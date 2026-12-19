from collections.abc import Callable

from fastapi import FastAPI
from sqlalchemy.orm import Session

from feishu_ops.api.agent_runtime import create_agent_router
from feishu_ops.api.feishu_events import EventEnvelope, create_event_router
from feishu_ops.config import Settings, get_settings
from feishu_ops.integrations.pi_agent import PiAgentClient


def create_app(
    settings: Settings | None = None,
    event_session_factory: Callable[[], Session] | None = None,
    event_enqueue: Callable[[EventEnvelope], None] | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    app = FastAPI(title="Feishu AI Operations")
    app.state.settings = resolved_settings
    app.include_router(
        create_agent_router(
            PiAgentClient(
                resolved_settings.pi_agent_url,
                resolved_settings.pi_agent_timeout_seconds,
            )
        )
    )
    app.include_router(
        create_event_router(
            event_session_factory,
            event_enqueue or (lambda event: None),
            resolved_settings.feishu_event_encrypt_key,
        )
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "timezone": resolved_settings.timezone,
        }

    return app


app = create_app()
