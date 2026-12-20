from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from feishu_ops.domain.enums import BatchStatus


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    return datetime.now(UTC)


class MessageEventModel(Base):
    __tablename__ = "message_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class BatchModel(Base):
    __tablename__ = "ingest_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    chat_id: Mapped[str] = mapped_column(String(128), index=True)
    operator_open_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    team_name: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)
    team_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    team_status: Mapped[str] = mapped_column(String(32), default="pending")
    report_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default=BatchStatus.COLLECTING.value)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AssetModel(Base):
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("batch_id", "file_hash", name="uq_asset_batch_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(128), index=True)
    message_id: Mapped[str] = mapped_column(String(128), index=True)
    resource_key: Mapped[str] = mapped_column(String(256))
    file_name: Mapped[str] = mapped_column(String(512))
    file_type: Mapped[str] = mapped_column(String(64))
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    object_key: Mapped[str] = mapped_column(String(1024))
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class SkillRunModel(Base):
    __tablename__ = "skill_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(128), index=True)
    skill_name: Mapped[str] = mapped_column(String(128))
    skill_version: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class AlertModel(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(128), index=True)
    skill_name: Mapped[str] = mapped_column(String(128))
    subject_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(32))
    owner_open_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    management_chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="open")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class OperatorPermissionModel(Base):
    __tablename__ = "operator_permissions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key",
            "operator_id",
            "role",
            "dataset",
            name="uq_operator_permission_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    operator_id: Mapped[str] = mapped_column(String(128), index=True)
    role: Mapped[str] = mapped_column(String(64))
    dataset: Mapped[str] = mapped_column(String(128), index=True)
    actions: Mapped[list[str]] = mapped_column(JSON)
    team_scope: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    active: Mapped[bool] = mapped_column(default=True)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    effective_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AgentRunModel(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    operator_id: Mapped[str] = mapped_column(String(128), index=True)
    conversation_id: Mapped[str] = mapped_column(String(256), index=True)
    message_id: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(32), default="created")
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ToolCallModel(Base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        UniqueConstraint("run_id", "idempotency_key", name="uq_tool_call_idempotency"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tool_call_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    run_id: Mapped[str] = mapped_column(String(128), index=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    operator_id: Mapped[str] = mapped_column(String(128), index=True)
    tool_name: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued")
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    output_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    attempt: Mapped[int] = mapped_column(default=1)
    idempotency_key: Mapped[str] = mapped_column(String(256))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ArtifactModel(Base):
    __tablename__ = "artifacts"
    __table_args__ = (Index("ix_artifact_team_lookup", "tenant_key", "team_id", "artifact_type", "business_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    team_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    source_message_id: Mapped[str] = mapped_column(String(128), index=True)
    uploaded_by: Mapped[str] = mapped_column(String(128), index=True)
    business_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    artifact_type: Mapped[str] = mapped_column(String(64), index=True)
    file_name: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(nullable=True)
    sha256: Mapped[str] = mapped_column(String(128), index=True)
    object_key: Mapped[str] = mapped_column(String(1024))
    recognition_status: Mapped[str] = mapped_column(String(32), default="pending")
    validation_status: Mapped[str] = mapped_column(String(32), default="pending")
    canonical_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    session_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class DailySubmissionModel(Base):
    __tablename__ = "daily_submissions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key",
            "team_id",
            "business_date",
            "data_group",
            name="uq_daily_submission_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    tenant_key: Mapped[str] = mapped_column(String(128), index=True)
    team_id: Mapped[str] = mapped_column(String(128), index=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    data_group: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="missing")
    received_artifact_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    missing_artifact_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PiTeamModel(Base):
    __tablename__ = "pi_teams"
    __table_args__ = (UniqueConstraint("tenant_key", "name", name="uq_pi_team_name"),)

    tenant_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    active: Mapped[bool] = mapped_column(default=True)
    guarantee_sound_waves: Mapped[int | None] = mapped_column(nullable=True)
    reminder_operator_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reminder_chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)


class PiConversationModel(Base):
    __tablename__ = "pi_conversations"

    tenant_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    operator_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(128))
    selection_order: Mapped[str] = mapped_column(String(160))
    session_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    session_order: Mapped[str | None] = mapped_column(String(160), nullable=True)
    session_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PiDeliveryModel(Base):
    __tablename__ = "pi_deliveries"

    delivery_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(128))
    team_id: Mapped[str] = mapped_column(String(128))
    business_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
