from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from feishu_ops.extractors.pi_canonical import AttachmentRecognition
from feishu_ops.persistence.models import (
    ArtifactModel,
    DailySubmissionModel,
    PiConversationModel,
    PiTeamModel,
)
from feishu_ops.skills.pi_business import (
    analyze_performance_trend,
    analyze_return_gift_potential,
    analyze_session_traffic_trend,
)

PERFORMANCE = {"performance_csv", "performance_xlsx"}
SESSIONS = "session_list_csv"
TRAFFIC = "traffic_detail_image"
FIRST_GIFT = "first_gift_fans_image"
ENGAGEMENT = "like_tipping_fans_image"
SCREENSHOTS = {TRAFFIC, FIRST_GIFT, ENGAGEMENT}
ARTIFACT_LABELS = {
    "performance_csv": "业绩表", "performance_xlsx": "业绩表", SESSIONS: "场次列表",
    TRAFFIC: "单场流量明细", FIRST_GIFT: "首次送礼", ENGAGEMENT: "点赞打赏",
    "unknown": "待确认",
}
GROUP_LABELS = {"performance": "业绩表", "sessions": "场次列表", "screenshots": "单场截图"}


def delivery_id(*parts: object) -> str:
    return str(uuid5(NAMESPACE_URL, "feishu-pi|" + "|".join(
        f"{len(str(part))}:{part}" for part in parts
    )))


def _team_artifact_filters(team: PiTeamModel) -> tuple[ColumnElement[bool], ...]:
    return (
        ArtifactModel.tenant_key == team.tenant_key, ArtifactModel.team_id == team.team_id,
        ArtifactModel.validation_status == "valid",
    )


def canonicalize(
    artifact: ArtifactModel, recognition: AttachmentRecognition,
    records: list[dict[str, object]], state: PiConversationModel, order: str,
    *, use_conversation_session: bool = True,
) -> str | None:
    """Return an actionable error when the evidence cannot be assigned safely."""
    kind = artifact.artifact_type
    if kind in PERFORMANCE or kind == SESSIONS:
        records = list(records)
        if kind in PERFORMANCE:
            while records and not float(records[-1].get("sound_waves") or 0):
                records.pop()
            if not records:
                return "请上传含有效业绩数据的原始表格。"
        if not records:
            return "请上传含可识别业务日期和指标的原始表格。"
        days = sorted({str(record["report_date"]) for record in records})
        if kind == SESSIONS and len(days) != 1:
            return "请按同一业务日导出场次列表后重新上传。"
        artifact.business_date = date.fromisoformat(days[-1])
        artifact.canonical_data = {"rows": records, "days": days}
        return None
    if kind not in SCREENSHOTS:
        return "请重新上传支持的运营素材。"
    start = recognition.session_time()
    now = datetime.now(UTC).replace(tzinfo=None)
    if start and recognition.business_date and start.date() != recognition.business_date:
        return "截图中的业务日期和开播时间不一致，请核对后重新上传。"
    if start:
        artifact.session_key = sha256(start.isoformat(timespec="minutes").encode()).hexdigest()
        artifact.business_date = start.date()
    elif (
        use_conversation_session and kind != TRAFFIC
        and state.session_key and state.session_date and state.session_order
        and state.session_order < order and state.session_expires_at and state.session_expires_at > now
        and recognition.business_date in {None, state.session_date}
    ):
        artifact.session_key, artifact.business_date = state.session_key, state.session_date
    else:
        return "请先上传能看清开播时间的同场流量明细，再上传粉丝截图。"
    if kind == TRAFFIC:
        if recognition.traffic is None:
            return "请重新上传能看清进房人数或观看人数的流量明细。"
        artifact.canonical_data = {"traffic": recognition.traffic}
        if use_conversation_session and (not state.session_order or state.session_order < order):
            state.session_key = artifact.session_key
            state.session_date = artifact.business_date
            state.session_order = order
            state.session_expires_at = now + timedelta(hours=2)
    else:
        # Nicknames can support follow-up recommendations. Only a visible ID supports exact matching.
        fans = [
            fan.model_dump() for fan in recognition.fans
            if (fan.fan_id or fan.nickname) and (
                kind == FIRST_GIFT or any(value is not None for value in (
                    fan.likes, fan.gift_amount, fan.watch_minutes, fan.contribution_score,
                ))
            )
        ]
        if not fans:
            return "截图未读到可用的粉丝记录，请上传清晰完整的列表。"
        artifact.canonical_data = {"fans": fans, "complete": recognition.fans_complete}
    return None


