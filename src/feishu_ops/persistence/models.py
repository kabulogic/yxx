from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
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
    tenant_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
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
    tenant_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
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
    tenant_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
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
    tenant_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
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
    live_room: Mapped[str | None] = mapped_column(String(128), nullable=True)
    shift: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)
    guarantee_sound_waves: Mapped[int | None] = mapped_column(nullable=True)
    reminder_operator_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reminder_chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    owner_operator_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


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


class TenantModel(Base):
    __tablename__ = "tenants"

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class UserModel(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_key", "feishu_open_id", name="uq_users_tenant_feishu_open_id"),
        Index("ix_users_tenant_manager", "tenant_key", "manager_id"),
    )

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    feishu_open_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16), default="operator")
    manager_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AnchorModel(Base):
    __tablename__ = "anchors"
    __table_args__ = (Index("ix_anchors_tenant_stage", "tenant_key", "stage_name"),)

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    anchor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stage_name: Mapped[str] = mapped_column(String(128))
    real_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    gender: Mapped[str] = mapped_column(String(16), default="unknown")
    photo_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_live_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TeamAnchorModel(Base):
    __tablename__ = "team_anchors"
    __table_args__ = (Index("ix_team_anchors_tenant_anchor", "tenant_key", "anchor_id"),)

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    anchor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_live_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    joined_at: Mapped[date] = mapped_column(Date, default=date.today)
    left_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    transfer_team_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PermissionGrantModel(Base):
    __tablename__ = "permission_grants"
    __table_args__ = (
        Index("ix_permission_grants_tenant_subject", "tenant_key", "subject_type", "subject_id"),
    )

    grant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64), index=True)
    subject_type: Mapped[str] = mapped_column(String(16))
    subject_id: Mapped[str] = mapped_column(String(128))
    dataset: Mapped[str] = mapped_column(String(32))
    actions: Mapped[list[str]] = mapped_column(JSON, default=list)
    team_scope_mode: Mapped[str] = mapped_column(String(16), default="owned")
    team_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AuditLogModel(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_tenant_created", "tenant_key", "created_at"),
        Index("ix_audit_logs_tenant_actor", "tenant_key", "actor_id", "created_at"),
        Index("ix_audit_logs_tenant_team", "tenant_key", "team_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    team_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(32))
    resource_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision: Mapped[str] = mapped_column(String(8), default="allow")
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class AnchorPerformanceDailyModel(Base):
    __tablename__ = "anchor_performance_daily"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "biz_date", "anchor_raw_name",
            name="uq_anchor_performance_daily_raw",
        ),
        Index("ix_anchor_perf_tenant_team_anchor_date", "tenant_key", "team_id", "anchor_id", "biz_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    biz_date: Mapped[date] = mapped_column(Date)
    anchor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    anchor_raw_name: Mapped[str] = mapped_column(String(128))
    is_main_account: Mapped[bool] = mapped_column(default=False)
    live_hours: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    wave: Mapped[int] = mapped_column(BigInteger, default=0)
    remark: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class SupportCycleModel(Base):
    __tablename__ = "support_cycles"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "anchor_id", "cycle_no",
            name="uq_support_cycles_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    anchor_id: Mapped[str] = mapped_column(String(64))
    cycle_no: Mapped[int] = mapped_column(default=1)
    cycle_start: Mapped[date] = mapped_column(Date)
    cycle_end: Mapped[date] = mapped_column(Date)
    wave_total: Mapped[int] = mapped_column(BigInteger, default=0)
    support_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    tier: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="calculated")
    approver_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    calculated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ReviewDecisionModel(Base):
    __tablename__ = "review_decisions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "anchor_id", "window_day", "biz_date",
            name="uq_review_decisions_scope",
        ),
        UniqueConstraint("idempotency_key", name="uq_review_decisions_idempotency"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    anchor_id: Mapped[str] = mapped_column(String(64))
    window_day: Mapped[int] = mapped_column(default=45)
    biz_date: Mapped[date] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    metrics_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class DailySessionListModel(Base):
    __tablename__ = "daily_session_list"
    __table_args__ = (
        UniqueConstraint("tenant_key", "team_id", "start_time", name="uq_daily_session_list_start"),
        Index("ix_daily_session_list_lookup", "tenant_key", "team_id", "biz_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    biz_date: Mapped[date] = mapped_column(Date)
    room_title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_sec: Mapped[int] = mapped_column(default=0)
    exposure_users: Mapped[int] = mapped_column(BigInteger, default=0)
    exposure_count: Mapped[int] = mapped_column(BigInteger, default=0)
    enter_users: Mapped[int] = mapped_column(default=0)
    enter_count: Mapped[int] = mapped_column(default=0)
    gift_users: Mapped[int] = mapped_column(default=0)
    gift_count: Mapped[int] = mapped_column(default=0)
    avg_watch_sec: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    pk_count: Mapped[int] = mapped_column(default=0)
    new_fans: Mapped[int] = mapped_column(default=0)
    wave: Mapped[int] = mapped_column(BigInteger, default=0)
    cover_click_rate: Mapped[float] = mapped_column(Numeric(8, 4), default=0)
    client_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acu: Mapped[int | None] = mapped_column(nullable=True)
    comment_users: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(BigInteger, default=0)
    source_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class SessionTrafficDetailModel(Base):
    __tablename__ = "session_traffic_detail"
    __table_args__ = (
        UniqueConstraint("tenant_key", "team_id", "session_id", name="uq_session_traffic_detail"),
        Index("ix_session_traffic_detail_date", "tenant_key", "team_id", "session_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[str] = mapped_column(String(128))
    session_date: Mapped[date] = mapped_column(Date)
    room_title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    session_pass_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    agent_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_sec: Mapped[int] = mapped_column(default=0)
    wave_income: Mapped[int] = mapped_column(BigInteger, default=0)
    gift_users: Mapped[int] = mapped_column(default=0)
    gift_rate: Mapped[float | None] = mapped_column(Numeric(8, 4), nullable=True)
    member_income: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    star_guard_income: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    exposure_users: Mapped[int] = mapped_column(BigInteger, default=0)
    enter_users: Mapped[int] = mapped_column(default=0)
    enter_rate: Mapped[float | None] = mapped_column(Numeric(8, 4), nullable=True)
    avg_online_users: Mapped[int | None] = mapped_column(nullable=True)
    peak_online_users: Mapped[int | None] = mapped_column(nullable=True)
    avg_watch_minutes: Mapped[float | None] = mapped_column(Numeric(8, 2), nullable=True)
    comment_users: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(BigInteger, default=0)
    new_fans: Mapped[int] = mapped_column(default=0)
    share_count: Mapped[int] = mapped_column(default=0)
    join_fan_club_users: Mapped[int] = mapped_column(default=0)
    compare_last_7_sessions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class FanIdentityMapModel(Base):
    __tablename__ = "fan_identity_map"
    __table_args__ = (
        UniqueConstraint("tenant_key", "platform_user_id", name="uq_fan_identity_platform"),
        Index("ix_fan_identity_nickname", "tenant_key", "nickname_hash"),
    )

    fan_uid: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    platform_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    latest_nickname: Mapped[str] = mapped_column(String(256))
    nickname_aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    nickname_hash: Mapped[str] = mapped_column(String(128))
    gender: Mapped[str] = mapped_column(String(16), default="unknown")
    age: Mapped[int | None] = mapped_column(nullable=True)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_fan: Mapped[bool] = mapped_column(default=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class FanIngestStagingModel(Base):
    __tablename__ = "fan_ingest_staging"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "session_id", "source_tab", "rank_no", "nickname",
            name="uq_fan_ingest_staging",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    artifact_id: Mapped[str] = mapped_column(String(128))
    session_id: Mapped[str] = mapped_column(String(128))
    session_date: Mapped[date] = mapped_column(Date)
    source_tab: Mapped[str] = mapped_column(String(16))
    rank_no: Mapped[int] = mapped_column(default=0)
    raw_page_no: Mapped[int | None] = mapped_column(nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nickname: Mapped[str] = mapped_column(String(256))
    is_nickname_truncated: Mapped[bool] = mapped_column(default=False)
    wealth_level: Mapped[int | None] = mapped_column(nullable=True)
    is_level_hidden: Mapped[bool] = mapped_column(default=False)
    contribution_value: Mapped[int] = mapped_column(BigInteger, default=0)
    watch_minutes: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(BigInteger, default=0)
    comment_count: Mapped[int | None] = mapped_column(nullable=True)
    accompany_days_15d: Mapped[int] = mapped_column(default=0)
    accompany_total_15d: Mapped[int] = mapped_column(default=0)
    gender: Mapped[str] = mapped_column(String(16), default="unknown")
    age: Mapped[int | None] = mapped_column(nullable=True)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_fan: Mapped[bool] = mapped_column(default=False)
    activity_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    ocr_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="staged")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class _FanLogFields:
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[str] = mapped_column(String(128))
    session_date: Mapped[date] = mapped_column(Date)
    artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_tab: Mapped[str] = mapped_column(String(16))
    fan_uid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    rank_no: Mapped[int] = mapped_column(default=0)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nickname: Mapped[str] = mapped_column(String(256))
    is_nickname_truncated: Mapped[bool] = mapped_column(default=False)
    wealth_level: Mapped[int | None] = mapped_column(nullable=True)
    is_level_hidden: Mapped[bool] = mapped_column(default=False)
    contribution_value: Mapped[int] = mapped_column(BigInteger, default=0)
    watch_minutes: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(BigInteger, default=0)
    comment_count: Mapped[int | None] = mapped_column(nullable=True)
    accompany_days_15d: Mapped[int] = mapped_column(default=0)
    accompany_total_15d: Mapped[int] = mapped_column(default=0)
    gender: Mapped[str] = mapped_column(String(16), default="unknown")
    age: Mapped[int | None] = mapped_column(nullable=True)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_fan: Mapped[bool] = mapped_column(default=False)
    activity_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class FanLikeRewardLogModel(_FanLogFields, Base):
    __tablename__ = "fan_like_reward_log"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "session_id", "rank_no", "nickname",
            name="uq_fan_like_reward_log",
        ),
        Index("ix_fan_like_reward_lookup", "tenant_key", "team_id", "fan_uid", "session_date"),
    )


class FanFirstGiftLogModel(_FanLogFields, Base):
    __tablename__ = "fan_first_gift_log"
    __table_args__ = (
        UniqueConstraint(
            "tenant_key", "team_id", "session_id", "rank_no", "nickname",
            name="uq_fan_first_gift_log",
        ),
        Index("ix_fan_first_gift_lookup", "tenant_key", "team_id", "fan_uid", "session_date"),
    )


class PerformanceDailySummaryModel(Base):
    __tablename__ = "performance_daily_summary"
    __table_args__ = (
        UniqueConstraint("tenant_key", "team_id", "biz_date", name="uq_performance_daily_summary"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_key: Mapped[str] = mapped_column(String(64))
    team_id: Mapped[str] = mapped_column(String(64))
    biz_date: Mapped[date] = mapped_column(Date)
    live_hours: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    total_wave: Mapped[int] = mapped_column(BigInteger, default=0)
    main_account_wave: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    remark_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    guarantee_target_wave: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    risk_level: Mapped[str] = mapped_column(String(8), default="green")
    source_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class NotificationSettingModel(Base):
    __tablename__ = "notification_settings"

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    management_chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    management_chat_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    celebration_threshold: Mapped[int] = mapped_column(BigInteger, default=300000)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class FeishuTenantAppModel(Base):
    """Per-tenant Feishu self-built app credentials (encrypted at rest)."""

    __tablename__ = "feishu_tenant_apps"
    __table_args__ = (UniqueConstraint("app_id", name="uq_feishu_tenant_apps_app_id"),)

    tenant_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(128))
    app_secret_encrypted: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
