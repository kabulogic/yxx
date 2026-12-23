from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from feishu_ops.admin.service import can as admin_can
from feishu_ops.admin.service import sensitive_permission_state
from feishu_ops.api.agent_runtime import PiAgentClient
from feishu_ops.application.agent_requests import AgentRequest
from feishu_ops.application.pi_business import (
    ENGAGEMENT,
    FIRST_GIFT,
    PERFORMANCE,
    SESSIONS,
    TRAFFIC,
    _distinct_sessions,
    _latest_rows,
    _team_artifact_filters,
)
from feishu_ops.application.pi_context import conversation
from feishu_ops.persistence.models import (
    AgentRunModel,
    AnchorModel,
    AnchorPerformanceDailyModel,
    ArtifactModel,
    DailySessionListModel,
    FanFirstGiftLogModel,
    FanLikeRewardLogModel,
    PerformanceDailySummaryModel,
    PiTeamModel,
    ReviewDecisionModel,
    SessionTrafficDetailModel,
    SupportCycleModel,
    TeamAnchorModel,
    UserModel,
)
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.skills.operations import (
    compute_session_fan_retention,
    compute_session_traffic_funnel,
)
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext


class BusinessQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: Literal[
        "performance", "sessions", "traffic", "first_gift", "engagement",
        "daily_sessions", "traffic_detail", "fans", "anchor_performance",
        "performance_summary", "support", "reviews", "anchors", "team_profile",
        "funnel", "fan_retention",
    ]
    start: date | None = None
    end: date | None = None
    view: Literal["daily", "detail"] = "daily"
    anchor: Literal["latest", "follow_up"] = "latest"
    sort: Literal["time", "highest"] = "time"
    team: str | None = None
    session_id: str | None = None
    anchor_name: str | None = None


DATASETS = {
    "performance": ("performance", PERFORMANCE, "业绩音浪"),
    "sessions": ("sessions", {SESSIONS}, "场次流量"),
    "traffic": ("screenshots", {TRAFFIC}, "单场流量"),
    "first_gift": ("screenshots", {FIRST_GIFT}, "首次送礼"),
    "engagement": ("screenshots", {ENGAGEMENT}, "点赞打赏"),
}
MAX_DAYS = 92
MAX_ROWS = 35


async def answer_chat(
    sessions: Callable[[], Session], pi: PiAgentClient, request: AgentRequest, timezone: str,
) -> str:
    if not request.operator_id:
        return "暂时无法确认发送人身份，请在飞书里重新发起私聊。"
    with sessions() as session:
        team = _current_team(session, request)
        if request.chat_type != "p2p" and team is None:
            return (
                "请先在群里发送「当前团队：团队名」绑定查询团队。"
                "群内仅支持查询该团队的非敏感数据，敏感或跨团查询请在私聊中提问。"
            )
        prior = _previous_query(session, request) if team else None
        accessible = _accessible_team_names(session, request)
        if request.chat_type != "p2p" and team is not None:
            accessible = [team.name] if team.name in accessible else []
        user = _resolve_user(session, request)
        context = {
            "today": datetime.now(ZoneInfo(timezone)).date().isoformat(),
            "team": team.name if team else None,
            "accessible_teams": accessible,
            "permission_signature": {
                "role": user.role if user else None,
                "sensitive": sensitive_permission_state(session, user) if user else {},
            },
            "previous_query": prior,
            "latest_upload": _latest_upload(session, request, team) if team else None,
        }
    result = await pi.run({**request.as_payload(), "chat_query_context": context})
    if "data_query" not in result:
        return str(result.get("text") or "请说明想查哪类数据和日期。")
    try:
        query = BusinessQuery.model_validate(result["data_query"])
    except ValidationError:
        return "请说明想查哪类数据和日期，例如「12 月 18 日每场进房人数」。"
    with sessions() as session:
        team = _current_team(session, request)
        return query_business_data(session, request, team, query, prior)


def _current_team(session: Session, request: AgentRequest) -> PiTeamModel | None:
    state = conversation(session, request)
    if state is None:
        return None
    if request.chat_type == "p2p" and state.team_id != request.team_id:
        return None
    team = session.get(PiTeamModel, (request.tenant_key, state.team_id))
    return team if team and team.active else None


