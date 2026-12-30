import json
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_attachments import AgentAttachmentService
from feishu_ops.application.agent_requests import build_agent_request
from feishu_ops.application.agent_runtime import AgentRunService
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.extractors.attachment_archive import ArchiveError, read_attachment_archive
from feishu_ops.persistence.models import (
    AgentRunModel,
    ArtifactModel,
    Base,
    DailySubmissionModel,
    NotificationSettingModel,
    PerformanceDailySummaryModel,
    PiDeliveryModel,
    PiTeamModel,
)
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.scheduler.pi_missing_submissions import send_missing_submissions

DAY = date(2026, 12, 19)


class FakeFeishu:
    def __init__(self):
        self.blobs = {}
        self.messages = []
        self.images = []

    async def download_message_resource(self, message_id, key, resource_type):
        return httpx.Response(200, content=self.blobs[key])

    async def send_message(self, recipient_type, recipient, content, **options):
        self.messages.append((recipient_type, recipient, content, options))
        return f"response-{len(self.messages)}"

    async def upload_image(self, content):
        assert content.startswith(b"\x89PNG\r\n\x1a\n")
        self.images.append(content)
        return "image_key"


class FakePi:
    def __init__(self):
        self.recognitions = {}
        self.skills = []

    async def run(self, request):
        if "business_analysis" in request:
            skill = request["business_analysis"]
            self.skills.append(skill["skill"])
            return {"text": json.dumps({"actions": skill["actions"]}), "status": "completed"}
        assert request["team_id"] == "t1"
        name = request["attachments"][0]["file_name"]
        return {"text": json.dumps(self.recognitions[name]), "status": "completed"}


def event(number, content, message_type="text", tenant="tenant-1", operator="ou-owner"):
    return EventEnvelope(
        f"ev-{number}", "im.message.receive_v1", "app", tenant, f"om-{number}",
        "chat-1", "p2p", message_type, json.dumps(content),
        {"event": {"message": {"create_time": str(1_800_000_000_000 + number)}}},
        sender_open_id=operator,
    )


async def confirm_performance(service, sessions, tenant="tenant-1", team_id="t1", operator="ou-owner"):
    with sessions() as session:
        artifact = session.scalars(select(ArtifactModel).where(
            ArtifactModel.tenant_key == tenant,
            ArtifactModel.team_id == team_id,
            ArtifactModel.artifact_type.in_(("performance_csv", "performance_xlsx")),
            ArtifactModel.validation_status == "pending_confirmation",
        ).order_by(ArtifactModel.id.desc())).first()
        assert artifact is not None
        artifact_id = artifact.artifact_id
    await service.confirm_performance_import(tenant, team_id, artifact_id, operator, "confirm-test")
    return artifact_id


