import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import lark_oapi as lark  # type: ignore[import-untyped]
from lark_oapi.api.application.v6 import P2ApplicationBotMenuV6  # type: ignore[import-untyped]
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1  # type: ignore[import-untyped]
from lark_oapi.core.json import JSON  # type: ignore[import-untyped]
from lark_oapi.event.callback.model.p2_card_action_trigger import (  # type: ignore[import-untyped]
    P2CardActionTrigger,
    P2CardActionTriggerResponse,
)
from sqlalchemy import select

from feishu_ops.admin.service import decide_support_cycle
from feishu_ops.api.feishu_events import EventEnvelope, parse_event, process_event
from feishu_ops.application.agent_requests import build_agent_request
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.config import Settings, get_settings
from feishu_ops.delivery.pi_cards import CONFIRM_TEAM_ACTION, UPLOAD_MENU_KEY, team_upload_card
from feishu_ops.integrations.feishu.apps import FeishuAppCredentials, list_runtime_apps
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.persistence.models import UserModel
from feishu_ops.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def event_to_envelope(event: P2ImMessageReceiveV1) -> EventEnvelope:
    """Convert the SDK event model into the application's event contract."""
    serialized = JSON.marshal(event)
    if serialized is None:
        raise ValueError("Feishu long-connection event was empty")
    payload: dict[str, Any] = json.loads(serialized)
    return parse_event(payload, {})


