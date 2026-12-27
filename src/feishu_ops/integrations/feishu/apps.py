"""Per-tenant Feishu self-built application credentials and resolution."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from feishu_ops.config import Settings
from feishu_ops.persistence.models import FeishuTenantAppModel, TenantModel


class FeishuAppError(RuntimeError):
    """Raised when a tenant has no usable Feishu application configuration."""


@dataclass(frozen=True, slots=True)
class FeishuAppCredentials:
    app_id: str
    app_secret: str
    tenant_key: str | None = None
    source: str = "global"


def _fernet(settings: Settings) -> Fernet:
    raw = (settings.feishu_credential_key or "").strip()
    if raw:
        try:
            return Fernet(raw.encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise FeishuAppError("FEISHU_CREDENTIAL_KEY 不是有效的 Fernet 密钥") from exc
    seed = (
        settings.admin_session_secret
        or settings.feishu_app_secret
        or "feishu-ops-local-development-credential-key"
    )
    derived = base64.urlsafe_b64encode(hashlib.sha256(seed.encode("utf-8")).digest())
    return Fernet(derived)


def encrypt_app_secret(settings: Settings, secret: str) -> str:
    return _fernet(settings).encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_app_secret(settings: Settings, token: str) -> str:
    try:
        return _fernet(settings).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise FeishuAppError("飞书应用密钥无法解密，请检查 FEISHU_CREDENTIAL_KEY 是否变化") from exc


def global_app_tenant_key(settings: Settings) -> str | None:
    value = (settings.feishu_global_app_tenant_key or "").strip()
    return value or None


def _global_credentials(settings: Settings, tenant_key: str) -> FeishuAppCredentials | None:
    if not (settings.feishu_app_id and settings.feishu_app_secret):
        return None
    owner = global_app_tenant_key(settings)
    if owner and owner != tenant_key:
        return None
    return FeishuAppCredentials(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_key=tenant_key,
        source="global",
    )


def resolve_tenant_app(
    session: Session, tenant_key: str, settings: Settings,
) -> FeishuAppCredentials:
    """Resolve credentials for a tenant.

    Priority: tenant-specific self-built app row, then the legacy global app
    (restricted to FEISHU_GLOBAL_APP_TENANT_KEY when configured). When no
    global app is configured at all, empty credentials are returned so legacy
    tests/mocks keep working; real API calls will fail loudly.
    """
    tenant = session.get(TenantModel, tenant_key)
    if tenant is not None and tenant.status != "active":
        raise FeishuAppError("该公司已停用")
    row = session.get(FeishuTenantAppModel, tenant_key)
    if row is not None:
        if row.status != "active":
            raise FeishuAppError("该公司的飞书应用已停用")
        return FeishuAppCredentials(
            app_id=row.app_id,
            app_secret=decrypt_app_secret(settings, row.app_secret_encrypted),
            tenant_key=tenant_key,
            source="tenant",
        )
    global_creds = _global_credentials(settings, tenant_key)
    if global_creds is not None:
        return global_creds
    if not (settings.feishu_app_id or settings.feishu_app_secret):
        return FeishuAppCredentials("", "", tenant_key, "none")
    raise FeishuAppError("该公司未配置飞书应用")


def list_login_tenants(session: Session, settings: Settings) -> list[dict[str, Any]]:
    """Return active tenants that can be selected on the login page."""
    tenants = {
        tenant.tenant_key: tenant
        for tenant in session.scalars(
            select(TenantModel).where(TenantModel.status == "active")
        ).all()
    }
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    rows = session.scalars(
        select(FeishuTenantAppModel).where(FeishuTenantAppModel.status == "active")
    ).all()
    for row in rows:
        tenant = tenants.get(row.tenant_key)
        if tenant is None:
            continue
        result.append({
            "tenant_key": tenant.tenant_key,
            "name": tenant.name,
            "app_id": row.app_id,
            "source": "tenant",
        })
        seen.add(tenant.tenant_key)
    if settings.feishu_app_id and settings.feishu_app_secret:
        owner = global_app_tenant_key(settings)
        if owner:
            tenant = tenants.get(owner)
            if tenant is not None and owner not in seen:
                result.append({
                    "tenant_key": owner, "name": tenant.name,
                    "app_id": settings.feishu_app_id, "source": "global",
                })
        elif not rows and len(tenants) == 1:
            # Legacy single-tenant deployment: the global app belongs to the
            # only company. Never guess when multiple companies exist.
            tenant = next(iter(tenants.values()))
            result.append({
                "tenant_key": tenant.tenant_key, "name": tenant.name,
                "app_id": settings.feishu_app_id, "source": "global",
            })
    return sorted(result, key=lambda item: (item["name"], item["tenant_key"]))


def list_runtime_apps(session: Session, settings: Settings) -> list[FeishuAppCredentials]:
    """Return every Feishu app that should receive events in the listener."""
    apps: list[FeishuAppCredentials] = []
    seen_tenants: set[str] = set()
    rows = session.scalars(
        select(FeishuTenantAppModel).where(FeishuTenantAppModel.status == "active")
    ).all()
    for row in rows:
        tenant = session.get(TenantModel, row.tenant_key)
        if tenant is not None and tenant.status != "active":
            continue
        apps.append(FeishuAppCredentials(
            app_id=row.app_id,
            app_secret=decrypt_app_secret(settings, row.app_secret_encrypted),
            tenant_key=row.tenant_key,
            source="tenant",
        ))
        seen_tenants.add(row.tenant_key)
    if settings.feishu_app_id and settings.feishu_app_secret:
        owner = global_app_tenant_key(settings)
        if owner is None or owner not in seen_tenants:
            apps.append(FeishuAppCredentials(
                app_id=settings.feishu_app_id,
                app_secret=settings.feishu_app_secret,
                tenant_key=owner,
                source="global",
            ))
    return apps


def validate_feishu_app(settings: Settings, app_id: str, app_secret: str) -> dict[str, Any]:
    """Validate app credentials and return tenant info (empty when scope is missing)."""
    from feishu_ops.admin.feishu import FeishuAdminClient

    client = FeishuAdminClient(settings, app_id=app_id, app_secret=app_secret)
    client.tenant_access_token()
    try:
        return client.tenant_info()
    except Exception:  # noqa: BLE001 - tenant info scope is optional
        return {}


def token_provider_for_tenant(
    settings: Settings,
    session_factory: Callable[[], Session],
    tenant_key: str,
    client: Any | None = None,
) -> Any:
    from feishu_ops.integrations.feishu.auth import TenantTokenProvider

    with session_factory() as session:
        credentials = resolve_tenant_app(session, tenant_key, settings)
    return TenantTokenProvider(
        settings, client, app_id=credentials.app_id, app_secret=credentials.app_secret,
    )