async def test_three_pi_skills_and_20h_reminder(tmp_path):
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add_all([
            PiTeamModel(
                tenant_key="tenant-1", team_id="t1", name="星光团", guarantee_sound_waves=450000,
                reminder_operator_id="ou-director", reminder_chat_id="oc-private",
            ),
            PiTeamModel(tenant_key="tenant-2", team_id="t1", name="星光团"),
        ])
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        for dataset in ("performance", "sessions", "screenshots"):
            permissions.grant(
                "tenant-1", "ou-owner", "operator", dataset, ["write", "read", "send"], ["t1"],
            )
        permissions.grant("tenant-1", "ou-director", "director", "submission", ["send"], ["t1"])
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    runtime = AgentRunService(sessions)
    assert runtime.create_from_event(event(2, {"text": "你好"})).team_id == "t1"
    assert runtime.create_from_event(event(3, {"text": "你好"}, tenant="tenant-2")).team_id is None
    assert runtime.create_from_event(event(4, {"text": "你好"}, operator="ou-other")).team_id is None

    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)

    async def upload(index, name, content, recognition, is_image=False):
        feishu.blobs[name] = content
        pi.recognitions[name] = recognition
        key = "image_key" if is_image else "file_key"
        incoming = event(index, {key: name, "file_name": name}, "image" if is_image else "file")
        await service.handle(incoming)
        return incoming

    mapping = {"table": "CSV", "header_row": 0, "date_column": 0, "value_columns": [1]}
    performance = {"artifact_type": "performance_csv"}
    history = "2026-12-18,1\n" * 30
    await upload(10, "p.csv", ("日期,当日音浪\n" + history + f"{DAY},300000\n").encode(), performance)
    await confirm_performance(service, sessions)
    assert not feishu.images
    upper = await upload(
        11, "p2.csv", ("日期,当日音浪\n" + history + f"{DAY},300001\n").encode(), performance,
    )
    assert not feishu.images
    paid_messages = len(feishu.messages)
    await service.handle(upper)
    assert len(feishu.messages) == paid_messages
    await confirm_performance(service, sessions)
    assert len(feishu.images) == 1
    paid_messages = len(feishu.messages)
    feishu.blobs["same-performance.csv"] = feishu.blobs["p2.csv"]
    await service.handle(event(
        12, {"file_key": "same-performance.csv", "file_name": "same-performance.csv"}, "file",
    ))
    assert len(feishu.messages) == paid_messages + 1
    assert "已复用归档数据" in str(feishu.messages[-1][2])

    session_mapping = {
        "artifact_type": "session_list_csv", "mapping": {**mapping, "label_column": 2},
    }
    for offset, value in ((3, 1000), (2, 1000), (1, 1000), (0, 300)):
        day = DAY - timedelta(days=offset)
        await upload(
            20 - offset, f"session-{day}.csv",
            f"直播开始时间,进房人数,标题\n{day} 9:30:00,{value},晚场\n".encode(),
            session_mapping,
        )

    png = b"\x89PNG\r\n\x1a\n"
    for offset in (3, 2, 1):
        day = DAY - timedelta(days=offset)
        await upload(30 - offset, f"first-{day}.png", png + str(day).encode(), {
            "artifact_type": "first_gift_fans_image", "session_start": f"{day}T10:00:00",
            "fans": [{"fan_id": "a"}, {"fan_id": "b"}], "fans_complete": True,
        }, True)
    await upload(32, "traffic.png", png + b"traffic", {
        "artifact_type": "traffic_detail_image", "session_start": f"{DAY}T10:00:00",
        "business_date": str(DAY), "traffic": 250,
    }, True)
    await upload(33, "fans.png", png + b"fans", {
        "artifact_type": "like_tipping_fans_image", "fans_complete": True,
        "fans": [{"fan_id": "a", "gift_amount": 5}, {"fan_id": "c", "likes": 200, "gift_amount": 0}],
    }, True)

    assert await send_missing_submissions(sessions, feishu, DAY) == 1
    assert await send_missing_submissions(sessions, feishu, DAY) == 0
    assert feishu.messages[-1][:2] == ("chat_id", "oc-private")
    assert "09:00 运营缺报" in json.dumps(feishu.messages[-1][2], ensure_ascii=False)
    assert "首次送礼" in json.dumps(feishu.messages[-1][2], ensure_ascii=False)
    assert "业绩表" not in json.dumps(feishu.messages[-1][2], ensure_ascii=False)
    await upload(34, "today-first.png", png + b"first", {
        "artifact_type": "first_gift_fans_image", "fans": [{"nickname": "粉丝"}],
    }, True)
    assert await send_missing_submissions(sessions, feishu, DAY) == 0

    with sessions() as session:
        assert len(list(session.scalars(select(ArtifactModel).where(
            ArtifactModel.artifact_type == "performance_csv",
        )))) == 2
        outputs = {row.kind: row.payload for row in session.scalars(
            select(PiDeliveryModel).where(PiDeliveryModel.business_date == DAY).order_by(
                PiDeliveryModel.kind,
            ),
        )}
        reports = list(session.scalars(select(PiDeliveryModel).where(
            PiDeliveryModel.kind == "performance-trend", PiDeliveryModel.business_date == DAY,
        )))
        assert sorted(row.payload["result"]["monthly_cumulative_sound_waves"] for row in reports) == [
            300030, 300031,
        ]
        assert outputs["session-traffic-trend"]["result"]["trend_status"] == "down"
        assert outputs["session-traffic-trend"]["result"]["history_days"] == 3
        assert outputs["return-gift-potential-fans"]["result"]["return_gift_rate"] == 0.5
        assert outputs["return-gift-potential-fans"]["result"]["potential_fans"][0]["name"] == "c"
        assert set(session.scalars(select(DailySubmissionModel.status).where(
            DailySubmissionModel.tenant_key == "tenant-1", DailySubmissionModel.business_date == DAY
        ))) == {"valid"}
        assert session.scalar(select(AgentRunModel).where(AgentRunModel.message_id == "om-33")).status == "completed"
    assert set(pi.skills) == {"performance-trend", "session-traffic-trend", "return-gift-potential-fans"}


