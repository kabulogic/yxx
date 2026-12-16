from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.contracts import ExcelExtractionResult, ExtractionIssue, MetricSet
from feishu_ops.storage.object_store import StoredAsset


class ExcelExtractor:
    aliases: dict[str, tuple[str, ...]] = {
        "report_date": ("日期", "date", "report_date"),
        "account_id": ("账号", "账号ID", "account_id", "account"),
        "team_id": ("团队", "团队ID", "team_id", "team"),
        "entry_count": ("入库数", "entry_count", "entries"),
        "total_count": ("总数", "total_count", "total"),
        "traffic": ("流量", "traffic", "room_traffic"),
        "contribution": ("团员贡献", "贡献", "contribution"),
    }

    def infer_type(self, filename: str, sheets: list[str]) -> FileType:
        return FileType.from_filename(filename)

    def extract(self, asset: StoredAsset, report_date: date) -> ExcelExtractionResult:
        file_type = asset.file_type
        warnings: list[ExtractionIssue] = []
        errors: list[ExtractionIssue] = []
        if not asset.local_path:
            return ExcelExtractionResult(
                source_asset_id=asset.resource_key,
                file_type=file_type,
                report_date=report_date,
                records=[],
                errors=[ExtractionIssue("MISSING_LOCAL_FILE", "asset has no local path")],
            )

        path = Path(asset.local_path)
        if not path.exists():
            return ExcelExtractionResult(
                source_asset_id=asset.resource_key,
                file_type=file_type,
                report_date=report_date,
                records=[],
                errors=[ExtractionIssue("FILE_NOT_FOUND", str(path))],
            )

        frame = pd.read_excel(path)
        frame.columns = [str(column).strip() for column in frame.columns]
        mapping = self._resolve_columns(frame.columns)
        required = {"report_date"}
        if file_type is FileType.ACCOUNT_DAILY:
            required.update({"account_id", "team_id"})
        for field_name in sorted(required):
            if field_name not in mapping:
                errors.append(ExtractionIssue("MISSING_COLUMN", field_name))
        if errors:
            return ExcelExtractionResult(
                source_asset_id=asset.resource_key,
                file_type=file_type,
                report_date=report_date,
                records=[],
                warnings=warnings,
                errors=errors,
            )

        records: list[dict[str, Any]] = []
        seen_keys: set[tuple[date, str | None]] = set()
        for index, row in frame.iterrows():
            record = self._to_record(row, mapping)
            actual_date = record.get("report_date")
            if actual_date != report_date:
                errors.append(
                    ExtractionIssue("REPORT_DATE_MISMATCH", f"expected {report_date}, got {actual_date}", index + 2)
                )
            duplicate_key = (actual_date, record.get("account_id"))
            if duplicate_key in seen_keys:
                warnings.append(ExtractionIssue("DUPLICATE_DATE", "duplicate date and account", index + 2))
            seen_keys.add(duplicate_key)
            records.append(record)

        return ExcelExtractionResult(
            source_asset_id=asset.resource_key,
            file_type=file_type,
            report_date=report_date,
            records=records,
            warnings=warnings,
            errors=errors,
        )

    def _resolve_columns(self, columns: Any) -> dict[str, str]:
        normalized = {str(column).strip(): str(column) for column in columns}
        mapping: dict[str, str] = {}
        for field_name, aliases in self.aliases.items():
            for alias in aliases:
                if alias in normalized:
                    mapping[field_name] = normalized[alias]
                    break
        return mapping

    @staticmethod
    def _to_record(row: Any, mapping: dict[str, str]) -> dict[str, Any]:
        record: dict[str, Any] = {}
        for field_name, column in mapping.items():
            value = row[column]
            if field_name == "report_date":
                record[field_name] = pd.to_datetime(value).date()
            elif pd.isna(value):
                record[field_name] = None
            elif field_name in {"entry_count", "total_count", "traffic", "contribution"}:
                record[field_name] = float(value)
            else:
                record[field_name] = str(value).strip()
        return record


class MetricCalculator:
    @staticmethod
    def calculate(records: list[dict[str, Any]]) -> MetricSet:
        ratios: dict[str, float] = {}
        averages: dict[str, float] = {}
        changes: dict[str, float] = {}
        entry_total = sum(float(record.get("entry_count") or 0) for record in records)
        total_total = sum(float(record.get("total_count") or 0) for record in records)
        if total_total:
            ratios["entry_rate"] = entry_total / total_total
        for field_name in ("traffic", "contribution"):
            values = [float(record[field_name]) for record in records if record.get(field_name) is not None]
            if values:
                averages[field_name] = sum(values) / len(values)
        return MetricSet(ratios=ratios, averages=averages, changes=changes)
