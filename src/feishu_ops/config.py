from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    timezone: str = "Asia/Shanghai"
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_event_encrypt_key: str = ""
    feishu_management_chat_id: str = ""
    feishu_boss_open_ids: str = ""
    feishu_global_app_tenant_key: str = ""
    feishu_credential_key: str = ""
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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
