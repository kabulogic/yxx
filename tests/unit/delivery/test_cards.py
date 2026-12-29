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


def test_schema_v2_cards_put_callback_buttons_directly_in_body() -> None:
    from feishu_ops.delivery.pi_cards import anchor_approval_card, performance_preview_card

    preview = performance_preview_card(
        "258-X", "2026-12-29",
        {
            "date_range": "2026-12-01 ~ 2026-12-29", "days_count": 29,
            "added_date_count": 1, "changed_date_count": 0,
            "anchor_added_count": 2, "anchor_changed_count": 0,
            "changes": [{"kind": "date_added", "date": "2026-12-29", "total": 310890}],
        },
        "artifact-1", "team-1", "ou-1",
    )
    elements = preview["body"]["elements"]
    assert all(element["tag"] != "action" for element in elements)
    button = next(element for element in elements if element["tag"] == "button")
    assert button["text"]["content"] == "确认写入数据库"
    callback = button["behaviors"][0]["value"]
    assert callback["action"] == "confirm_performance_import"
    assert callback["artifact_id"] == "artifact-1"

    approval = anchor_approval_card(
        {
            "tenant_key": "tenant-1", "team_id": "team-1",
            "pending_approvals": [{
                "anchor_id": "anchor-1", "anchor_name": "沉星", "cycle_no": 1,
                "tier_label": "超额审批档", "support_amount": 5000, "wave_total": 10000,
            }],
        },
        "258-X", "2026-12-29",
    )
    buttons = [
        element for element in approval["body"]["elements"]
        if element.get("tag") == "button"
    ]
    assert [item["text"]["content"] for item in buttons] == ["通过", "驳回"]
    assert all(item["behaviors"][0]["type"] == "callback" for item in buttons)
    assert all(element.get("tag") != "action" for element in approval["body"]["elements"])
