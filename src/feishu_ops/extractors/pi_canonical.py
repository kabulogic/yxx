import csv
import math
import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from io import BytesIO, StringIO

from openpyxl import load_workbook  # type: ignore[import-untyped]
from pydantic import BaseModel, Field

from feishu_ops.extractors.attachment_input import AttachmentInput, csv_text


class ColumnMapping(BaseModel):
    table: str
    header_row: int = Field(ge=0, lt=25)
    date_column: int = Field(ge=0, lt=48)
    value_columns: list[int] = Field(min_length=1, max_length=48)
    label_column: int | None = Field(default=None, ge=0, lt=48)


class FanEvidence(BaseModel):
    nickname: str | None = Field(default=None, max_length=100)
    fan_id: str | None = Field(default=None, max_length=100)
    gift_amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    likes: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    watch_minutes: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    contribution_score: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    contribution_value: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    wealth_level: int | None = Field(default=None, ge=0)
    is_level_hidden: bool | None = None
    comment_count: int | None = Field(default=None, ge=0)
    accompany_days_15d: int | None = Field(default=None, ge=0)
    accompany_total_15d: int | None = Field(default=None, ge=0)
    gender: str | None = Field(default=None, max_length=16)
    age: int | None = Field(default=None, ge=0)
    region: str | None = Field(default=None, max_length=64)
    is_fan: bool | None = None
    activity_tags: list[str] = Field(default_factory=list)
    rank_no: int | None = Field(default=None, ge=1)
    is_nickname_truncated: bool | None = None
    raw_page_no: int | None = Field(default=None, ge=1)


class AttachmentRecognition(BaseModel):
    artifact_type: str
    business_date: date | None = None
    mapping: ColumnMapping | None = None
    session_start: str | None = None
    traffic: int | None = Field(default=None, ge=0, le=10**12)
    fans: list[FanEvidence] = Field(default_factory=list, max_length=150)
    fans_complete: bool = False
    session_pass_status: str | None = Field(default=None, max_length=16)
    agent_name: str | None = Field(default=None, max_length=128)
    end_time: str | None = None
    duration_text: str | None = Field(default=None, max_length=64)
    duration_sec: int | None = Field(default=None, ge=0)
    wave_income: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    gift_users: int | None = Field(default=None, ge=0)
    gift_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    member_income: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    star_guard_income: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    exposure_users: int | None = Field(default=None, ge=0, le=10**12)
    enter_users: int | None = Field(default=None, ge=0, le=10**12)
    enter_rate: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    avg_online_users: int | None = Field(default=None, ge=0)
    peak_online_users: int | None = Field(default=None, ge=0)
    avg_watch_minutes: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    comment_users: int | None = Field(default=None, ge=0)
    like_count: int | None = Field(default=None, ge=0, le=10**12)
    new_fans: int | None = Field(default=None, ge=0)
    share_count: int | None = Field(default=None, ge=0)
    join_fan_club_users: int | None = Field(default=None, ge=0)
    compare_last_7_sessions: dict[str, object] = Field(default_factory=dict)

    def session_time(self) -> datetime | None:
        if not self.session_start:
            return None
        try:
            result = datetime.fromisoformat(self.session_start)
        except ValueError:
            return None
        return result if result.tzinfo is None and "T" in self.session_start else None


def number(value: object) -> float | None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(万|亿)?", str(value).replace(",", "").strip())
    if not match:
        return None
    result = float(match[1]) * {None: 1, "万": 10_000, "亿": 100_000_000}[match[2]]
    return result if math.isfinite(result) and result <= 10**12 else None


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    raw = str(value).strip().replace("/", "-").replace("年", "-").replace("月", "-").replace("日", "")
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(.*)", raw)
    if not match:
        return None
    time = re.sub(r"^([T ])(\d):", r"\g<1>0\2:", match[4])
    try:
        return datetime.fromisoformat(f"{match[1]}-{int(match[2]):02}-{int(match[3]):02}{time}")
    except ValueError:
        return None


