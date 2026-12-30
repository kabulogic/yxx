from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    timezone: str = "Asia/Shanghai"
    feishu_event_encrypt_key: str = ""
    feishu_credential_key: str = ""
    feishu_event_reload_seconds: float = 10.0
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/feishu_ops"
    redis_url: str = "redis://localhost:6379/0"
    object_store_bucket: str = "feishu-ops"
    object_store_path: str = "/data/feishu-ops-objects"
    model_base_url: str = ""
    model_api_key: str = ""
    model_name: str = ""
    model_timeout_seconds: float = 120.0
    model_max_retries: int = 2
    model_retry_backoff_seconds: float = 1.0
    skills_path: str = "docs/markdown"
    vision_confidence_threshold: float = 0.85
    pi_agent_url: str = "http://pi-agent:8090"
    pi_agent_timeout_seconds: float = 120.0
    admin_username: str = "admin"
    admin_password: str = ""
    admin_password_hash: str = ""
    admin_session_secret: str = ""
    admin_oauth_redirect_uri: str = ""
    admin_public_base_url: str = ""
    admin_dev_login: bool = False
    admin_cookie_secure: bool = False
    admin_auto_provision: bool = True
    disabled_analysis_skills: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def disabled_skill_names() -> set[str]:
    """Return analysis skills disabled via DISABLED_ANALYSIS_SKILLS."""
    raw = get_settings().disabled_analysis_skills or ""
    return {
        part.strip().strip('"').strip("'")
        for part in raw.split(",")
        if part.strip().strip('"').strip("'")
    }
