from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from feishu_ops.persistence.models import (
    AnchorModel,
    AnchorPerformanceDailyModel,
    DailySessionListModel,
    FanFirstGiftLogModel,
    FanIdentityMapModel,
    FanLikeRewardLogModel,
    PiTeamModel,
    ReviewDecisionModel,
    SessionTrafficDetailModel,
    SupportCycleModel,
    TeamAnchorModel,
)

SUPPORT_BASE_AMOUNT = 7000.0
WAVE_DEDUCTION_RATE = 0.20
TIER_BASIC_MAX = 1500.0
TIER_STANDARD_MAX = 2500.0
TIER_EXCESS_MAX = 4000.0
PASS_RATE_THRESHOLD = 0.05
VALID_DURATION_MIN = 2700
VALID_DURATION_MAX = 4500
LONG_SESSION_MIN = 7200
TRAFFIC_TIER_COLD_MAX = 4000
TRAFFIC_TIER_PRIMARY_MAX = 10000
TRAFFIC_TIER_INTERMEDIATE_MAX = 50000
POTENTIAL_FIRST_GIFT_MIN = 1000
WHALE_SESSION_THRESHOLD = 10000
SUPPORT_WINDOWS = (45, 60)
TIER_RANK = {"basic": 1, "standard": 2, "excess": 3, "special": 4}
TIER_LABELS = {
    "basic": "基础保底档",
    "standard": "达标档",
    "excess": "超额审批档",
    "special": "特批档",
}
TRAFFIC_POOL_LABELS = {
    "cold_start": "冷启动阶段",
    "primary": "初级流量池",
    "intermediate": "中级流量池",
    "advanced": "高级流量池",
}
TRAFFIC_FOCUS = {
    "cold_start": "重点做内容调整和停留优化（前 30 秒留人、节奏紧凑、开场钩子）",
    "primary": "优化停留的同时，同步优化评论与送礼数据（拉互动密度与首礼破冰）",
    "intermediate": "重点关注评论率和送礼率是否达到 5% 及格线，稳住转化效率",
    "advanced": "重点关注粉丝回访率与送礼率（承接大流量并沉淀高价值粉丝）",
}
GIFT_HOOKS = [
    "刚进来的哥哥姐姐，点个关注不迷路，今天想听什么歌或想看什么互动，扣在公屏上。",
    "喜欢今天节目的家人，点亮粉丝灯牌，团里每一份支持我们都会记住。",
    "下一轮 PK 马上开始，愿意帮我们冲一把的哥哥姐姐，现在加入粉丝团最划算。",
    "今天有一首点歌福利，送个小礼物点亮歌单，主播马上安排。",
    "还没送礼的新朋友，先来一毛钱的小灯牌试试水，一起把场子热起来。",
]
COMMENT_HOOKS = [
    "公屏扣 1 让主播看看今天有多少家人陪我们，人气越高节目越多。",
    "你是从哪个城市刷到我们的？把城市名打在公屏上，看看今天哪个城市的家人最多。",
    "二选一投票：下一首想听慢歌还是快歌？扣 1 慢歌，扣 2 快歌。",
    "刚进来的家人打个“来了”，主播给大家点个名。",
    "今天想加什么互动？把想看的节目扣在公屏上，主播现场翻牌。",
]


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)


def traffic_tier(hourly_exposure: float | None) -> str:
    if hourly_exposure is None:
        return "cold_start"
    if hourly_exposure <= TRAFFIC_TIER_COLD_MAX:
        return "cold_start"
    if hourly_exposure <= TRAFFIC_TIER_PRIMARY_MAX:
        return "primary"
    if hourly_exposure <= TRAFFIC_TIER_INTERMEDIATE_MAX:
        return "intermediate"
    return "advanced"


def _trend(values: list[float | None]) -> str:
    if len(values) < 2 or any(value is None for value in values):
        return "insufficient_data"
    numbers = [float(value) for value in values if value is not None]
    if all(numbers[index] > numbers[index - 1] for index in range(1, len(numbers))):
        return "up"
    if all(numbers[index] < numbers[index - 1] for index in range(1, len(numbers))):
        return "down"
    return "stable"


