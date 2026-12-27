from sqlalchemy.orm import Session

from feishu_ops.config import get_settings
from feishu_ops.persistence.models import NotificationSettingModel

DEFAULT_CELEBRATION_THRESHOLD = 300_000


def global_chat_fallback_allowed(tenant_key: str) -> bool:
    """The env management chat only belongs to the legacy global-app tenant."""
    settings = get_settings()
    owner = (getattr(settings, "feishu_global_app_tenant_key", "") or "").strip()
    return bool(settings.feishu_management_chat_id) and (not owner or owner == tenant_key)


def resolve_management_chat_id(session: Session, tenant_key: str) -> str | None:
    """Return the configured operations group chat id for a tenant.

    Priority: database setting saved from the admin web, then the
    FEISHU_MANAGEMENT_CHAT_ID environment variable for the legacy
    single-tenant/global-app company only.
    """
    row = session.get(NotificationSettingModel, tenant_key)
    if row is not None and row.management_chat_id:
        return row.management_chat_id
    if global_chat_fallback_allowed(tenant_key):
        return get_settings().feishu_management_chat_id or None
    return None


def resolve_celebration_threshold(session: Session, tenant_key: str) -> int:
    """Return the configured celebration threshold in sound waves."""
    row = session.get(NotificationSettingModel, tenant_key)
    if row is not None and row.celebration_threshold is not None:
        return int(row.celebration_threshold)
    return DEFAULT_CELEBRATION_THRESHOLD
