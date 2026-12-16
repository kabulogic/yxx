from dataclasses import dataclass, field
from datetime import date
from typing import Any

from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.contracts import ExcelExtractionResult
from feishu_ops.extractors.image import ImageExtractionResult


@dataclass
class CanonicalAnalysis:
    report_date: date | None = None
    team_metrics: list[dict[str, Any]] = field(default_factory=list)
    account_metrics: list[dict[str, Any]] = field(default_factory=list)
    violation_records: list[dict[str, Any]] = field(default_factory=list)
    screenshot_metrics: list[dict[str, Any]] = field(default_factory=list)
    source_assets: list[str] = field(default_factory=list)
    validation_warnings: list[dict[str, Any]] = field(default_factory=list)


def normalize_batch(
    extractions: list[ExcelExtractionResult | ImageExtractionResult],
) -> CanonicalAnalysis:
    analysis = CanonicalAnalysis()
    for extraction in extractions:
        analysis.source_assets.append(extraction.source_asset_id)
        if isinstance(extraction, ExcelExtractionResult):
            analysis.report_date = analysis.report_date or extraction.report_date
            analysis.validation_warnings.extend(
                {"code": issue.code, "message": issue.message, "row": issue.row}
                for issue in [*extraction.warnings, *extraction.errors]
            )
            if extraction.file_type is FileType.ACCOUNT_DAILY:
                analysis.account_metrics.extend(extraction.records)
            elif extraction.file_type in {FileType.TEAM_DETAIL, FileType.TEAM_LIST}:
                analysis.team_metrics.extend(extraction.records)
            elif extraction.file_type is FileType.VIOLATION_DETAIL:
                analysis.violation_records.extend(extraction.records)
            continue

        analysis.screenshot_metrics.extend(
            {
                "source_asset_id": extraction.source_asset_id,
                "field": name,
                "value": field.value,
                "confidence": field.confidence,
                "evidence_text": field.evidence_text,
                "bbox": field.bbox,
                "validation_status": field.validation_status,
            }
            for name, field in extraction.fields.items()
        )
        analysis.validation_warnings.extend(
            {"code": issue.code, "message": issue.message}
            for issue in extraction.warnings
        )
    return analysis


def apply_field_confirmation(
    analysis: CanonicalAnalysis,
    confirmation: dict[str, Any],
) -> CanonicalAnalysis:
    updated = CanonicalAnalysis(
        report_date=analysis.report_date,
        team_metrics=[*analysis.team_metrics],
        account_metrics=[*analysis.account_metrics],
        violation_records=[*analysis.violation_records],
        screenshot_metrics=[dict(item) for item in analysis.screenshot_metrics],
        source_assets=[*analysis.source_assets],
        validation_warnings=[*analysis.validation_warnings],
    )
    for item in updated.screenshot_metrics:
        if (
            item["source_asset_id"] == confirmation.get("source_asset_id")
            and item["field"] == confirmation.get("field")
        ):
            item["value"] = confirmation["value"]
            item["validation_status"] = "passed"
    return updated
