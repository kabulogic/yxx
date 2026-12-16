import time
from dataclasses import dataclass

import httpx

from feishu_ops.config import Settings


class FeishuApiError(RuntimeError):
    """Raised when Feishu returns an unsuccessful API response."""


@dataclass(slots=True)
class _TokenCache:
    token: str
    expires_at: float


class TenantTokenProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(base_url="https://open.feishu.cn")
        self._cache: _TokenCache | None = None

    async def get_token(self) -> str:
        if self._cache and self._cache.expires_at > time.monotonic():
            return self._cache.token

        response = await self.client.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={
                "app_id": self.settings.feishu_app_id,
                "app_secret": self.settings.feishu_app_secret,
            },
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 0:
            raise FeishuApiError(payload.get("msg", "failed to obtain tenant access token"))

        expires_in = int(payload.get("expire", 7200))
        self._cache = _TokenCache(
            token=payload["tenant_access_token"],
            expires_at=time.monotonic() + max(expires_in - 60, 1),
        )
        return self._cache.token
