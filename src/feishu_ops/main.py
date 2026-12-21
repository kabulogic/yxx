from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from feishu_ops.api.admin import create_admin_router
from feishu_ops.api.agent_runtime import create_agent_router
from feishu_ops.api.feishu_events import EventEnvelope, create_event_router
from feishu_ops.config import Settings, get_settings
from feishu_ops.integrations.pi_agent import PiAgentClient

ADMIN_STATIC_DIR = Path(__file__).parent / "static" / "admin"


def create_app(
    settings: Settings | None = None,
    event_session_factory: Callable[[], Session] | None = None,
    event_enqueue: Callable[[EventEnvelope], None] | None = None,
    admin_session_factory: Callable[[], Session] | None = None,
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
    app.include_router(create_admin_router(resolved_settings, admin_session_factory))

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    def admin_index() -> FileResponse:
        return FileResponse(ADMIN_STATIC_DIR / "index.html")

    app.mount(
        "/admin/static",
        StaticFiles(directory=ADMIN_STATIC_DIR),
        name="admin-static",
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "timezone": resolved_settings.timezone,
        }

    return app


app = create_app()
