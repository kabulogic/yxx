import calendar
from collections import defaultdict
from datetime import date
from typing import Any


def analyze_performance_trend(
    records: list[dict[str, Any]],
    business_date: date,
    guarantee_target: float | None = None,
    celebration_threshold: float = 300_000,
) -> dict[str, Any]:
    month_records = [
        record
        for record in records
        if (report_date := _record_date(record)) is not None
        and business_date.replace(day=1) <= report_date <= business_date
    ]
    daily_totals: dict[date, float] = defaultdict(float)
    for record in month_records:
        report_date = _record_date(record)
        if report_date is not None:
            daily_totals[report_date] += _number(record, "sound_waves", "daily_sound_waves", "revenue")

    sorted_days = sorted(daily_totals)
    daily_total = daily_totals.get(business_date, 0.0)
    cumulative = sum(daily_totals.values())
    trend_status = _trend_status([daily_totals[item] for item in sorted_days])
    if guarantee_target is None:
        guarantee_status = "target_missing"
    elif cumulative >= guarantee_target:
        guarantee_status = "achieved"
    else:
        days_in_month = calendar.monthrange(business_date.year, business_date.month)[1]
        elapsed_days = max(1, business_date.day)
        projected = cumulative / elapsed_days * days_in_month
        guarantee_status = "on_track" if projected >= guarantee_target else "at_risk"

    risks: list[str] = []
    if trend_status == "down":
        risks.append("daily_trend_declining")
    if guarantee_status == "at_risk":
        risks.append("guarantee_gap")
    if not month_records:
        risks.append("insufficient_data")
    return {
        "trend_status": trend_status,
        "guarantee_status": guarantee_status,
        "daily_sound_waves": _integer_or_float(daily_total),
        "monthly_cumulative_sound_waves": _integer_or_float(cumulative),
        "risk_points": risks,
        "celebration_required": daily_total > celebration_threshold,
        "data_quality": "valid" if month_records else "insufficient_data",
    }


def analyze_return_gift_potential(
    current_fans: list[dict[str, Any]],
    historical_first_gift_fans: list[str],
) -> dict[str, Any]:
    historical_keys = {key for key in (_fan_key(item) for item in historical_first_gift_fans) if key}
    current_by_key: dict[str, dict[str, Any]] = {}
    for fan in current_fans:
        key = _fan_key(fan)
        if not key:
            continue
        current = current_by_key.setdefault(key, {"fan_key": key})
        current["gift_amount"] = max(
            _number(current, "gift_amount", "contribution"),
            _number(fan, "gift_amount", "contribution"),
        )
        current["likes"] = max(_number(current, "likes", "like_count"), _number(fan, "likes", "like_count"))
        current["watch_minutes"] = max(
            _number(current, "watch_minutes", "watch_time"),
            _number(fan, "watch_minutes", "watch_time"),
        )
        current["contribution_score"] = max(
            _number(current, "contribution_score"), _number(fan, "contribution_score"),
        )

    current_keys = set(current_by_key)
    current_gift_keys = {
        key for key, fan in current_by_key.items() if _number(fan, "gift_amount", "contribution") > 0
    }
    repeat_keys = historical_keys & current_gift_keys
    rate = len(repeat_keys) / len(historical_keys) if historical_keys else None
    potential = []
    for key, fan in current_by_key.items():
        if key in repeat_keys:
            continue
        score = (
            _number(fan, "gift_amount", "contribution") * 10
            + _number(fan, "likes", "like_count")
            + _number(fan, "watch_minutes", "watch_time")
            + _number(fan, "contribution_score")
        )
        potential.append(
            {
                "fan_key": key,
                "potential_level": "high" if score >= 100 else "medium" if score >= 30 else "low",
                "score": _integer_or_float(score),
            }
        )
    potential.sort(key=lambda item: item["score"], reverse=True)
    return {
        "return_gift_rate": rate,
        "return_gift_status": _rate_status(rate),
        "match_quality": "high" if historical_keys and current_keys else "low",
        "potential_fans": potential[:20],
        "data_quality": "valid" if historical_keys and current_keys else "insufficient_data",
    }


