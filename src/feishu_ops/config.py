from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    timezone: str = "Asia/Shanghai"
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_event_encrypt_key: str = ""
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/feishu_ops"
    redis_url: str = "redis://localhost:6379/0"
    object_store_bucket: str = "feishu-ops"
    model_base_url: str = ""
    model_api_key: str = ""
    model_name: str = ""
    vision_confidence_threshold: float = 0.85

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