def _previous_query(session: Session, request: AgentRequest) -> dict[str, Any] | None:
    conditions = [
        AgentRunModel.tenant_key == request.tenant_key,
        AgentRunModel.conversation_id == request.conversation_id,
        AgentRunModel.request_payload["team_id"].as_string() == request.team_id,
        AgentRunModel.result_payload["business_query"]["dataset"].as_string().is_not(None),
    ]
    if request.chat_type == "p2p":
        conditions.append(AgentRunModel.operator_id == request.operator_id)
    result = session.scalar(select(AgentRunModel.result_payload).where(
        *conditions,
    ).order_by(AgentRunModel.id.desc()).limit(1))
    return (result or {}).get("business_query")


def _latest_upload(session: Session, request: AgentRequest, team: PiTeamModel) -> dict[str, str] | None:
    if not request.operator_id:
        return None
    permissions = ToolAuthorization.from_session(session).permissions
    datasets = {
        kind: dataset for dataset, (group, kinds, _) in DATASETS.items()
        if permissions.authorize(request.tenant_key, request.operator_id, group, "read", team.team_id)
        for kind in kinds
    }
    if not datasets:
        return None
    query = select(ArtifactModel.artifact_type, ArtifactModel.business_date).where(
        *_team_artifact_filters(team),
        ArtifactModel.artifact_type.in_(datasets),
        ArtifactModel.business_date.is_not(None),
    ).order_by(ArtifactModel.id.desc()).limit(1)
    latest_run = session.scalar(select(AgentRunModel).where(
        AgentRunModel.tenant_key == request.tenant_key,
        AgentRunModel.operator_id == request.operator_id,
        AgentRunModel.conversation_id == request.conversation_id,
        AgentRunModel.request_payload["team_id"].as_string() == team.team_id,
        AgentRunModel.run_id.like("upload-%"),
        AgentRunModel.status == "completed",
    ).order_by(AgentRunModel.id.desc()).limit(1))
    item = None
    if latest_run:
        references = [
            item["artifact_id"] for item in latest_run.request_payload.get("attachments", [])
            if isinstance(item, dict) and isinstance(item.get("artifact_id"), str)
        ]
        item = session.execute(query.where(
            (ArtifactModel.source_message_id == latest_run.message_id)
            | ArtifactModel.artifact_id.in_(references),
        )).one_or_none()
    if item is None:
        item = session.execute(query.where(ArtifactModel.uploaded_by == request.operator_id)).one_or_none()
    if item is None:
        return None
    return {"dataset": datasets[item.artifact_type], "date": str(item.business_date)}


def _legacy_team_query(
    session: Session, request: AgentRequest, team: PiTeamModel, query: BusinessQuery,
    prior: dict[str, Any] | None,
) -> str:
    group, kinds, title = DATASETS[query.dataset]
    if request.chat_type != "p2p":
        return "请在与机器人的私聊中查询团队数据。"
    if not request.operator_id or (team.tenant_key, team.team_id) != (request.tenant_key, request.team_id):
        return "请先确认当前团队。"
    context = ToolContext(request.tenant_key, request.operator_id, request.run_id, team.team_id)
    try:
        ToolAuthorization.from_session(session).require(context, group, "read")
    except ToolAuthorizationError:
        return f"当前账号没有「{title}」的查询权限。"

    artifacts = select(ArtifactModel).where(
        *_team_artifact_filters(team),
        ArtifactModel.artifact_type.in_(kinds),
        ArtifactModel.business_date.is_not(None),
    )
    start, end = query.start, query.end
    if start is None and end is None and query.anchor == "follow_up" and prior:
        start, end = date.fromisoformat(prior["start"]), date.fromisoformat(prior["end"])
    if start is None and end is None:
        latest = session.scalar(artifacts.order_by(
            (ArtifactModel.uploaded_by == request.operator_id).desc(), ArtifactModel.id.desc(),
        ).limit(1))
        start = latest.business_date if latest else None
    start, end = start or end, end or start
    if start is None or end is None:
        return f"「{team.name}」还没有可查询的{title}记录。"
    if not 0 <= (end - start).days < MAX_DAYS:
        return f"请提供有效日期范围，每次最多查询 {MAX_DAYS} 天。"

    selected = artifacts.where(ArtifactModel.business_date >= start)
    if query.dataset != "performance":
        selected = selected.where(ArtifactModel.business_date <= end)
    items = session.scalars(selected.order_by(ArtifactModel.id.desc())).all()
    lines = (
        _table_lines(items, query, start, end)
        if query.dataset in {"performance", "sessions"}
        else _screenshot_lines(items, query)
    )
    window = str(start) if start == end else f"{start} 至 {end}"
    run = session.scalar(select(AgentRunModel).where(AgentRunModel.run_id == request.run_id))
    if run is not None:
        run.result_payload = {"business_query": {
            "dataset": query.dataset, "start": str(start), "end": str(end), "view": query.view,
        }}
        run.status = "completed"
        session.commit()
    if not lines:
        return f"「{team.name}」在 {window} 没有已归档的{title}记录。"
    return "\n".join([f"{team.name} · {title} · {window}", *lines])


