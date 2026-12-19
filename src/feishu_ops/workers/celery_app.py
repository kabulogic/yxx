from celery import Celery  # type: ignore[import-untyped]
from celery.schedules import crontab  # type: ignore[import-untyped]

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

# Import task registrations after the Celery application is configured.
from feishu_ops.workers import tasks as _tasks  # noqa: F401
