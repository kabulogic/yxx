import time
from dataclasses import dataclass

import httpx

from feishu_ops.config import Settings
from feishu_ops.integrations.feishu.token_cache import (
    async_get_token,
    async_set_token,
    token_cache_key,
)


class FeishuApiError(RuntimeError):
    """Raised when Feishu returns an unsuccessful API response."""


@dataclass(slots=True)
class _TokenCache:
    token: str
    expires_at: float


# Per-process cache shared by all per-task providers (keyed by app credentials).
_SHARED_TOKEN_CACHE: dict[str, _TokenCache] = {}


class TenantTokenProvider:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(base_url="https://open.feishu.cn")
        self._cache: _TokenCache | None = None
        self.app_id = app_id or ""
        self.app_secret = app_secret or ""

    @property
    def _cache_key(self) -> str:
        return f"feishu:tenant_token:{token_cache_key(self.app_id, self.app_secret)}"

    async def get_token(self) -> str:
        now = time.monotonic()
        if self._cache and self._cache.expires_at > now:
            return self._cache.token
        shared = _SHARED_TOKEN_CACHE.get(self._cache_key)
        if shared and shared.expires_at > now:
            self._cache = shared
            return shared.token
        cached = await async_get_token(self.settings, self._cache_key)
        if cached:
            self._cache = _TokenCache(token=cached, expires_at=now + 60)
            _SHARED_TOKEN_CACHE[self._cache_key] = self._cache
            return cached

        response = await self.client.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={
                "app_id": self.app_id,
                "app_secret": self.app_secret,
            },
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 0:
            raise FeishuApiError(payload.get("msg", "failed to obtain tenant access token"))

        expires_in = int(payload.get("expire", 7200))
        ttl = max(expires_in - 60, 1)
        self._cache = _TokenCache(
            token=payload["tenant_access_token"],
            expires_at=time.monotonic() + ttl,
        )
        _SHARED_TOKEN_CACHE[self._cache_key] = self._cache
        await async_set_token(self.settings, self._cache_key, self._cache.token, ttl)
        return self._cache.token
