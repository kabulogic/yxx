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


def _event(message_type: str, content: dict) -> EventEnvelope:
    return EventEnvelope(
        event_id="event-mention", event_type="im.message.receive_v1", app_id="app-1",
        tenant_key="tenant-1", message_id="message-1", chat_id="chat-1",
        chat_type="group", message_type=message_type,
        content=json.dumps(content, ensure_ascii=False), payload={},
        sender_open_id="ou-1",
    )


def test_agent_request_strips_bot_mention_from_group_text() -> None:
    request = build_agent_request(
        _event("text", {"text": "@_user_1 当前团队：258-X"}), "run-mention",
    )
    assert request.message == "当前团队：258-X"


def test_agent_request_ignores_at_elements_in_group_post() -> None:
    request = build_agent_request(
        _event("post", {
            "title": "",
            "content": [[
                {"tag": "at", "user_id": "ou_bot", "user_name": "AI运营"},
                {"tag": "text", "text": " ink这个团的数据有么"},
            ]],
        }),
        "run-post-mention",
    )
    assert request.message == "ink这个团的数据有么"
