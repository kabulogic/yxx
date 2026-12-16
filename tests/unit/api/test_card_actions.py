import httpx
import pytest

from feishu_ops.api.card_actions import CardAction, CardActionHandler, create_card_action_router


@pytest.mark.asyncio
async def test_card_action_is_idempotent() -> None:
    handled: list[str] = []
    handler = CardActionHandler(lambda action: handled.append(action.action_id))

    first = handler.handle(CardAction("action-1", "complete_task", "task-1", "operator-1"))
    second = handler.handle(CardAction("action-1", "complete_task", "task-1", "operator-1"))

    assert first.accepted is True
    assert second.duplicate is True
    assert handled == ["action-1"]


@pytest.mark.asyncio
async def test_card_action_route_returns_result() -> None:
    handler = CardActionHandler(lambda action: None)
    app = __import__("fastapi").FastAPI()
    app.include_router(create_card_action_router(handler))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/feishu/card-actions",
            json={
                "action_id": "action-1",
                "action": "complete_task",
                "task_id": "task-1",
                "operator_id": "operator-1",
            },
        )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
