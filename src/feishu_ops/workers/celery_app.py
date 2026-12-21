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
        "pi-missing-submissions-at-20": {
            "task": "feishu_ops.check_pi_missing_submissions",
            "schedule": crontab(hour=20, minute=0),
        },
        "pi-anchor-support-guard-at-9": {
            "task": "feishu_ops.run_anchor_support_guard",
            "schedule": crontab(hour=9, minute=0),
        },
    },
)

# Import task registrations after the Celery application is configured.
from feishu_ops.workers import tasks as _tasks  # noqa: F401
