import json
from collections.abc import Mapping
from typing import Any

import httpx

from feishu_ops.integrations.feishu.auth import TenantTokenProvider

_BOT_OPEN_ID_CACHE: dict[str, str] = {}


class FeishuClient:
    def __init__(
        self,
        token_provider: TenantTokenProvider,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.token_provider = token_provider
        self.client = client or httpx.AsyncClient(base_url="https://open.feishu.cn")

    async def bot_open_id(self) -> str:
        cached = _BOT_OPEN_ID_CACHE.get(self.token_provider.app_id)
        if cached:
            return cached
        payload = await self._request("GET", "/open-apis/bot/v3/info")
        bot = payload.get("bot") or payload.get("data") or {}
        open_id = bot.get("open_id") if isinstance(bot, dict) else None
        if not isinstance(open_id, str) or not open_id:
            raise TypeError("Feishu API response did not include a bot open_id")
        _BOT_OPEN_ID_CACHE[self.token_provider.app_id] = open_id
        return open_id

    async def send_message(
        self,
        receive_id_type: str,
        receive_id: str,
        content: dict[str, Any],
        msg_type: str = "interactive",
        *,
        idempotency_key: str | None = None,
    ) -> str:
        response = await self._request(
            "POST",
            f"/open-apis/im/v1/messages?receive_id_type={receive_id_type}",
            json={
                "receive_id": receive_id,
                "msg_type": msg_type,
                "content": json.dumps(content, ensure_ascii=False, separators=(",", ":")),
                **({"uuid": idempotency_key} if idempotency_key else {}),
            },
        )
        message_id = response["data"].get("message_id")
        if not isinstance(message_id, str):
            raise TypeError("Feishu API response did not include a message ID")
        return message_id

    async def reply_message(
        self,
        message_id: str,
        content: dict[str, Any],
        msg_type: str = "interactive",
    ) -> str:
        response = await self._request(
            "POST",
            f"/open-apis/im/v1/messages/{message_id}/reply",
            json={
                "msg_type": msg_type,
                "content": json.dumps(content, ensure_ascii=False, separators=(",", ":")),
            },
        )
        message_id = response["data"].get("message_id")
        if not isinstance(message_id, str):
            raise TypeError("Feishu API response did not include a message ID")
        return message_id

    async def update_message(self, message_id: str, content: dict[str, Any]) -> None:
        await self._request(
            "PATCH",
            f"/open-apis/im/v1/messages/{message_id}",
            json={
                "content": json.dumps(content, ensure_ascii=False, separators=(",", ":")),
                "msg_type": "interactive",
            },
        )

    async def download_message_resource(
        self,
        message_id: str,
        resource_key: str,
        resource_type: str,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        token = await self.token_provider.get_token()
        request_headers = {"Authorization": f"Bearer {token}"}
        if headers:
            request_headers.update(headers)
        response = await self.client.get(
            f"/open-apis/im/v1/messages/{message_id}/resources/{resource_key}",
            params={"type": resource_type},
            headers=request_headers,
        )
        response.raise_for_status()
        return response

    async def upload_image(self, image: bytes) -> str:
        response = await self._request(
            "POST", "/open-apis/im/v1/images",
            data={"image_type": "message"},
            files={"image": ("celebration.png", image, "image/png")},
        )
        key = response["data"].get("image_key")
        if not isinstance(key, str) or not key:
            raise TypeError("Feishu API response did not include an image key")
        return key

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        token = await self.token_provider.get_token()
        headers = dict(kwargs.pop("headers", {}))
        headers["Authorization"] = f"Bearer {token}"
        response = await self.client.request(method, url, headers=headers, **kwargs)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise TypeError("Feishu API response was not a JSON object")
        if payload.get("code") != 0:
            raise RuntimeError(payload.get("msg", "Feishu API request failed"))
        return payload
