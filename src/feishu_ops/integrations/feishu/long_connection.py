import json
import logging
from collections.abc import Callable
from typing import Any

import lark_oapi as lark  # type: ignore[import-untyped]
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1  # type: ignore[import-untyped]
from lark_oapi.core.json import JSON  # type: ignore[import-untyped]

from feishu_ops.api.feishu_events import EventEnvelope, parse_event, process_event
from feishu_ops.config import Settings, get_settings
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
