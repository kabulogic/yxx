from datetime import date

from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.contracts import ExcelExtractionResult
from feishu_ops.extractors.image import ImageExtractionResult, VisionField
from feishu_ops.validation.normalizer import apply_field_confirmation, normalize_batch


def test_normalizes_team_and_account_records() -> None:
    extraction = ExcelExtractionResult(
        source_asset_id="asset-1",
        file_type=FileType.ACCOUNT_DAILY,
        report_date=date(2026, 12, 15),
        records=[{"account_id": "account-1", "team_id": "team-1", "traffic": 100}],
    )

    analysis = normalize_batch([extraction])

    assert analysis.report_date == date(2026, 12, 15)
    assert analysis.account_metrics == extraction.records


def test_confirmation_clears_pending_field() -> None:
    extraction = ImageExtractionResult(
        source_asset_id="image-1",
        fields={
            "fan_change": VisionField(
                value=-18,
                confidence=0.5,
                evidence_text="-18",
                validation_status="needs_confirmation",
            )
        },
        warnings=[],
    )
    analysis = normalize_batch([extraction])

    confirmed = apply_field_confirmation(
        analysis,
        {"source_asset_id": "image-1", "field": "fan_change", "value": -20},
    )

    assert confirmed.screenshot_metrics[0]["value"] == -20
    assert confirmed.screenshot_metrics[0]["validation_status"] == "passed"
