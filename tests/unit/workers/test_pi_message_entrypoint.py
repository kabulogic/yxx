import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.config import Settings
from feishu_ops.persistence.models import (
    AgentRunModel,
    Base,
    BatchModel,
    PiConversationModel,
    PiTeamModel,
)
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.workers import tasks


@pytest.mark.parametrize(
    ("kind", "message", "upload_groups"), [
        ("text", "开始分析 2026-12-19", None),
        ("text", "当前团队：星光团", None),
        ("text", "帮我看看今天的业绩趋势", None),
        ("post", "当前团队：星光团", ("performance", "sessions", "screenshots")),
        ("text", "团队：星光团", ("screenshots",)),
        ("text", "当前团队：星光团", ()),
    ],
)
def test_text_messages_keep_team_selection_and_chat_separate(
    kind, message, upload_groups, monkeypatch, tmp_path,
):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'runtime.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    if upload_groups is not None:
        with sessions() as session:
            session.add(PiTeamModel(tenant_key="tenant-1", team_id="test", name="星光团"))
            permissions = OperatorPermissionRepository(session)
            permissions.grant("tenant-1", "ou-1", "operator", "artifact", ["analyze"], ["test"])
            for group in upload_groups:
                permissions.grant("tenant-1", "ou-1", "operator", group, ["write"], ["test"])
    pi_requests = []
    replies = []

    class PiClient:
        def __init__(self, *_):
            pass

        async def run(self, request):
            pi_requests.append(request)
            return {"text": "Pi 回复"}

    class FeishuClient:
        def __init__(self, *_):
            pass

        async def send_message(self, receive_id_type, receive_id, content, *, msg_type="interactive"):
            replies.append((receive_id_type, receive_id, content, msg_type))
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
    tasks.process_message_event_task.run({
        "header": {
            "event_id": "ev-1",
            "event_type": "im.message.receive_v1",
            "app_id": "app-1",
            "tenant_key": "tenant-1",
        },
        "event": {
            "sender": {"sender_id": {"open_id": "ou-1"}},
            "message": {
                "message_id": "om-1",
                "chat_id": "chat-1",
                "chat_type": "p2p",
                "message_type": kind,
                "content": json.dumps(
                    {"title": "", "content_v2": [[{"tag": "text", "text": message, "style": []}]]}
                    if kind == "post" else {"text": message},
                ),
            },
        },
    })

    assert len(replies) == 1
    if upload_groups is not None:
        assert not pi_requests
        recipient_type, recipient, card, msg_type = replies[0]
        assert (recipient_type, recipient, msg_type) == ("open_id", "ou-1", "interactive")
        content = "\n".join(element["content"] for element in card["body"]["elements"])
        assert "星光团" in content
        for group, label in {
            "performance": "业绩表", "sessions": "当日场次列表", "screenshots": "单场截图",
        }.items():
            assert (label in content) == (group in upload_groups)
        if upload_groups:
            assert "添加附件" in content
            assert "团队已确认 · 上传素材" == card["header"]["title"]["content"]
        else:
            assert "请联系管理员" in content
    elif message.startswith("当前团队"):
        assert not pi_requests
        assert replies == [("open_id", "ou-1", {"text": "团队不可用，请核对团队名称或联系管理员。"}, "text")]
    else:
        assert [request["message"] for request in pi_requests] == [message]
        assert replies == [("open_id", "ou-1", {"text": "Pi 回复"}, "text")]
    with sessions() as session:
        assert session.scalar(select(AgentRunModel)).operator_id == "ou-1"
        assert session.scalar(select(BatchModel)) is None
        if upload_groups is not None:
            assert session.scalar(select(PiConversationModel)).team_id == "test"
