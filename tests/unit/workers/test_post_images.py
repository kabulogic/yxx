import json

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.config import Settings
from feishu_ops.persistence.models import ArtifactModel, Base, PiConversationModel, PiTeamModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.workers import tasks
from feishu_ops.workers.tasks import _post_attachments, _post_image_event


def test_post_image_events_get_increasing_order() -> None:
    from feishu_ops.api.feishu_events import EventEnvelope
    from feishu_ops.application.pi_context import event_order

    event = EventEnvelope(
        event_id="ev-1", event_type="im.message.receive_v1", app_id="app-1",
        tenant_key="tenant-1", message_id="om-1", chat_id="chat-1", chat_type="p2p",
        message_type="post", content="{}",
        payload={"event": {"message": {"create_time": "1800000000000"}}},
        sender_open_id="ou-1",
    )
    first = _post_image_event(event, "img-1", 0)
    second = _post_image_event(event, "img-2", 1)
    assert event_order(first) < event_order(second)
    assert first.message_id == event.message_id
    assert second.payload["post_image_index"] == 1


def test_post_attachments_extracts_img_and_files() -> None:
    from feishu_ops.api.feishu_events import EventEnvelope

    event = EventEnvelope(
        event_id="ev-files", event_type="im.message.receive_v1", app_id="app-1",
        tenant_key="tenant-1", message_id="om-files", chat_id="chat-1", chat_type="p2p",
        message_type="post",
        content=json.dumps({
            "title": "", "content": [[{"tag": "img", "image_key": "img-1"}]],
            "files": [
                {"file_key": "file-1", "file_name": "ScreenShot_1.png", "is_folder": False},
                {"file_key": "file-2", "file_name": "report.xlsx", "is_folder": False},
                {"file_key": "folder-1", "file_name": "folder", "is_folder": True},
            ],
        }),
        payload={}, sender_open_id="ou-1",
    )
    attachments = _post_attachments(event)
    assert [(item["type"], item["key"], item["name"]) for item in attachments] == [
        ("image", "img-1", "图片1.png"),
        ("image", "file-1", "ScreenShot_1.png"),
        ("file", "file-2", "report.xlsx"),
    ]


