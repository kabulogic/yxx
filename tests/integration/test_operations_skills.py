from datetime import date, timedelta
from io import BytesIO

from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.admin.service import decide_support_cycle
from feishu_ops.application.agent_requests import AgentRequest
from feishu_ops.application.chat_data import answer_chat
from feishu_ops.application.operations_ingest import (
    ingest_anchor_performance,
    ingest_session_csv,
)
from feishu_ops.application.pi_context import GROUP_SELECTION_OPERATOR_ID, select_team
from feishu_ops.persistence.models import (
    AnchorModel,
    AnchorPerformanceDailyModel,
    AuditLogModel,
    Base,
    DailySessionListModel,
    FanFirstGiftLogModel,
    FanIdentityMapModel,
    FanLikeRewardLogModel,
    PiConversationModel,
    PiTeamModel,
    SessionTrafficDetailModel,
    TeamAnchorModel,
    UserModel,
)
from feishu_ops.skills.operations import (
    compute_anchor_support_guard,
    compute_session_fan_retention,
    compute_session_traffic_funnel,
)


def factory():
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(engine)


def team_row(team_id: str = "team-1", name: str = "星光团") -> PiTeamModel:
    return PiTeamModel(
        tenant_key="tenant-1", team_id=team_id, name=name, active=True,
        owner_operator_id="usr-op",
    )


def session_csv(day: date, value: int, *, gift: int = 10, comment: int = 10) -> bytes:
    header = (
        "直播间标题,直播开始时间,直播结束时间,直播时长,曝光人数,曝光次数,进直播间人数,"
        "进直播间次数,打赏人数,打赏次数,人均观看时长,pk次数,新增粉丝,音浪(火力),"
        "直播间封面点击率,开播端,ACU,评论人数,点赞次数\n"
    )
    rows = [
        (
            f"早场,{day} 09:00,{day} 10:00,3600,10000,0,500,0,{gift},0,300,0,5,{value},"
            f"0.05,抖音,100,{comment},200\n"
        ),
        (
            f"短场,{day} 20:00,{day} 20:30,1800,20000,0,800,0,5,0,100,0,1,50,"
            "0.05,抖音,80,5,10\n"
        ),
    ]
    return (header + "".join(rows)).encode("utf-8")


async def test_ingest_session_list_and_traffic_funnel() -> None:
    sessions = factory()
    with sessions() as session:
        session.add(team_row())
        session.flush()
        day = date(2026, 12, 18)
        for offset in (3, 2, 1, 0):
            ingest_session_csv(
                session, session.get(PiTeamModel, ("tenant-1", "team-1")),
                f"artifact-{offset}", session_csv(day - timedelta(days=offset), 1000 + offset),
            )
        session.commit()
        rows = session.scalars(select(DailySessionListModel)).all()
        assert len(rows) == 8
        result = compute_session_traffic_funnel(
            session, session.get(PiTeamModel, ("tenant-1", "team-1")), day,
        )
        assert result["valid_session_count"] == 1
        assert result["excluded_session_count"] == 1
        assert result["metrics"]["enter_rate"]["value"] == (500 + 800) / (10000 + 20000)
        assert result["metrics"]["gift_rate"]["value"] == (10 + 5) / (500 + 800)
        assert result["metrics"]["gift_rate"]["pass"] is False
        assert result["metrics"]["comment_rate"]["pass"] is False
        assert result["traffic_pool"]["tier"] == "primary"
        assert len(result["hook_scripts"]["gift"]) == 5
        assert len(result["hook_scripts"]["comment"]) == 5
        assert result["suggestions"]


