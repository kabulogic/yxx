import pytest

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.delivery.sender import CardSender


class FakeTextClient:
    def __init__(self) -> None:
        self.calls = []

    async def send_message(self, receive_id_type, receive_id, content, msg_type="interactive"):
        self.calls.append(("send", receive_id_type, receive_id, content, msg_type))
        return "message-1"

    async def reply_message(self, message_id, content, msg_type="interactive"):
        self.calls.append(("reply", message_id, content, msg_type))
        return "reply-1"


def event(chat_type: str) -> EventEnvelope:
    return EventEnvelope(
        event_id="event-1",
        event_type="im.message.receive_v1",
        app_id="app-1",
        tenant_key="tenant-1",
        message_id="message-1",
        chat_id="chat-1",
        chat_type=chat_type,
        message_type="text",
        content="{}",
        payload={},
        sender_open_id="ou-1",
    )


@pytest.mark.asyncio
async def test_p2p_text_reply_uses_feishu_text_message() -> None:
    client = FakeTextClient()

    await CardSender(client).send_text_for_message(event("p2p"), "普通回复")

    assert client.calls == [("send", "open_id", "ou-1", {"text": "普通回复"}, "text")]


@pytest.mark.asyncio
async def test_group_text_reply_uses_feishu_text_message() -> None:
    client = FakeTextClient()

    await CardSender(client).send_text_for_message(event("group"), "群聊回复")

    assert client.calls == [("reply", "message-1", {"text": "群聊回复"}, "text")]
