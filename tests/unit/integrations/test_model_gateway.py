import httpx
import pytest

from feishu_ops.config import Settings
from feishu_ops.integrations.model_gateway import ModelGateway, RetryableModelError


@pytest.mark.asyncio
async def test_model_output_is_schema_validated() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"value": 42}'}}],
            },
            request=request,
        )

    client = httpx.AsyncClient(
        base_url="https://api.siliconflow.cn/v1",
        transport=httpx.MockTransport(handler),
    )
    gateway = ModelGateway(Settings(model_base_url="https://api.siliconflow.cn/v1"), client=client)

    result = await gateway.generate_json("return JSON", None, {"type": "object"}, "model-1")

    assert result == {"value": 42}
    await client.aclose()


@pytest.mark.asyncio
async def test_model_timeout_is_retryable() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.AsyncClient(
        base_url="https://api.siliconflow.cn/v1",
        transport=httpx.MockTransport(handler),
    )
    gateway = ModelGateway(
        Settings(model_base_url="https://api.siliconflow.cn/v1"),
        client=client,
        max_retries=2,
    )

    with pytest.raises(RetryableModelError):
        await gateway.generate_json("return JSON", None, {"type": "object"}, "model-1")

    assert calls == 3
    await client.aclose()
