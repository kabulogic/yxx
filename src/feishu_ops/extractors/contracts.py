from dataclasses import dataclass, field
from datetime import date
from typing import Any

from feishu_ops.domain.enums import FileType


@dataclass(frozen=True, slots=True)
class ExtractionIssue:
    code: str
    message: str
    row: int | None = None


@dataclass(frozen=True, slots=True)
class ExcelExtractionResult:
    source_asset_id: str
    file_type: FileType
    report_date: date
    records: list[dict[str, Any]]
    warnings: list[ExtractionIssue] = field(default_factory=list)
    errors: list[ExtractionIssue] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class MetricSet:
    ratios: dict[str, float]
    averages: dict[str, float]
    changes: dict[str, float]
