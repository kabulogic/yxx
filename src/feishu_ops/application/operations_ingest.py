from __future__ import annotations

import csv
import hashlib
import re
from datetime import UTC, date, datetime
from io import BytesIO, StringIO
from typing import Any
from uuid import uuid4
from zipfile import BadZipFile

from openpyxl import load_workbook  # type: ignore[import-untyped]
from openpyxl.utils.exceptions import InvalidFileException  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from feishu_ops.extractors.attachment_input import csv_text
from feishu_ops.extractors.pi_canonical import AttachmentRecognition
from feishu_ops.persistence.models import (
    AnchorModel,
    AnchorPerformanceDailyModel,
    DailySessionListModel,
    FanFirstGiftLogModel,
    FanIdentityMapModel,
    FanIngestStagingModel,
    FanLikeRewardLogModel,
    PerformanceDailySummaryModel,
    PiTeamModel,
    SessionTrafficDetailModel,
)

SESSION_HEADERS = {
    "直播间标题": "room_title",
    "直播标题": "room_title",
    "直播开始时间": "start_time",
    "开播时间": "start_time",
    "直播结束时间": "end_time",
    "结束时间": "end_time",
    "直播时长": "duration_sec",
    "直播时长(秒)": "duration_sec",
    "曝光人数": "exposure_users",
    "曝光次数": "exposure_count",
    "进直播间人数": "enter_users",
    "进房人数": "enter_users",
    "进房用户数": "enter_users",
    "进直播间次数": "enter_count",
    "进房次数": "enter_count",
    "打赏人数": "gift_users",
    "打赏次数": "gift_count",
    "人均观看时长": "avg_watch_sec",
    "pk次数": "pk_count",
    "新增粉丝": "new_fans",
    "音浪(火力)": "wave",
    "音浪（火力）": "wave",
    "音浪": "wave",
    "直播间封面点击率": "cover_click_rate",
    "开播端": "client_type",
    "acu": "acu",
    "评论人数": "comment_users",
    "点赞次数": "like_count",
}


def _normalize_header(value: object) -> str:
    text = str(value or "").strip().replace("（", "(").replace("）", ")")
    return re.sub(r"\s+", "", text).casefold()


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("，", "")
    if text in {"", "-", "--", "/", "None", "null"}:
        return None
    percent = text.endswith("%")
    text = text.rstrip("%").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(万|亿)?", text)
    if not match:
        return None
    number = float(match[1]) * {None: 1, "万": 10_000, "亿": 100_000_000}[match[2]]
    return number / 100 if percent else number


def _int(value: object) -> int:
    number = _number(value)
    return round(number) if number is not None else 0


def _optional_int(value: object) -> int | None:
    number = _number(value)
    return round(number) if number is not None else None


def _optional_float(value: object) -> float | None:
    return _number(value)


def _rate(value: object) -> float | None:
    number = _number(value)
    if number is None:
        return None
    if number > 1:
        return number / 100
    return number


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if value is None:
        return None
    raw = str(value).strip()
    if not raw or raw in {"-", "--", "/"}:
        return None
    raw = raw.replace("年", "-").replace("月", "-").replace("日", " ").replace("/", "-")
    raw = re.sub(r"\s+", " ", raw).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d %H:%M",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None)


def _normalize_name(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "").strip().replace("（", "(").replace("）", ")")).casefold()


def _now_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _upsert(session: Session, model: Any, filters: dict[str, Any], values: dict[str, Any]) -> Any:
    statement = select(model)
    for key, value in filters.items():
        statement = statement.where(getattr(model, key) == value)
    row = session.scalars(statement).first()
    if row is None:
        row = model(**{**filters, **values})
        session.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    return row