class LongConnectionListener:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Any],
        event_enqueue: Callable[[EventEnvelope], None] | None = None,
        *,
        apps: list[FeishuAppCredentials] | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.event_enqueue = event_enqueue or self._enqueue_event
        default_app = FeishuAppCredentials(
            app_id=settings.feishu_app_id,
            app_secret=settings.feishu_app_secret,
            tenant_key=None,
            source="global",
        )
        self._apps = apps or [default_app]
        self._default_app = self._apps[0]

    @staticmethod
    def _app_matches(app: FeishuAppCredentials, app_id: str, tenant_key: str) -> bool:
        return app_id == app.app_id and (
            app.tenant_key is None or tenant_key == app.tenant_key
        )

    def start(self) -> None:
        with self.session_factory() as session:
            apps = list_runtime_apps(session, self.settings)
        if not apps:
            logger.warning("no Feishu apps configured; long connection not started")
            return
        self._apps = apps
        self._default_app = apps[0]
        threads = []
        for app in apps:
            thread = threading.Thread(
                target=self._run_app, args=(app,),
                name=f"feishu-ws-{app.app_id}", daemon=False,
            )
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()

    def _run_app(self, app: FeishuAppCredentials) -> None:
        while True:
            try:
                handler = (
                    lark.EventDispatcherHandler.builder("", "")
                    .register_p2_im_message_receive_v1(
                        lambda event, current=app: self.handle_message(event, app=current)
                    )
                    .register_p2_application_bot_menu_v6(
                        lambda event, current=app: self.handle_bot_menu(event, app=current)
                    )
                    .register_p2_card_action_trigger(
                        lambda event, current=app: self.handle_card_action(event, app=current)
                    )
                    .build()
                )
                client = lark.ws.Client(
                    app.app_id,
                    app.app_secret,
                    event_handler=handler,
                    log_level=lark.LogLevel.WARNING,
                )
                logger.info(
                    "starting Feishu long connection app_id=%s tenant_key=%s",
                    app.app_id, app.tenant_key,
                )
                client.start()
            except Exception:
                logger.exception("Feishu long connection failed app_id=%s", app.app_id)
            time.sleep(5)

    def handle_message(
        self, event: P2ImMessageReceiveV1, *, app: FeishuAppCredentials | None = None,
    ) -> None:
        current = app or self._default_app
        envelope = event_to_envelope(event)
        if not self._app_matches(current, envelope.app_id, envelope.tenant_key):
            logger.warning(
                "message event rejected app_id=%s tenant_key=%s",
                envelope.app_id, envelope.tenant_key,
            )
            return
        accepted = process_event(envelope, self.session_factory, self.event_enqueue)
        logger.info(
            "received Feishu message tenant_key=%s message_id=%s accepted=%s",
            envelope.tenant_key, envelope.message_id, accepted,
        )

    def handle_bot_menu(
        self, data: P2ApplicationBotMenuV6, *, app: FeishuAppCredentials | None = None,
    ) -> None:
        current = app or self._default_app
        header, event = data.header, data.event
        if (
            not header or not header.tenant_key or not header.event_id or not event
            or not self._app_matches(current, header.app_id, header.tenant_key)
            or event.event_key != UPLOAD_MENU_KEY or not event.operator
            or not event.operator.operator_id or not event.operator.operator_id.open_id
        ):
            return
        celery_app.send_task(
            "feishu_ops.send_upload_form",
            args=[header.tenant_key, event.operator.operator_id.open_id, header.event_id],
        )

    def handle_card_action(
        self, data: P2CardActionTrigger, *, app: FeishuAppCredentials | None = None,
    ) -> P2CardActionTriggerResponse:
        current = app or self._default_app
        header, event = data.header, data.event
        if (
            not header or not header.tenant_key or not header.event_id or not event
            or not event.action
            or not self._app_matches(current, header.app_id, header.tenant_key)
        ):
            return P2CardActionTriggerResponse()
        action_value = event.action.value if isinstance(event.action.value, dict) else {}
        action = action_value.get("action")
        if action in {"approve_support", "reject_support"}:
            return self._handle_support_action(header.tenant_key, event, action, action_value)
        if action != CONFIRM_TEAM_ACTION:
            return P2CardActionTriggerResponse()
        operator_id = event.operator.open_id if event.operator else None
        if not operator_id or event.action.value.get("owner_open_id") != operator_id:
            return P2CardActionTriggerResponse({
                "toast": {"type": "error", "content": "请从你与机器人的私聊中打开上传素材。"},
            })
        team_name = (event.action.form_value or {}).get("team_name")
        if not isinstance(team_name, str) or not 1 <= len(team_name.strip()) <= 128 or len(team_name.splitlines()) != 1:
            return P2CardActionTriggerResponse({
                "toast": {"type": "error", "content": "请输入有效的团名。"},
            })
        timestamp = str(header.create_time or "")
        if timestamp.isascii() and timestamp.isdigit() and len(timestamp) == 16:
            timestamp = timestamp[:-3]
        envelope = EventEnvelope(
            event_id=header.event_id, event_type="card.action.trigger", app_id=header.app_id,
            tenant_key=header.tenant_key, message_id=header.event_id,
            chat_id=event.context.open_chat_id if event.context and event.context.open_chat_id else "",
            chat_type="p2p", message_type="text",
            content=json.dumps({"text": f"团队：{team_name.strip()}"}),
            payload={"event": {"message": {"create_time": timestamp}}},
            sender_open_id=operator_id,
        )
        request = build_agent_request(envelope, f"card-{header.event_id}")
        with self.session_factory() as session:
            selection = select_team(session, request, event_order(envelope))
            if not selection or not selection.team_name:
                return P2CardActionTriggerResponse({
                    "toast": {"type": "error", "content": selection.message if selection else "请核对团名。"},
                })
            session.commit()
        return P2CardActionTriggerResponse({
            "card": {"type": "raw", "data": team_upload_card(selection.team_name, selection.upload_groups)},
        })

    def _handle_support_action(
        self, tenant_key: str, event: Any, action: str, value: dict[str, Any],
    ) -> P2CardActionTriggerResponse:
        operator_id = event.operator.open_id if event.operator else None
        if not operator_id:
            return P2CardActionTriggerResponse({
                "toast": {"type": "error", "content": "无法确认审批人身份。"},
            })
        team_id = value.get("team_id")
        anchor_id = value.get("anchor_id")
        cycle_no = value.get("cycle_no")
        if (
            not isinstance(team_id, str) or not isinstance(anchor_id, str)
            or not isinstance(cycle_no, int)
        ):
            return P2CardActionTriggerResponse({
                "toast": {"type": "error", "content": "审批卡片信息不完整。"},
            })
        with self.session_factory() as session:
            user = session.scalars(
                select(UserModel).where(
                    UserModel.tenant_key == tenant_key,
                    UserModel.feishu_open_id == operator_id,
                    UserModel.status == "active",
                )
            ).first()
            if user is None or user.role != "director":
                return P2CardActionTriggerResponse({
                    "toast": {"type": "error", "content": "仅总监可以审批扶持档位。"},
                })
            try:
                result = decide_support_cycle(
                    session,
                    tenant_key,
                    team_id=team_id,
                    anchor_id=anchor_id,
                    cycle_no=cycle_no,
                    approve=action == "approve_support",
                    actor=user,
                )
            except Exception as exc:  # noqa: BLE001 - surface callback errors to Feishu
                detail = getattr(exc, "detail", None) or "审批失败，请稍后重试。"
                return P2CardActionTriggerResponse({
                    "toast": {"type": "error", "content": str(detail)},
                })
        return P2CardActionTriggerResponse({
            "toast": {"type": "success", "content": result["message"]},
        })

    @staticmethod
    def _enqueue_event(event: EventEnvelope) -> None:
        celery_app.send_task("feishu_ops.process_message_event", args=[event.payload])


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    LongConnectionListener(settings, session_factory).start()


if __name__ == "__main__":
    main()
