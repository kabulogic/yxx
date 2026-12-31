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

        async def send_message(self, receive_id_type, receive_id, content, *, msg_type="interactive"):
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
    assert len(replies) == 3
    assert all("请发送文本" not in json.dumps(reply[2], ensure_ascii=False) for reply in replies)
    with sessions() as session:
        artifacts = list(session.scalars(select(ArtifactModel)))
        assert len(artifacts) == 3
        assert {artifact.file_name for artifact in artifacts} == {
            "图片1.png", "ScreenShot_1.png", "ScreenShot_2.png",
        }
