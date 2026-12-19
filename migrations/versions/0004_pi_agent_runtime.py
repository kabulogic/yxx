"""Add Pi Agent runtime, operator permissions, and artifact tracking tables.

Revision ID: 0004_pi_agent_runtime
Revises: 0003_batch_team_context
"""

import sqlalchemy as sa
from alembic import op


revision = "0004_pi_agent_runtime"
down_revision = "0003_batch_team_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "operator_permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("operator_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=False),
        sa.Column("team_scope", sa.JSON()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("effective_from", sa.DateTime()),
        sa.Column("effective_until", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "tenant_key",
            "operator_id",
            "role",
            "dataset",
            name="uq_operator_permission_scope",
        ),
    )
    op.create_index("ix_operator_permissions_tenant_key", "operator_permissions", ["tenant_key"])
    op.create_index("ix_operator_permissions_operator_id", "operator_permissions", ["operator_id"])
    op.create_index("ix_operator_permissions_dataset", "operator_permissions", ["dataset"])

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("operator_id", sa.String(length=128), nullable=False),
        sa.Column("conversation_id", sa.String(length=256), nullable=False),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("result_payload", sa.JSON()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index("ix_agent_runs_run_id", "agent_runs", ["run_id"])
    op.create_index("ix_agent_runs_tenant_key", "agent_runs", ["tenant_key"])
    op.create_index("ix_agent_runs_operator_id", "agent_runs", ["operator_id"])
    op.create_index("ix_agent_runs_conversation_id", "agent_runs", ["conversation_id"])
    op.create_index("ix_agent_runs_message_id", "agent_runs", ["message_id"])

    op.create_table(
        "tool_calls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tool_call_id", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("operator_id", sa.String(length=128), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("input_payload", sa.JSON(), nullable=False),
        sa.Column("output_payload", sa.JSON()),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tool_call_id"),
        sa.UniqueConstraint("run_id", "idempotency_key", name="uq_tool_call_idempotency"),
    )
    op.create_index("ix_tool_calls_tool_call_id", "tool_calls", ["tool_call_id"])
    op.create_index("ix_tool_calls_run_id", "tool_calls", ["run_id"])
    op.create_index("ix_tool_calls_tenant_key", "tool_calls", ["tenant_key"])
    op.create_index("ix_tool_calls_operator_id", "tool_calls", ["operator_id"])
    op.create_index("ix_tool_calls_tool_name", "tool_calls", ["tool_name"])

    op.create_table(
        "artifacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("artifact_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("team_id", sa.String(length=128)),
        sa.Column("source_message_id", sa.String(length=128), nullable=False),
        sa.Column("uploaded_by", sa.String(length=128), nullable=False),
        sa.Column("business_date", sa.Date()),
        sa.Column("artifact_type", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=128)),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("sha256", sa.String(length=128), nullable=False),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("recognition_status", sa.String(length=32), nullable=False),
        sa.Column("validation_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("artifact_id"),
    )
    op.create_index("ix_artifacts_artifact_id", "artifacts", ["artifact_id"])
    op.create_index("ix_artifacts_tenant_key", "artifacts", ["tenant_key"])
    op.create_index("ix_artifacts_team_id", "artifacts", ["team_id"])
    op.create_index("ix_artifacts_source_message_id", "artifacts", ["source_message_id"])
    op.create_index("ix_artifacts_uploaded_by", "artifacts", ["uploaded_by"])
    op.create_index("ix_artifacts_business_date", "artifacts", ["business_date"])
    op.create_index("ix_artifacts_artifact_type", "artifacts", ["artifact_type"])
    op.create_index("ix_artifacts_sha256", "artifacts", ["sha256"])

    op.create_table(
        "daily_submissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("submission_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("team_id", sa.String(length=128), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("data_group", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("received_artifact_ids", sa.JSON(), nullable=False),
        sa.Column("missing_artifact_types", sa.JSON(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("submission_id"),
        sa.UniqueConstraint(
            "tenant_key",
            "team_id",
            "business_date",
            "data_group",
            name="uq_daily_submission_scope",
        ),
    )
    op.create_index("ix_daily_submissions_submission_id", "daily_submissions", ["submission_id"])
    op.create_index("ix_daily_submissions_tenant_key", "daily_submissions", ["tenant_key"])
    op.create_index("ix_daily_submissions_team_id", "daily_submissions", ["team_id"])
    op.create_index("ix_daily_submissions_business_date", "daily_submissions", ["business_date"])
    op.create_index("ix_daily_submissions_data_group", "daily_submissions", ["data_group"])


def downgrade() -> None:
    op.drop_table("daily_submissions")
    op.drop_table("artifacts")
    op.drop_table("tool_calls")
    op.drop_table("agent_runs")
    op.drop_table("operator_permissions")
