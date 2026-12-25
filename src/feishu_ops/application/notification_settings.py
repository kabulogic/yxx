from sqlalchemy.orm import Session

from feishu_ops.config import get_settings
from feishu_ops.persistence.models import NotificationSettingModel

DEFAULT_CELEBRATION_THRESHOLD = 300_000


def resolve_management_chat_id(session: Session, tenant_key: str) -> str | None:
    """Return the configured operations group chat id for a tenant.

    Priority: database setting saved from the admin web, then the
    FEISHU_MANAGEMENT_CHAT_ID environment variable.
    """
    row = session.get(NotificationSettingModel, tenant_key)
    if row is not None and row.management_chat_id:
        return row.management_chat_id
    return get_settings().feishu_management_chat_id or None


def resolve_celebration_threshold(session: Session, tenant_key: str) -> int:
    """Return the configured celebration threshold in sound waves."""
    row = session.get(NotificationSettingModel, tenant_key)
    if row is not None and row.celebration_threshold is not None:
        return int(row.celebration_threshold)
    return DEFAULT_CELEBRATION_THRESHOLD