# ---------------------------------------------------------------- session CSV
def parse_session_csv(content: bytes) -> list[dict[str, Any]]:
    rows = list(csv.reader(StringIO(csv_text(content), newline="")))
    header_index = None
    headers: list[str] = []
    for index, row in enumerate(rows[:10]):
        normalized = [_normalize_header(cell) for cell in row]
        if any(cell in {_normalize_header(key) for key in SESSION_HEADERS} for cell in normalized):
            header_index = index
            headers = normalized
            break
    if header_index is None:
        return []
    mapping: dict[str, int] = {}
    for index, header in enumerate(headers):
        for label, field in SESSION_HEADERS.items():
            if header == _normalize_header(label):
                mapping[field] = index
                break
    if "start_time" not in mapping:
        return []
    result: list[dict[str, Any]] = []
    for row in rows[header_index + 1:]:
        if not any(str(cell).strip() for cell in row):
            continue
        start_time = _parse_datetime(row[mapping["start_time"]] if mapping["start_time"] < len(row) else None)
        if start_time is None:
            continue
        end_time = _parse_datetime(row[mapping["end_time"]] if "end_time" in mapping and mapping["end_time"] < len(row) else None)
        duration_sec = _int(row[mapping["duration_sec"]]) if "duration_sec" in mapping and mapping["duration_sec"] < len(row) else 0
        if duration_sec <= 0 and end_time is not None:
            duration_sec = max(0, int((end_time - start_time).total_seconds()))

        def cell(field: str, row: list[str] = row) -> object:
            if field not in mapping or mapping[field] >= len(row):
                return None
            return row[mapping[field]]

        cover = _rate(cell("cover_click_rate"))
        result.append({
            "biz_date": start_time.date(),
            "room_title": (str(cell("room_title") or "").strip() or None),
            "start_time": start_time,
            "end_time": end_time,
            "duration_sec": duration_sec,
            "exposure_users": _int(cell("exposure_users")),
            "exposure_count": _int(cell("exposure_count")),
            "enter_users": _int(cell("enter_users")),
            "enter_count": _int(cell("enter_count")),
            "gift_users": _int(cell("gift_users")),
            "gift_count": _int(cell("gift_count")),
            "avg_watch_sec": _optional_float(cell("avg_watch_sec")),
            "pk_count": _int(cell("pk_count")),
            "new_fans": _int(cell("new_fans")),
            "wave": _int(cell("wave")),
            "cover_click_rate": cover if cover is not None else 0,
            "client_type": (str(cell("client_type") or "").strip() or None),
            "acu": _optional_int(cell("acu")),
            "comment_users": _int(cell("comment_users")),
            "like_count": _int(cell("like_count")),
        })
    return result


def ingest_session_csv(
    session: Session, team: PiTeamModel, artifact_id: str, content: bytes,
) -> int:
    rows = parse_session_csv(content)
    for item in rows:
        _upsert(
            session,
            DailySessionListModel,
            {
                "tenant_key": team.tenant_key,
                "team_id": team.team_id,
                "start_time": item["start_time"],
            },
            {**item, "source_artifact_id": artifact_id},
        )
    session.flush()
    return len(rows)


# ---------------------------------------------------------------- anchor XLSX
def _team_anchor_lookup(session: Session, tenant_key: str) -> dict[str, str | None]:
    anchors = session.scalars(
        select(AnchorModel).where(AnchorModel.tenant_key == tenant_key)
    ).all()
    lookup: dict[str, list[str]] = {}
    for anchor in anchors:
        names = [anchor.stage_name, anchor.real_name or "", *(anchor.aliases or [])]
        if anchor.real_name and anchor.stage_name:
            names.extend([
                f"{anchor.real_name}（{anchor.stage_name}）",
                f"{anchor.real_name}({anchor.stage_name})",
                f"{anchor.stage_name}（{anchor.real_name}）",
                f"{anchor.stage_name}({anchor.real_name})",
            ])
        for name in names:
            key = _normalize_name(name)
            if not key:
                continue
            lookup.setdefault(key, []).append(anchor.anchor_id)
    return {
        key: ids[0] if len(set(ids)) == 1 else None
        for key, ids in lookup.items()
    }


