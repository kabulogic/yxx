import asyncio
from collections.abc import Callable

from feishu_ops.workers.celery_app import celery_app
from feishu_ops.workers.pipeline import AnalysisPipeline, PipelineResult


_pipeline_factory: Callable[[], AnalysisPipeline] | None = None


def configure_pipeline(factory: Callable[[], AnalysisPipeline]) -> None:
    global _pipeline_factory
    _pipeline_factory = factory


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
