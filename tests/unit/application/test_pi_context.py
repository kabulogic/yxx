import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_requests import build_agent_request
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.persistence.models import Base, PiConversationModel, PiTeamModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository


def _event(number: int, text: str) -> EventEnvelope:
    return EventEnvelope(
        f"ev-{number}", "im.message.receive_v1", "app", "tenant-1", f"om-{number}",
        "chat-1", "p2p", "text", json.dumps({"text": text}),
        {"event": {"message": {"create_time": str(1_800_000_000_000 + number)}}},
        sender_open_id="ou-owner",
    )


def _setup():
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions() as session:
        session.add_all([
            PiTeamModel(tenant_key="tenant-1", team_id="t-x", name="258-X"),
            PiTeamModel(tenant_key="tenant-1", team_id="t-y", name="258-Y"),
            PiTeamModel(
                tenant_key="tenant-1", team_id="t-ink", name="InK LIVE",
                aliases=["ink"],
            ),
            PiTeamModel(tenant_key="tenant-1", team_id="t-other", name="其他团"),
        ])
        permissions = OperatorPermissionRepository(session)
        permissions.grant(
            "tenant-1", "ou-owner", "operator", "artifact", ["analyze"],
            ["t-x", "t-y", "t-ink"],
        )
        session.commit()
    return sessions


def _select(session, number: int, text: str):
    incoming = _event(number, text)
    request = build_agent_request(incoming, f"run-{number}")
    return select_team(session, request, event_order(incoming))


def test_team_fuzzy_matching_lists_ambiguous_results_and_exact_match_wins() -> None:
    sessions = _setup()
    with sessions() as session:
        ambiguous = _select(session, 1, "当前团队：258")
        assert ambiguous is not None and ambiguous.team_name is None
        assert set(ambiguous.candidates) == {"258-X", "258-Y"}
        assert "258-X" in ambiguous.message and "258-Y" in ambiguous.message
        assert "重新输入" in ambiguous.message
        assert session.scalar(select(PiConversationModel)) is None

        exact = _select(session, 2, "当前团队：258-X")
        assert exact is not None and exact.team_name == "258-X"
        assert exact.candidates == ()
        session.commit()
        assert session.scalar(select(PiConversationModel)).team_id == "t-x"

        alias = _select(session, 3, "团队：ink")
        assert alias is not None and alias.team_name == "InK LIVE"
        session.commit()
        assert session.scalar(select(PiConversationModel)).team_id == "t-ink"

        no_access = _select(session, 4, "当前团队：其他")
        assert no_access is not None and no_access.team_name is None
        assert no_access.message == "团队不可用，请核对团队名称或联系管理员。"