def parse_anchor_performance_xlsx(content: bytes) -> list[dict[str, Any]]:
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    records: list[dict[str, Any]] = []
    try:
        for sheet in workbook.worksheets:
            rows = [list(row) for row in sheet.iter_rows(max_col=60, values_only=True)]
            header_index = None
            header: list[Any] = []
            for index, row in enumerate(rows[:10]):
                normalized = [_normalize_header(cell) for cell in row]
                if any(cell in {"日期", "直播日期", "统计日期"} for cell in normalized):
                    header_index = index
                    header = row
                    break
            if header_index is None:
                continue
            header_norm = [_normalize_header(cell) for cell in header]
            date_col = next(
                (i for i, cell in enumerate(header_norm) if cell in {"日期", "直播日期", "统计日期"}),
                None,
            )
            if date_col is None:
                continue
            hours_col = next(
                (i for i, cell in enumerate(header_norm) if "开播时长" in cell or cell == "时长"),
                None,
            )
            total_col = next(
                (i for i, cell in enumerate(header_norm) if "业绩" in cell or cell == "音浪"),
                None,
            )
            remark_col = next((i for i, cell in enumerate(header_norm) if cell == "备注"), None)
            names_row = rows[header_index + 1] if header_index + 1 < len(rows) else []
            date_cell = names_row[date_col] if date_col < len(names_row) else None
            has_names_row = any(
                str(cell).strip() for i, cell in enumerate(names_row) if i != date_col
            ) and (date_cell is None or not str(date_cell).strip())
            names = names_row if has_names_row else []
            anchor_cols: list[tuple[int, str]] = []
            main_col = None
            for i, cell in enumerate(names):
                name = str(cell).strip() if cell is not None else ""
                if not name:
                    continue
                if _normalize_header(name) in {"主号", "主账号", "总号"}:
                    main_col = i
                    continue
                if i in {date_col, hours_col, total_col, remark_col}:
                    continue
                anchor_cols.append((i, name))
            data_start = header_index + (2 if has_names_row else 1)
            for row in rows[data_start:]:
                if date_col >= len(row):
                    continue
                day = _parse_datetime(row[date_col])
                if day is None:
                    continue
                remark = (
                    str(row[remark_col]).strip()
                    if remark_col is not None and remark_col < len(row) and row[remark_col] is not None
                    else ""
                )
                anchor_values: list[tuple[str, int]] = []
                for col, name in anchor_cols:
                    value = _number(row[col]) if col < len(row) else None
                    if value is not None:
                        anchor_values.append((name, round(value)))
                main_value = (
                    _number(row[main_col]) if main_col is not None and main_col < len(row) else None
                )
                total_value = (
                    _number(row[total_col]) if total_col is not None and total_col < len(row) else None
                )
                hours = _number(row[hours_col]) if hours_col is not None and hours_col < len(row) else None
                if not anchor_values and main_value is None and total_value is None and not remark:
                    continue
                if total_value is None:
                    total_value = sum(value for _, value in anchor_values) + (main_value or 0)
                has_positive = (
                    any(value != 0 for _, value in anchor_values)
                    or bool(main_value) or bool(total_value)
                )
                if not has_positive and not remark:
                    # Trailing empty/zero rows (e.g. future dates pre-filled with 0)
                    # must not move the business date past the last real day.
                    continue
                records.append({
                    "biz_date": day.date(),
                    "anchors": anchor_values,
                    "main_account_wave": round(main_value) if main_value is not None else None,
                    "total_wave": round(total_value),
                    "live_hours": hours,
                    "remark_raw": remark or None,
                })
            if records:
                break
    finally:
        workbook.close()
    return records


