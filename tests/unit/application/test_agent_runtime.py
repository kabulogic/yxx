import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_runtime import AgentRunService
from feishu_ops.persistence.models import Base
from feishu_ops.persistence.repositories import AgentRunRepository


def session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def test_agent_run_service_persists_request_with_feishu_operator() -> None:
    event = EventEnvelope(
        event_id="event-1",
        event_type="im.message.receive_v1",
        app_id="app-1",
        tenant_key="tenant-1",
        message_id="message-1",
        chat_id="chat-1",
        chat_type="p2p",
        message_type="text",
        content=json.dumps({"text": "你好"}),
        payload={},
        sender_open_id="ou-1",
    )
    factory = session_factory()

    request = AgentRunService(factory).create_from_event(event, run_id="run-1")

    assert request.operator_id == "ou-1"
    with factory() as session:
        stored = AgentRunRepository(session).get("run-1")
        assert stored is not None
        assert stored.operator_id == "ou-1"
        assert stored.request_payload["message"] == "你好"
