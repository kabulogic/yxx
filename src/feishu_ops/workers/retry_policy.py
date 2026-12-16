from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx

from feishu_ops.integrations.model_gateway import RetryableModelError


Result = TypeVar("Result")


class RetryPolicy:
    def __init__(self, max_attempts: int = 3) -> None:
        self.max_attempts = max_attempts

    async def run(self, operation: Callable[[], Awaitable[Result]]) -> Result:
        for attempt in range(self.max_attempts):
            try:
                return await operation()
            except (RetryableModelError, httpx.TimeoutException, httpx.NetworkError):
                if attempt == self.max_attempts - 1:
                    raise
        raise RuntimeError("retry policy exhausted")
