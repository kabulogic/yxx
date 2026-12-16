from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request


@dataclass(frozen=True, slots=True)
class CardAction:
    action_id: str
    action: str
    task_id: str | None
    operator_id: str


@dataclass(frozen=True, slots=True)
class CardActionResult:
    accepted: bool
    duplicate: bool = False


class CardActionHandler:
    def __init__(self, callback: Callable[[CardAction], None]) -> None:
        self.callback = callback
        self._handled: set[str] = set()

    def handle(self, action: CardAction) -> CardActionResult:
        if action.action_id in self._handled:
            return CardActionResult(accepted=True, duplicate=True)
        self._handled.add(action.action_id)
        self.callback(action)
        return CardActionResult(accepted=True)


def create_card_action_router(handler: CardActionHandler) -> APIRouter:
    router = APIRouter()

    @router.post("/feishu/card-actions")
    async def card_action(request: Request) -> dict[str, Any]:
        payload = await request.json()
        action = CardAction(
            action_id=payload["action_id"],
            action=payload["action"],
            task_id=payload.get("task_id"),
            operator_id=payload["operator_id"],
        )
        result = handler.handle(action)
        return {"accepted": result.accepted, "duplicate": result.duplicate}

    return router
