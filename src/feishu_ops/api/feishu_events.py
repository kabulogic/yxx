import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.orm import Session

from feishu_ops.persistence.repositories import MessageEventRepository


class EventValidationError(ValueError):
    """Raised when a Feishu event cannot be authenticated or parsed."""


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: str
    event_type: str
    app_id: str
    tenant_key: str
    message_id: str
    chat_id: str
    chat_type: str
    message_type: str
    content: str
    payload: dict[str, Any]
    sender_open_id: str | None = None
    sender_union_id: str | None = None

    @property
    def operator_id(self) -> str | None:
        """Return the Feishu sender identity used by Tool authorization."""
        return self.sender_open_id


def _signature(secret: str, timestamp: str, nonce: str, raw_body: bytes) -> str:
    source = f"{timestamp}{nonce}{secret}".encode() + raw_body
    return hashlib.sha256(source).hexdigest()


def parse_event(
    payload: dict[str, Any],
    headers: Mapping[str, str],
    signing_secret: str = "",
    raw_body: bytes | None = None,
) -> EventEnvelope:
    if signing_secret:
        timestamp = headers.get("x-lark-timestamp", "")
        nonce = headers.get("x-lark-nonce", "")
        signature = headers.get("x-lark-signature", "")
        body = raw_body or json.dumps(payload, separators=(",", ":")).encode()
        if not timestamp or not nonce or signature != _signature(signing_secret, timestamp, nonce, body):
            raise EventValidationError("invalid Feishu event signature")

    header = payload.get("header", {})
    event = payload.get("event", {})
    message = event.get("message", {})
    required = {
        "event_id": header.get("event_id"),
        "event_type": header.get("event_type"),
        "app_id": header.get("app_id"),
        "tenant_key": header.get("tenant_key"),
        "message_id": message.get("message_id"),
        "chat_id": message.get("chat_id"),
        "chat_type": message.get("chat_type"),
        "message_type": message.get("message_type"),
        "content": message.get("content"),
    }
    if any(value is None for value in required.values()):
        raise EventValidationError("event is missing required message fields")
    sender = event.get("sender", {})
    sender_id = sender.get("sender_id", {})
    return EventEnvelope(
        payload=payload,
        sender_open_id=sender_id.get("open_id"),
        sender_union_id=sender_id.get("union_id"),
        **required,
    )


def create_event_router(
    session_factory: Callable[[], Session] | None,
    enqueue: Callable[[EventEnvelope], None],
    signing_secret: str = "",
) -> APIRouter:
    router = APIRouter()

    @router.post("/feishu/events")
    async def receive_event(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        payload = json.loads(raw_body)
        if "challenge" in payload:
            return {"challenge": payload["challenge"]}

        try:
            envelope = parse_event(payload, request.headers, signing_secret, raw_body)
        except (EventValidationError, json.JSONDecodeError) as exc:
            if isinstance(exc, EventValidationError) and "signature" in str(exc):
                raise HTTPException(status_code=401, detail=str(exc)) from exc
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        process_event(envelope, session_factory, enqueue)
        return {"code": 0}

    return router


def process_event(
    envelope: EventEnvelope,
    session_factory: Callable[[], Session] | None,
    enqueue: Callable[[EventEnvelope], None],
) -> bool:
    """Persist an event once and send newly claimed events to the queue."""
    if session_factory is not None:
        with session_factory() as session:
            claimed = MessageEventRepository(session).claim(
                envelope.message_id,
                envelope.payload,
                tenant_key=envelope.tenant_key,
            )
        if not claimed:
            return False

    enqueue(envelope)
    return True
