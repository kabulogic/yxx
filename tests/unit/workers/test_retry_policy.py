import pytest

from feishu_ops.integrations.model_gateway import RetryableModelError
from feishu_ops.workers.retry_policy import RetryPolicy


@pytest.mark.asyncio
async def test_retry_policy_stops_after_max_attempts() -> None:
    calls = 0

    async def operation() -> str:
        nonlocal calls
        calls += 1
        raise RetryableModelError("temporary")

    with pytest.raises(RetryableModelError):
        await RetryPolicy(max_attempts=3).run(operation)

    assert calls == 3
