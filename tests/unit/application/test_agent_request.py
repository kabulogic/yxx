import json

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_requests import build_agent_request


def test_agent_request_carries_feishu_operator_and_artifact_context() -> None:
    event = EventEnvelope(
        event_id="event-1",
        event_type="im.message.receive_v1",
        app_id="app-1",
        tenant_key="tenant-1",
        message_id="message-1",
        chat_id="chat-1",
        chat_type="p2p",
        message_type="text",
        content=json.dumps({"text": "分析今天的业绩"}),
        payload={},
        sender_open_id="ou-1",
        sender_union_id="on-1",
    )

    request = build_agent_request(
        event,
        run_id="run-1",
        attachments=[{"artifact_id": "artifact-1", "artifact_type": "performance_csv"}],
    )

    assert request.operator_id == "ou-1"
    assert request.union_id == "on-1"
    assert request.message == "分析今天的业绩"
    assert request.conversation_id == "tenant-1:p2p:ou-1"
    assert request.attachments[0]["artifact_id"] == "artifact-1"