def standard_table_mapping(preview: AttachmentInput, artifact_type: str) -> ColumnMapping | None:
    """Recover the mapping when Pi recognizes a standard export but omits its column indexes."""
    sessions = artifact_type == "session_list_csv"
    date_labels = {"直播开始时间", "开播时间", "开始时间"} if sessions else {
        "日期", "统计日期", "业务日期",
    }
    metric_labels = {"进直播间人数", "进房人数", "进房用户数"} if sessions else {
        "当日音浪", "当日合计音浪", "日音浪", "业绩(音浪)", "音浪合计", "音浪", "sound_waves",
    }
    for table in preview.tables:
        for index, row in enumerate(table.rows[:10]):
            labels = [value.strip().casefold().replace("（", "(").replace("）", ")") for value in row]
            dates = [i for i, value in enumerate(labels) if value in date_labels]
            values = [i for i, value in enumerate(labels) if value in metric_labels]
            if sessions and not values:
                values = [i for i, value in enumerate(labels) if value in {"曝光人数", "直播间曝光人数"}]
            if len(dates) == len(values) == 1:
                label = next((i for i, value in enumerate(labels) if value in {
                    "直播间标题", "直播标题", "场次名称", "标题",
                }), None)
                return ColumnMapping(
                    table=table.name, header_row=index, date_column=dates[0],
                    value_columns=values, label_column=label,
                )
    return None


def read_mapped_table(
    content: bytes, preview: AttachmentInput, recognition: AttachmentRecognition,
) -> list[dict[str, object]]:
    mapping = standard_table_mapping(preview, recognition.artifact_type) or recognition.mapping
    if mapping is None:
        return []
    table = next((item for item in preview.tables if item.name == mapping.table), None)
    if table is None or mapping.header_row >= len(table.rows):
        return []
    columns = list(dict.fromkeys(mapping.value_columns))
    if any(i < 0 or i >= 48 or i == mapping.date_column for i in columns):
        return []
    sessions = recognition.artifact_type == "session_list_csv"
    if sessions and len(columns) != 1:
        return []
    header = table.rows[mapping.header_row]
    if max([mapping.date_column, *columns, mapping.label_column or 0]) >= len(header):
        return []
    metric_label = header[columns[0]]

    def parse(rows: Iterable[Sequence[object]]) -> list[dict[str, object]]:
        records: list[dict[str, object]] = []
        for row_index, row in enumerate(rows):
            if row_index <= mapping.header_row or mapping.date_column >= len(row):
                continue
            start = _timestamp(row[mapping.date_column])
            if start is None:
                if sessions and re.match(r"\d{4}[-/年]", str(row[mapping.date_column]).strip()):
                    raise ValueError("Invalid session timestamp")
                continue
            values = [number(row[index]) for index in columns if index < len(row)]
            valid = [value for value in values if value is not None]
            # Empty per-host slots are normal. A populated but invalid cell requires confirmation.
            if any(
                index < len(row) and str(row[index]).strip() not in {"", "None", "-", "--", "/"}
                and number(row[index]) is None for index in columns
            ):
                raise ValueError("Unsupported metric")
            if not valid:
                if sessions:
                    raise ValueError("Dated session has no valid metric")
                continue
            day = start.date().isoformat()
            if sessions:
                label = str(row[mapping.label_column] or "").strip()[:100] if (
                    mapping.label_column is not None and mapping.label_column < len(row)
                ) else ""
                if not re.search(r"[T ]\d{1,2}:\d{2}", str(row[mapping.date_column])):
                    raise ValueError("Session start time is missing")
                records.append({
                    "report_date": day, "start": start.isoformat(),
                    "session_id": label, "traffic": valid[0],
                    "traffic_metric": "exposure" if "曝光" in metric_label else "entrants",
                })
            else:
                records.append({"report_date": day, "sound_waves": sum(valid)})
        return records

    if mapping.table == "CSV" and recognition.artifact_type != "performance_xlsx":
        return parse(csv.reader(StringIO(csv_text(content), newline="")))
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        return parse(workbook[mapping.table].iter_rows(max_col=48, values_only=True))
    finally:
        workbook.close()