def submission_snapshot(
    session: Session, team: PiTeamModel, day: date,
) -> tuple[dict[str, list[str]], list[ArtifactModel]]:
    artifacts = session.scalars(select(ArtifactModel).where(
        *_team_artifact_filters(team),
        ArtifactModel.business_date == day,
    )).all()
    overview_by_session: dict[str, set[str]] = {}
    for item in artifacts:
        if item.artifact_type in SCREENSHOTS and item.session_key:
            overview_by_session.setdefault(item.session_key, set()).add(item.artifact_type)
    best = max(overview_by_session.values(), key=lambda kinds: (len(kinds), sorted(kinds)), default=set())
    required = {
        "performance": [] if any(item.artifact_type in PERFORMANCE for item in artifacts) else ["performance_csv"],
        "sessions": [] if any(item.artifact_type == SESSIONS for item in artifacts) else [SESSIONS],
        "screenshots": sorted(SCREENSHOTS - best),
    }
    return required, list(artifacts)


def update_submission(
    session: Session, team: PiTeamModel, day: date, groups: set[str],
) -> dict[str, list[str]]:
    required, artifacts = submission_snapshot(session, team, day)
    for group in groups:
        types = {"performance": PERFORMANCE, "sessions": {SESSIONS}, "screenshots": SCREENSHOTS}[group]
        key = delivery_id("submission", team.tenant_key, team.team_id, day, group)
        row = session.scalar(select(DailySubmissionModel).where(
            DailySubmissionModel.submission_id == key,
        ))
        if row is None:
            row = DailySubmissionModel(
                submission_id=key, tenant_key=team.tenant_key, team_id=team.team_id,
                business_date=day, data_group=group,
            )
            session.add(row)
        row.missing_artifact_types = required[group]
        row.received_artifact_ids = sorted(
            item.artifact_id for item in artifacts if item.artifact_type in types
        )
        row.status = "valid" if not required[group] else "incomplete" if row.received_artifact_ids else "missing"
        row.last_checked_at = datetime.now(UTC)
    return {group: missing for group, missing in required.items() if missing}


def _latest_rows(artifacts: Sequence[ArtifactModel]) -> list[dict[str, Any]]:
    rows_by_day: dict[str, list[dict[str, Any]]] = {}
    for artifact in artifacts:  # newest first
        rows = (artifact.canonical_data or {}).get("rows", [])
        days = {row["report_date"] for row in rows} - rows_by_day.keys()
        for row in rows:
            if row["report_date"] in days:
                rows_by_day.setdefault(row["report_date"], []).append(row)
    return [row for rows in rows_by_day.values() for row in rows]


def _fans(artifacts: list[ArtifactModel], kind: str) -> list[dict[str, Any]]:
    return [
        fan for item in artifacts if item.artifact_type == kind
        for fan in (item.canonical_data or {}).get("fans", [])
    ]


