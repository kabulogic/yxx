import json
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from feishu_ops.config import Settings
from feishu_ops.integrations.feishu.token_cache import (
    sync_get_token,
    sync_set_token,
    token_cache_key,
)

FEISHU_BASE_URL = "https://open.feishu.cn"


class FeishuClientError(RuntimeError):
    """Raised when a Feishu Open API call fails."""


class FeishuAdminClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
        app_id: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.settings = settings
        self.app_id = app_id or ""
        self.app_secret = app_secret or ""
        self._client = httpx.Client(
            base_url=FEISHU_BASE_URL,
            timeout=timeout,
            transport=transport,
        )
        self._app_token: str | None = None
        self._app_token_expires_at: float = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.app_secret)

    def _require_configured(self) -> None:
        if not self.configured:
            raise FeishuClientError("飞书应用未配置，请设置 FEISHU_APP_ID / FEISHU_APP_SECRET")

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            if response.status_code >= 400:
                raise FeishuClientError(f"飞书接口返回 HTTP {response.status_code}") from exc
            raise FeishuClientError("飞书接口返回内容无法解析") from exc
        if response.status_code >= 400:
            if isinstance(payload, dict):
                message = payload.get("msg") or payload.get("message")
                code = payload.get("code")
                if message:
                    raise FeishuClientError(
                        f"飞书接口返回 HTTP {response.status_code}：{message}（code {code}）"
                    )
            raise FeishuClientError(f"飞书接口返回 HTTP {response.status_code}")
        if not isinstance(payload, dict):
            raise FeishuClientError("飞书接口返回格式异常")
        if payload.get("code", 0) not in (0, None):
            message = payload.get("msg") or payload.get("message") or "未知错误"
            raise FeishuClientError(f"飞书接口错误：{message}")
        return payload

    def app_access_token(self) -> str:
        self._require_configured()
        if self._app_token and self._app_token_expires_at > 0 and time.time() < self._app_token_expires_at:
            return self._app_token
        cache_key = f"feishu:app_token:{token_cache_key(self.app_id, self.app_secret)}"
        cached = sync_get_token(self.settings, cache_key)
        if cached:
            self._app_token = cached
            self._app_token_expires_at = time.time() + 60
            return cached
        payload = self._json(
            self._client.post(
                "/open-apis/auth/v3/app_access_token/internal",
                json={
                    "app_id": self.app_id,
                    "app_secret": self.app_secret,
                },
            )
        )
        token = payload.get("app_access_token")
        if not isinstance(token, str) or not token:
            raise FeishuClientError("无法获取飞书 app_access_token")
        ttl = max(int(payload.get("expire", 7200)) - 120, 1)
        self._app_token = token
        self._app_token_expires_at = time.time() + ttl
        sync_set_token(self.settings, cache_key, token, ttl)
        return token

    def tenant_access_token(self) -> str:
        self._require_configured()
        cache_key = f"feishu:tenant_token:{token_cache_key(self.app_id, self.app_secret)}"
        cached = sync_get_token(self.settings, cache_key)
        if cached:
            return cached
        payload = self._json(
            self._client.post(
                "/open-apis/auth/v3/tenant_access_token/internal",
                json={
                    "app_id": self.app_id,
                    "app_secret": self.app_secret,
                },
            )
        )
        token = payload.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise FeishuClientError("无法获取飞书 tenant_access_token")
        ttl = max(int(payload.get("expire", 7200)) - 120, 1)
        sync_set_token(self.settings, cache_key, token, ttl)
        return token

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        self._require_configured()
        query = urlencode(
            {
                "app_id": self.app_id,
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"{FEISHU_BASE_URL}/open-apis/authen/v1/authorize?{query}"

    def exchange_code(self, code: str) -> dict[str, Any]:
        app_token = self.app_access_token()
        payload = self._client.post(
            "/open-apis/authen/v1/access_token",
            headers={"Authorization": f"Bearer {app_token}"},
            json={"grant_type": "authorization_code", "code": code},
        )
        data = self._json(payload).get("data")
        user_access_token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(user_access_token, str) or not user_access_token:
            raise FeishuClientError("飞书授权码换取 access_token 失败")
        info = self._json(
            self._client.get(
                "/open-apis/authen/v1/user_info",
                headers={"Authorization": f"Bearer {user_access_token}"},
            )
        )
        user_data = info.get("data")
        if not isinstance(user_data, dict):
            raise FeishuClientError("无法获取飞书用户信息")
        return user_data

    def tenant_info(self) -> dict[str, Any]:
        token = self.tenant_access_token()
        payload = self._json(
            self._client.get(
                "/open-apis/tenant/v2/tenant/query",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
        data = payload.get("data")
        tenant = data.get("tenant") if isinstance(data, dict) else None
        return tenant if isinstance(tenant, dict) else {}

    def list_contact_users(self) -> list[dict[str, Any]]:
        token = self.tenant_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        department_ids = ["0"]
        seen_departments = {"0"}
        index = 0
        while index < len(department_ids) and len(department_ids) < 100:
            department_id = department_ids[index]
            index += 1
            page_token: str | None = None
            while True:
                params: dict[str, str | int] = {
                    "page_size": 50,
                    "department_id_type": "open_department_id",
                }
                if page_token:
                    params["page_token"] = page_token
                try:
                    payload = self._json(
                        self._client.get(
                            f"/open-apis/contact/v3/departments/{department_id}/children",
                            headers=headers,
                            params=params,
                        )
                    )
                except FeishuClientError:
                    break
                data = payload.get("data") or {}
                items = data.get("items") or []
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        dept_id = item.get("open_department_id") or item.get("department_id")
                        if isinstance(dept_id, str) and dept_id not in seen_departments:
                            seen_departments.add(dept_id)
                            department_ids.append(dept_id)
                if not data.get("has_more"):
                    break
                page_token = data.get("page_token")
                if not isinstance(page_token, str) or not page_token:
                    break

        users: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for department_id in department_ids:
            page_token = None
            while True:
                params = {
                    "department_id": department_id,
                    "department_id_type": "open_department_id",
                    "page_size": 50,
                    "user_id_type": "open_id",
                }
                if page_token:
                    params["page_token"] = page_token
                try:
                    payload = self._json(
                        self._client.get(
                            "/open-apis/contact/v3/users/find_by_department",
                            headers=headers,
                            params=params,
                        )
                    )
                except FeishuClientError as exc:
                    errors.append(str(exc))
                    break
                data = payload.get("data") or {}
                items = data.get("items") or []
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        open_id = item.get("open_id")
                        name = item.get("name")
                        if isinstance(open_id, str) and open_id:
                            users[open_id] = {
                                "open_id": open_id,
                                "name": name if isinstance(name, str) else open_id,
                            }
                if not data.get("has_more"):
                    break
                page_token = data.get("page_token")
                if not isinstance(page_token, str) or not page_token:
                    break
        if not users and errors:
            raise FeishuClientError(errors[0])
        open_ids = list(users.keys())
        for start in range(0, len(open_ids), 50):
            chunk = open_ids[start:start + 50]
            try:
                detail_payload = self._json(
                    self._client.get(
                        "/open-apis/contact/v3/users/batch",
                        headers=headers,
                        params={
                            "user_ids": chunk,
                            "user_id_type": "open_id",
                            "department_id_type": "open_department_id",
                        },
                    )
                )
            except FeishuClientError:
                continue
            detail_data = detail_payload.get("data") or {}
            detail_items = detail_data.get("items") or []
            if not isinstance(detail_items, list):
                continue
            for item in detail_items:
                if not isinstance(item, dict):
                    continue
                open_id = item.get("open_id")
                name = item.get("name")
                if (
                    isinstance(open_id, str)
                    and open_id in users
                    and isinstance(name, str)
                    and name.strip()
                ):
                    users[open_id]["name"] = name.strip()
        return sorted(users.values(), key=lambda item: item["name"])

    def list_chats(self) -> list[dict[str, Any]]:
        token = self.tenant_access_token()
        chats: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str | int] = {"page_size": 100}
            if page_token:
                params["page_token"] = page_token
            payload = self._json(
                self._client.get(
                    "/open-apis/im/v1/chats",
                    headers={"Authorization": f"Bearer {token}"},
                    params=params,
                )
            )
            data = payload.get("data") or {}
            items = data.get("items") or []
            if not isinstance(items, list):
                break
            for item in items:
                if isinstance(item, dict):
                    chats.append(
                        {
                            "chat_id": item.get("chat_id"),
                            "name": item.get("name") or item.get("chat_id"),
                            "member_count": item.get("user_count") or item.get("member_count"),
                        }
                    )
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
            if not page_token:
                break
        return chats

    def send_text(self, chat_id: str, text: str) -> dict[str, Any]:
        token = self.tenant_access_token()
        payload = self._json(
            self._client.post(
                "/open-apis/im/v1/messages",
                params={"receive_id_type": "chat_id"},
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "receive_id": chat_id,
                    "msg_type": "text",
                    "content": json.dumps({"text": text}, ensure_ascii=False),
                },
            )
        )
        data = payload.get("data")
        return data if isinstance(data, dict) else {}