def _rates(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    exposure = sum(_num(row.get("exposure_users")) for row in rows)
    enter = sum(_num(row.get("enter_users")) for row in rows)
    gift = sum(_num(row.get("gift_users")) for row in rows)
    comment = sum(_num(row.get("comment_users")) for row in rows)
    return {
        "enter_rate": enter / exposure if exposure else None,
        "gift_rate": gift / enter if enter else None,
        "comment_rate": comment / enter if enter else None,
    }


def compute_session_traffic_funnel(
    session: Session, team: PiTeamModel, biz_date: date,
) -> dict[str, Any]:
    def rows_for(day: date) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(DailySessionListModel).where(
                DailySessionListModel.tenant_key == team.tenant_key,
                DailySessionListModel.team_id == team.team_id,
                DailySessionListModel.biz_date == day,
            )
        ).all()
        return [
            {
                "duration_sec": row.duration_sec,
                "exposure_users": row.exposure_users,
                "enter_users": row.enter_users,
                "gift_users": row.gift_users,
                "comment_users": row.comment_users,
                "wave": row.wave,
                "room_title": row.room_title,
                "start_time": row.start_time,
            }
            for row in rows
        ]

    day_rows = rows_for(biz_date)
    all_days = [biz_date - timedelta(days=offset) for offset in (3, 2, 1, 0)]
    history_days = [day for day in all_days if rows_for(day)]
    rates_by_day = {day: _rates(rows_for(day)) for day in all_days if rows_for(day)}
    current_rates = _rates(day_rows)
    metrics: dict[str, Any] = {}
    for key in ("enter_rate", "gift_rate", "comment_rate"):
        values = [rates_by_day.get(day, {}).get(key) for day in all_days if day in rates_by_day]
        if len(values) < 4:
            trend = "insufficient_data"
        else:
            trend = _trend(values)
        metrics[key] = {
            "value": current_rates.get(key),
            "trend": trend,
            "pass": (
                current_rates.get(key) >= PASS_RATE_THRESHOLD
                if key in {"gift_rate", "comment_rate"} and current_rates.get(key) is not None
                else None
            ),
        }
    valid = [
        row for row in day_rows
        if VALID_DURATION_MIN <= int(row["duration_sec"]) <= VALID_DURATION_MAX
    ]
    excluded = len(day_rows) - len(valid)
    total_duration = sum(int(row["duration_sec"]) for row in valid)
    total_exposure = sum(_num(row["exposure_users"]) for row in valid)
    hourly_exposure = total_exposure / (total_duration / 3600) if total_duration else None
    tier = traffic_tier(hourly_exposure)
    suggestions: list[str] = []
    if tier == "cold_start":
        suggestions.append("前 30 秒强化开场钩子与画面信息，提升停留和进房承接。")
    elif tier == "primary":
        suggestions.append("稳住停留的同时增加投票/扣字等低门槛互动，拉动评论和首礼。")
    elif tier == "intermediate":
        suggestions.append("把评论率和送礼率盯到 5% 以上，复盘高转化时段的话术与节奏。")
    else:
        suggestions.append("承接大流量时优先做好粉丝回访和高价值用户维护。")
    if metrics["enter_rate"]["trend"] == "down":
        suggestions.append("进房率连续下滑，明天优先复盘封面、标题和开场承接。")
    if metrics["gift_rate"]["value"] is not None and not metrics["gift_rate"]["pass"]:
        suggestions.append("送礼率低于 5%，安排拉付费钩子话术并设计首礼破冰环节。")
    if metrics["comment_rate"]["value"] is not None and not metrics["comment_rate"]["pass"]:
        suggestions.append("评论率低于 5%，增加二选一、扣数字、城市互动等低门槛评论话题。")
    suggestions = suggestions[:3]
    return {
        "skill": "session_traffic_funnel",
        "biz_date": biz_date.isoformat(),
        "team_id": team.team_id,
        "team_name": team.name,
        "valid_session_count": len(valid),
        "excluded_session_count": excluded,
        "history_days_available": len(history_days),
        "metrics": metrics,
        "traffic_pool": {
            "hourly_exposure": hourly_exposure,
            "tier": tier,
            "tier_label": TRAFFIC_POOL_LABELS[tier],
            "focus": TRAFFIC_FOCUS[tier],
        },
        "suggestions": suggestions,
        "hook_scripts": {
            "gift": GIFT_HOOKS
            if metrics["gift_rate"]["value"] is not None and not metrics["gift_rate"]["pass"]
            else [],
            "comment": COMMENT_HOOKS
            if metrics["comment_rate"]["value"] is not None and not metrics["comment_rate"]["pass"]
            else [],
        },
        "data_quality": "valid" if day_rows else "insufficient_data",
    }


