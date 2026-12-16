from fastapi import FastAPI

from feishu_ops.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    app = FastAPI(title="Feishu AI Operations")
    app.state.settings = resolved_settings

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "timezone": resolved_settings.timezone,
        }

    return app


app = create_app()
