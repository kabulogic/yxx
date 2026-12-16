from collections.abc import Awaitable, Callable, Iterable
from datetime import date
from zoneinfo import ZoneInfo


BatchProvider = Callable[[date], Iterable[dict]]
ReportRunner = Callable[[dict], Awaitable[None]]


class DailyReportScheduler:
    def __init__(
        self,
        completed_batches: BatchProvider,
        report_runner: ReportRunner,
        timezone: str = "Asia/Shanghai",
    ) -> None:
        ZoneInfo(timezone)
        self.completed_batches = completed_batches
        self.report_runner = report_runner
        self.timezone = timezone

    async def run_for_date(self, report_date: date) -> int:
        count = 0
        for batch in self.completed_batches(report_date):
            if batch.get("status") != "completed":
                continue
            if batch.get("report_date") != report_date:
                continue
            await self.report_runner(batch)
            count += 1
        return count
