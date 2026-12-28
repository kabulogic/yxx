import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.config import Settings
from feishu_ops.persistence.models import AgentRunModel, Base, PiTeamModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.workers import tasks


def _run_group_message(monkeypatch, tmp_path, *, text: str, mentions: list[dict] | None):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'group.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="258-X"))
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
            return {"text": "Pi 回复"}

    class FeishuClient:
        def __init__(self, *_):
            pass

        async def bot_open_id(self):
            return "ou_bot"

        async def send_message(self, receive_id_type, receive_id, content, *, msg_type="interactive"):
            replies.append((receive_id_type, receive_id, content, msg_type))
            return "reply-1"

        async def reply_message(self, message_id, content, msg_type="interactive"):
            replies.append(("reply", message_id, content, msg_type))
            return "reply-1"

    from feishu_ops.integrations.feishu.apps import FeishuAppCredentials

    monkeypatch.setattr(tasks, "get_settings", Settings)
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
    message: dict = {
        "message_id": "om-1", "chat_id": "oc-group", "chat_type": "group",
        "message_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False),
    }
    if mentions is not None:
        message["mentions"] = mentions
    tasks.process_message_event_task.run({
        "header": {
            "event_id": "ev-1", "event_type": "im.message.receive_v1",
            "app_id": "app-1", "tenant_key": "tenant-1",
        },
        "event": {
            "sender": {"sender_id": {"open_id": "ou-1"}},
            "message": message,
        },
    })
    with sessions() as session:
        runs = list(session.scalars(select(AgentRunModel)))
    return replies, pi_requests, runs


def test_group_message_without_mention_is_ignored(monkeypatch, tmp_path) -> None:
    replies, pi_requests, runs = _run_group_message(
        monkeypatch, tmp_path, text="大家好", mentions=None,
    )
    assert replies == []
    assert pi_requests == []
    assert runs == []


def test_group_message_mentioning_someone_else_is_ignored(monkeypatch, tmp_path) -> None:
    replies, pi_requests, runs = _run_group_message(
        monkeypatch, tmp_path, text="@_user_1 大家好",
        mentions=[{"key": "@_user_1", "id": {"open_id": "ou_other"}, "name": "同事"}],
    )
    assert replies == []
    assert pi_requests == []
    assert runs == []


def test_group_message_mentioning_bot_replies_and_strips_mention(monkeypatch, tmp_path) -> None:
    replies, pi_requests, runs = _run_group_message(
        monkeypatch, tmp_path, text="@_user_1 当前团队：258",
        mentions=[{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "AI运营"}],
    )
    assert pi_requests == []
    assert len(runs) == 1
    assert len(replies) == 1
    recipient_type, recipient, card, msg_type = replies[0]
    assert (recipient_type, recipient, msg_type) == ("reply", "om-1", "interactive")
    serialized = json.dumps(card, ensure_ascii=False)
    assert "当前团队 **258-X**" in serialized