def business_result(
    session: Session,
    team: PiTeamModel,
    artifact: ArtifactModel,
    *,
    celebration_threshold: float = 300_000,
) -> tuple[str, dict[str, Any], str] | None:
    day = artifact.business_date
    if day is None:
        return None
    query = select(ArtifactModel).where(*_team_artifact_filters(team)).order_by(ArtifactModel.id.desc())
    previous_days = day - timedelta(days=3)
    kind = artifact.artifact_type
    if kind in PERFORMANCE:
        candidates = session.scalars(query.where(
            ArtifactModel.artifact_type.in_(PERFORMANCE),
            ArtifactModel.business_date >= day.replace(day=1),
        )).all()
        rows = _latest_rows(candidates)
        target = team.guarantee_sound_waves
        result = analyze_performance_trend(
            rows, day, target if target and target > 0 else None,
            celebration_threshold=celebration_threshold,
        )
        return "performance-trend", result, artifact.sha256
    if kind == SESSIONS:
        history = _latest_rows(list(session.scalars(query.where(
            ArtifactModel.artifact_type == SESSIONS,
            ArtifactModel.business_date >= previous_days, ArtifactModel.business_date < day,
        ))))
        current = _distinct_sessions((artifact.canonical_data or {})["rows"])
        metric = current[0].get("traffic_metric", "entrants")
        history = _distinct_sessions([
            row for row in history if row.get("traffic_metric", "entrants") == metric
        ])
        result = analyze_session_traffic_trend(current, history)
        result["traffic_metric"] = metric
        result["history_days"] = len({row["report_date"] for row in history})
        if not result["history_days"]:
            result["trend_status"] = "insufficient_data"
        return "session-traffic-trend", result, artifact.sha256
    if kind not in {TRAFFIC, ENGAGEMENT}:
        return None
    screenshots = session.scalars(query.where(
        ArtifactModel.artifact_type.in_(SCREENSHOTS),
        ArtifactModel.business_date >= previous_days, ArtifactModel.business_date <= day,
    ))
    by_page: dict[tuple[str, date | None, str | None, str], ArtifactModel] = {}
    for item in screenshots:
        page = (item.artifact_type, item.business_date, item.session_key, item.sha256)
        by_page.setdefault(page, item)
    nearby = list(by_page.values())
    current_artifacts = [
        item for item in nearby if item.business_date == day and item.session_key == artifact.session_key
    ]
    overview = next((item for item in current_artifacts if item.artifact_type == TRAFFIC), None)
    current_fans = _fans(current_artifacts, ENGAGEMENT)
    if overview is None or not current_fans:
        return None
    historical_artifacts = [
        item for item in nearby if item.business_date is not None and item.business_date < day
    ]
    historical_fans = _fans(historical_artifacts, FIRST_GIFT)
    history_days = len({
        item.business_date for item in historical_artifacts if item.artifact_type == FIRST_GIFT
    })
    exact_fans = [
        {**fan, "fan_key": fan["fan_id"]} for fan in current_fans if fan.get("fan_id")
    ]
    exact_history = [fan["fan_id"] for fan in historical_fans if fan.get("fan_id")]
    result = analyze_return_gift_potential(exact_fans, exact_history)
    has_gift_metric = all(fan.get("gift_amount") is not None for fan in current_fans)
    full_ids = len(exact_fans) == len(current_fans) and len(exact_history) == len(historical_fans)
    coverage = all(
        any(item.artifact_type == FIRST_GIFT and item.business_date == day - timedelta(days=offset)
            and (item.canonical_data or {}).get("complete") for item in historical_artifacts)
        for offset in range(1, 4)
    ) and any(item.artifact_type == ENGAGEMENT and (item.canonical_data or {}).get("complete")
              for item in current_artifacts)
    if not (full_ids and has_gift_metric and coverage):
        result.update(return_gift_rate=None, return_gift_status="insufficient_data", match_quality="low")
    candidates = analyze_return_gift_potential([
        {**fan, "fan_key": fan.get("fan_id") or fan.get("nickname")} for fan in current_fans
    ], exact_history)["potential_fans"]
    names = {
        (fan.get("fan_id") or fan.get("nickname")): fan.get("nickname") or fan.get("fan_id")
        for fan in current_fans
    }
    result["potential_fans"] = [
        {"name": names[item["fan_key"]], "potential_level": item["potential_level"]}
        for item in candidates if item["score"] > 0
    ]
    result["history_days"] = history_days
    result["session_traffic"] = (overview.canonical_data or {})["traffic"]
    signature = delivery_id(artifact.session_key, *sorted({
        item.sha256 for item in [overview, *current_artifacts, *historical_artifacts]
        if item.artifact_type in {FIRST_GIFT, ENGAGEMENT, TRAFFIC}
    }))
    return "return-gift-potential-fans", result, signature


def _distinct_sessions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({(row["start"], row["session_id"]): row for row in rows}.values())