async def test_folder_archive_merges_screenshot_pages_and_replays_safely(tmp_path, monkeypatch):
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    selection = event(1, {"text": "当前团队：星光团"})
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", "ou-owner", "operator", "screenshots", ["write", "read", "send"], ["t1"],
        )
        selected = select_team(
            session, build_agent_request(selection, "select-team"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()

    class RateLimitedPi(FakePi):
        rate_limited = False

        async def run(self, request):
            if not self.rate_limited:
                self.rate_limited = True
                response = httpx.Response(429, request=httpx.Request("POST", "http://pi.test/agent/run"))
                response.raise_for_status()
            return await super().run(request)

    monkeypatch.setattr(
        "feishu_ops.application.agent_attachments.ARCHIVE_RATE_LIMIT_DELAYS", (0,),
    )
    feishu, pi = FakeFeishu(), RateLimitedPi()
    archive = BytesIO()
    names = [
        "早场/点赞2.png", "早场/点赞1.png", "早场/首次送礼.png", "早场/流量.png",
        "晚场/流量2.png", "无法归场.png",
    ]
    with ZipFile(archive, "w") as package:
        for name in names:
            package.writestr(name, b"\x89PNG\r\n\x1a\n" + name.encode())
        package.writestr("早场/备注.txt", "ignored")
    feishu.blobs["folder.zip"] = archive.getvalue()
    pi.recognitions.update({
        "流量.png": {"artifact_type": "traffic_detail_image", "session_start": f"{DAY}T10:00:00", "traffic": 250},
        "流量2.png": {"artifact_type": "traffic_detail_image", "session_start": f"{DAY}T20:00:00", "traffic": 400},
        "首次送礼.png": {"artifact_type": "first_gift_fans_image", "fans": [{"nickname": "小舟"}]},
        "点赞1.png": {"artifact_type": "like_tipping_fans_image", "fans": [{"nickname": "小舟", "likes": 50}]},
        "点赞2.png": {"artifact_type": "like_tipping_fans_image", "fans": [{"nickname": "小林", "likes": 200}]},
        "无法归场.png": {"artifact_type": "like_tipping_fans_image", "fans": [{"nickname": "路人", "likes": 200}]},
    })
    upload = event(10, {"file_key": "folder.zip", "file_name": "场次截图.zip"}, "file")
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    await service.handle(upload)
    await service.handle(upload)
    assert [message[2]["header"]["title"]["content"] for message in feishu.messages] == [
        "文件夹处理结果", "返场复送与潜力粉丝", "单场粉丝留存复盘", "单场粉丝留存复盘",
    ]
    assert pi.skills == ["return-gift-potential-fans"]
    with sessions() as session:
        run = session.scalar(select(AgentRunModel))
        assert "已归档 **5** 项 · 待确认 **1** 项 · 跳过 **1** 项" in run.result_payload["receipt"]
        assert len(run.request_payload["archive_members"]) == 5
        assert session.scalar(select(DailySubmissionModel)).status == "valid"
        assert len(list(session.scalars(select(ArtifactModel)))) == 6
        result = session.scalar(select(PiDeliveryModel).where(
            PiDeliveryModel.kind == "return-gift-potential-fans",
        )).payload["result"]
        assert [fan["name"] for fan in result["potential_fans"]] == ["小林", "小舟"]

    complete_archive = BytesIO()
    with ZipFile(complete_archive, "w") as package:
        for name in names[:-1]:
            package.writestr(name, b"\x89PNG\r\n\x1a\n" + name.encode())
    feishu.blobs["complete.zip"] = complete_archive.getvalue()
    pi.recognitions["点赞2.png"]["fans"] = [{"nickname": "小林新版", "likes": 220}]
    await service.handle(event(11, {"file_key": "complete.zip", "file_name": "complete.zip"}, "file"))
    assert pi.skills == ["return-gift-potential-fans", "return-gift-potential-fans"]
    with sessions() as session:
        recent = list(session.scalars(select(PiDeliveryModel).where(
            PiDeliveryModel.kind == "return-gift-potential-fans",
        )))
        assert {"小林新版", "小舟"} in [
            {fan["name"] for fan in row.payload["result"]["potential_fans"]} for row in recent
        ]
        artifact_ids = set(session.scalars(select(ArtifactModel.artifact_id)))
    pi.recognitions.clear()
    sent = len(feishu.messages)
    await service.handle(event(12, {"file_key": "complete.zip", "file_name": "renamed.zip"}, "file"))
    assert len(feishu.messages) == sent + 1
    assert "已复用 **5** 项" in str(feishu.messages[-1][2])
    with sessions() as session:
        assert set(session.scalars(select(ArtifactModel.artifact_id))) == artifact_ids


def test_rejects_unsafe_archive_members():
    archive = BytesIO()
    with ZipFile(archive, "w") as package:
        package.writestr("../image.png", b"image")
    with pytest.raises(ArchiveError, match="无效路径"):
        read_attachment_archive(archive.getvalue())


async def test_missing_submissions_go_to_management_chat() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.commit()
    feishu = FakeFeishu()
    assert await send_missing_submissions(
        sessions, feishu, DAY, management_chat_id="oc-big-group",
    ) == 1
    assert feishu.messages[-1][:2] == ("chat_id", "oc-big-group")
    assert "09:00 运营缺报" in json.dumps(feishu.messages[-1][2], ensure_ascii=False)
    assert "星光团" in json.dumps(feishu.messages[-1][2], ensure_ascii=False)
    assert await send_missing_submissions(
        sessions, feishu, DAY, management_chat_id="oc-big-group",
    ) == 0


async def test_celebration_image_goes_to_management_chat(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", "ou-owner", "operator", "performance",
            ["write", "read", "send"], ["t1"],
        )
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    with sessions() as session:
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    content = ("日期,当日音浪\n" + "2026-12-18,1\n" * 30 + f"{DAY},300001\n").encode()
    feishu.blobs["p.csv"] = content
    pi.recognitions["p.csv"] = {"artifact_type": "performance_csv"}
    await service.handle(event(10, {"file_key": "p.csv", "file_name": "p.csv"}, "file"))
    assert not feishu.images
    await confirm_performance(service, sessions)
    assert len(feishu.images) == 1
    assert feishu.messages[-1][:2] == ("chat_id", "oc-big-group")
    assert feishu.messages[-1][3]["msg_type"] == "post"
    post = feishu.messages[-1][2]["zh_cn"]
    assert post["title"] == "2026年12月19日喜报"
    assert post["content"][0][0]["text"] == "恭喜星光团单日突破3万🎉🎉🎉"
    assert post["content"][1][0]["tag"] == "img"
    assert post["content"][1][0]["image_key"] == "image_key"


async def test_performance_preview_compares_and_trims_future_zero_rows(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.add(PerformanceDailySummaryModel(
            tenant_key="tenant-1", team_id="t1", biz_date=date(2026, 12, 26),
            total_wave=100,
        ))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", "ou-owner", "operator", "performance",
            ["write", "read", "send"], ["t1"],
        )
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    content = (
        "日期,当日音浪\n" + "2026-12-18,1\n" * 20
        + "2026-12-26,559754\n"
        + "".join(f"2026-12-{day},0\n" for day in range(27, 32))
    ).encode()
    feishu.blobs["p.csv"] = content
    pi.recognitions["p.csv"] = {"artifact_type": "performance_csv"}
    await service.handle(event(10, {"file_key": "p.csv", "file_name": "p.csv"}, "file"))

    with sessions() as session:
        artifact = session.scalars(select(ArtifactModel).where(
            ArtifactModel.artifact_type == "performance_csv",
        ).order_by(ArtifactModel.id.desc())).first()
        assert artifact is not None
        assert artifact.business_date == date(2026, 12, 26)
        assert artifact.validation_status == "pending_confirmation"
        preview = (artifact.canonical_data or {})["preview"]
        assert preview["changed_date_count"] == 1
        assert preview["changes"][0]["kind"] == "date_changed"
        assert "100 → 559,754" in preview["changes"][0]["detail"]
        assert session.scalars(select(PerformanceDailySummaryModel).where(
            PerformanceDailySummaryModel.biz_date == date(2026, 12, 26),
        )).one().total_wave == 100

    # The preview card is sent, but no celebration happens before confirmation.
    assert not feishu.images
    cards = [m[2] for m in feishu.messages if isinstance(m[2], dict)]
    assert any("业绩表更新确认" in json.dumps(card, ensure_ascii=False) for card in cards)
    assert not any("数据库" in json.dumps(card, ensure_ascii=False) for card in cards)
    assert any("559,754" in json.dumps(card, ensure_ascii=False) for card in cards)

    await confirm_performance(service, sessions)
    with sessions() as session:
        assert session.scalars(select(PerformanceDailySummaryModel).where(
            PerformanceDailySummaryModel.biz_date == date(2026, 12, 26),
        )).one().total_wave == 559754
        assert not list(session.scalars(select(PerformanceDailySummaryModel).where(
            PerformanceDailySummaryModel.biz_date > date(2026, 12, 26),
        )))
    assert len(feishu.images) == 1
    assert any(m[:2] == ("chat_id", "oc-big-group") for m in feishu.messages)


async def test_missing_submissions_use_database_notification_setting() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-db-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
    feishu = FakeFeishu()
    assert await send_missing_submissions(sessions, feishu, DAY) == 1
    assert feishu.messages[-1][:2] == ("chat_id", "oc-db-group")


async def _session_upload_setup(sessions, operator: str = "ou-owner") -> None:
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", operator, "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", operator, "operator", "sessions",
            ["write", "read", "send"], ["t1"],
        )
        selection = event(1, {"text": "当前团队：星光团"}, operator=operator)
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()


def _session_list_csv(day: date, wave_a: int, wave_b: int) -> bytes:
    header = (
        "直播间标题,直播开始时间,直播结束时间,直播时长,曝光人数,进直播间人数,音浪(火力),"
        "评论人数,点赞次数\n"
    )
    rows = [
        f"早场,{day} 09:00,{day} 10:00,3600,10000,500,{wave_a},20,100\n",
        f"晚场,{day} 20:00,{day} 21:00,3600,10000,800,{wave_b},30,200\n",
    ]
    return (header + "".join(rows)).encode("utf-8")


SESSION_RECOGNITION = {
    "artifact_type": "session_list_csv",
    "mapping": {
        "table": "CSV", "header_row": 0, "date_column": 1,
        "value_columns": [4], "label_column": 0,
    },
}


async def test_session_list_upload_triggers_group_celebration(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    await _session_upload_setup(sessions)
    with sessions() as session:
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            celebration_threshold=300000,
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    feishu.blobs["sessions.csv"] = _session_list_csv(DAY, 200_000, 150_000)
    pi.recognitions["sessions.csv"] = SESSION_RECOGNITION
    await service.handle(event(10, {"file_key": "sessions.csv", "file_name": "sessions.csv"}, "file"))
    assert len(feishu.images) == 1
    group_messages = [m for m in feishu.messages if m[0] == "chat_id" and m[1] == "oc-big-group"]
    assert len(group_messages) == 1
    assert "image_key" in json.dumps(group_messages[0][2], ensure_ascii=False)

    # Re-uploading the same day does not send another celebration image.
    feishu.blobs["sessions2.csv"] = _session_list_csv(DAY, 400_000, 100_000)
    pi.recognitions["sessions2.csv"] = SESSION_RECOGNITION
    await service.handle(event(11, {"file_key": "sessions2.csv", "file_name": "sessions2.csv"}, "file"))
    assert len(feishu.images) == 1
    assert len([m for m in feishu.messages if m[0] == "chat_id" and m[1] == "oc-big-group"]) == 1


async def test_session_list_celebration_uses_configured_threshold(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    await _session_upload_setup(sessions)
    with sessions() as session:
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            celebration_threshold=500_000,
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    feishu.blobs["sessions.csv"] = _session_list_csv(DAY, 200_000, 150_000)
    pi.recognitions["sessions.csv"] = SESSION_RECOGNITION
    await service.handle(event(10, {"file_key": "sessions.csv", "file_name": "sessions.csv"}, "file"))
    assert not feishu.images


async def test_performance_celebration_does_not_depend_on_uploader_read_permission(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        # 只有上传权限，没有业绩数据的查看/分析权限
        permissions.grant("tenant-1", "ou-owner", "operator", "performance", ["write"], ["t1"])
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    content = ("日期,当日音浪\n" + "2026-12-18,1\n" * 30 + f"{DAY},300001\n").encode()
    feishu.blobs["p.csv"] = content
    pi.recognitions["p.csv"] = {"artifact_type": "performance_csv"}
    await service.handle(event(10, {"file_key": "p.csv", "file_name": "p.csv"}, "file"))
    assert not feishu.images
    await confirm_performance(service, sessions)
    assert len(feishu.images) == 1
    assert any(m[:2] == ("chat_id", "oc-big-group") for m in feishu.messages)
    with sessions() as session:
        rows = list(session.scalars(select(PiDeliveryModel)))
        assert not [row for row in rows if row.kind == "performance-trend"]
        celebration = next(row for row in rows if row.kind == "celebration")
        assert celebration.message_id


async def test_session_celebration_does_not_depend_on_uploader_read_permission(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant("tenant-1", "ou-owner", "operator", "sessions", ["write"], ["t1"])
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(sessions, feishu, pi, tmp_path)
    feishu.blobs["sessions.csv"] = _session_list_csv(DAY, 200_000, 150_000)
    pi.recognitions["sessions.csv"] = SESSION_RECOGNITION
    await service.handle(event(10, {"file_key": "sessions.csv", "file_name": "sessions.csv"}, "file"))
    assert len(feishu.images) == 1
    assert any(m[:2] == ("chat_id", "oc-big-group") for m in feishu.messages)


async def test_disabled_performance_trend_keeps_celebration(tmp_path) -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
        session.add(NotificationSettingModel(
            tenant_key="tenant-1", management_chat_id="oc-big-group",
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ))
        session.commit()
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-owner", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", "ou-owner", "operator", "performance",
            ["write", "read", "send"], ["t1"],
        )
        selection = event(1, {"text": "当前团队：星光团"})
        selected = select_team(
            session, build_agent_request(selection, "team-selection"), event_order(selection),
        )
        assert selected and selected.team_name == "星光团"
        session.commit()
    feishu, pi = FakeFeishu(), FakePi()
    service = AgentAttachmentService(
        sessions, feishu, pi, tmp_path, disabled_skills={"performance-trend"},
    )
    content = ("日期,当日音浪\n" + "2026-12-18,1\n" * 30 + f"{DAY},300001\n").encode()
    feishu.blobs["p.csv"] = content
    pi.recognitions["p.csv"] = {"artifact_type": "performance_csv"}
    await service.handle(event(10, {"file_key": "p.csv", "file_name": "p.csv"}, "file"))
    await confirm_performance(service, sessions)
    with sessions() as session:
        kinds = [row.kind for row in session.scalars(select(PiDeliveryModel))]
        assert "performance-trend" not in kinds
        assert "celebration" in kinds
    assert len(feishu.images) == 1
    assert any(m[:2] == ("chat_id", "oc-big-group") for m in feishu.messages)