def _fan_key(row: Any) -> str:
    if getattr(row, "fan_uid", None):
        return f"uid:{row.fan_uid}"
    return f"nick:{row.nickname}"


def _first_gift_range(
    session: Session, team: PiTeamModel, session_date: date,
) -> list[FanFirstGiftLogModel]:
    return list(session.scalars(
        select(FanFirstGiftLogModel).where(
            FanFirstGiftLogModel.tenant_key == team.tenant_key,
            FanFirstGiftLogModel.team_id == team.team_id,
            FanFirstGiftLogModel.session_date >= session_date - timedelta(days=3),
            FanFirstGiftLogModel.session_date < session_date,
        )
    ))


def compute_session_fan_retention(
    session: Session, team: PiTeamModel, session_id: str,
) -> dict[str, Any]:
    detail = session.scalars(
        select(SessionTrafficDetailModel).where(
            SessionTrafficDetailModel.tenant_key == team.tenant_key,
            SessionTrafficDetailModel.team_id == team.team_id,
            SessionTrafficDetailModel.session_id == session_id,
        )
    ).first()
    if detail is None:
        return {
            "skill": "session_fan_retention_ops",
            "session_id": session_id,
            "data_quality": "insufficient_data",
            "message": "该场次还没有流量明细数据",
        }
    session_date = detail.session_date
    current_logs = list(session.scalars(
        select(FanLikeRewardLogModel).where(
            FanLikeRewardLogModel.tenant_key == team.tenant_key,
            FanLikeRewardLogModel.team_id == team.team_id,
            FanLikeRewardLogModel.session_id == session_id,
        )
    ))
    first_gift_previous = _first_gift_range(session, team, session_date)
    current_first_gift = list(session.scalars(
        select(FanFirstGiftLogModel).where(
            FanFirstGiftLogModel.tenant_key == team.tenant_key,
            FanFirstGiftLogModel.team_id == team.team_id,
            FanFirstGiftLogModel.session_id == session_id,
        )
    ))
    previous_by_key: dict[str, FanFirstGiftLogModel] = {}
    for row in first_gift_previous:
        key = _fan_key(row)
        existing = previous_by_key.get(key)
        if existing is None or row.contribution_value > existing.contribution_value:
            previous_by_key[key] = row
    current_gift_keys = {_fan_key(row) for row in current_logs if row.contribution_value > 0}
    repeat_keys = set(previous_by_key) & current_gift_keys
    rate = len(repeat_keys) / len(previous_by_key) if previous_by_key else None

    potential: dict[str, dict[str, Any]] = {}
    for row in [*first_gift_previous, *current_first_gift]:
        if row.contribution_value > POTENTIAL_FIRST_GIFT_MIN:
            key = _fan_key(row)
            potential[key] = {
                "name": row.nickname,
                "fan_uid": row.fan_uid,
                "reason": "首礼>1000音浪",
                "previous_wave": None,
                "current_wave": row.contribution_value,
                "wealth_level": row.wealth_level,
                "level_hidden": row.is_level_hidden,
                "accompany": f"{row.accompany_days_15d}/{row.accompany_total_15d}",
                "is_fan": row.is_fan,
            }
    for row in current_logs:
        key = _fan_key(row)
        previous = previous_by_key.get(key)
        if previous is not None and row.contribution_value > previous.contribution_value:
            item = potential.setdefault(key, {
                "name": row.nickname,
                "fan_uid": row.fan_uid,
                "reason": "",
                "previous_wave": previous.contribution_value,
                "current_wave": row.contribution_value,
                "wealth_level": row.wealth_level,
                "level_hidden": row.is_level_hidden,
                "accompany": f"{row.accompany_days_15d}/{row.accompany_total_15d}",
                "is_fan": row.is_fan,
            })
            item["reason"] = "返场消费递增"
            item["previous_wave"] = previous.contribution_value
            item["current_wave"] = row.contribution_value
    potential_list = sorted(
        potential.values(), key=lambda item: int(item["current_wave"] or 0), reverse=True,
    )[:20]

    duration = int(detail.duration_sec or 0)
    diagnosis: dict[str, Any] = {
        "duration_sec": duration,
        "duration_minutes": round(duration / 60, 1),
        "range": "normal",
        "note": "未落入 45～75 分钟评级区间或 >120 分钟长场区间",
    }
    if VALID_DURATION_MIN <= duration <= VALID_DURATION_MAX:
        hourly = (
            float(detail.exposure_users) / (duration / 3600) if duration else None
        )
        tier = traffic_tier(hourly)
        diagnosis.update({
            "range": "45-75",
            "hourly_exposure": hourly,
            "tier": tier,
            "tier_label": TRAFFIC_POOL_LABELS[tier],
            "focus": TRAFFIC_FOCUS[tier],
        })
    elif duration > LONG_SESSION_MIN:
        hourly_wave = float(detail.wave_income) / (duration / 3600) if duration else None
        uv_value = (
            (float(detail.wave_income) / detail.enter_users) / (duration / 3600)
            if detail.enter_users and duration
            else None
        )
        diagnosis.update({
            "range": "long",
            "hourly_wave": hourly_wave,
            "hourly_wave_per_entrant": uv_value,
            "note": "关注长场次中后段的体力衰减与互动效率波动",
        })

    whale_map: dict[str, dict[str, Any]] = {}
    for row in current_logs:
        if row.contribution_value < WHALE_SESSION_THRESHOLD:
            continue
        key = _fan_key(row)
        whale_map[key] = {"name": row.nickname, "fan_uid": row.fan_uid, "current": row.contribution_value}
    whales: list[dict[str, Any]] = []
    for key, item in whale_map.items():
        query = select(FanLikeRewardLogModel).where(
            FanLikeRewardLogModel.tenant_key == team.tenant_key,
            FanLikeRewardLogModel.team_id == team.team_id,
            FanLikeRewardLogModel.session_date >= session_date - timedelta(days=6),
            FanLikeRewardLogModel.session_date <= session_date,
        )
        if item["fan_uid"]:
            query = query.where(FanLikeRewardLogModel.fan_uid == item["fan_uid"])
        else:
            query = query.where(FanLikeRewardLogModel.nickname == item["name"])
        history = list(session.scalars(query))
        by_day: dict[date, int] = defaultdict(int)
        for row in history:
            by_day[row.session_date] += row.contribution_value
        values = [by_day[day] for day in sorted(by_day)]
        earlier = values[:-1]
        if not earlier:
            trend = "首次大额到场"
        elif all(values[index] >= values[index - 1] for index in range(1, len(values))) or (
            values and values[-1] == max(values)
        ):
            trend = "持续上升 / 爆发"
        elif values[-1] < max(values) * 0.7:
            trend = "高位回落 / 预警"
        else:
            trend = "稳定核心"
        whales.append({
            "name": item["name"],
            "fan_uid": item["fan_uid"],
            "current_wave": item["current"],
            "trend": trend,
            "daily_waves": {day.isoformat(): value for day, value in sorted(by_day.items())},
        })
    return {
        "skill": "session_fan_retention_ops",
        "session_id": session_id,
        "session_date": session_date.isoformat(),
        "team_id": team.team_id,
        "team_name": team.name,
        "return_gift_rate": rate,
        "return_gift_status": (
            "insufficient_data" if rate is None else "high" if rate >= 0.5 else "medium" if rate >= 0.2 else "low"
        ),
        "first_gift_baseline_count": len(previous_by_key),
        "return_gift_count": len(repeat_keys),
        "potential_fans": potential_list,
        "duration_diagnosis": diagnosis,
        "whale_trends": whales,
        "traffic": {
            "exposure_users": detail.exposure_users,
            "enter_users": detail.enter_users,
            "wave_income": detail.wave_income,
            "gift_users": detail.gift_users,
        },
        "data_quality": "valid",
    }


