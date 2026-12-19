from typing import Any

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.integrations.feishu.client import FeishuClient


class CardSender:
    def __init__(self, feishu_client: FeishuClient) -> None:
        self.feishu_client = feishu_client

    async def send_for_message(self, event: EventEnvelope, card: dict[str, Any]) -> str:
        if event.chat_type == "p2p":
            receive_id = event.sender_open_id or event.chat_id
            return await self.feishu_client.send_message("open_id", receive_id, card)
        return await self.feishu_client.reply_message(event.message_id, card)

    async def send_text_for_message(self, event: EventEnvelope, text: str) -> str:
        content = {"text": text}
        if event.chat_type == "p2p":
            receive_id = event.sender_open_id or event.chat_id
            return await self.feishu_client.send_message(
                "open_id",
                receive_id,
                content,
                msg_type="text",
            )
        return await self.feishu_client.reply_message(
            event.message_id,
            content,
            msg_type="text",
        )
