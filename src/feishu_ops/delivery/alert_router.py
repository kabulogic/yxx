from collections.abc import Callable
from typing import Any

from feishu_ops.application.notification_settings import resolve_management_chat_id
from feishu_ops.config import Settings
from feishu_ops.delivery.cards import render_management_alert_card
from feishu_ops.domain.models import Batch
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.persistence.repositories import AlertRepository


class AlertRouter:
    """将 Skill 输出中的高风险告警发送到运营管理群。"""

    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Any],
        feishu_client: FeishuClient,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.feishu_client = feishu_client

    async def dispatch(self, batch: Batch, skill_name: str, output: dict[str, Any]) -> int:
        candidates = output.get("alerts")
        if not isinstance(candidates, list):
            return 0

        sent_count = 0
        for candidate in candidates:
            if not isinstance(candidate, dict) or not self._is_realtime(candidate):
                continue
            owner_open_id = self._owner_open_id(batch, candidate)
            payload = dict(candidate)
            message_id: str | None = None
            with self.session_factory() as session:
                management_chat_id = resolve_management_chat_id(session, batch.tenant_key)
            if management_chat_id:
                card = render_management_alert_card(skill_name, payload, owner_open_id)
                try:
                    message_id = await self.feishu_client.send_message(
                        "chat_id",
                        management_chat_id,
                        card,
                    )
                    sent_count += 1
                except Exception:  # noqa: BLE001 - the alert is still persisted for retry
                    message_id = None
            with self.session_factory() as session:
                AlertRepository(session).record(
                    batch_id=batch.batch_id,
                    skill_name=skill_name,
                    subject_id=self._string_or_none(payload.get("subject_id")),
                    risk_level=str(payload.get("risk_level") or "high"),
                    owner_open_id=owner_open_id,
                    management_chat_id=management_chat_id,
                    payload=payload,
                    message_id=message_id,
                    tenant_key=batch.tenant_key,
                )
        return sent_count

    @staticmethod
    def _is_realtime(candidate: dict[str, Any]) -> bool:
        level = str(candidate.get("risk_level") or "").lower()
        return bool(candidate.get("realtime")) or level in {"high", "critical"}

    @staticmethod
    def _owner_open_id(batch: Batch, candidate: dict[str, Any]) -> str | None:
        value = candidate.get("owner_open_id")
        if isinstance(value, str) and value:
            return value
        return batch.operator_open_id

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None
