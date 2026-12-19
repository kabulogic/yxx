from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import pandas as pd

from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.contracts import ExcelExtractionResult, ExtractionIssue, MetricSet
from feishu_ops.storage.object_store import StoredAsset


class ExcelExtractor:
    aliases: ClassVar[dict[str, tuple[str, ...]]] = {
        "report_date": ("日期", "直播开始时间", "date", "report_date"),
        "account_id": ("账号", "账号ID", "account_id", "account"),
        "anchor_id": ("主播ID", "主播 id", "anchor_id"),
        "anchor_name": ("主播昵称", "昵称", "姓名", "艺名", "anchor_name"),
        "operator_name": ("运营经纪人", "运营", "operator_name"),
        "operator_id": ("运营经纪人ID", "运营ID", "operator_id"),
        "team_name": ("团名", "团队名称", "团队", "team_name"),
        "team_id": ("团队", "团队ID", "team_id", "team"),
        "entry_count": ("入库数", "entry_count", "entries"),
        "total_count": ("总数", "total_count", "total"),
        "traffic": ("流量", "曝光人数", "人气峰值", "traffic", "room_traffic"),
        "room_entries": ("进房人数", "进直播间人数", "entry_users"),
        "entry_rate": ("进房率", "进直播间转化率", "entry_rate"),
        "gift_users": ("送礼人数", "打赏人数", "gift_users"),
        "gift_count": ("打赏次数", "送礼次数", "gift_count"),
        "comments": ("评论人数", "评论次数", "comments"),
        "new_followers": ("新增粉丝", "涨粉", "new_followers"),
        "sound_waves": ("音浪", "团播音浪", "音浪(火力)", "总音浪", "音浪收入", "sound_waves"),
        "duration_hours": ("有效开播时长(小时)", "开播时长（h）", "团播开播时长", "duration_hours"),
        "duration_seconds": ("直播时长", "duration_seconds"),
        "acu": ("ACU", "平均在线人数", "acu"),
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

        frame = self._read_frame(path, file_type)
        frame.columns = [str(column).strip() for column in frame.columns]
        mapping = self._resolve_columns(frame.columns)
        required: set[str] = set()
        if file_type not in {
            FileType.ANCHOR_LIST,
            FileType.ANCHOR_OVERVIEW,
            FileType.MONTHLY_REVENUE,
        }:
            required.add("report_date")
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
        seen_keys: set[tuple[date | None, str | None]] = set()
        for row_number, (_, row) in enumerate(frame.iterrows(), start=2):
            record = self._to_record(row, mapping)
            actual_date_value = record.get("report_date")
            actual_date = actual_date_value if isinstance(actual_date_value, date) else report_date
            record["report_date"] = actual_date
            strict_date_check = file_type in {
                FileType.TEAM_DETAIL,
                FileType.ACCOUNT_DAILY,
                FileType.TEAM_LIST,
                FileType.VIOLATION_DETAIL,
            }
            if strict_date_check and actual_date_value is not None and actual_date != report_date:
                errors.append(
                    ExtractionIssue("REPORT_DATE_MISMATCH", f"expected {report_date}, got {actual_date}", row_number)
                )
            account_id_value = record.get("account_id")
            account_id = account_id_value if isinstance(account_id_value, str) else None
            duplicate_key = (actual_date, account_id)
            if duplicate_key in seen_keys:
                warnings.append(ExtractionIssue("DUPLICATE_DATE", "duplicate date and account", row_number))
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

    @staticmethod
    def _read_frame(path: Path, file_type: FileType) -> pd.DataFrame:
        if path.suffix.lower() == ".csv":
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    return pd.read_csv(path, encoding=encoding)
                except UnicodeDecodeError:
                    continue
            return pd.read_csv(path)
        if file_type is FileType.MONTHLY_REVENUE:
            frame = pd.read_excel(path, sheet_name="团播业绩", header=1)
            if "团名" in frame.columns:
                frame["团名"] = frame["团名"].ffill()
            return frame
        return pd.read_excel(path)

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
            elif field_name in {
                "entry_count", "total_count", "traffic", "room_entries", "entry_rate",
                "gift_users", "gift_count", "comments", "new_followers", "sound_waves",
                "duration_hours", "duration_seconds", "acu", "contribution",
            }:
                text = str(value).strip().replace(",", "")
                if text.endswith("%"):
                    record[field_name] = float(text[:-1]) / 100
                else:
                    record[field_name] = float(text)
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