def _table_lines(
    artifacts: Sequence[ArtifactModel], query: BusinessQuery, start: date, end: date,
) -> list[str]:
    rows = [
        row for row in _latest_rows(artifacts) if str(start) <= row["report_date"] <= str(end)
    ]
    if query.dataset == "sessions":
        rows = _distinct_sessions(rows)
        if query.view == "detail":
            if query.sort == "highest":
                rows.sort(key=lambda row: (_traffic_label(row.get("traffic_metric")), -row["traffic"], row["start"]))
            else:
                rows.sort(key=lambda row: row["start"])
            return _limited([
                f"{row['start'].replace('T', ' ')} · {_label(row['session_id'] or '未命名场次')}"
                f" · {_traffic_label(row.get('traffic_metric'))} {row['traffic']:,.0f} 人"
                for row in rows
            ])
    totals: dict[tuple[str, str], float] = defaultdict(float)
    for row in rows:
        if query.dataset == "performance":
            label, value = "音浪", row["sound_waves"]
        else:
            label, value = _traffic_label(row.get("traffic_metric")) + "人次", row["traffic"]
        totals[row["report_date"], label] += value
    if not totals:
        return []
    if query.sort == "highest":
        days = sorted(totals.items(), key=lambda item: (item[0][1], -item[1], item[0][0]))
    else:
        days = sorted(totals.items())
    aggregates: dict[str, float] = defaultdict(float)
    for (_, metric), value in totals.items():
        aggregates[metric] += value
    summary = " · ".join(f"{metric}合计 {total:,.0f}" for metric, total in sorted(aggregates.items()))
    return [
        f"覆盖 {len({day for day, _ in totals})} 天 · {summary}",
        *[f"{day} · {metric} {value:,.0f}" for (day, metric), value in days],
    ]


def _screenshot_lines(artifacts: Sequence[ArtifactModel], query: BusinessQuery) -> list[str]:
    pages: dict[tuple[date | None, str | None, str], ArtifactModel] = {}
    for artifact in artifacts:
        page = artifact.session_key if query.dataset == "traffic" else artifact.sha256
        pages.setdefault((artifact.business_date, artifact.session_key, page or artifact.sha256), artifact)
    if query.dataset == "traffic":
        grouped: dict[date | None, list[int]] = defaultdict(list)
        for artifact in pages.values():
            grouped[artifact.business_date].append((artifact.canonical_data or {})["traffic"])
        return [
            f"{day} · 共 {len(values)} 场 · 各场截图流量 "
            + " / ".join(f"{value:,}" for value in sorted(values, reverse=True)[:15])
            + ("（显示前 15 场）" if len(values) > 15 else "")
            for day, values in sorted(grouped.items(), key=lambda item: str(item[0]))
        ]
    entries: dict[tuple[str, str, str], dict[str, Any]] = {}
    for artifact in pages.values():
        for fan in (artifact.canonical_data or {}).get("fans", []):
            name = fan.get("nickname")
            identity = fan.get("fan_id") or name
            if not isinstance(name, str) or not identity:
                continue
            key = (str(artifact.business_date), artifact.session_key or "", identity)
            entries.setdefault(key, fan)
    if not entries:
        return []
    counts: dict[str, int] = defaultdict(int)
    for day, _, _ in entries:
        counts[day] += 1
    if query.view == "daily":
        return [
            f"{day} · 截图中识别到 {count} 条粉丝记录" for day, count in sorted(counts.items())
        ]
    details = [
        f"{day} · {_label(fan['nickname'])}" + (
            f" · 点赞 {fan['likes']:,g}" if isinstance(fan.get("likes"), (int, float)) else ""
        ) + (
            f" · 打赏 {fan['gift_amount']:,g}" if isinstance(fan.get("gift_amount"), (int, float)) else ""
        ) for (day, _, _), fan in sorted(entries.items())
    ]
    return ["以下为截图可识别的记录，重名可能合并。", *_limited(details)]


def _label(value: str) -> str:
    return " ".join(value.split())[:60]


def _traffic_label(metric: str | None) -> str:
    return "曝光" if metric == "exposure" else "进房"