def test_anchor_xlsx_ingest_and_support_guard() -> None:
    sessions = factory()
    with sessions() as session:
        team = team_row()
        session.add(team)
        session.add_all([
            AnchorModel(
                tenant_key="tenant-1", anchor_id="anc-a", stage_name="沉星",
                real_name="苏星", aliases=[], status="active",
                first_live_date=date(2026, 12, 15) - timedelta(days=44),
            ),
            AnchorModel(
                tenant_key="tenant-1", anchor_id="anc-b", stage_name="锦澄",
                real_name="李威", aliases=[], status="active",
            ),
        ])
        biz = date(2026, 12, 15)
        first_live = biz - timedelta(days=44)
        session.add(TeamAnchorModel(
            tenant_key="tenant-1", team_id="team-1", anchor_id="anc-a",
            first_live_date=first_live, joined_at=first_live + timedelta(days=5),
            is_active=True,
        ))
        session.flush()

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "开播明细"
        sheet.append(["测试表"])
        sheet.append(["日期", "姓名", None, None, "开播时长（h）", "业绩（音浪）", "备注"])
        sheet.append([None, "苏星（沉星）", "李威（锦澄）", "主号", None, None, None])
        sheet.append([date(2026, 10, 31), 1000, 500, 200, 7, 1700, "测试"])
        buffer = BytesIO()
        workbook.save(buffer)
        count = ingest_anchor_performance(
            session, team, "artifact-xlsx", buffer.getvalue(),
        )
        assert count == 2
        perf = session.scalars(select(AnchorPerformanceDailyModel)).all()
        by_name = {row.anchor_raw_name: row for row in perf}
        assert by_name["苏星（沉星）"].anchor_id == "anc-a"
        assert by_name["李威（锦澄）"].anchor_id == "anc-b"
        assert by_name["苏星（沉星）"].wave == 1000

        # Seed cycle 1 wave so support amount falls in "special" tier.
        session.add(AnchorPerformanceDailyModel(
            tenant_key="tenant-1", team_id="team-1", biz_date=first_live,
            anchor_id="anc-a", anchor_raw_name="沉星", wave=10000,
        ))
        session.commit()

        result = compute_anchor_support_guard(session, team, biz)
        assert result["cycles"]
        cycle1 = next(
            item for item in result["cycles"]
            if item["anchor_id"] == "anc-a" and item["cycle_no"] == 1
        )
        assert cycle1["support_amount"] == 5000.0
        assert cycle1["tier"] == "special"
        assert result["reviews"]
        review = result["reviews"][0]
        assert review["window_day"] == 45
        # Re-running is idempotent.
        again = compute_anchor_support_guard(session, team, biz)
        assert len(again["reviews"]) == 1

        director = UserModel(
            tenant_key="tenant-1", user_id="usr-dir", name="总监",
            role="director", status="active", feishu_open_id="ou-dir",
        )
        session.add(director)
        session.flush()
        decision = decide_support_cycle(
            session, "tenant-1", team_id="team-1", anchor_id="anc-a",
            cycle_no=1, approve=True, actor=director,
        )
        assert decision["status"] == "approved"
        assert decision["already_decided"] is False
        repeated = decide_support_cycle(
            session, "tenant-1", team_id="team-1", anchor_id="anc-a",
            cycle_no=1, approve=False, actor=director,
        )
        assert repeated["already_decided"] is True
        assert repeated["status"] == "approved"
        audit = session.scalars(select(AuditLogModel)).all()
        assert any(row.action == "approve" for row in audit)