def ingest_anchor_performance(
    session: Session, team: PiTeamModel, artifact_id: str, content: bytes,
) -> int:
    try:
        records = parse_anchor_performance_xlsx(content)
    except (BadZipFile, InvalidFileException, OSError, ValueError):
        return 0
    lookup = _team_anchor_lookup(session, team.tenant_key)
    count = 0
    for record in records:
        for raw_name, wave in record["anchors"]:
            anchor_id = lookup.get(_normalize_name(raw_name))
            _upsert(
                session,
                AnchorPerformanceDailyModel,
                {
                    "tenant_key": team.tenant_key,
                    "team_id": team.team_id,
                    "biz_date": record["biz_date"],
                    "anchor_raw_name": raw_name,
                },
                {
                    "anchor_id": anchor_id,
                    "is_main_account": False,
                    "live_hours": None,
                    "wave": wave,
                    "remark": record["remark_raw"],
                    "source_artifact_id": artifact_id,
                },
            )
            count += 1
        _upsert(
            session,
            PerformanceDailySummaryModel,
            {
                "tenant_key": team.tenant_key,
                "team_id": team.team_id,
                "biz_date": record["biz_date"],
            },
            {
                "live_hours": record["live_hours"],
                "total_wave": record["total_wave"],
                "main_account_wave": record["main_account_wave"],
                "remark_raw": record["remark_raw"],
                "source_artifact_id": artifact_id,
            },
        )
    session.flush()
    return count


def ingest_performance_canonical(
    session: Session, team: PiTeamModel, artifact_id: str,
    rows: list[dict[str, Any]] | None,
) -> int:
    """Upsert daily performance totals from canonical mapped rows (CSV path)."""
    count = 0
    for row in rows or []:
        try:
            biz_date = date.fromisoformat(str(row.get("report_date")))
        except (TypeError, ValueError):
            continue
        wave = round(float(row.get("sound_waves") or 0))
        _upsert(
            session,
            PerformanceDailySummaryModel,
            {"tenant_key": team.tenant_key, "team_id": team.team_id, "biz_date": biz_date},
            {"total_wave": wave, "source_artifact_id": artifact_id},
        )
        count += 1
    session.flush()
    return count


# ---------------------------------------------------------------- screenshots
def ingest_traffic_detail(
    session: Session, team: PiTeamModel, artifact_id: str, artifact_session_key: str | None,
    recognition: AttachmentRecognition,
) -> int:
    start_time = recognition.session_time()
    if start_time is None:
        return 0
    session_id = artifact_session_key or _now_hash(start_time.isoformat(timespec="minutes"))
    end_time = _parse_datetime(recognition.end_time)
    duration_sec = recognition.duration_sec or (
        max(0, int((end_time - start_time).total_seconds())) if end_time else 0
    )
    enter_users = recognition.enter_users if recognition.enter_users is not None else (recognition.traffic or 0)
    exposure_users = recognition.exposure_users or 0
    gift_users = recognition.gift_users or 0
    gift_rate = recognition.gift_rate
    if gift_rate is None and enter_users:
        gift_rate = gift_users / enter_users
    enter_rate = recognition.enter_rate
    if enter_rate is None and exposure_users:
        enter_rate = enter_users / exposure_users
    values = {
        "session_date": start_time.date(),
        "session_pass_status": recognition.session_pass_status,
        "agent_name": recognition.agent_name,
        "start_time": start_time,
        "end_time": end_time,
        "duration_text": recognition.duration_text,
        "duration_sec": duration_sec,
        "wave_income": int(recognition.wave_income or 0),
        "gift_users": gift_users,
        "gift_rate": gift_rate,
        "member_income": recognition.member_income or 0,
        "star_guard_income": recognition.star_guard_income or 0,
        "exposure_users": exposure_users,
        "enter_users": enter_users,
        "enter_rate": enter_rate,
        "avg_online_users": recognition.avg_online_users,
        "peak_online_users": recognition.peak_online_users,
        "avg_watch_minutes": recognition.avg_watch_minutes,
        "comment_users": recognition.comment_users or 0,
        "like_count": int(recognition.like_count or 0),
        "new_fans": recognition.new_fans or 0,
        "share_count": recognition.share_count or 0,
        "join_fan_club_users": recognition.join_fan_club_users or 0,
        "compare_last_7_sessions": recognition.compare_last_7_sessions or {},
        "source_artifact_id": artifact_id,
    }
    _upsert(
        session,
        SessionTrafficDetailModel,
        {
            "tenant_key": team.tenant_key,
            "team_id": team.team_id,
            "session_id": session_id,
        },
        values,
    )
    session.flush()
    return 1


