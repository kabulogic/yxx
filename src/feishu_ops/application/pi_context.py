import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_requests import AgentRequest
from feishu_ops.persistence.models import PiConversationModel, PiTeamModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext

TEAM_COMMAND = re.compile(r"(?:当前)?团队\s*[:：]\s*([^\r\n]{1,128})")
GROUP_SELECTION_OPERATOR_ID = "__group__"


@dataclass(frozen=True, slots=True)
class TeamSelection:
    message: str
    team_name: str | None = None
    upload_groups: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()


def _normalize_team_text(value: str) -> str:
    return re.sub(r"[\s\-_—–·.()（）\[\]【】]+", "", value.casefold())


def _selection_operator_id(request: AgentRequest) -> str | None:
    if request.chat_type == "p2p":
        return request.operator_id
    return GROUP_SELECTION_OPERATOR_ID if request.operator_id else None


def conversation(session: Session, request: AgentRequest) -> PiConversationModel | None:
    operator_id = _selection_operator_id(request)
    if not operator_id:
        return None
    return session.get(PiConversationModel, (
        request.tenant_key, operator_id, request.conversation_id,
    ))


def event_order(event: EventEnvelope) -> str:
    raw = event.payload.get("event", {}).get("message", {}).get("create_time", "")
    timestamp = int(raw) if str(raw).isdigit() else int(datetime.now(UTC).timestamp() * 1000)
    message_id = event.message_id
    post_image_index = event.payload.get("post_image_index")
    if post_image_index is not None:
        message_id = f"{message_id}:img{post_image_index}"
    return f"{timestamp:016d}:{message_id}"


def select_team(session: Session, request: AgentRequest, order: str) -> TeamSelection | None:
    match = TEAM_COMMAND.fullmatch(request.message)
    if not match:
        return None
    if not request.operator_id:
        return TeamSelection("无法确认飞书发送者身份。")
    query = match[1].strip()
    normalized = _normalize_team_text(query)
    if not normalized:
        return TeamSelection("团队不可用，请核对团队名称或联系管理员。")
    teams = session.scalars(select(PiTeamModel).where(
        PiTeamModel.tenant_key == request.tenant_key,
        PiTeamModel.active.is_(True),
    )).all()

    def names(team: PiTeamModel) -> list[str]:
        return [team.name, *(str(alias) for alias in (team.aliases or []) if alias)]

    exact = [
        team for team in teams
        if any(_normalize_team_text(name) == normalized for name in names(team))
    ]
    if exact:
        matches = exact
    else:
        matches = [
            team for team in teams
            if any(
                normalized in _normalize_team_text(name)
                or _normalize_team_text(name) in normalized
                for name in names(team)
            )
        ]
    if not matches:
        return TeamSelection("团队不可用，请核对团队名称或联系管理员。")
    permissions = OperatorPermissionRepository(session)
    authorized = [
        team for team in matches
        if permissions.authorize(
            request.tenant_key, request.operator_id, "artifact", "analyze", team.team_id,
        )
    ]
    if not authorized:
        return TeamSelection("团队不可用，请核对团队名称或联系管理员。")
    if len(authorized) > 1:
        lines = ["找到多个匹配团队，请重新输入更完整的团名："]
        for team in authorized[:20]:
            aliases = [str(alias).strip() for alias in (team.aliases or []) if str(alias).strip()]
            suffix = f"（别名：{'、'.join(aliases)}）" if aliases else ""
            lines.append(f"- {team.name}{suffix}")
        if len(authorized) > 20:
            lines.append(f"... 共 {len(authorized)} 个")
        lines.append("请重新输入更完整的团队名称并确认。")
        return TeamSelection(
            "\n".join(lines), candidates=tuple(team.name for team in authorized),
        )
    team = authorized[0]
    context = ToolContext(request.tenant_key, request.operator_id, request.run_id, team.team_id)
    try:
        ToolAuthorization(permissions).require(context, "artifact", "analyze")
    except ToolAuthorizationError:
        return TeamSelection("团队不可用，请核对团队名称或联系管理员。")
    selection_operator_id = _selection_operator_id(request)
    if not selection_operator_id:
        return TeamSelection("无法确认飞书发送者身份。")
    values = {
        "tenant_key": request.tenant_key, "operator_id": selection_operator_id,
        "conversation_id": request.conversation_id, "team_id": team.team_id,
        "selection_order": order,
    }
    insert = postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(PiConversationModel).values(**values)
    session.execute(statement.on_conflict_do_update(
        index_elements=["tenant_key", "operator_id", "conversation_id"],
        set_={
            "team_id": team.team_id, "selection_order": order,
            "session_key": None, "session_date": None,
            "session_order": None, "session_expires_at": None,
        },
        where=PiConversationModel.selection_order < order,
    ))
    selected = conversation(session, request)
    if selected is None or selected.team_id != team.team_id:
        return TeamSelection("该团队设置早于最近一次选择，已保留最近的设置。")
    upload_groups = tuple(
        group for group in ("performance", "sessions", "screenshots")
        if permissions.authorize(request.tenant_key, request.operator_id, group, "write", team.team_id)
    )
    return TeamSelection(f"当前团队已设置为「{team.name}」。", team.name, upload_groups)
