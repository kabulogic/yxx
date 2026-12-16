from enum import StrEnum


class BatchStatus(StrEnum):
    COLLECTING = "collecting"
    READY = "ready"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    VALIDATING = "validating"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    PARTIAL_FAILED = "partial_failed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class InvalidTransitionError(ValueError):
    """Raised when a batch state transition violates the workflow."""


ALLOWED_BATCH_TRANSITIONS: dict[BatchStatus, frozenset[BatchStatus]] = {
    BatchStatus.COLLECTING: frozenset({BatchStatus.READY, BatchStatus.CANCELLED}),
    BatchStatus.READY: frozenset({BatchStatus.QUEUED, BatchStatus.COLLECTING, BatchStatus.CANCELLED}),
    BatchStatus.QUEUED: frozenset({BatchStatus.EXTRACTING, BatchStatus.FAILED, BatchStatus.CANCELLED}),
    BatchStatus.EXTRACTING: frozenset({BatchStatus.VALIDATING, BatchStatus.PARTIAL_FAILED, BatchStatus.FAILED}),
    BatchStatus.VALIDATING: frozenset({BatchStatus.ANALYZING, BatchStatus.PARTIAL_FAILED, BatchStatus.FAILED}),
    BatchStatus.ANALYZING: frozenset({BatchStatus.COMPLETED, BatchStatus.PARTIAL_FAILED, BatchStatus.FAILED}),
    BatchStatus.COMPLETED: frozenset({BatchStatus.QUEUED}),
    BatchStatus.PARTIAL_FAILED: frozenset({BatchStatus.QUEUED, BatchStatus.COMPLETED, BatchStatus.CANCELLED}),
    BatchStatus.FAILED: frozenset({BatchStatus.QUEUED, BatchStatus.CANCELLED}),
    BatchStatus.CANCELLED: frozenset(),
}