def _normalize_gender(value: str | None) -> str:
    text = (value or "").strip().casefold()
    if text in {"male", "男", "♂"}:
        return "male"
    if text in {"female", "女", "♀"}:
        return "female"
    return "unknown"


def _fan_payload(fan: Any, index: int, default_rank: int | None = None) -> dict[str, Any]:
    nickname = (fan.nickname or "").strip() or (fan.fan_id or "").strip() or f"用户{index}"
    contribution = fan.contribution_value
    if contribution is None:
        contribution = fan.contribution_score if fan.contribution_score is not None else fan.gift_amount
    fan_id = (fan.fan_id or "").strip() or None
    age = int(fan.age) if fan.age is not None else None
    return {
        "rank_no": fan.rank_no or default_rank or index,
        "raw_page_no": fan.raw_page_no,
        "user_id": fan_id,
        "fan_id": fan_id,
        "nickname": nickname[:256],
        "is_nickname_truncated": fan.is_nickname_truncated if fan.is_nickname_truncated is not None else nickname.endswith("..."),
        "wealth_level": fan.wealth_level,
        "is_level_hidden": bool(fan.is_level_hidden),
        "contribution_value": round(contribution or 0),
        "watch_minutes": round(fan.watch_minutes or 0),
        "like_count": round(fan.likes or 0),
        "comment_count": fan.comment_count,
        "accompany_days_15d": fan.accompany_days_15d or 0,
        "accompany_total_15d": fan.accompany_total_15d or 0,
        "gender": _normalize_gender(fan.gender),
        "age": age,
        "region": (fan.region or "").strip() or None,
        "is_fan": bool(fan.is_fan),
        "activity_tags": list(fan.activity_tags or []),
    }


def _resolve_fan_identity(
    session: Session, tenant_key: str, payload: dict[str, Any],
) -> FanIdentityMapModel:
    platform_user_id = payload.get("user_id")
    identity = None
    if platform_user_id:
        identity = session.scalars(
            select(FanIdentityMapModel).where(
                FanIdentityMapModel.tenant_key == tenant_key,
                FanIdentityMapModel.platform_user_id == platform_user_id,
            )
        ).first()
    nickname_hash = _now_hash(payload["nickname"])
    if identity is None:
        identity = session.scalars(
            select(FanIdentityMapModel).where(
                FanIdentityMapModel.tenant_key == tenant_key,
                FanIdentityMapModel.nickname_hash == nickname_hash,
            )
        ).first()
    if identity is None:
        identity = FanIdentityMapModel(
            fan_uid=str(uuid4()),
            tenant_key=tenant_key,
            platform_user_id=platform_user_id,
            latest_nickname=payload["nickname"],
            nickname_aliases=[],
            nickname_hash=nickname_hash,
            gender=payload["gender"],
            age=payload["age"],
            region=payload["region"],
            is_fan=payload["is_fan"],
        )
        session.add(identity)
    else:
        aliases = list(identity.nickname_aliases or [])
        if identity.latest_nickname != payload["nickname"]:
            if identity.latest_nickname and identity.latest_nickname not in aliases:
                aliases.append(identity.latest_nickname)
            identity.latest_nickname = payload["nickname"]
        if payload["nickname"] not in aliases and payload["nickname"] != identity.latest_nickname:
            aliases.append(payload["nickname"])
        identity.nickname_aliases = aliases
        if platform_user_id and not identity.platform_user_id:
            identity.platform_user_id = platform_user_id
        identity.gender = payload["gender"]
        if payload["age"] is not None:
            identity.age = payload["age"]
        if payload["region"]:
            identity.region = payload["region"]
        identity.is_fan = identity.is_fan or payload["is_fan"]
        identity.last_seen_at = datetime.now(UTC).replace(tzinfo=None)
    return identity


