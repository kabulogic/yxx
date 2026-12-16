from celery import Celery
from celery.schedules import crontab

from feishu_ops.config import get_settings


settings = get_settings()
celery_app = Celery(
    "feishu_ops",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone=settings.timezone,
    enable_utc=True,
    beat_schedule={
        "daily-operations-report": {
            "task": "feishu_ops.daily_report",
            "schedule": crontab(minute=0, hour=10),
        }
    },
)
