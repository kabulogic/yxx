import pytest

from feishu_ops.integrations.model_gateway import RetryableModelError
from feishu_ops.workers.pipeline import AnalysisPipeline


@pytest.mark.asyncio
async def test_pipeline_runs_stages_in_order() -> None:
    events: list[str] = []

    async def stage(name: str):
        async def run(batch_id: str) -> None:
            events.append(f"{name}:{batch_id}")

        return run

    pipeline = AnalysisPipeline(
        extract=await stage("extract"),
        validate=await stage("validate"),
        analyze=await stage("analyze"),
        deliver=await stage("deliver"),
    )

    result = await pipeline.run_batch("batch-1")

    assert result.status == "completed"
    assert events == [
        "extract:batch-1",
        "validate:batch-1",
        "analyze:batch-1",
        "deliver:batch-1",
    ]


@pytest.mark.asyncio
async def test_failed_asset_does_not_rerun_completed_assets() -> None:
    calls: list[str] = []

    async def extract(batch_id: str) -> None:
        calls.append("extract")

    async def validate(batch_id: str) -> None:
        calls.append("validate")

    pipeline = AnalysisPipeline(
        extract=extract,
        validate=validate,
        analyze=lambda batch_id: _fail_once(calls, "analyze"),
        deliver=lambda batch_id: _fail_once(calls, "deliver"),
    )

    first = await pipeline.run_batch("batch-1")
    second = await pipeline.run_batch("batch-1")

    assert first.status == "partial_failed"
    assert second.status == "partial_failed"
    assert calls.count("extract") == 1
    assert calls.count("validate") == 1


@pytest.mark.asyncio
async def test_retryable_model_error_retries_twice() -> None:
    calls = 0

    async def analyze(batch_id: str) -> None:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RetryableModelError("temporary")

    pipeline = AnalysisPipeline(
        extract=lambda batch_id: _noop(),
        validate=lambda batch_id: _noop(),
        analyze=analyze,
        deliver=lambda batch_id: _noop(),
    )

    result = await pipeline.run_batch("batch-1")

    assert result.status == "completed"
    assert calls == 3


@pytest.mark.asyncio
async def test_terminal_failure_marks_partial_failed() -> None:
    async def fail(batch_id: str) -> None:
        raise ValueError("bad data")

    pipeline = AnalysisPipeline(
        extract=fail,
        validate=lambda batch_id: _noop(),
        analyze=lambda batch_id: _noop(),
        deliver=lambda batch_id: _noop(),
    )

    result = await pipeline.run_batch("batch-1")

    assert result.status == "partial_failed"
    assert result.failed_stage == "extract"


async def _noop() -> None:
    return None


async def _fail_once(calls: list[str], name: str) -> None:
    calls.append(name)
    raise ValueError(name)
