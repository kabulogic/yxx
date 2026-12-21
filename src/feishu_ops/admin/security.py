import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request

from feishu_ops.config import Settings

COOKIE_NAME = "admin_session"
_FALLBACK_SECRET = secrets.token_urlsafe(32)


def session_secret(settings: Settings) -> str:
    return settings.admin_session_secret or settings.feishu_app_secret or _FALLBACK_SECRET


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    body = _b64encode(raw)
    signature = hmac.new(secret.encode(), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64encode(signature)}"


def verify_payload(token: str, secret: str) -> dict[str, Any] | None:
    try:
        body, signature_text = token.split(".", 1)
        expected = hmac.new(secret.encode(), body.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(signature_text)):
            return None
        payload = json.loads(_b64decode(body))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    expires = payload.get("exp")
    if not isinstance(expires, int) or expires <= int(time.time()):
        return None
    return payload


@dataclass(frozen=True, slots=True)
class Principal:
    kind: str
    tenant_key: str | None
    user_id: str | None
    role: str | None
    csrf: str
    expires: int


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def create_session_token(
    *,
    kind: str,
    tenant_key: str | None,
    user_id: str | None,
    role: str | None,
    csrf: str,
    secret: str,
    ttl_seconds: int = 8 * 3600,
) -> tuple[str, Principal]:
    expires = int(time.time()) + ttl_seconds
    token = sign_payload(
        {
            "k": kind,
            "t": tenant_key,
            "u": user_id,
            "r": role,
            "c": csrf,
            "exp": expires,
        },
        secret,
    )
    return token, Principal(kind, tenant_key, user_id, role, csrf, expires)


def parse_session_token(token: str, secret: str) -> Principal | None:
    payload = verify_payload(token, secret)
    if payload is None or payload.get("k") not in {"platform_admin", "user"}:
        return None
    csrf = payload.get("c")
    if not isinstance(csrf, str) or not csrf:
        return None
    tenant_key = payload.get("t")
    user_id = payload.get("u")
    role = payload.get("r")
    return Principal(
        kind=str(payload["k"]),
        tenant_key=tenant_key if isinstance(tenant_key, str) else None,
        user_id=user_id if isinstance(user_id, str) else None,
        role=role if isinstance(role, str) else None,
        csrf=csrf,
        expires=int(payload["exp"]),
    )


def principal_from_request(request: Request, secret: str) -> Principal:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    principal = parse_session_token(token, secret)
    if principal is None:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    return principal


def require_csrf(request: Request, principal: Principal) -> None:
    token = request.headers.get("x-csrf-token", "")
    if not token or not hmac.compare_digest(token, principal.csrf):
        raise HTTPException(status_code=403, detail="CSRF 校验失败")
