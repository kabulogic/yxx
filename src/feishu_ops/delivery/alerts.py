import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    status: str
    error: str | None = None


class AlertDispatcher:
    def __init__(self, sender: Callable[[dict[str, Any]], Awaitable[None] | None]) -> None:
        self.sender = sender

    async def dispatch(self, alert: dict[str, Any]) -> DeliveryResult:
        try:
            result = self.sender(alert)
            if inspect.isawaitable(result):
                await result
            return DeliveryResult(status="sent")
        except Exception as exc:  # noqa: BLE001 - delivery errors become a result
            return DeliveryResult(status="failed", error=str(exc))