def _limited(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_ROWS:
        return lines
    return [*lines[:MAX_ROWS], f"共 {len(lines)} 条，显示前 {MAX_ROWS} 条。可缩短日期范围继续查询。"]


# ---------------------------------------------------------------- permissions / team scope
DATASET_PERMISSIONS: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "performance": ("performance", ("performance",)),
    "sessions": ("sessions", ("sessions",)),
    "traffic": ("screenshots", ("traffic",)),
    "first_gift": ("screenshots", ("fans",)),
    "engagement": ("screenshots", ("fans",)),
    "daily_sessions": ("sessions", ("sessions",)),
    "traffic_detail": ("screenshots", ("traffic",)),
    "fans": ("screenshots", ("fans",)),
    "anchor_performance": ("performance", ("performance",)),
    "performance_summary": ("performance", ("performance",)),
    "support": (None, ("anchor_support",)),
    "reviews": (None, ("anchor_support",)),
    "anchors": (None, ("anchors",)),
    "team_profile": (None, ("team_profile",)),
    "funnel": ("sessions", ("sessions",)),
    "fan_retention": ("screenshots", ("fans", "traffic")),
}
ALL_TEAM_ALIASES = {"all", "*", "全部", "全部团", "所有", "所有团"}
GROUP_FORBIDDEN_DATASETS = {
    "performance", "first_gift", "engagement", "fans", "anchor_performance",
    "performance_summary", "support", "reviews", "fan_retention",
}


def _resolve_user(session: Session, request: AgentRequest) -> UserModel | None:
    if not request.operator_id:
        return None
    return session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == request.tenant_key,
            UserModel.feishu_open_id == request.operator_id,
            UserModel.status == "active",
        )
    ).first()


def _accessible_team_names(session: Session, request: AgentRequest) -> list[str]:
    if not request.operator_id:
        return []
    teams = session.scalars(
        select(PiTeamModel).where(
            PiTeamModel.tenant_key == request.tenant_key,
            PiTeamModel.active.is_(True),
        )
    ).all()
    user = _resolve_user(session, request)
    legacy = OperatorPermissionRepository(session)
    names: list[str] = []
    for team in teams:
        allowed = False
        if user is not None and user.role == "director":
            allowed = True
        else:
            for group in ("performance", "sessions", "screenshots", "artifact"):
                for action in ("read", "analyze"):
                    if legacy.authorize(
                        request.tenant_key, request.operator_id, group, action, team.team_id,
                    ):
                        allowed = True
                        break
                if allowed:
                    break
            if not allowed and user is not None:
                for dataset in ("team_profile", "performance", "sessions", "traffic", "fans",
                                "anchors", "anchor_support"):
                    if admin_can(session, user, dataset, "read", team.team_id):
                        allowed = True
                        break
        if allowed:
            names.append(team.name)
    return sorted(set(names))


def _authorized_teams(session: Session, request: AgentRequest, dataset: str) -> list[PiTeamModel]:
    if not request.operator_id:
        return []
    spec = DATASET_PERMISSIONS.get(dataset)
    if spec is None:
        return []
    legacy_group, admin_datasets = spec
    teams = session.scalars(
        select(PiTeamModel).where(
            PiTeamModel.tenant_key == request.tenant_key,
            PiTeamModel.active.is_(True),
        )
    ).all()
    user = _resolve_user(session, request)
    legacy = OperatorPermissionRepository(session)
    allowed: list[PiTeamModel] = []
    for team in teams:
        ok = False
        if legacy_group is not None:
            ok = legacy.authorize(
                request.tenant_key, request.operator_id, legacy_group, "read", team.team_id,
            )
        if not ok and user is not None:
            ok = any(
                admin_can(session, user, admin_dataset, "read", team.team_id)
                for admin_dataset in admin_datasets
            )
        if ok:
            allowed.append(team)
    return allowed


def _resolve_target_teams(
    session: Session, request: AgentRequest, query: BusinessQuery,
    allowed: list[PiTeamModel],
) -> list[PiTeamModel]:
    if not allowed:
        return []
    identifier = (query.team or "").strip()
    if identifier.casefold() in ALL_TEAM_ALIASES:
        return allowed
    if identifier:
        target = identifier.casefold()
        matches = [
            team for team in allowed
            if target in {
                team.name.casefold(),
                *(alias.casefold() for alias in (team.aliases or []) if isinstance(alias, str)),
            }
            or team.team_id == query.team
        ]
        return matches
    state = conversation(session, request)
    if state is not None:
        current = next((team for team in allowed if team.team_id == state.team_id), None)
        if current is not None:
            return [current]
    return allowed


