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
    return f"{timestamp:016d}:{event.message_id}"


def select_team(session: Session, request: AgentRequest, order: str) -> TeamSelection | None:
    match = TEAM_COMMAND.fullmatch(request.message)
    if not match:
        return None
    if not request.operator_id:
        return TeamSelection("无法确认飞书发送者身份。")
    team = session.scalar(select(PiTeamModel).where(
        PiTeamModel.tenant_key == request.tenant_key, PiTeamModel.name == match[1].strip(),
        PiTeamModel.active.is_(True),
    ))
    if team is None:
        return TeamSelection("团队不可用，请核对团队名称或联系管理员。")
    context = ToolContext(request.tenant_key, request.operator_id, request.run_id, team.team_id)
    permissions = OperatorPermissionRepository(session)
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
