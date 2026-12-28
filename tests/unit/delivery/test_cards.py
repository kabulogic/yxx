from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.delivery.cards import (
    AlertView,
    BatchView,
    render_ack_card,
    render_alert_card,
    render_result_card,
)
from feishu_ops.delivery.sender import CardSender


class FakeFeishuClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def send_message(self, receive_id_type, receive_id, content):
        self.calls.append(("send", receive_id))
        return "sent-1"

    async def reply_message(self, message_id, content):
        self.calls.append(("reply", message_id))
        return "reply-1"


def test_ack_card_contains_batch_and_missing_files() -> None:
    card = render_ack_card(
        BatchView(
            batch_id="batch-1",
            received_count=2,
            file_types=["team_detail", "screenshot"],
            missing_files=["account_daily"],
            status="collecting",
        )
    )

    serialized = str(card)
    assert "batch-1" in serialized
    assert "account_daily" in serialized
    assert "collecting" in serialized


def test_result_card_contains_metrics_and_tasks() -> None:
    card = render_result_card(
        {
            "summary": "需要关注流量下降",
            "highlights": ["account-1"],
            "recommendations": ["调整开场"],
            "tasks": [{"subject_id": "fan-1", "risk_level": "high"}],
        }
    )

    assert "需要关注流量下降" in str(card)
    assert "调整开场" in str(card)
    assert "fan-1" in str(card)


def test_alert_card_contains_owner_and_due_time() -> None:
    card = render_alert_card(
        AlertView(
            subject_id="account-1",
            risk_level="high",
            reason="违规话术",
            action="立即复核",
            owner="ops-1",
            due_at="2026-12-15T18:00:00+08:00",
        )
    )

    assert "ops-1" in str(card)
    assert "2026-12-15T18:00:00+08:00" in str(card)


import pytest


@pytest.mark.asyncio
async def test_group_message_uses_reply_route() -> None:
    client = FakeFeishuClient()
    sender = CardSender(client)
    event = EventEnvelope(
        event_id="event-1",
        event_type="im.message.receive_v1",
        app_id="app-1",
        tenant_key="tenant-1",
        message_id="message-1",
        chat_id="chat-1",
        chat_type="group",
        message_type="text",
        content="{}",
        payload={},
    )

    result = await sender.send_for_message(event, {"schema": "2.0"})

    assert result == "reply-1"
    assert client.calls == [("reply", "message-1")]


def test_celebration_copy_converts_waves_to_wan() -> None:
    from feishu_ops.delivery.pi_cards import celebration_copy

    assert celebration_copy("2026-12-25", 620_000, "星光团") == (
        "2026年12月25日喜报",
        "恭喜星光团单日突破6万[撒花][撒花][撒花]",
    )
    assert celebration_copy("2026-12-25", 1_140_000, "星光团")[1] == (
        "恭喜星光团单日突破11万[撒花][撒花][撒花]"
    )
    assert celebration_copy("2026-12-25", 1_011_015, "星光团")[1] == (
        "恭喜星光团单日突破10万[撒花][撒花][撒花]"
    )