def query_business_data(
    session: Session, request: AgentRequest, team: PiTeamModel | None, query: BusinessQuery,
    prior: dict[str, Any] | None,
) -> str:
    if request.chat_type != "p2p" and query.dataset in GROUP_FORBIDDEN_DATASETS:
        return "群聊仅支持查询已绑定团队的非敏感数据；该数据属于敏感数据，请在私聊中查询。"
    allowed = _authorized_teams(session, request, query.dataset)
    if not allowed:
        if query.dataset in DATASETS:
            return f"当前账号没有「{DATASETS[query.dataset][2]}」的查询权限。"
        return "当前账号没有该数据的查询权限，或所选团队不在你的权限范围内。"
    if request.chat_type != "p2p":
        bound = _current_team(session, request)
        if bound is None:
            return "请先在群里发送「当前团队：团队名」绑定查询团队。"
        if (query.team or "").strip().casefold() in ALL_TEAM_ALIASES:
            return "群聊仅支持查询已绑定团队的数据，跨团查询请在私聊中提问。"
        allowed = [team for team in allowed if team.team_id == bound.team_id]
        if not allowed:
            return "当前账号没有群绑定团队的查询权限，请在私聊查询或联系管理员开通。"
    targets = _resolve_target_teams(session, request, query, allowed)
    if not targets:
        if request.chat_type != "p2p":
            return "群聊只能查询已绑定团队，请确认团队名称，或到私聊查询其他团队。"
        return "没有找到你可查询的团队，请确认团队名称或先在飞书中选择当前团队。"
    if query.dataset in DATASETS:
        parts = []
        for target in targets:
            text = _legacy_team_query(session, request, target, query, prior)
            if len(targets) > 1:
                text = f"【{target.name}】\n{text}"
            parts.append(text)
        result = "\n\n".join(parts)
    else:
        result = _operations_query(session, request, targets, query)
    return result


def _window(
    session: Session, request: AgentRequest, teams: list[PiTeamModel], model: Any,
    date_column: Any, query: BusinessQuery,
) -> tuple[date, date] | str:
    tenant = request.tenant_key
    team_ids = [team.team_id for team in teams]
    start, end = query.start, query.end
    if start is None and end is None:
        latest = session.scalar(
            select(func.max(date_column)).where(
                model.tenant_key == tenant,
                model.team_id.in_(team_ids),
            )
        )
        if latest is None:
            return "没有找到已归档的记录。"
        start = end = latest
    start = start or end
    end = end or start
    if start is None or end is None:
        return "请提供要查询的日期。"
    if end < start:
        start, end = end, start
    if (end - start).days >= MAX_DAYS:
        return f"请缩短日期范围，每次最多查询 {MAX_DAYS} 天。"
    return start, end


def _rate_text(value: float | None) -> str:
    return f"{value:.1%}" if isinstance(value, (int, float)) else "—"


def _anchor_name_filter(session: Session, request: AgentRequest, name: str | None) -> set[str] | None:
    if not name:
        return None
    keyword = name.strip().casefold()
    rows = session.scalars(
        select(AnchorModel).where(AnchorModel.tenant_key == request.tenant_key)
    ).all()
    matched = {
        row.anchor_id for row in rows
        if keyword in row.stage_name.casefold()
        or keyword in (row.real_name or "").casefold()
        or any(keyword in alias.casefold() for alias in (row.aliases or []))
    }
    return matched


