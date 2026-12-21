"""Admin web organization, permissions, anchors and audit tables."""

import sqlalchemy as sa
from alembic import op

revision = "0006_admin_web"
down_revision = "0005_pi_business"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
    )
    op.create_table(
        "users",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("feishu_open_id", sa.String(128)),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("role", sa.String(16), nullable=False, server_default="operator"),
        sa.Column("manager_id", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_key", "feishu_open_id", name="uq_users_tenant_feishu_open_id"),
    )
    op.create_index("ix_users_tenant_manager", "users", ["tenant_key", "manager_id"])

    op.create_table(
        "anchors",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("anchor_id", sa.String(64), primary_key=True),
        sa.Column("stage_name", sa.String(128), nullable=False),
        sa.Column("real_name", sa.String(128)),
        sa.Column("aliases", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
    )
    op.create_index("ix_anchors_tenant_stage", "anchors", ["tenant_key", "stage_name"])

    op.create_table(
        "team_anchors",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("team_id", sa.String(64), primary_key=True),
        sa.Column("anchor_id", sa.String(64), primary_key=True),
        sa.Column("first_live_date", sa.Date()),
        sa.Column("joined_at", sa.Date(), nullable=False),
        sa.Column("left_at", sa.Date()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
    )
    op.create_index("ix_team_anchors_tenant_anchor", "team_anchors", ["tenant_key", "anchor_id"])

    op.create_table(
        "permission_grants",
        sa.Column("grant_id", sa.String(36), primary_key=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("subject_type", sa.String(16), nullable=False),
        sa.Column("subject_id", sa.String(128), nullable=False),
        sa.Column("dataset", sa.String(32), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("team_scope_mode", sa.String(16), nullable=False, server_default="owned"),
        sa.Column("team_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(128)),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
    )
    op.create_index("ix_permission_grants_tenant_key", "permission_grants", ["tenant_key"])
    op.create_index(
        "ix_permission_grants_tenant_subject", "permission_grants",
        ["tenant_key", "subject_type", "subject_id"],
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(128)),
        sa.Column("actor_role", sa.String(16)),
        sa.Column("team_id", sa.String(64)),
        sa.Column("dataset", sa.String(32)),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("resource_type", sa.String(32)),
        sa.Column("resource_id", sa.String(128)),
        sa.Column("decision", sa.String(8), nullable=False, server_default="allow"),
        sa.Column("detail", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("created_at", sa.DateTime()),
    )
    op.create_index("ix_audit_logs_tenant_created", "audit_logs", ["tenant_key", "created_at"])
    op.create_index(
        "ix_audit_logs_tenant_actor", "audit_logs", ["tenant_key", "actor_id", "created_at"],
    )
    op.create_index(
        "ix_audit_logs_tenant_team", "audit_logs", ["tenant_key", "team_id", "created_at"],
    )

    op.create_table(
        "anchor_performance_daily",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("biz_date", sa.Date(), nullable=False),
        sa.Column("anchor_id", sa.String(64)),
        sa.Column("anchor_raw_name", sa.String(128), nullable=False),
        sa.Column("is_main_account", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("live_hours", sa.Numeric(6, 2)),
        sa.Column("wave", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("remark", sa.String(512)),
        sa.Column("source_artifact_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "biz_date", "anchor_raw_name",
            name="uq_anchor_performance_daily_raw",
        ),
    )
    op.create_index(
        "ix_anchor_perf_tenant_team_anchor_date", "anchor_performance_daily",
        ["tenant_key", "team_id", "anchor_id", "biz_date"],
    )

    op.create_table(
        "support_cycles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("anchor_id", sa.String(64), nullable=False),
        sa.Column("cycle_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("cycle_start", sa.Date(), nullable=False),
        sa.Column("cycle_end", sa.Date(), nullable=False),
        sa.Column("wave_total", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("support_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="calculated"),
        sa.Column("approver_id", sa.String(128)),
        sa.Column("approved_at", sa.DateTime()),
        sa.Column("calculated_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "anchor_id", "cycle_no", name="uq_support_cycles_scope",
        ),
    )

    op.create_table(
        "review_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("anchor_id", sa.String(64), nullable=False),
        sa.Column("window_day", sa.Integer(), nullable=False, server_default="45"),
        sa.Column("biz_date", sa.Date(), nullable=False),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(256)),
        sa.Column("metrics_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("notified_at", sa.DateTime()),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "anchor_id", "window_day", "biz_date",
            name="uq_review_decisions_scope",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_review_decisions_idempotency"),
    )

    op.add_column("pi_teams", sa.Column("owner_operator_id", sa.String(128)))
    op.add_column(
        "pi_teams",
        sa.Column("aliases", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
    )
    op.add_column("pi_teams", sa.Column("created_at", sa.DateTime()))
    op.add_column("pi_teams", sa.Column("updated_at", sa.DateTime()))


def downgrade() -> None:
    op.drop_column("pi_teams", "updated_at")
    op.drop_column("pi_teams", "created_at")
    op.drop_column("pi_teams", "aliases")
    op.drop_column("pi_teams", "owner_operator_id")
    op.drop_table("review_decisions")
    op.drop_table("support_cycles")
    op.drop_index("ix_anchor_perf_tenant_team_anchor_date", table_name="anchor_performance_daily")
    op.drop_table("anchor_performance_daily")
    op.drop_index("ix_audit_logs_tenant_team", table_name="audit_logs")
    op.drop_index("ix_audit_logs_tenant_actor", table_name="audit_logs")
    op.drop_index("ix_audit_logs_tenant_created", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index("ix_permission_grants_tenant_subject", table_name="permission_grants")
    op.drop_index("ix_permission_grants_tenant_key", table_name="permission_grants")
    op.drop_table("permission_grants")
    op.drop_index("ix_team_anchors_tenant_anchor", table_name="team_anchors")
    op.drop_table("team_anchors")
    op.drop_index("ix_anchors_tenant_stage", table_name="anchors")
    op.drop_table("anchors")
    op.drop_index("ix_users_tenant_manager", table_name="users")
    op.drop_table("users")
    op.drop_table("tenants")