def _support_amount(wave_total: float) -> float:
    return max(0.0, SUPPORT_BASE_AMOUNT - wave_total * WAVE_DEDUCTION_RATE)


def _support_tier(amount: float) -> str:
    if amount <= TIER_BASIC_MAX:
        return "basic"
    if amount <= TIER_STANDARD_MAX:
        return "standard"
    if amount <= TIER_EXCESS_MAX:
        return "excess"
    return "special"


def _cycle_rows(
    session: Session, team: PiTeamModel, anchor_id: str, start: date, end: date,
) -> list[AnchorPerformanceDailyModel]:
    return list(session.scalars(
        select(AnchorPerformanceDailyModel).where(
            AnchorPerformanceDailyModel.tenant_key == team.tenant_key,
            AnchorPerformanceDailyModel.team_id == team.team_id,
            AnchorPerformanceDailyModel.anchor_id == anchor_id,
            AnchorPerformanceDailyModel.biz_date >= start,
            AnchorPerformanceDailyModel.biz_date <= end,
        )
    ))


def compute_support_cycles_for_anchor(
    session: Session, team: PiTeamModel, anchor: AnchorModel, first_live: date, biz_date: date,
) -> dict[str, Any]:
    elapsed = (biz_date - first_live).days + 1
    if elapsed < 1:
        return {}
    current_cycle = (elapsed - 1) // 30 + 1
    cycles: dict[int, dict[str, Any]] = {}
    for cycle_no in range(1, current_cycle + 1):
        start = first_live + timedelta(days=30 * (cycle_no - 1))
        if start > biz_date:
            break
        end = start + timedelta(days=29)
        rows = _cycle_rows(session, team, anchor.anchor_id, start, min(end, biz_date))
        wave_total = sum(row.wave for row in rows)
        amount = round(_support_amount(wave_total), 2)
        tier = _support_tier(amount)
        status = "calculated"
        if cycle_no < current_cycle and tier in {"excess", "special"}:
            status = "pending_approval"
        existing = session.scalars(
            select(SupportCycleModel).where(
                SupportCycleModel.tenant_key == team.tenant_key,
                SupportCycleModel.team_id == team.team_id,
                SupportCycleModel.anchor_id == anchor.anchor_id,
                SupportCycleModel.cycle_no == cycle_no,
            )
        ).first()
        if existing is None:
            existing = SupportCycleModel(
                tenant_key=team.tenant_key, team_id=team.team_id, anchor_id=anchor.anchor_id,
                cycle_no=cycle_no, cycle_start=start, cycle_end=end,
            )
            session.add(existing)
        existing.wave_total = wave_total
        existing.support_amount = amount
        existing.tier = tier
        existing.status = status
        cycles[cycle_no] = {
            "anchor_id": anchor.anchor_id,
            "anchor_name": anchor.stage_name,
            "cycle_no": cycle_no,
            "cycle_start": start.isoformat(),
            "cycle_end": end.isoformat(),
            "wave_total": wave_total,
            "support_amount": amount,
            "tier": tier,
            "tier_label": TIER_LABELS[tier],
            "status": status,
        }
    return {"cycles": cycles, "elapsed_days": elapsed, "current_cycle": current_cycle}


