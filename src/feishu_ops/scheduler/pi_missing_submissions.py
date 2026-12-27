import logging
from collections.abc import Callable
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from feishu_ops.application.notification_settings import resolve_management_chat_id
from feishu_ops.application.pi_business import (
    ARTIFACT_LABELS,
    GROUP_LABELS,
    delivery_id,
    update_submission,
)
from feishu_ops.delivery.cards import _card
from feishu_ops.delivery.pi_cards import safe_label
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.persistence.models import PiDeliveryModel, PiTeamModel
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext

logger = logging.getLogger(__name__)


async def send_missing_submissions(
    sessions: Callable[[], Session],
    feishu: FeishuClient | Callable[[str], FeishuClient | None],
    day: date,
    *, management_chat_id: str | None = None,
) -> int:
    with sessions() as session:
        team_keys = list(session.execute(select(
            PiTeamModel.tenant_key, PiTeamModel.team_id,
        ).where(PiTeamModel.active.is_(True))))
    sent = 0
    failures: list[Exception] = []
    for tenant_key, team_id in team_keys:
        try:
            with sessions() as session:
                team = session.get(PiTeamModel, (tenant_key, team_id), with_for_update=True)
                if team is None or not team.active:
                    continue
                missing = update_submission(session, team, day, set(GROUP_LABELS))
                if not missing:
                    session.commit()
                    continue
                key = delivery_id("reminder", tenant_key, team_id, day, sorted(missing.items()))
                chat_id = management_chat_id or resolve_management_chat_id(session, tenant_key)
                if chat_id:
                    recipient = chat_id
                    receive_type = "chat_id"
                else:
                    if not team.reminder_operator_id:
                        session.commit()
                        continue
                    recipient = team.reminder_chat_id or team.reminder_operator_id
                    receive_type = "chat_id" if team.reminder_chat_id else "open_id"
                    context = ToolContext(tenant_key, team.reminder_operator_id, key, team_id)
                    try:
                        ToolAuthorization.from_session(session).require(
                            context, "submission", "send",
                        )
                    except ToolAuthorizationError:
                        logger.warning("Pi reminder recipient lacks scoped permission")
                        session.commit()
                        continue
                delivery = session.get(PiDeliveryModel, key)
                if delivery is not None and delivery.message_id:
                    session.commit()
                    continue
                if delivery is None:
                    delivery = PiDeliveryModel(
                        delivery_id=key, tenant_key=tenant_key, team_id=team_id,
                        business_date=day, kind="missing-submission",
                        payload={"missing": missing, "recipient": recipient, "receive_type": receive_type},
                    )
                    session.add(delivery)
                lines = [f"**{safe_label(team.name)}** · {day}"]
                for group, types in sorted(missing.items()):
                    labels = "、".join(ARTIFACT_LABELS[kind] for kind in types)
                    lines.append(f"- **{GROUP_LABELS[group]}**　待提交 {labels}")
                card = _card("09:00 运营缺报", lines)
                card["header"]["template"] = "orange"
                client = feishu(tenant_key) if callable(feishu) else feishu
                if client is None:
                    session.commit()
                    continue
                delivery.message_id = await client.send_message(
                    receive_type, recipient, card, idempotency_key=key,
                )
                session.commit()
                sent += 1
        except Exception as exc:
            failures.append(exc)
            logger.exception("Scheduled Pi reminder delivery failed")
    if failures:
        raise failures[0]
    return sent
