import hashlib
import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.config import Settings
from feishu_ops.main import create_app
from feishu_ops.persistence.models import Base
from feishu_ops.persistence.repositories import MessageEventRepository


def create_session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def make_payload(message_id: str) -> dict:
    return {
        "schema": "2.0",
        "header": {
            "event_id": f"event-{message_id}",
            "event_type": "im.message.receive_v1",
            "app_id": "app-1",
            "tenant_key": "tenant-1",
        },
        "event": {
            "message": {
                "message_id": message_id,
                "chat_id": "chat-1",
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": "开始分析 2026-12-15"}),
            }
        },
    }


def signature(payload: dict, secret: str, timestamp: str, nonce: str) -> str:
    body = json.dumps(payload, separators=(",", ":")).encode()
    source = f"{timestamp}{nonce}{secret}".encode() + body
    return hashlib.sha256(source).hexdigest()


@pytest.mark.asyncio
async def test_challenge_is_echoed() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/feishu/events", json={"challenge": "challenge-1"})

    assert response.status_code == 200
    assert response.json() == {"challenge": "challenge-1"}


@pytest.mark.asyncio
async def test_invalid_signature_returns_4xx() -> None:
    settings = Settings(feishu_event_encrypt_key="secret-1")
    session_factory = create_session_factory()
    app = create_app(
        settings,
        event_session_factory=session_factory,
        event_enqueue=lambda event: None,
    )
    payload = make_payload("message-1")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/feishu/events",
            headers={
                "X-Lark-Timestamp": "1700000000",
                "X-Lark-Nonce": "nonce-1",
                "X-Lark-Signature": "invalid",
            },
            json=payload,
        )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_duplicate_message_is_accepted_without_enqueue() -> None:
    settings = Settings(feishu_event_encrypt_key="secret-1")
    session_factory = create_session_factory()
    enqueued: list[EventEnvelope] = []
    app = create_app(settings, session_factory, enqueued.append)
    payload = make_payload("message-1")
    body = json.dumps(payload, separators=(",", ":"))
    headers = {
        "X-Lark-Timestamp": "1700000000",
        "X-Lark-Nonce": "nonce-1",
        "X-Lark-Signature": signature(payload, "secret-1", "1700000000", "nonce-1"),
        "Content-Type": "application/json",
    }
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post("/feishu/events", content=body, headers=headers)
        second = await client.post("/feishu/events", content=body, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(enqueued) == 1


@pytest.mark.asyncio
async def test_event_is_persisted_before_enqueue() -> None:
    settings = Settings(feishu_event_encrypt_key="secret-1")
    session_factory = create_session_factory()
    observed: list[bool] = []

    def enqueue(event: EventEnvelope) -> None:
        with session_factory() as session:
            observed.append(MessageEventRepository(session).claim(event.message_id, {}))

    app = create_app(settings, session_factory, enqueue)
    payload = make_payload("message-2")
    body = json.dumps(payload, separators=(",", ":"))
    headers = {
        "X-Lark-Timestamp": "1700000000",
        "X-Lark-Nonce": "nonce-2",
        "X-Lark-Signature": signature(payload, "secret-1", "1700000000", "nonce-2"),
        "Content-Type": "application/json",
    }
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/feishu/events", content=body, headers=headers)

    assert response.status_code == 200
    assert observed == [False]


def test_event_uses_feishu_open_id_as_operator_identity() -> None:
    payload = make_payload("message-operator")
    payload["event"]["sender"] = {
        "sender_id": {
            "open_id": "ou_operator-1",
            "union_id": "on_operator-1",
        }
    }

    from feishu_ops.api.feishu_events import parse_event

    envelope = parse_event(payload, {})

    assert envelope.operator_id == "ou_operator-1"
    assert envelope.sender_union_id == "on_operator-1"