def _record_review(
    session: Session, team: PiTeamModel, anchor: AnchorModel, window_day: int, biz_date: date,
    result: str, reason: str, metrics: dict[str, Any],
) -> dict[str, Any]:
    existing = session.scalars(
        select(ReviewDecisionModel).where(
            ReviewDecisionModel.tenant_key == team.tenant_key,
            ReviewDecisionModel.team_id == team.team_id,
            ReviewDecisionModel.anchor_id == anchor.anchor_id,
            ReviewDecisionModel.window_day == window_day,
            ReviewDecisionModel.biz_date == biz_date,
        )
    ).first()
    idempotency = f"{team.tenant_key}:{team.team_id}:{anchor.anchor_id}:{window_day}:{biz_date}"
    if existing is None:
        existing = ReviewDecisionModel(
            tenant_key=team.tenant_key, team_id=team.team_id, anchor_id=anchor.anchor_id,
            window_day=window_day, biz_date=biz_date, result=result, reason=reason,
            metrics_snapshot=metrics, idempotency_key=idempotency,
        )
        session.add(existing)
    else:
        existing.result = result
        existing.reason = reason
        existing.metrics_snapshot = metrics
    return {
        "anchor_id": anchor.anchor_id,
        "anchor_name": anchor.stage_name,
        "window_day": window_day,
        "biz_date": biz_date.isoformat(),
        "result": result,
        "reason": reason,
        "metrics": metrics,
    }


