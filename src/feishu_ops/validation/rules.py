from dataclasses import dataclass, field
from typing import Any

from feishu_ops.validation.normalizer import CanonicalAnalysis


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    severity: str = "error"
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ValidationReport:
    analysis: CanonicalAnalysis
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]
    needs_confirmation: list[ValidationIssue]

    @property
    def can_analyze(self) -> bool:
        return not self.errors


def validate_analysis(analysis: CanonicalAnalysis) -> ValidationReport:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    needs_confirmation: list[ValidationIssue] = []

    account_teams: dict[str, str] = {}
    for record in analysis.account_metrics:
        account_id = record.get("account_id")
        team_id = record.get("team_id")
        if account_id and team_id and account_id in account_teams and account_teams[account_id] != team_id:
            errors.append(
                ValidationIssue(
                    "ACCOUNT_TEAM_CONFLICT",
                    f"account {account_id} maps to multiple teams",
                )
            )
        if account_id and team_id:
            account_teams[account_id] = team_id

        entry_rate = record.get("entry_rate")
        if entry_rate is not None and not 0 <= float(entry_rate) <= 1:
            errors.append(ValidationIssue("ENTRY_RATE_OUT_OF_RANGE", "entry_rate must be between 0 and 1"))
        for field_name in ("traffic", "contribution", "entry_count", "total_count"):
            value = record.get(field_name)
            if value is not None and float(value) < 0:
                errors.append(ValidationIssue("NEGATIVE_METRIC", f"{field_name} cannot be negative"))

    screenshot_by_field = {
        item["field"]: item
        for item in analysis.screenshot_metrics
        if item.get("field")
    }
    for item in analysis.screenshot_metrics:
        if item.get("validation_status") == "needs_confirmation":
            needs_confirmation.append(
                ValidationIssue(
                    "LOW_CONFIDENCE_FIELD",
                    f"field {item['field']} requires confirmation",
                    severity="needs_confirmation",
                )
            )

    account_traffic = [
        float(record["traffic"])
        for record in analysis.account_metrics
        if record.get("traffic") is not None
    ]
    screenshot_traffic = screenshot_by_field.get("traffic") or screenshot_by_field.get("room_traffic")
    if account_traffic and screenshot_traffic and screenshot_traffic.get("validation_status") == "passed":
        expected = sum(account_traffic) / len(account_traffic)
        actual = float(screenshot_traffic["value"])
        if abs(actual - expected) > max(1, abs(expected) * 0.2):
            errors.append(
                ValidationIssue(
                    "CROSS_SOURCE_CONFLICT",
                    "screenshot traffic differs materially from account metrics",
                    details={"expected": expected, "actual": actual},
                )
            )

    return ValidationReport(
        analysis=analysis,
        errors=errors,
        warnings=warnings,
        needs_confirmation=needs_confirmation,
    )
