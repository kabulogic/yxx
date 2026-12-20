from collections.abc import Callable
from dataclasses import replace
from uuid import uuid4

from sqlalchemy.orm import Session

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_requests import AgentRequest, build_agent_request
from feishu_ops.application.pi_context import conversation
from feishu_ops.persistence.models import PiTeamModel
from feishu_ops.persistence.repositories import AgentRunRepository
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext


class AgentRunService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self.session_factory = session_factory

    def create_from_event(
        self,
        event: EventEnvelope,
        run_id: str | None = None,
        attachments: list[dict[str, object]] | None = None,
    ) -> AgentRequest:
        request = build_agent_request(
            event,
            run_id or f"run-{uuid4().hex}",
            attachments=attachments,
        )
        with self.session_factory() as session:
            state = conversation(session, request)
            if state and request.operator_id:
                team = session.get(PiTeamModel, (request.tenant_key, state.team_id))
                if team and team.active:
                    context = ToolContext(request.tenant_key, request.operator_id, request.run_id, team.team_id)
                    try:
                        ToolAuthorization.from_session(session).require(context, "artifact", "analyze")
                    except ToolAuthorizationError:
                        pass
                    else:
                        request = replace(request, team_id=team.team_id)
            AgentRunRepository(session).create(
                run_id=request.run_id,
                tenant_key=request.tenant_key,
                operator_id=request.operator_id or "unknown",
                conversation_id=request.conversation_id,
                message_id=request.message_id,
                request_payload=request.as_payload(),
            )
        return request
