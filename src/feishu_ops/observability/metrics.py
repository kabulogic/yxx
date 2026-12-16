from collections import Counter


class Metrics:
    def __init__(self) -> None:
        self.batch_stages: Counter[tuple[str, str, str]] = Counter()

    def record_batch_stage(self, batch_id: str, stage: str, duration_ms: int, status: str) -> None:
        del duration_ms
        self.batch_stages[(batch_id, stage, status)] += 1