def _operations_query(
    session: Session, request: AgentRequest, teams: list[PiTeamModel], query: BusinessQuery,
) -> str:
    tenant = request.tenant_key
    team_ids = [team.team_id for team in teams]
    names = {team.team_id: team.name for team in teams}
    anchor_filter = _anchor_name_filter(session, request, query.anchor_name)

    if query.dataset == "daily_sessions":
        window = _window(session, request, teams, DailySessionListModel,
                         DailySessionListModel.biz_date, query)
        if isinstance(window, str):
            return window
        rows = session.scalars(
            select(DailySessionListModel).where(
                DailySessionListModel.tenant_key == tenant,
                DailySessionListModel.team_id.in_(team_ids),
                DailySessionListModel.biz_date >= window[0],
                DailySessionListModel.biz_date <= window[1],
            ).order_by(DailySessionListModel.biz_date, DailySessionListModel.start_time)
        ).all()
        if not rows:
            return "该日期范围内没有单日场次列表数据。"
        if query.view == "detail":
            lines = [
                f"{names.get(row.team_id, row.team_id)} · {row.biz_date} · "
                f"{row.start_time:%H:%M} · {_label(row.room_title or '未命名场次')} · "
                f"曝光 {row.exposure_users:,} · 进房 {row.enter_users:,} · 打赏 {row.gift_users:,} · "
                f"评论 {row.comment_users:,} · 音浪 {row.wave:,}"
                for row in rows
            ]
        else:
            grouped: dict[tuple[str, date], dict[str, float]] = defaultdict(
                lambda: {"sessions": 0, "exposure": 0, "enter": 0, "gift": 0, "comment": 0, "wave": 0}
            )
            for row in rows:
                bucket = grouped[(row.team_id, row.biz_date)]
                bucket["sessions"] += 1
                bucket["exposure"] += row.exposure_users
                bucket["enter"] += row.enter_users
                bucket["gift"] += row.gift_users
                bucket["comment"] += row.comment_users
                bucket["wave"] += row.wave
            lines = [
                f"{names.get(team_id, team_id)} · {day} · {int(values['sessions'])} 场 · "
                f"曝光 {int(values['exposure']):,} · 进房 {int(values['enter']):,} · "
                f"打赏 {int(values['gift']):,} · 评论 {int(values['comment']):,} · "
                f"音浪 {int(values['wave']):,}"
                for (team_id, day), values in sorted(grouped.items())
            ]
        return "\n".join(_limited(lines)) if lines else "没有可展示的记录。"

    if query.dataset == "traffic_detail":
        window = _window(session, request, teams, SessionTrafficDetailModel,
                         SessionTrafficDetailModel.session_date, query)
        if isinstance(window, str):
            return window
        statement = select(SessionTrafficDetailModel).where(
            SessionTrafficDetailModel.tenant_key == tenant,
            SessionTrafficDetailModel.team_id.in_(team_ids),
            SessionTrafficDetailModel.session_date >= window[0],
            SessionTrafficDetailModel.session_date <= window[1],
        )
        if query.session_id:
            statement = statement.where(SessionTrafficDetailModel.session_id == query.session_id)
        rows = session.scalars(
            statement.order_by(SessionTrafficDetailModel.session_date,
                               SessionTrafficDetailModel.start_time)
        ).all()
        if not rows:
            return "该日期范围内没有单场流量明细。"
        lines = [
            f"{names.get(row.team_id, row.team_id)} · {row.session_date} · "
            f"{row.start_time:%H:%M} · {row.duration_sec / 60:.1f} 分钟 · "
            f"音浪 {row.wave_income:,} · 曝光 {row.exposure_users:,} · 进房 {row.enter_users:,} · "
            f"送礼率 {_rate_text(row.gift_rate)} · 进房率 {_rate_text(row.enter_rate)} · "
            f"评论 {row.comment_users:,}"
            for row in rows
        ]
        return "\n".join(_limited(lines))

    if query.dataset == "fans":
        window = _window(session, request, teams, FanLikeRewardLogModel,
                         FanLikeRewardLogModel.session_date, query)
        if isinstance(window, str):
            return window
        rows: list[Any] = []
        for model in (FanLikeRewardLogModel, FanFirstGiftLogModel):
            statement = select(model).where(
                model.tenant_key == tenant,
                model.team_id.in_(team_ids),
                model.session_date >= window[0],
                model.session_date <= window[1],
            )
            if query.session_id:
                statement = statement.where(model.session_id == query.session_id)
            rows.extend(session.scalars(statement).all())
        if not rows:
            return "该日期范围内没有粉丝明细。"
        rows.sort(key=lambda row: int(row.contribution_value or 0), reverse=True)
        if query.view == "daily":
            summary: dict[tuple[str, date], dict[str, int]] = defaultdict(
                lambda: {"like": 0, "first": 0, "wave": 0}
            )
            for row in rows:
                bucket = summary[(row.team_id, row.session_date)]
                key = "first" if row.source_tab == "first_gift" else "like"
                bucket[key] += 1
                bucket["wave"] += int(row.contribution_value or 0)
            lines = [
                f"{names.get(team_id, team_id)} · {day} · 点赞打赏 {values['like']} 条 · "
                f"首次送礼 {values['first']} 条 · 贡献值合计 {values['wave']:,}"
                for (team_id, day), values in sorted(summary.items())
            ]
            return "\n".join(_limited(lines))
        lines = []
        for row in rows[:MAX_ROWS]:
            tab = "首次送礼" if row.source_tab == "first_gift" else "点赞打赏"
            lines.append(
                f"{names.get(row.team_id, row.team_id)} · {row.session_date} · {tab} · "
                f"{_label(row.nickname)} · 贡献值 {row.contribution_value:,} · "
                f"观看 {row.watch_minutes} 分钟 · 点赞 {row.like_count:,}"
                + (" · 粉丝" if row.is_fan else "")
            )
        if len(rows) > MAX_ROWS:
            lines.append(f"共 {len(rows)} 条，显示贡献值最高的前 {MAX_ROWS} 条。")
        return "\n".join(lines)

    if query.dataset == "anchor_performance":
        window = _window(session, request, teams, AnchorPerformanceDailyModel,
                         AnchorPerformanceDailyModel.biz_date, query)
        if isinstance(window, str):
            return window
        statement = select(AnchorPerformanceDailyModel).where(
            AnchorPerformanceDailyModel.tenant_key == tenant,
            AnchorPerformanceDailyModel.team_id.in_(team_ids),
            AnchorPerformanceDailyModel.biz_date >= window[0],
            AnchorPerformanceDailyModel.biz_date <= window[1],
        )
        if anchor_filter is not None:
            statement = statement.where(AnchorPerformanceDailyModel.anchor_id.in_(anchor_filter))
        rows = session.scalars(
            statement.order_by(AnchorPerformanceDailyModel.biz_date)
        ).all()
        if not rows:
            return "该日期范围内没有主播每日业绩。"
        grouped_anchor: dict[tuple[str, str], int] = defaultdict(int)
        for row in rows:
            label = row.anchor_raw_name if row.anchor_id is None else row.anchor_id
            grouped_anchor[(names.get(row.team_id, row.team_id), label)] += row.wave
        lines = [
            f"{team_name} · {anchor} · 音浪合计 {wave:,}"
            for (team_name, anchor), wave in sorted(grouped_anchor.items())
        ]
        if query.view == "detail":
            lines = [
                f"{names.get(row.team_id, row.team_id)} · {row.biz_date} · {row.anchor_raw_name} · "
                f"音浪 {row.wave:,}" + ("（未映射主播）" if row.anchor_id is None else "")
                for row in rows
            ]
        return "\n".join(_limited(lines))

    if query.dataset == "performance_summary":
        window = _window(session, request, teams, PerformanceDailySummaryModel,
                         PerformanceDailySummaryModel.biz_date, query)
        if isinstance(window, str):
            return window
        rows = session.scalars(
            select(PerformanceDailySummaryModel).where(
                PerformanceDailySummaryModel.tenant_key == tenant,
                PerformanceDailySummaryModel.team_id.in_(team_ids),
                PerformanceDailySummaryModel.biz_date >= window[0],
                PerformanceDailySummaryModel.biz_date <= window[1],
            ).order_by(PerformanceDailySummaryModel.biz_date)
        ).all()
        if not rows:
            return "该日期范围内没有团每日业绩汇总。"
        return "\n".join(_limited([
            f"{names.get(row.team_id, row.team_id)} · {row.biz_date} · 总音浪 {row.total_wave:,} · "
            f"开播 {row.live_hours or 0} 小时"
            + (f" · 备注：{_label(row.remark_raw)}" if row.remark_raw else "")
            for row in rows
        ]))

    if query.dataset == "support":
        statement = select(SupportCycleModel).where(
            SupportCycleModel.tenant_key == tenant,
            SupportCycleModel.team_id.in_(team_ids),
        )
        if query.start is not None:
            statement = statement.where(SupportCycleModel.cycle_end >= query.start)
        if query.end is not None:
            statement = statement.where(SupportCycleModel.cycle_start <= query.end)
        if anchor_filter is not None:
            statement = statement.where(SupportCycleModel.anchor_id.in_(anchor_filter))
        rows = session.scalars(statement.order_by(SupportCycleModel.cycle_start)).all()
        if not rows:
            return "没有符合条件的扶持周期记录。"
        lines = [
            f"{names.get(row.team_id, row.team_id)} · {row.cycle_start}~{row.cycle_end} · "
            f"周期 {row.cycle_no} · 音浪 {row.wave_total:,} · 扶持 {row.support_amount:,.0f} 元 · "
            f"{row.tier} · {row.status}"
            for row in rows
        ]
        return "\n".join(_limited(lines))

    if query.dataset == "reviews":
        window = _window(session, request, teams, ReviewDecisionModel,
                         ReviewDecisionModel.biz_date, query)
        if isinstance(window, str):
            return window
        statement = select(ReviewDecisionModel).where(
            ReviewDecisionModel.tenant_key == tenant,
            ReviewDecisionModel.team_id.in_(team_ids),
            ReviewDecisionModel.biz_date >= window[0],
            ReviewDecisionModel.biz_date <= window[1],
        )
        if anchor_filter is not None:
            statement = statement.where(ReviewDecisionModel.anchor_id.in_(anchor_filter))
        rows = session.scalars(statement.order_by(ReviewDecisionModel.biz_date)).all()
        if not rows:
            return "该日期范围内没有 45/60 天研判记录。"
        return "\n".join(_limited([
            f"{names.get(row.team_id, row.team_id)} · {row.biz_date} · 第 {row.window_day} 天 · "
            f"{row.result}" + (f" · {row.reason}" if row.reason else "")
            for row in rows
        ]))

    if query.dataset == "anchors":
        rows = session.execute(
            select(TeamAnchorModel, AnchorModel).join(
                AnchorModel,
                (TeamAnchorModel.tenant_key == AnchorModel.tenant_key)
                & (TeamAnchorModel.anchor_id == AnchorModel.anchor_id),
            ).where(
                TeamAnchorModel.tenant_key == tenant,
                TeamAnchorModel.team_id.in_(team_ids),
            ).order_by(AnchorModel.stage_name)
        ).all()
        if anchor_filter is not None:
            rows = [(link, anchor) for link, anchor in rows if anchor.anchor_id in anchor_filter]
        if not rows:
            return "没有查到主播与团队的关联记录。"
        return "\n".join(_limited([
            f"{names.get(link.team_id, link.team_id)} · {anchor.stage_name}"
            + (f"（{anchor.real_name}）" if anchor.real_name else "")
            + f" · 状态 {anchor.status} · 首播 "
            + (link.first_live_date.isoformat() if link.first_live_date else "未填写")
            for link, anchor in rows
        ]))

    if query.dataset == "team_profile":
        users = session.scalars(
            select(UserModel).where(UserModel.tenant_key == tenant)
        ).all()
        user_names = {user.user_id: user.name for user in users}
        return "\n".join([
            f"{team.name} · 负责人 {user_names.get(team.owner_operator_id or '', team.owner_operator_id or '未分配')} · "
            f"直播间 {team.live_room or '未填写'} · 班次 {team.shift or '未填写'} · "
            f"{'启用' if team.active else '停用'}"
            for team in teams
        ])

    if query.dataset == "funnel":
        lines: list[str] = []
        for team in teams:
            if query.start is not None:
                day = query.start
            else:
                day = session.scalar(
                    select(func.max(DailySessionListModel.biz_date)).where(
                        DailySessionListModel.tenant_key == tenant,
                        DailySessionListModel.team_id == team.team_id,
                    )
                )
            if day is None:
                continue
            result = compute_session_traffic_funnel(session, team, day)
            if result.get("data_quality") != "valid":
                continue
            metrics = result["metrics"]
            pool = result["traffic_pool"]
            lines.append(
                f"{team.name} · {day} · 有效场次 {result['valid_session_count']} · "
                f"进房率 {_rate_text(metrics['enter_rate']['value'])} · "
                f"送礼率 {_rate_text(metrics['gift_rate']['value'])} · "
                f"评论率 {_rate_text(metrics['comment_rate']['value'])} · "
                f"流量池 {pool['tier_label']}"
            )
            if result.get("suggestions"):
                lines.append("  建议：" + "；".join(result["suggestions"][:3]))
        return "\n".join(lines) if lines else "没有可用于场次流量诊断的数据。"

    if query.dataset == "fan_retention":
        lines = []
        for team in teams:
            session_id = query.session_id
            if not session_id:
                session_id = session.scalar(
                    select(SessionTrafficDetailModel.session_id).where(
                        SessionTrafficDetailModel.tenant_key == tenant,
                        SessionTrafficDetailModel.team_id == team.team_id,
                    ).order_by(SessionTrafficDetailModel.session_date.desc())
                )
            if not session_id:
                continue
            result = compute_session_fan_retention(session, team, session_id)
            if result.get("data_quality") != "valid":
                continue
            diagnosis = result.get("duration_diagnosis", {})
            lines.append(
                f"{team.name} · 场次 {session_id} · {result.get('session_date')} · "
                f"返场复送率 {_rate_text(result.get('return_gift_rate'))} · "
                f"潜力粉丝 {len(result.get('potential_fans', []))} 人 · "
                f"时长区间 {diagnosis.get('range')}"
            )
        return "\n".join(lines) if lines else "没有可用于粉丝留存复盘的数据。"
    return "暂不支持该查询类型。"
