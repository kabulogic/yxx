import json
from dataclasses import dataclass
from typing import Any

from feishu_ops.api.feishu_events import EventEnvelope


@dataclass(frozen=True, slots=True)
class AgentRequest:
    run_id: str
    conversation_id: str
    tenant_key: str
    operator_id: str | None
    user_id: str | None
    open_id: str | None
    union_id: str | None
    chat_id: str
    chat_type: str
    message_id: str
    message: str
    attachments: tuple[dict[str, Any], ...] = ()
    business_date: str | None = None
    team_id: str | None = None
    permissions: tuple[str, ...] = ()

    def as_payload(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "conversation_id": self.conversation_id,
            "tenant_key": self.tenant_key,
            "operator_id": self.operator_id,
            "user_id": self.user_id,
            "open_id": self.open_id,
            "union_id": self.union_id,
            "chat_id": self.chat_id,
            "chat_type": self.chat_type,
            "message_id": self.message_id,
            "message": self.message,
            "attachments": list(self.attachments),
            "business_date": self.business_date,
            "team_id": self.team_id,
            "permissions": list(self.permissions),
        }


def build_agent_request(
    event: EventEnvelope,
    run_id: str,
    attachments: list[dict[str, Any]] | None = None,
    business_date: str | None = None,
    team_id: str | None = None,
    permissions: list[str] | None = None,
) -> AgentRequest:
    operator_id = event.operator_id
    scope_id = operator_id if event.chat_type == "p2p" else event.chat_id
    conversation_id = f"{event.tenant_key}:{event.chat_type}:{scope_id or event.chat_id}"
    return AgentRequest(
        run_id=run_id,
        conversation_id=conversation_id,
        tenant_key=event.tenant_key,
        operator_id=operator_id,
        user_id=operator_id,
        open_id=event.sender_open_id,
        union_id=event.sender_union_id,
        chat_id=event.chat_id,
        chat_type=event.chat_type,
        message_id=event.message_id,
        message=_message_text(event.content),
        attachments=tuple(attachments or []),
        business_date=business_date,
        team_id=team_id,
        permissions=tuple(permissions or []),
    )


def _message_text(content: str) -> str:
    try:
        decoded = json.loads(content)
    except json.JSONDecodeError:
        return content
    if isinstance(decoded, dict) and isinstance(decoded.get("text"), str):
        return decoded["text"].strip()
    return str(decoded)
