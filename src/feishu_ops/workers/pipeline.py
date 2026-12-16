from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from feishu_ops.integrations.model_gateway import RetryableModelError
from feishu_ops.workers.retry_policy import RetryPolicy


Stage = Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class PipelineResult:
    batch_id: str
    status: str
    completed_stages: tuple[str, ...]
    failed_stage: str | None = None
    error: str | None = None


class AnalysisPipeline:
    def __init__(
        self,
        extract: Stage,
        validate: Stage,
        analyze: Stage,
        deliver: Stage,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self.stages: tuple[tuple[str, Stage], ...] = (
            ("extract", extract),
            ("validate", validate),
            ("analyze", analyze),
            ("deliver", deliver),
        )
        self.retry_policy = retry_policy or RetryPolicy()
        self._completed_by_batch: dict[str, set[str]] = {}

    async def run_batch(self, batch_id: str) -> PipelineResult:
        completed = self._completed_by_batch.setdefault(batch_id, set())
        for name, stage in self.stages:
            if name in completed:
                continue
            try:
                await self.retry_policy.run(lambda: stage(batch_id))
            except Exception as exc:
                return PipelineResult(
                    batch_id=batch_id,
                    status="partial_failed",
                    completed_stages=tuple(name for name, _ in self.stages if name in completed),
                    failed_stage=name,
                    error=str(exc),
                )
            completed.add(name)
        return PipelineResult(
            batch_id=batch_id,
            status="completed",
            completed_stages=tuple(name for name, _ in self.stages),
        )