def test_session_fan_retention_skill() -> None:
    sessions = factory()
    with sessions() as session:
        team = team_row()
        session.add(team)
        session.add(FanIdentityMapModel(
            fan_uid="fan-a", tenant_key="tenant-1", latest_nickname="阿青",
            nickname_hash="hash-a",
        ))
        session.add(FanIdentityMapModel(
            fan_uid="fan-c", tenant_key="tenant-1", latest_nickname="大鹏",
            nickname_hash="hash-c",
        ))
        day = date(2026, 12, 18)
        session.add(SessionTrafficDetailModel(
            tenant_key="tenant-1", team_id="team-1", session_id="session-1",
            session_date=day, start_time=day, duration_sec=7300,
            wave_income=10000, enter_users=100, exposure_users=20000,
            gift_users=3, comment_users=10,
        ))
        session.add_all([
            FanFirstGiftLogModel(
                tenant_key="tenant-1", team_id="team-1", session_id="old-1",
                session_date=day - timedelta(days=2), source_tab="first_gift",
                fan_uid="fan-a", nickname="阿青", rank_no=1, contribution_value=1200,
            ),
            FanFirstGiftLogModel(
                tenant_key="tenant-1", team_id="team-1", session_id="old-2",
                session_date=day - timedelta(days=2), source_tab="first_gift",
                fan_uid=None, nickname="普通", rank_no=2, contribution_value=400,
            ),
            FanLikeRewardLogModel(
                tenant_key="tenant-1", team_id="team-1", session_id="session-1",
                session_date=day, source_tab="like_reward", fan_uid="fan-a",
                nickname="阿青", rank_no=1, contribution_value=2000,
            ),
            FanLikeRewardLogModel(
                tenant_key="tenant-1", team_id="team-1", session_id="session-1",
                session_date=day, source_tab="like_reward", fan_uid="fan-c",
                nickname="大鹏", rank_no=2, contribution_value=15000,
            ),
        ])
        session.commit()
        result = compute_session_fan_retention(session, team, "session-1")
        assert result["return_gift_rate"] == 0.5
        assert result["return_gift_count"] == 1
        assert result["first_gift_baseline_count"] == 2
        assert any(item["name"] == "阿青" and item["current_wave"] == 2000
                   for item in result["potential_fans"])
        assert any(item["reason"] == "返场消费递增" for item in result["potential_fans"])
        assert result["duration_diagnosis"]["range"] == "long"
        assert result["duration_diagnosis"]["hourly_wave"] > 4900
        assert result["duration_diagnosis"]["hourly_wave_per_entrant"] > 49
        assert result["whale_trends"][0]["trend"] == "首次大额到场"


async def test_free_query_respects_team_permissions() -> None:
    sessions = factory()
    with sessions() as session:
        session.add_all([
            team_row("team-a", "团A"),
            PiTeamModel(
                tenant_key="tenant-1", team_id="team-b", name="团B", active=True,
                owner_operator_id="usr-other",
            ),
            UserModel(
                tenant_key="tenant-1", user_id="usr-op", name="运营",
                role="operator", status="active", feishu_open_id="ou-op",
            ),
            UserModel(
                tenant_key="tenant-1", user_id="usr-other", name="其他运营",
                role="operator", status="active",
            ),
            UserModel(
                tenant_key="tenant-1", user_id="usr-dir", name="总监",
                role="director", status="active",
            ),
        ])
        day = date(2026, 12, 18)
        for team_id in ("team-a", "team-b"):
            session.add(DailySessionListModel(
                tenant_key="tenant-1", team_id=team_id, biz_date=day,
                start_time=day, duration_sec=3600, exposure_users=10000,
                enter_users=500, gift_users=10, comment_users=20, wave=1000,
            ))
        session.commit()

    request = AgentRequest(
        run_id="run-q", conversation_id="tenant:p2p:ou-op",
        tenant_key="tenant-1", operator_id="ou-op", user_id="ou-op",
        open_id="ou-op", union_id=None, chat_id="chat", chat_type="p2p",
        message_id="msg-q", message="查所有团场次", team_id="team-a",
    )

    class Planner:
        async def run(self, payload):
            assert payload["chat_query_context"]["accessible_teams"] == ["团A"]
            return {"data_query": {"dataset": "daily_sessions", "team": "all"}}

    answer = await answer_chat(sessions, Planner(), request, "Asia/Shanghai")
    assert "团A" in answer and "团B" not in answer
    assert "每日" not in answer


