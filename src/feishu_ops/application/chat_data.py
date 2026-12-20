from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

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
from feishu_ops.persistence.models import AgentRunModel, ArtifactModel, PiTeamModel
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext


class BusinessQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: Literal["performance", "sessions", "traffic", "first_gift", "engagement"]
    start: date | None = None
    end: date | None = None
    view: Literal["daily", "detail"] = "daily"
    anchor: Literal["latest", "follow_up"] = "latest"
    sort: Literal["time", "highest"] = "time"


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
        team = _current_team(session, request) if request.chat_type == "p2p" else None
        prior = _previous_query(session, request) if team else None
        context = {
            "today": datetime.now(ZoneInfo(timezone)).date().isoformat(),
            "team": team.name if team else None,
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
    if request.chat_type != "p2p":
        return "请在与机器人的私聊中查询团队数据。"
    with sessions() as session:
        team = _current_team(session, request)
        if team is None:
            return "请先确认当前团队，再查询已归档数据。"
        return query_business_data(session, request, team, query, prior)


def _current_team(session: Session, request: AgentRequest) -> PiTeamModel | None:
    state = conversation(session, request)
    if state is None or state.team_id != request.team_id:
        return None
    team = session.get(PiTeamModel, (request.tenant_key, state.team_id))
    return team if team and team.active else None


def _previous_query(session: Session, request: AgentRequest) -> dict[str, Any] | None:
    result = session.scalar(select(AgentRunModel.result_payload).where(
        AgentRunModel.tenant_key == request.tenant_key,
        AgentRunModel.operator_id == request.operator_id,
        AgentRunModel.conversation_id == request.conversation_id,
        AgentRunModel.request_payload["team_id"].as_string() == request.team_id,
        AgentRunModel.result_payload["business_query"]["dataset"].as_string().is_not(None),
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


def query_business_data(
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