def analyze_session_traffic_trend(
    current_sessions: list[dict[str, Any]],
    historical_sessions: list[dict[str, Any]],
) -> dict[str, Any]:
    current_total = sum(_number(item, "traffic", "room_traffic", "entry_count") for item in current_sessions)
    historical_by_day: dict[str, float] = defaultdict(float)
    historical_by_session: dict[str, list[float]] = defaultdict(list)
    for item in historical_sessions:
        value = _number(item, "traffic", "room_traffic", "entry_count")
        historical_by_day[str(item.get("report_date", "unknown"))] += value
        session_id = _fan_key(item, "session_id", "session")
        if session_id:
            historical_by_session[session_id].append(value)

    historical_average = sum(historical_by_day.values()) / len(historical_by_day) if historical_by_day else 0.0
    trend_status = _comparison_status(current_total, historical_average)
    focus_sessions: list[dict[str, Any]] = []
    for item in current_sessions:
        session_id = _fan_key(item, "session_id", "session")
        if not session_id:
            continue
        current_value = _number(item, "traffic", "room_traffic", "entry_count")
        historical_values = historical_by_session.get(session_id, [])
        if not historical_values:
            continue
        baseline = sum(historical_values) / len(historical_values)
        deficit = baseline - current_value
        if deficit > 0:
            focus_sessions.append(
                {
                    "session_id": session_id,
                    "risk_level": "high" if deficit >= baseline * 0.3 else "medium",
                    "current_traffic": _integer_or_float(current_value),
                    "historical_average": _integer_or_float(baseline),
                    "deficit": _integer_or_float(deficit),
                }
            )
    focus_sessions.sort(key=lambda item: item["deficit"], reverse=True)
    return {
        "trend_status": trend_status,
        "current_total_traffic": _integer_or_float(current_total),
        "historical_average_traffic": _integer_or_float(historical_average),
        "focus_sessions": focus_sessions[:20],
        "data_quality": "valid" if historical_by_day and current_sessions else "insufficient_data",
    }


def _record_date(record: dict[str, Any]) -> date | None:
    value = record.get("report_date") or record.get("date")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10].replace("/", "-"))
        except ValueError:
            return None
    return None


def _fan_key(value: Any, *fields: str) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for field in fields or ("fan_key", "fan_id", "user_id", "nickname"):
            candidate = value.get(field)
            if candidate is not None and str(candidate).strip():
                return str(candidate).strip()
    return ""


def _number(record: dict[str, Any], *fields: str) -> float:
    for field in fields:
        value = record.get(field)
        if value is None or value == "":
            continue
        try:
            return float(str(value).replace(",", "").replace("%", ""))
        except ValueError:
            continue
    return 0.0


def _trend_status(values: list[float]) -> str:
    if len(values) < 2:
        return "insufficient_data"
    first = values[0]
    last = values[-1]
    if first == 0:
        return "up" if last > 0 else "stable"
    change = (last - first) / abs(first)
    if change >= 0.05:
        return "up"
    if change <= -0.05:
        return "down"
    return "stable"


def _comparison_status(current: float, baseline: float) -> str:
    if baseline == 0:
        return "up" if current > 0 else "insufficient_data"
    change = (current - baseline) / abs(baseline)
    if change <= -0.15:
        return "down"
    if change >= 0.15:
        return "up"
    return "stable"


def _rate_status(rate: float | None) -> str:
    if rate is None:
        return "insufficient_data"
    if rate >= 0.5:
        return "high"
    if rate >= 0.2:
        return "medium"
    return "low"


def _integer_or_float(value: float) -> int | float:
    return int(value) if value.is_integer() else round(value, 4)
