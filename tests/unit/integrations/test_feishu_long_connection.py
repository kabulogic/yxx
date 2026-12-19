from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

from feishu_ops.integrations.feishu.long_connection import event_to_envelope


def test_long_connection_event_is_converted_to_event_envelope() -> None:
    event = P2ImMessageReceiveV1(
        {
            "schema": "2.0",
            "header": {
                "event_id": "event-1",
                "event_type": "im.message.receive_v1",
                "app_id": "app-1",
                "tenant_key": "tenant-1",
            },
            "event": {
                "sender": {
                    "sender_id": {"open_id": "ou-1"},
                    "sender_type": "user",
                    "tenant_key": "tenant-1",
                },
                "message": {
                    "message_id": "message-1",
                    "chat_id": "chat-1",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": '{"text":"hello"}',
                },
            },
        }
    )

    envelope = event_to_envelope(event)

    assert envelope.message_id == "message-1"
    assert envelope.chat_id == "chat-1"
    assert envelope.sender_open_id == "ou-1"
