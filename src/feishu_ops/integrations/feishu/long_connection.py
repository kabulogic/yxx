import json
import logging
import multiprocessing
import signal
import threading
import time
from collections.abc import Callable
from contextlib import suppress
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
from feishu_ops.delivery.pi_cards import (
    CONFIRM_PERFORMANCE_ACTION,
    CONFIRM_TEAM_ACTION,
    UPLOAD_MENU_KEY,
    team_upload_card,
    team_upload_form,
)
from feishu_ops.integrations.feishu.apps import FeishuAppCredentials, list_runtime_apps
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.persistence.models import ArtifactModel, UserModel
from feishu_ops.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def event_to_envelope(event: P2ImMessageReceiveV1) -> EventEnvelope:
    """Convert the SDK event model into the application's event contract."""
    serialized = JSON.marshal(event)
    if serialized is None:
        raise ValueError("Feishu long-connection event was empty")
    payload: dict[str, Any] = json.loads(serialized)
    return parse_event(payload, {})


def _app_process_entry(
    settings_data: dict[str, Any], app_id: str, app_secret: str, tenant_key: str | None,
) -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings(**settings_data)
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        listener = LongConnectionListener(
            settings, session_factory,
            apps=[FeishuAppCredentials(app_id, app_secret, tenant_key, "tenant")],
        )
        listener._run_app(listener._default_app)  # type: ignore[arg-type]
    finally:
        engine.dispose()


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
        self._apps = list(apps or [])
        self._default_app = self._apps[0] if self._apps else None

    @staticmethod
    def _app_matches(app: FeishuAppCredentials, app_id: str, tenant_key: str) -> bool:
        return app_id == app.app_id and (
            app.tenant_key is None or tenant_key == app.tenant_key
        )

    def start(self) -> None:
        """Run one OS process per tenant app and hot-reload DB config periodically.

        The Feishu SDK uses a module-level asyncio event loop, so multiple
        long connections cannot safely share one process. Each tenant app gets
        its own spawned process; this manager starts/stops/restarts processes
        when feishu_tenant_apps or tenants.status changes.
        """
        context = multiprocessing.get_context("spawn")
        processes: dict[str, tuple[multiprocessing.Process, tuple[str, str | None]]] = {}
        stop = threading.Event()
        previous_handlers: dict[int, Any] = {}

        def _request_stop(_signum: int, _frame: Any) -> None:
            stop.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            with suppress(ValueError, OSError):
                previous_handlers[sig] = signal.signal(sig, _request_stop)
        reload_seconds = max(1.0, float(self.settings.feishu_event_reload_seconds))
        logger.info("Feishu event listener manager started (reload=%ss)", reload_seconds)

        def _stop_process(app_id: str, proc: multiprocessing.Process) -> None:
            logger.info("Stopping Feishu connection app_id=%s", app_id)
            if proc.is_alive():
                proc.terminate()
            proc.join(timeout=5)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=2)

        try:
            while not stop.is_set():
                try:
                    with self.session_factory() as session:
                        desired = {
                            app.app_id: app for app in list_runtime_apps(session, self.settings)
                        }
                except Exception:
                    logger.exception("Failed to load Feishu apps; keeping current connections")
                    desired = {
                        app_id: FeishuAppCredentials(
                            app_id, signature[0], signature[1], "tenant",
                        )
                        for app_id, (_proc, signature) in processes.items()
                    }
                # Stop removed apps or apps whose credentials/tenant changed.
                for app_id, (proc, signature) in list(processes.items()):
                    app = desired.get(app_id)
                    new_signature = (
                        (app.app_secret, app.tenant_key) if app is not None else None
                    )
                    if app is None or new_signature != signature:
                        _stop_process(app_id, proc)
                        processes.pop(app_id, None)
                # Start newly added apps.
                for app_id, app in desired.items():
                    if app_id in processes:
                        continue
                    proc = context.Process(
                        target=_app_process_entry,
                        args=(
                            self.settings.model_dump(), app.app_id,
                            app.app_secret, app.tenant_key,
                        ),
                        name=f"feishu-ws-{app_id}",
                        daemon=False,
                    )
                    proc.start()
                    processes[app_id] = (proc, (app.app_secret, app.tenant_key))
                    logger.info(
                        "Started Feishu connection process app_id=%s tenant_key=%s pid=%s",
                        app_id, app.tenant_key, proc.pid,
                    )
                # Reap processes that exited; next loop restarts them if still desired.
                for app_id, (proc, _signature) in list(processes.items()):
                    if not proc.is_alive():
                        logger.warning(
                            "Feishu connection process exited app_id=%s code=%s",
                            app_id, proc.exitcode,
                        )
                        proc.join(timeout=1)
                        processes.pop(app_id, None)
                stop.wait(reload_seconds)
        finally:
            for app_id, (proc, _signature) in list(processes.items()):
                _stop_process(app_id, proc)
            processes.clear()
            for sig, handler in previous_handlers.items():
                with suppress(ValueError, OSError):
                    signal.signal(sig, handler)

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
        if current is None:
            return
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
        if current is None:
            return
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
        if current is None:
            return P2CardActionTriggerResponse()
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
        if action == CONFIRM_PERFORMANCE_ACTION:
            operator_id = event.operator.open_id if event.operator else None
            artifact_id = action_value.get("artifact_id")
            team_id = action_value.get("team_id")
            owner = action_value.get("owner_open_id")
            if (
                not operator_id or not isinstance(artifact_id, str)
                or not isinstance(team_id, str) or owner != operator_id
            ):
                return P2CardActionTriggerResponse({
                    "toast": {"type": "error", "content": "请由上传人本人在机器人私聊中确认。"},
                })
            with self.session_factory() as session:
                artifact = session.scalar(
                    select(ArtifactModel).where(ArtifactModel.artifact_id == artifact_id)
                )
                preview = (
                    (artifact.canonical_data or {}).get("preview")
                    if artifact is not None else None
                )
                if (
                    artifact is None or artifact.tenant_key != header.tenant_key
                    or artifact.team_id != team_id or not isinstance(preview, dict)
                    or preview.get("owner_open_id") != operator_id
                ):
                    return P2CardActionTriggerResponse({
                        "toast": {"type": "error", "content": "找不到对应的业绩表预览，请重新上传。"},
                    })
                if artifact.validation_status == "valid":
                    return P2CardActionTriggerResponse({
                        "toast": {"type": "info", "content": "这份业绩表已经保存过，无需重复确认。"},
                    })
            celery_app.send_task(
                "feishu_ops.confirm_performance_import",
                args=[header.tenant_key, team_id, artifact_id, operator_id, header.event_id],
            )
            return P2CardActionTriggerResponse({
                "toast": {"type": "info", "content": "已确认，正在更新业绩数据并生成最新分析..."},
            })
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
            if selection and selection.team_name:
                session.commit()
            message = selection.message if selection else "请核对团名。"
            candidates = tuple(selection.candidates) if selection else ()
        if not selection or not selection.team_name:
            if candidates:
                return P2CardActionTriggerResponse({
                    "card": {
                        "type": "raw",
                        "data": team_upload_form(
                            operator_id, message.splitlines(), title="请选择团队",
                        ),
                    },
                })
            return P2CardActionTriggerResponse({
                "toast": {"type": "error", "content": message},
            })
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
