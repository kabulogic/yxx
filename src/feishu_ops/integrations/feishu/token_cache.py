"""Redis-backed shared cache for Feishu app/tenant access tokens."""

from __future__ import annotations

import hashlib
import logging
from contextlib import suppress

import redis
import redis.asyncio as aioredis

from feishu_ops.config import Settings

_TIMEOUT = 0.5
logger = logging.getLogger(__name__)


def token_cache_key(app_id: str, app_secret: str) -> str:
    secret_hash = hashlib.sha256(app_secret.encode("utf-8")).hexdigest()[:16]
    return f"{app_id}:{secret_hash}"


def _url(settings: Settings) -> str:
    return (settings.redis_url or "").strip()


async def async_get_token(settings: Settings, key: str) -> str | None:
    url = _url(settings)
    if not url:
        return None
    client = aioredis.from_url(
        url, decode_responses=True, socket_connect_timeout=_TIMEOUT,
        socket_timeout=_TIMEOUT,
    )
    try:
        value = await client.get(key)
        return value if isinstance(value, str) and value else None
    except Exception as exc:  # noqa: BLE001 - cache is best-effort
        logger.debug("Feishu token cache get failed: %s", exc)
        return None
    finally:
        with suppress(Exception):
            await client.aclose()


async def async_set_token(
    settings: Settings, key: str, token: str, ttl_seconds: int,
) -> None:
    url = _url(settings)
    if not url:
        return
    client = aioredis.from_url(
        url, decode_responses=True, socket_connect_timeout=_TIMEOUT,
        socket_timeout=_TIMEOUT,
    )
    try:
        await client.set(key, token, ex=max(1, int(ttl_seconds)))
    except Exception as exc:  # noqa: BLE001 - cache is best-effort
        logger.debug("Feishu token cache set failed: %s", exc)
    finally:
        with suppress(Exception):
            await client.aclose()


def sync_get_token(settings: Settings, key: str) -> str | None:
    url = _url(settings)
    if not url:
        return None
    client = redis.Redis.from_url(
        url, decode_responses=True, socket_connect_timeout=_TIMEOUT,
        socket_timeout=_TIMEOUT,
    )
    try:
        value = client.get(key)
        return value if isinstance(value, str) and value else None
    except Exception as exc:  # noqa: BLE001 - cache is best-effort
        logger.debug("Feishu token cache get failed: %s", exc)
        return None
    finally:
        with suppress(Exception):
            client.close()


def sync_set_token(
    settings: Settings, key: str, token: str, ttl_seconds: int,
) -> None:
    url = _url(settings)
    if not url:
        return
    client = redis.Redis.from_url(
        url, decode_responses=True, socket_connect_timeout=_TIMEOUT,
        socket_timeout=_TIMEOUT,
    )
    try:
        client.set(key, token, ex=max(1, int(ttl_seconds)))
    except Exception as exc:  # noqa: BLE001 - cache is best-effort
        logger.debug("Feishu token cache set failed: %s", exc)
    finally:
        with suppress(Exception):
            client.close()
