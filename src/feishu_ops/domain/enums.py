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


class FileType(StrEnum):
    TEAM_DETAIL = "team_detail"
    ACCOUNT_DAILY = "account_daily"
    TEAM_LIST = "team_list"
    VIOLATION_DETAIL = "violation_detail"
    ANCHOR_LIST = "anchor_list"
    ANCHOR_OVERVIEW = "anchor_overview"
    ANCHOR_PROFILE = "anchor_profile"
    SESSION_LIST = "session_list"
    MONTHLY_REVENUE = "monthly_revenue"
    PERFORMANCE = "performance"
    SCREENSHOT = "screenshot"
    UNKNOWN = "unknown"

    @classmethod
    def from_filename(cls, filename: str) -> "FileType":
        lowered = filename.lower()
        if "团队明细" in filename or "team_detail" in lowered:
            return cls.TEAM_DETAIL
        if "账号每日" in filename or "account_daily" in lowered:
            return cls.ACCOUNT_DAILY
        if "团队列表" in filename or "team_list" in lowered:
            return cls.TEAM_LIST
        if "违规" in filename or "violation" in lowered:
            return cls.VIOLATION_DETAIL
        if "anchor-list" in lowered or "主播列表" in filename:
            return cls.ANCHOR_LIST
        if "主播概览" in filename or "anchor_overview" in lowered:
            return cls.ANCHOR_OVERVIEW
        if "主播画像" in filename or "anchor_profile" in lowered:
            return cls.ANCHOR_PROFILE
        if "场次列表" in filename or "session_list" in lowered:
            return cls.SESSION_LIST
        if "收益表" in filename or "团播收益" in filename or "monthly_revenue" in lowered:
            return cls.MONTHLY_REVENUE
        if "业绩" in filename or "performance" in lowered:
            return cls.PERFORMANCE
        if lowered.endswith((".png", ".jpg", ".jpeg", ".webp")):
            return cls.SCREENSHOT
        return cls.UNKNOWN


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