async def test_group_query_uses_shared_team_binding_and_blocks_sensitive_data() -> None:
    sessions = factory()
    with sessions() as session:
        session.add_all([
            team_row("team-a", "团A"),
            PiTeamModel(
                tenant_key="tenant-1", team_id="team-b", name="团B", active=True,
                owner_operator_id="usr-other",
            ),
            UserModel(
                tenant_key="tenant-1", user_id="usr-op", name="运营",
                role="operator", status="active", feishu_open_id="ou-op",
            ),
            UserModel(
                tenant_key="tenant-1", user_id="usr-other", name="其他运营",
                role="operator", status="active",
            ),
        ])
        day = date(2026, 12, 18)
        for team_id in ("team-a", "team-b"):
            session.add(DailySessionListModel(
                tenant_key="tenant-1", team_id=team_id, biz_date=day,
                start_time=day, duration_sec=3600, exposure_users=10000,
                enter_users=500, gift_users=10, comment_users=20, wave=1000,
            ))
        session.commit()

    request = AgentRequest(
        run_id="run-group", conversation_id="tenant-1:group:oc-group",
        tenant_key="tenant-1", operator_id="ou-op", user_id="ou-op",
        open_id="ou-op", union_id=None, chat_id="oc-group", chat_type="group",
        message_id="msg-group", message="当前团队：团A", team_id=None,
    )
    with sessions() as session:
        selection = select_team(session, request, "0000000000000001:msg-group")
        assert selection is not None and selection.team_name == "团A"
        session.commit()
        row = session.scalars(select(PiConversationModel)).first()
        assert row is not None
        assert row.operator_id == GROUP_SELECTION_OPERATOR_ID
        assert row.team_id == "team-a"

    class Planner:
        def __init__(self, query):
            self.query = query

        async def run(self, payload):
            self.context = payload["chat_query_context"]
            return {"data_query": self.query}

    query_request = AgentRequest(
        run_id="run-group-2", conversation_id="tenant-1:group:oc-group",
        tenant_key="tenant-1", operator_id="ou-op", user_id="ou-op",
        open_id="ou-op", union_id=None, chat_id="oc-group", chat_type="group",
        message_id="msg-group-2", message="查场次", team_id=None,
    )
    planner = Planner({"dataset": "daily_sessions"})
    answer = await answer_chat(sessions, planner, query_request, "Asia/Shanghai")
    assert "团A" in answer and "团B" not in answer
    assert planner.context["accessible_teams"] == ["团A"]

    sensitive = await answer_chat(
        sessions, Planner({"dataset": "fans"}), query_request, "Asia/Shanghai",
    )
    assert "敏感数据" in sensitive
    other_team = await answer_chat(
        sessions, Planner({"dataset": "daily_sessions", "team": "团B"}),
        query_request, "Asia/Shanghai",
    )
    assert "群聊只能查询已绑定团队" in other_team


def test_performance_xlsx_skips_trailing_empty_zero_rows() -> None:
    from feishu_ops.application.operations_ingest import parse_anchor_performance_xlsx

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["日期", "姓名", "业绩（音浪）", "备注"])
    sheet.append([date(2026, 12, 26), "苏星", 559754, ""])
    sheet.append([date(2026, 12, 27), None, 0, ""])
    sheet.append([date(2026, 12, 28), None, 0, ""])
    sheet.append([date(2026, 12, 29), None, 0, "团休"])
    buffer = BytesIO()
    workbook.save(buffer)
    records = parse_anchor_performance_xlsx(buffer.getvalue())
    assert [record["biz_date"] for record in records] == [
        date(2026, 12, 26), date(2026, 12, 29),
    ]


def test_operations_results_skips_disabled_anchor_support_guard(monkeypatch) -> None:
    from types import SimpleNamespace

    from feishu_ops.skills import operations

    def boom(*args, **kwargs):
        raise AssertionError("disabled skill should not be computed")

    monkeypatch.setattr(operations, "compute_anchor_support_guard", boom)
    artifact = SimpleNamespace(
        artifact_type="performance_xlsx", business_date=date(2026, 12, 30), sha256="hash",
    )
    assert operations.operations_results(
        None, None, artifact, disabled_skills={"anchor_support_guard"},
    ) == []


def test_scheduled_anchor_support_guard_skips_when_disabled(monkeypatch) -> None:
    from feishu_ops.workers import tasks

    monkeypatch.setattr(tasks, "disabled_skill_names", lambda: {"anchor_support_guard"})
    assert tasks.run_anchor_support_guard_task("2026-12-30") == 0
