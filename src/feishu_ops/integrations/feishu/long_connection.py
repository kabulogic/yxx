import json
import logging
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

from feishu_ops.api.feishu_events import EventEnvelope, parse_event, process_event
from feishu_ops.application.agent_requests import build_agent_request
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.config import Settings, get_settings
from feishu_ops.delivery.pi_cards import CONFIRM_TEAM_ACTION, UPLOAD_MENU_KEY, team_upload_card
from feishu_ops.persistence.database import create_database_engine, create_session_factory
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
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.event_enqueue = event_enqueue or self._enqueue_event

    def start(self) -> None:
        handler = (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(self.handle_message)
            .register_p2_application_bot_menu_v6(self.handle_bot_menu)
            .register_p2_card_action_trigger(self.handle_card_action)
            .build()
        )
        client = lark.ws.Client(
            self.settings.feishu_app_id,
            self.settings.feishu_app_secret,
            event_handler=handler,
            log_level=lark.LogLevel.WARNING,
        )
        logger.info("starting Feishu long connection")
        client.start()

    def handle_message(self, event: P2ImMessageReceiveV1) -> None:
        envelope = event_to_envelope(event)
        accepted = process_event(envelope, self.session_factory, self.event_enqueue)
        logger.info(
            "received Feishu message message_id=%s accepted=%s",
            envelope.message_id,
            accepted,
        )

    def handle_bot_menu(self, data: P2ApplicationBotMenuV6) -> None:
        header, event = data.header, data.event
        if (
            not header or header.app_id != self.settings.feishu_app_id
            or not header.tenant_key or not header.event_id or not event
            or event.event_key != UPLOAD_MENU_KEY or not event.operator
            or not event.operator.operator_id or not event.operator.operator_id.open_id
        ):
            return
        celery_app.send_task(
            "feishu_ops.send_upload_form",
            args=[header.tenant_key, event.operator.operator_id.open_id, header.event_id],
        )

    def handle_card_action(self, data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
        header, event = data.header, data.event
        if (
            not header or header.app_id != self.settings.feishu_app_id
            or not header.tenant_key or not header.event_id or not event or not event.action
            or (event.action.value or {}).get("action") != CONFIRM_TEAM_ACTION
        ):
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
