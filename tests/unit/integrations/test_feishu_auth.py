import httpx
import pytest

from feishu_ops.config import Settings
from feishu_ops.integrations.feishu.auth import TenantTokenProvider


@pytest.mark.asyncio
async def test_tenant_token_provider_caches_token_until_expiry() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"code": 0, "tenant_access_token": "token-1", "expire": 7200},
            request=request,
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = TenantTokenProvider(
        Settings(feishu_app_id="app-1", feishu_app_secret="secret-1"),
        client=client,
    )

    first = await provider.get_token()
    second = await provider.get_token()

    assert first == "token-1"
    assert second == "token-1"
    assert calls == 1
    await client.aclose()
