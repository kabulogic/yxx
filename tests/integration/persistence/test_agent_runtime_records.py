from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.persistence.models import Base
from feishu_ops.persistence.repositories import (
    AgentRunRepository,
    ArtifactRepository,
    DailySubmissionRepository,
    ToolCallRepository,
)


def session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def test_agent_run_and_tool_call_are_idempotently_addressable() -> None:
    factory = session_factory()
    with factory() as session:
        run = AgentRunRepository(session).create(
            run_id="run-1",
            tenant_key="tenant-1",
            operator_id="ou-1",
            conversation_id="tenant-1:p2p:ou-1",
            message_id="om-1",
            request_payload={"message": "分析"},
        )
        ToolCallRepository(session).create(
            tool_call_id="tool-call-1",
            run_id=run.run_id,
            tenant_key="tenant-1",
            operator_id="ou-1",
            tool_name="understand_artifact",
            idempotency_key="message-1:artifact-1",
            input_payload={"artifact_id": "artifact-1"},
        )

        assert AgentRunRepository(session).get("run-1").operator_id == "ou-1"
        assert (
            ToolCallRepository(session)
            .get_by_idempotency("run-1", "message-1:artifact-1")
            .tool_name
            == "understand_artifact"
        )


def test_artifact_and_daily_submission_are_persisted() -> None:
    factory = session_factory()
    with factory() as session:
        artifact = ArtifactRepository(session).create(
            artifact_id="artifact-1",
            tenant_key="tenant-1",
            source_message_id="om-1",
            uploaded_by="ou-1",
            artifact_type="performance_csv",
            file_name="performance.csv",
            sha256="hash-1",
            object_key="artifacts/hash-1/performance.csv",
            team_id="team-1",
            business_date=date(2026, 12, 19),
            content_type="text/csv",
            size_bytes=120,
        )
        submission = DailySubmissionRepository(session).upsert(
            submission_id="submission-1",
            tenant_key="tenant-1",
            team_id="team-1",
            business_date=date(2026, 12, 19),
            data_group="performance",
            status="validated",
            received_artifact_ids=[artifact.artifact_id],
            missing_artifact_types=[],
        )

        assert ArtifactRepository(session).get("artifact-1").uploaded_by == "ou-1"
        assert submission.status == "validated"
        assert submission.received_artifact_ids == ["artifact-1"]
