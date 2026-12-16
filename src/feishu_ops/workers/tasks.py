import asyncio
from collections.abc import Callable

from feishu_ops.workers.celery_app import celery_app
from feishu_ops.workers.pipeline import AnalysisPipeline, PipelineResult


_pipeline_factory: Callable[[], AnalysisPipeline] | None = None
_daily_report_factory: Callable[[], object] | None = None


def configure_pipeline(factory: Callable[[], AnalysisPipeline]) -> None:
    global _pipeline_factory
    _pipeline_factory = factory


def configure_daily_report(factory: Callable[[], object]) -> None:
    global _daily_report_factory
    _daily_report_factory = factory


@celery_app.task(name="feishu_ops.run_batch")
def run_batch_task(batch_id: str) -> dict:
    if _pipeline_factory is None:
        raise RuntimeError("analysis pipeline has not been configured")
    result: PipelineResult = asyncio.run(_pipeline_factory().run_batch(batch_id))
    return {
        "batch_id": result.batch_id,
        "status": result.status,
        "completed_stages": result.completed_stages,
        "failed_stage": result.failed_stage,
        "error": result.error,
    }


@celery_app.task(name="feishu_ops.daily_report")
def daily_report_task(report_date: str) -> int:
    if _daily_report_factory is None:
        raise RuntimeError("daily report scheduler has not been configured")
    scheduler = _daily_report_factory()
    result = asyncio.run(scheduler.run_for_date(__import__("datetime").date.fromisoformat(report_date)))
    return int(result)
