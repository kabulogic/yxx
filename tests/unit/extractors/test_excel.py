from datetime import date

import pandas as pd
import pytest

from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.excel import ExcelExtractor, MetricCalculator
from feishu_ops.storage.object_store import StoredAsset


def write_workbook(tmp_path, rows: list[dict]) -> StoredAsset:
    path = tmp_path / "account_daily.xlsx"
    pd.DataFrame(rows).to_excel(path, index=False)
    return StoredAsset(
        resource_key="resource-1",
        file_name=path.name,
        file_type=FileType.ACCOUNT_DAILY,
        file_hash="hash-1",
        object_key="assets/account_daily.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=path.stat().st_size,
        local_path=str(path),
    )


def test_extracts_alias_headers(tmp_path) -> None:
    asset = write_workbook(
        tmp_path,
        [{"日期": "2026-12-15", "账号": "account-1", "团队": "team-1", "流量": 100}],
    )

    result = ExcelExtractor().extract(asset, date(2026, 12, 15))

    assert result.errors == []
    assert result.records[0]["report_date"] == date(2026, 12, 15)
    assert result.records[0]["account_id"] == "account-1"
    assert result.records[0]["team_id"] == "team-1"


def test_duplicate_dates_are_warning(tmp_path) -> None:
    asset = write_workbook(
        tmp_path,
        [
            {"日期": "2026-12-15", "账号": "account-1", "团队": "team-1", "流量": 100},
            {"日期": "2026-12-15", "账号": "account-1", "团队": "team-1", "流量": 120},
        ],
    )

    result = ExcelExtractor().extract(asset, date(2026, 12, 15))

    assert any(warning.code == "DUPLICATE_DATE" for warning in result.warnings)


def test_missing_required_column_is_error(tmp_path) -> None:
    asset = write_workbook(tmp_path, [{"日期": "2026-12-15", "账号": "account-1"}])

    result = ExcelExtractor().extract(asset, date(2026, 12, 15))

    assert any(error.code == "MISSING_COLUMN" for error in result.errors)


def test_calculates_ratio_and_average() -> None:
    records = [
        {"entry_count": 8, "total_count": 10, "traffic": 100},
        {"entry_count": 6, "total_count": 10, "traffic": 200},
    ]

    metrics = MetricCalculator.calculate(records)

    assert metrics.ratios["entry_rate"] == pytest.approx(0.7)
    assert metrics.averages["traffic"] == pytest.approx(150)


def test_report_date_mismatch_is_rejected(tmp_path) -> None:
    asset = write_workbook(
        tmp_path,
        [{"日期": "2026-12-14", "账号": "account-1", "团队": "team-1", "流量": 100}],
    )

    result = ExcelExtractor().extract(asset, date(2026, 12, 15))

    assert any(error.code == "REPORT_DATE_MISMATCH" for error in result.errors)
