from datetime import date

from feishu_ops.validation.normalizer import CanonicalAnalysis
from feishu_ops.validation.rules import validate_analysis


def test_detects_account_team_conflict() -> None:
    analysis = CanonicalAnalysis(
        report_date=date(2026, 12, 15),
        account_metrics=[
            {"account_id": "account-1", "team_id": "team-1"},
            {"account_id": "account-1", "team_id": "team-2"},
        ],
    )

    report = validate_analysis(analysis)

    assert any(issue.code == "ACCOUNT_TEAM_CONFLICT" for issue in report.errors)


def test_detects_metric_range_error() -> None:
    analysis = CanonicalAnalysis(
        report_date=date(2026, 12, 15),
        account_metrics=[{"account_id": "account-1", "entry_rate": 1.4, "traffic": -1}],
    )

    report = validate_analysis(analysis)

    assert {issue.code for issue in report.errors} == {"ENTRY_RATE_OUT_OF_RANGE", "NEGATIVE_METRIC"}


def test_detects_cross_source_conflict() -> None:
    analysis = CanonicalAnalysis(
        report_date=date(2026, 12, 15),
        account_metrics=[{"account_id": "account-1", "traffic": 100}],
        screenshot_metrics=[
            {
                "field": "traffic",
                "value": 200,
                "validation_status": "passed",
                "source_asset_id": "image-1",
            }
        ],
    )

    report = validate_analysis(analysis)

    assert any(issue.code == "CROSS_SOURCE_CONFLICT" for issue in report.errors)
