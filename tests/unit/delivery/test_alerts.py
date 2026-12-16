import pytest

from feishu_ops.delivery.alerts import AlertDispatcher


@pytest.mark.asyncio
async def test_high_risk_alert_is_dispatched_immediately() -> None:
    dispatched: list[str] = []
    dispatcher = AlertDispatcher(lambda alert: dispatched.append(alert["subject_id"]))

    result = await dispatcher.dispatch({"subject_id": "account-1", "risk_level": "high"})

    assert result.status == "sent"
    assert dispatched == ["account-1"]


@pytest.mark.asyncio
async def test_alert_delivery_failure_is_recorded() -> None:
    dispatcher = AlertDispatcher(lambda alert: _fail())

    result = await dispatcher.dispatch({"subject_id": "account-1", "risk_level": "critical"})

    assert result.status == "failed"
    assert "delivery failed" in (result.error or "")


async def _fail() -> None:
    raise RuntimeError("delivery failed")
