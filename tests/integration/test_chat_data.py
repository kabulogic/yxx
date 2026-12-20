from dataclasses import replace
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from feishu_ops.application.agent_requests import AgentRequest
from feishu_ops.application.chat_data import answer_chat
from feishu_ops.persistence.models import (
    AgentRunModel,
    ArtifactModel,
    Base,
    PiConversationModel,
    PiTeamModel,
)
from feishu_ops.persistence.repositories import OperatorPermissionRepository


async def test_chat_queries_read_current_team_and_remember_range() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    request = AgentRequest(
        run_id="run-1", conversation_id="tenant:p2p:ou-operator",
        tenant_key="tenant", operator_id="ou-operator", user_id="ou-operator",
        open_id="ou-operator", union_id=None, chat_id="chat", chat_type="p2p",
        message_id="msg-1", message="12 月 18 日进房人数", team_id="team-a",
    )
    with sessions.begin() as session:
        session.add_all([
            PiTeamModel(tenant_key="tenant", team_id="team-a", name="星光团"),
            PiConversationModel(
                tenant_key="tenant", operator_id="ou-operator", conversation_id=request.conversation_id,
                team_id="team-a", selection_order="0000000000000001:msg",
            ),
            AgentRunModel(
                run_id=request.run_id, message_id=request.message_id, tenant_key=request.tenant_key,
                operator_id="ou-operator", conversation_id=request.conversation_id,
                request_payload=request.as_payload(),
            ),
        ])
        for artifact_id, tenant, team, traffic in (
            ("old", "tenant", "team-a", 40), ("new", "tenant", "team-a", 123),
            ("other-team", "tenant", "team-b", 999), ("other-tenant", "other", "team-a", 999),
        ):
            session.add(ArtifactModel(
                artifact_id=artifact_id, tenant_key=tenant, team_id=team, source_message_id=artifact_id,
                uploaded_by="ou-operator", business_date=date(2026, 12, 18),
                artifact_type="session_list_csv", file_name="sessions.csv", sha256=artifact_id,
                object_key=artifact_id, validation_status="valid",
                canonical_data={"rows": [{
                    "report_date": "2026-12-18", "start": "2026-12-18T10:30:00",
                    "session_id": "上午场", "traffic": traffic, "traffic_metric": "entrants",
                }]},
            ))
    with sessions() as session:
        OperatorPermissionRepository(session).grant(
            "tenant", "ou-operator", "operator", "sessions", ["read"], ["team-a"],
        )

    class Planner:
        def __init__(self):
            self.query = {"dataset": "sessions", "start": "2026-12-18"}

        async def run(self, payload):
            self.context = payload["chat_query_context"]
            return {"data_query": self.query}

    pi = Planner()
    result = await answer_chat(sessions, pi, request, "Asia/Shanghai")
    assert "123" in result and "999" not in result
    assert pi.context["latest_upload"] == {"dataset": "sessions", "date": "2026-12-18"}

    pi.query = {"dataset": "sessions", "anchor": "follow_up", "view": "detail"}
    follow_up = await answer_chat(
        sessions, pi, replace(request, run_id="run-2", message="逐场拆开看"), "Asia/Shanghai",
    )
    assert pi.context["previous_query"]["start"] == "2026-12-18"
    assert "上午场" in follow_up and "进房 123 人" in follow_up

    pi.query = {"dataset": "engagement"}
    denied = await answer_chat(sessions, pi, request, "Asia/Shanghai")
    assert "没有「点赞打赏」的查询权限" in denied

    pi.query = {"dataset": "sessions", "team_id": "team-b"}
    redirected = await answer_chat(sessions, pi, request, "Asia/Shanghai")
    assert "123" not in redirected and "999" not in redirected
    pi.query = {"dataset": "sessions"}
    group = await answer_chat(
        sessions, pi, replace(request, chat_type="group"), "Asia/Shanghai",
    )
    assert "请在与机器人的私聊中查询" in group
