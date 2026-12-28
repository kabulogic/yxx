from unittest.mock import patch

from lark_oapi.api.application.v6 import P2ApplicationBotMenuV6
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.core.json import JSON
from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTrigger
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.config import Settings
from feishu_ops.delivery.pi_cards import team_upload_form
from feishu_ops.integrations.feishu.apps import FeishuAppCredentials
from feishu_ops.integrations.feishu.long_connection import LongConnectionListener, event_to_envelope
from feishu_ops.persistence.models import ArtifactModel, Base, PiConversationModel, PiTeamModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository


def test_long_connection_event_is_converted_to_event_envelope() -> None:
    event = P2ImMessageReceiveV1(
        {
            "schema": "2.0",
            "header": {
                "event_id": "event-1",
                "event_type": "im.message.receive_v1",
                "app_id": "app-1",
                "tenant_key": "tenant-1",
            },
            "event": {
                "sender": {
                    "sender_id": {"open_id": "ou-1"},
                    "sender_type": "user",
                    "tenant_key": "tenant-1",
                },
                "message": {
                    "message_id": "message-1",
                    "chat_id": "chat-1",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": '{"text":"hello"}',
                },
            },
        }
    )

    envelope = event_to_envelope(event)

    assert envelope.message_id == "message-1"
    assert envelope.chat_id == "chat-1"
    assert envelope.sender_open_id == "ou-1"


def test_upload_menu_enqueues_form_for_clicking_user() -> None:
    listener = LongConnectionListener(
        Settings(), sessionmaker(),
        apps=[FeishuAppCredentials("app-1", "secret-1", None, "tenant")],
    )
    click = P2ApplicationBotMenuV6({
        "header": {"app_id": "app-1", "tenant_key": "tenant-1", "event_id": "menu-1"},
        "event": {"event_key": "upload_materials", "operator": {"operator_id": {"open_id": "ou-1"}}},
    })
    with patch("feishu_ops.integrations.feishu.long_connection.celery_app.send_task") as enqueue:
        listener.handle_bot_menu(click)
    enqueue.assert_called_once_with("feishu_ops.send_upload_form", args=["tenant-1", "ou-1", "menu-1"])


def test_upload_team_form_saves_scoped_team_and_updates_original_card() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(PiTeamModel(tenant_key="tenant-1", team_id="t1", name="星光团"))
    with sessions() as session:
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-1", "operator", "artifact", ["analyze"], ["t1"])
        permissions.grant("tenant-1", "ou-1", "operator", "screenshots", ["write"], ["t1"])

    listener = LongConnectionListener(
        Settings(), sessions,
        apps=[FeishuAppCredentials("app-1", "secret-1", None, "tenant")],
    )
    fields = team_upload_form("ou-1")["body"]["elements"][-1]["elements"]
    action = fields[1]["value"]

    def submit(actor: str, team: str) -> P2CardActionTrigger:
        return P2CardActionTrigger({
            "header": {
                "app_id": "app-1", "tenant_key": "tenant-1", "event_id": "form-1",
                "create_time": "1797660001234000",
            },
            "event": {
                "operator": {"open_id": actor}, "context": {"open_chat_id": "oc-1"},
                "action": {"value": action, "form_value": {fields[0]["name"]: team}},
            },
        })

    assert listener.handle_card_action(submit("ou-other", "星光团")).toast.type == "error"
    assert listener.handle_card_action(submit("ou-1", "另一个团队")).toast.type == "error"
    with sessions() as session:
        assert session.scalar(select(PiConversationModel)) is None

    result = listener.handle_card_action(submit("ou-1", "星光团"))
    assert result.card.type == "raw"
    serialized = JSON.marshal(result, indent=None)
    assert "上传素材" in serialized and "单场截图" in serialized and "业绩表" not in serialized
    with sessions() as session:
        selection = session.scalar(select(PiConversationModel))
        assert selection.conversation_id == "tenant-1:p2p:ou-1"
        assert selection.team_id == "t1"
        assert selection.selection_order == "0001797660001234:form-1"


def test_performance_preview_confirm_enqueues_worker_task() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(ArtifactModel(
            artifact_id="artifact-preview", tenant_key="tenant-1", team_id="t1",
            source_message_id="om-1", uploaded_by="ou-1",
            artifact_type="performance_csv", file_name="p.csv",
            sha256="hash", object_key="tenants/x/artifacts/y",
            recognition_status="recognized", validation_status="pending_confirmation",
            canonical_data={"preview": {"owner_open_id": "ou-1"}},
        ))
    listener = LongConnectionListener(
        Settings(), sessions,
        apps=[FeishuAppCredentials("app-1", "secret-1", "tenant-1", "tenant")],
    )

    def action(owner: str) -> P2CardActionTrigger:
        return P2CardActionTrigger({
            "header": {
                "app_id": "app-1", "tenant_key": "tenant-1", "event_id": "ev-confirm",
            },
            "event": {
                "operator": {"open_id": "ou-1"},
                "action": {"value": {
                    "action": "confirm_performance_import",
                    "artifact_id": "artifact-preview", "team_id": "t1",
                    "owner_open_id": owner,
                }},
            },
        })

    with patch("feishu_ops.integrations.feishu.long_connection.celery_app.send_task") as enqueue:
        denied = listener.handle_card_action(action("ou-other"))
        assert denied.toast.type == "error"
        enqueue.assert_not_called()
        confirmed = listener.handle_card_action(action("ou-1"))
        assert confirmed.toast.type == "info"
        enqueue.assert_called_once_with(
            "feishu_ops.confirm_performance_import",
            args=["tenant-1", "t1", "artifact-preview", "ou-1", "ev-confirm"],
        )


def test_upload_team_form_lists_ambiguous_matches_and_asks_again() -> None:
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add_all([
            PiTeamModel(tenant_key="tenant-1", team_id="t-x", name="258-X"),
            PiTeamModel(tenant_key="tenant-1", team_id="t-y", name="258-Y"),
        ])
    with sessions() as session:
        permissions = OperatorPermissionRepository(session)
        permissions.grant("tenant-1", "ou-1", "operator", "artifact", ["analyze"], ["t-x", "t-y"])
    listener = LongConnectionListener(
        Settings(), sessions,
        apps=[FeishuAppCredentials("app-1", "secret-1", None, "tenant")],
    )
    fields = team_upload_form("ou-1")["body"]["elements"][-1]["elements"]
    action = fields[1]["value"]

    def submit(team: str) -> P2CardActionTrigger:
        return P2CardActionTrigger({
            "header": {
                "app_id": "app-1", "tenant_key": "tenant-1", "event_id": "form-ambiguous",
                "create_time": "1797660001234000",
            },
            "event": {
                "operator": {"open_id": "ou-1"}, "context": {"open_chat_id": "oc-1"},
                "action": {"value": action, "form_value": {fields[0]["name"]: team}},
            },
        })

    ambiguous = listener.handle_card_action(submit("258"))
    assert ambiguous.card.type == "raw"
    serialized = JSON.marshal(ambiguous, indent=None)
    assert "请选择团队" in serialized and "258-X" in serialized and "258-Y" in serialized
    with sessions() as session:
        assert session.scalar(select(PiConversationModel)) is None

    exact = listener.handle_card_action(submit("258-X"))
    assert exact.card.type == "raw"
    assert "团队已确认" in JSON.marshal(exact, indent=None)
    with sessions() as session:
        assert session.scalar(select(PiConversationModel)).team_id == "t-x"