def compute_anchor_support_guard(
    session: Session, team: PiTeamModel, biz_date: date,
) -> dict[str, Any]:
    links = session.scalars(
        select(TeamAnchorModel).where(
            TeamAnchorModel.tenant_key == team.tenant_key,
            TeamAnchorModel.team_id == team.team_id,
            TeamAnchorModel.is_active.is_(True),
        )
    ).all()
    cycles: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    pending_approvals: list[dict[str, Any]] = []
    for link in links:
        anchor = session.get(AnchorModel, (team.tenant_key, link.anchor_id))
        if anchor is None or anchor.first_live_date is None:
            continue
        computed = compute_support_cycles_for_anchor(
            session, team, anchor, anchor.first_live_date, biz_date,
        )
        if not computed:
            continue
        anchor_cycles = computed["cycles"]
        for item in anchor_cycles.values():
            cycles.append(item)
            if item["status"] == "pending_approval":
                pending_approvals.append(item)
        elapsed = computed["elapsed_days"]
        if elapsed == 45:
            cycle1 = anchor_cycles.get(1)
            if cycle1 and cycle1["tier"] in {"excess", "special"}:
                recent_rows = _cycle_rows(
                    session, team, anchor.anchor_id,
                    biz_date - timedelta(days=6), biz_date,
                )
                recent_avg = sum(row.wave for row in recent_rows) / 7
                first_avg = cycle1["wave_total"] / 30
                if recent_avg <= first_avg:
                    result = "elimination_hint"
                    reason = "45天窗口近7日均值未超过首30日均值"
                else:
                    result = "pass_observation"
                    reason = "45天窗口近7日均值高于首30日均值"
                reviews.append(_record_review(
                    session, team, anchor, 45, biz_date, result, reason,
                    {
                        "recent_7d_avg": recent_avg,
                        "first_30d_avg": first_avg,
                        "cycle_1_tier": cycle1["tier"],
                    },
                ))
        if elapsed == 60:
            cycle1 = anchor_cycles.get(1)
            cycle2 = anchor_cycles.get(2)
            if cycle1 and cycle2:
                if TIER_RANK[cycle2["tier"]] > TIER_RANK[cycle1["tier"]]:
                    result = "elimination_hint"
                    reason = "第2周期扶持档位升档"
                else:
                    result = "normal"
                    reason = "第2周期持平或降档"
                reviews.append(_record_review(
                    session, team, anchor, 60, biz_date, result, reason,
                    {
                        "cycle_1_tier": cycle1["tier"],
                        "cycle_2_tier": cycle2["tier"],
                    },
                ))
    session.flush()
    return {
        "skill": "anchor_support_guard",
        "biz_date": biz_date.isoformat(),
        "tenant_key": team.tenant_key,
        "team_id": team.team_id,
        "team_name": team.name,
        "cycles": cycles,
        "reviews": reviews,
        "pending_approvals": pending_approvals,
        "missing_first_live": [
            anchor_id for anchor_id in session.scalars(
                select(TeamAnchorModel.anchor_id)
                .join(
                    AnchorModel,
                    (TeamAnchorModel.tenant_key == AnchorModel.tenant_key)
                    & (TeamAnchorModel.anchor_id == AnchorModel.anchor_id),
                )
                .where(
                    TeamAnchorModel.tenant_key == team.tenant_key,
                    TeamAnchorModel.team_id == team.team_id,
                    TeamAnchorModel.is_active.is_(True),
                    AnchorModel.first_live_date.is_(None),
                )
            ).all()
        ],
    }