def test_post_with_many_images_processes_each_image(monkeypatch, tmp_path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'post-images.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="258-X"))
        session.add(PiConversationModel(
            tenant_key="tenant-1", operator_id="ou-1",
            conversation_id="tenant-1:p2p:ou-1", team_id="t1",
            selection_order="0000000000000001:seed",
        ))
    with sessions() as session:
        OperatorPermissionRepository(session).grant(
            "tenant-1", "ou-1", "operator", "artifact", ["analyze"], ["t1"],
        )
    replies = []
    pi_requests = []

    class PiClient:
        def __init__(self, *_):
            pass

        async def run(self, request):
            pi_requests.append(request)
            name = request["attachments"][0]["file_name"]
            return {
                "text": json.dumps({"artifact_type": "unknown", "file_name": name}),
                "status": "completed",
            }

    class FeishuClient:
        def __init__(self, *_):
            pass

        async def send_message(
            self, receive_id_type, receive_id, content, *, msg_type="interactive",
            idempotency_key=None,
        ):
            replies.append((receive_id_type, receive_id, content, msg_type))
            return f"reply-{len(replies)}"

        async def reply_message(self, message_id, content, msg_type="interactive"):
            replies.append(("reply", message_id, content, msg_type))
            return f"reply-{len(replies)}"

        async def download_message_resource(self, message_id, key, resource_type):
            return httpx.Response(
                200, content=b"\x89PNG\r\n\x1a\n" + key.encode(),
                headers={"content-type": "image/png"},
            )

    from feishu_ops.integrations.feishu.apps import FeishuAppCredentials

    settings = Settings(object_store_path=str(tmp_path))
    monkeypatch.setattr(tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(
        tasks, "resolve_tenant_app",
        lambda session, tenant_key, settings: FeishuAppCredentials(
            "app-1", "secret-1", tenant_key, "tenant",
        ),
    )
    monkeypatch.setattr(tasks, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(tasks, "create_session_factory", lambda _: sessions)
    monkeypatch.setattr(tasks, "PiAgentClient", PiClient)
    monkeypatch.setattr(tasks, "FeishuClient", FeishuClient)
    post = {
        "title": "",
        "content": [
            [{"tag": "img", "image_key": "img-1"}],
        ],
        "files": [
            {"file_key": "file-1", "file_name": "ScreenShot_1.png", "is_folder": False},
            {"file_key": "file-2", "file_name": "ScreenShot_2.png", "is_folder": False},
        ],
    }
    tasks.process_message_event_task.run({
        "header": {
            "event_id": "ev-post-1", "event_type": "im.message.receive_v1",
            "app_id": "app-1", "tenant_key": "tenant-1",
        },
        "event": {
            "sender": {"sender_id": {"open_id": "ou-1"}},
            "message": {
                "message_id": "om-post-1", "chat_id": "chat-1", "chat_type": "p2p",
                "message_type": "post",
                "content": json.dumps(post, ensure_ascii=False),
                "create_time": "1800000000000",
            },
        },
    })
    assert len(pi_requests) == 3
    assert len(replies) == 1
    summary = json.dumps(replies[0][2], ensure_ascii=False)
    assert "本次共收到 3 个附件" in summary
    assert "待确认类型 **3** 个" in summary
    assert "请发送文本" not in summary
    with sessions() as session:
        artifacts = list(session.scalars(select(ArtifactModel)))
        assert len(artifacts) == 3
        assert {artifact.file_name for artifact in artifacts} == {
            "图片1.png", "ScreenShot_1.png", "ScreenShot_2.png",
        }


def test_post_batch_with_traffic_and_fans_sends_one_summary_and_one_analysis(monkeypatch, tmp_path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'batch-session.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="258-X"))
        session.add(PiConversationModel(
            tenant_key="tenant-1", operator_id="ou-1",
            conversation_id="tenant-1:p2p:ou-1", team_id="t1",
            selection_order="0000000000000001:seed",
        ))
    with sessions() as session:
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-1", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant(
            "tenant-1", "ou-1", "operator", "screenshots",
            ["write", "read", "send"], ["t1"],
        )
    replies = []
    pi_requests = []

    class PiClient:
        def __init__(self, *_):
            pass

        async def run(self, request):
            pi_requests.append(request)
            if "business_analysis" in request:
                return {
                    "text": json.dumps({"actions": request["business_analysis"]["actions"]}),
                    "status": "completed",
                }
            name = request["attachments"][0]["file_name"]
            if name == "traffic.png":
                recognition = {
                    "artifact_type": "traffic_detail_image",
                    "session_start": "2026-12-29T12:37:10",
                    "traffic": 1001,
                    "enter_users": 1001,
                    "exposure_users": 5763,
                    "wave_income": 138000,
                    "gift_users": 65,
                    "gift_rate": 0.065,
                    "enter_rate": 0.174,
                    "avg_online_users": 51,
                    "peak_online_users": 72,
                    "avg_watch_minutes": 6.4,
                    "comment_users": 76,
                    "like_count": 2242,
                    "new_fans": 7,
                    "share_count": 14,
                    "join_fan_club_users": 1,
                    "duration_sec": 18181,
                    "end_time": "2026-12-29T17:40:11",
                    "duration_text": "5小时3分钟1秒",
                    "agent_name": "尹戏仙",
                    "session_pass_status": "达标",
                }
            else:
                recognition = {
                    "artifact_type": "like_tipping_fans_image",
                    "fans": [{
                        "nickname": "测试观众", "fan_id": "u1", "likes": 10,
                        "gift_amount": 0, "contribution_score": 10,
                    }],
                }
            return {"text": json.dumps(recognition, ensure_ascii=False), "status": "completed"}

    class FeishuClient:
        def __init__(self, *_):
            pass

        async def send_message(
            self, receive_id_type, receive_id, content, *, msg_type="interactive",
            idempotency_key=None,
        ):
            replies.append((receive_id_type, receive_id, content, msg_type))
            return f"reply-{len(replies)}"

        async def reply_message(self, message_id, content, msg_type="interactive"):
            replies.append(("reply", message_id, content, msg_type))
            return f"reply-{len(replies)}"

        async def download_message_resource(self, message_id, key, resource_type):
            return httpx.Response(
                200, content=b"\x89PNG\r\n\x1a\n" + key.encode(),
                headers={"content-type": "image/png"},
            )

    from feishu_ops.integrations.feishu.apps import FeishuAppCredentials

    settings = Settings(object_store_path=str(tmp_path))
    monkeypatch.setattr(tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(
        tasks, "resolve_tenant_app",
        lambda session, tenant_key, settings: FeishuAppCredentials(
            "app-1", "secret-1", tenant_key, "tenant",
        ),
    )
    monkeypatch.setattr(tasks, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(tasks, "create_session_factory", lambda _: sessions)
    monkeypatch.setattr(tasks, "PiAgentClient", PiClient)
    monkeypatch.setattr(tasks, "FeishuClient", FeishuClient)
    post = {
        "title": "",
        "content": [[]],
        "files": [
            {"file_key": "traffic-key", "file_name": "traffic.png", "is_folder": False},
            {"file_key": "like-key", "file_name": "like.png", "is_folder": False},
        ],
    }
    tasks.process_message_event_task.run({
        "header": {
            "event_id": "ev-post-session", "event_type": "im.message.receive_v1",
            "app_id": "app-1", "tenant_key": "tenant-1",
        },
        "event": {
            "sender": {"sender_id": {"open_id": "ou-1"}},
            "message": {
                "message_id": "om-post-session", "chat_id": "chat-1", "chat_type": "p2p",
                "message_type": "post",
                "content": json.dumps(post, ensure_ascii=False),
                "create_time": "1800000000000",
            },
        },
    })
    assert replies
    summary = replies[0][2]
    serialized_summary = json.dumps(summary, ensure_ascii=False)
    assert "本次共收到 2 个附件" in serialized_summary
    assert "已全部归档" in serialized_summary
    titles = [
        reply[2]["header"]["title"]["content"]
        for reply in replies
        if isinstance(reply[2], dict) and "header" in reply[2]
    ]
    assert titles[0] == "本次上传结果"
    assert "素材接收结果" not in titles
    assert titles.count("本次上传结果") == 1
    assert "返场复送与潜力粉丝" in titles
    assert "单场粉丝留存复盘" in titles
