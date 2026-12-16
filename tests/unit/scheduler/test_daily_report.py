from datetime import date

import pytest

from feishu_ops.scheduler.daily_report import DailyReportScheduler


@pytest.mark.asyncio
async def test_daily_report_uses_shanghai_timezone() -> None:
    observed: list[tuple[date, str]] = []

    async def report_runner(batch: dict) -> None:
        observed.append((batch["report_date"], batch["batch_id"]))

    scheduler = DailyReportScheduler(
        completed_batches=lambda report_date: [{"batch_id": "batch-1", "report_date": report_date, "status": "completed"}],
        report_runner=report_runner,
        timezone="Asia/Shanghai",
    )

    count = await scheduler.run_for_date(date(2026, 12, 15))

    assert count == 1
    assert scheduler.timezone == "Asia/Shanghai"
    assert observed == [(date(2026, 12, 15), "batch-1")]


@pytest.mark.asyncio
async def test_daily_report_ignores_incomplete_batches() -> None:
    run_batches: list[str] = []

    async def report_runner(batch: dict) -> None:
        run_batches.append(batch["batch_id"])

    scheduler = DailyReportScheduler(
        completed_batches=lambda report_date: [
            {"batch_id": "batch-1", "report_date": report_date, "status": "completed"},
            {"batch_id": "batch-2", "report_date": report_date, "status": "partial_failed"},
        ],
        report_runner=report_runner,
    )

    count = await scheduler.run_for_date(date(2026, 12, 15))

    assert count == 1
    assert run_batches == ["batch-1"]