def ingest_fan_screenshot(
    session: Session, team: PiTeamModel, artifact_id: str,
    artifact_session_key: str | None, artifact_session_date: date | None,
    artifact_type: str, recognition: AttachmentRecognition,
) -> int:
    if not artifact_session_key or artifact_session_date is None:
        return 0
    source_tab = "first_gift" if artifact_type == "first_gift_fans_image" else "like_reward"
    count = 0
    for index, fan in enumerate(recognition.fans, start=1):
        payload = _fan_payload(fan, index)
        identity = _resolve_fan_identity(session, team.tenant_key, payload)
        session.flush()
        common = {
            "session_id": artifact_session_key,
            "session_date": artifact_session_date,
            "artifact_id": artifact_id,
            "source_tab": source_tab,
            "fan_uid": identity.fan_uid,
            "user_id": payload["user_id"],
            "is_nickname_truncated": payload["is_nickname_truncated"],
            "wealth_level": payload["wealth_level"],
            "is_level_hidden": payload["is_level_hidden"],
            "contribution_value": payload["contribution_value"],
            "watch_minutes": payload["watch_minutes"],
            "like_count": payload["like_count"],
            "comment_count": payload["comment_count"],
            "accompany_days_15d": payload["accompany_days_15d"],
            "accompany_total_15d": payload["accompany_total_15d"],
            "gender": payload["gender"],
            "age": payload["age"],
            "region": payload["region"],
            "is_fan": payload["is_fan"],
            "activity_tags": payload["activity_tags"],
        }
        _upsert(
            session,
            FanIngestStagingModel,
            {
                "tenant_key": team.tenant_key,
                "team_id": team.team_id,
                "session_id": artifact_session_key,
                "source_tab": source_tab,
                "rank_no": payload["rank_no"],
                "nickname": payload["nickname"],
            },
            {
                **{key: value for key, value in common.items() if key != "fan_uid"},
                "raw_page_no": payload["raw_page_no"],
                "ocr_confidence": None,
                "status": "confirmed",
            },
        )
        model = FanFirstGiftLogModel if source_tab == "first_gift" else FanLikeRewardLogModel
        _upsert(
            session,
            model,
            {
                "tenant_key": team.tenant_key,
                "team_id": team.team_id,
                "session_id": artifact_session_key,
                "rank_no": payload["rank_no"],
                "nickname": payload["nickname"],
            },
            {**common, "nickname": payload["nickname"]},
        )
        count += 1
    session.flush()
    return count


def ingest_artifact_data(
    session: Session,
    team: PiTeamModel,
    artifact_id: str,
    artifact_type: str,
    artifact_session_key: str | None,
    artifact_session_date: date | None,
    recognition: AttachmentRecognition | None,
    content: bytes | None,
    canonical_rows: list[dict[str, Any]] | None = None,
) -> None:
    if content and artifact_type == "session_list_csv":
        ingest_session_csv(session, team, artifact_id, content)
        return
    if content and artifact_type in {"performance_xlsx", "performance_csv"}:
        count = ingest_anchor_performance(session, team, artifact_id, content)
        if artifact_type == "performance_csv" or count == 0:
            ingest_performance_canonical(session, team, artifact_id, canonical_rows)
        return
    if recognition is None:
        return
    if artifact_type == "traffic_detail_image":
        ingest_traffic_detail(session, team, artifact_id, artifact_session_key, recognition)
    elif artifact_type in {"first_gift_fans_image", "like_tipping_fans_image"}:
        ingest_fan_screenshot(
            session,
            team,
            artifact_id,
            artifact_session_key,
            artifact_session_date,
            artifact_type,
            recognition,
        )