def compute_anchor_support_guard_for_all_teams(
    session: Session, biz_date: date,
) -> list[dict[str, Any]]:
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.active.is_(True))
    ).all()
    return [
        compute_anchor_support_guard(session, team, biz_date)
        for team in teams
    ]


def fan_snapshot(session: Session, team: PiTeamModel, session_id: str) -> list[dict[str, Any]]:
    """Collect fan rows for query output (used by the free-query tool)."""
    logs = session.scalars(
        select(FanLikeRewardLogModel).where(
            FanLikeRewardLogModel.tenant_key == team.tenant_key,
            FanLikeRewardLogModel.team_id == team.team_id,
            FanLikeRewardLogModel.session_id == session_id,
        )
    ).all()
    first = session.scalars(
        select(FanFirstGiftLogModel).where(
            FanFirstGiftLogModel.tenant_key == team.tenant_key,
            FanFirstGiftLogModel.team_id == team.team_id,
            FanFirstGiftLogModel.session_id == session_id,
        )
    ).all()
    result: list[dict[str, Any]] = []
    for row in [*first, *logs]:
        result.append({
            "session_id": row.session_id,
            "nickname": row.nickname,
            "fan_uid": row.fan_uid,
            "source_tab": row.source_tab,
            "contribution_value": row.contribution_value,
            "watch_minutes": row.watch_minutes,
            "like_count": row.like_count,
            "is_fan": row.is_fan,
            "rank_no": row.rank_no,
        })
    return result


def identity_names(session: Session, tenant_key: str) -> dict[str, str]:
    rows = session.scalars(
        select(FanIdentityMapModel).where(FanIdentityMapModel.tenant_key == tenant_key)
    ).all()
    return {row.fan_uid: row.latest_nickname for row in rows}


def operations_results(
    session: Session, team: PiTeamModel, artifact: Any,
    disabled_skills: set[str] | None = None,
) -> list[tuple[str, dict[str, Any], str]]:
    """Return new-generation skill results for an artifact after canonical ingestion."""
    results: list[tuple[str, dict[str, Any], str]] = []
    disabled = disabled_skills or set()
    kind = artifact.artifact_type
    if (
        kind == "session_list_csv" and artifact.business_date is not None
        and "session_traffic_funnel" not in disabled
    ):
        result = compute_session_traffic_funnel(session, team, artifact.business_date)
        if result.get("data_quality") == "valid":
            results.append(("session_traffic_funnel", result, artifact.sha256))
    if (
        kind in {"traffic_detail_image", "first_gift_fans_image", "like_tipping_fans_image"}
        and artifact.session_key
        and "session_fan_retention_ops" not in disabled
    ):
        result = compute_session_fan_retention(session, team, artifact.session_key)
        if result.get("data_quality") == "valid":
            results.append((
                "session_fan_retention_ops", result,
                artifact.session_key or artifact.sha256,
            ))
    if (
        kind in {"performance_xlsx", "performance_csv"}
        and artifact.business_date is not None
        and "anchor_support_guard" not in disabled
    ):
        result = compute_anchor_support_guard(session, team, artifact.business_date)
        if result.get("cycles") or result.get("reviews"):
            results.append(("anchor_support_guard", result, artifact.sha256))
    return results
