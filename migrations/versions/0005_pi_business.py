"""Persist team context, canonical Pi data and delivery state."""

import sqlalchemy as sa
from alembic import op

revision = "0005_pi_business"
down_revision = "0004_pi_agent_runtime"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pi_teams",
        sa.Column("tenant_key", sa.String(128), primary_key=True),
        sa.Column("team_id", sa.String(128), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("guarantee_sound_waves", sa.Integer()),
        sa.Column("reminder_operator_id", sa.String(128)),
        sa.Column("reminder_chat_id", sa.String(128)),
        sa.UniqueConstraint("tenant_key", "name", name="uq_pi_team_name"),
    )
    op.create_table(
        "pi_conversations",
        sa.Column("tenant_key", sa.String(128), primary_key=True),
        sa.Column("operator_id", sa.String(128), primary_key=True),
        sa.Column("conversation_id", sa.String(256), primary_key=True),
        sa.Column("team_id", sa.String(128), nullable=False),
        sa.Column("selection_order", sa.String(160), nullable=False),
        sa.Column("session_key", sa.String(128)),
        sa.Column("session_date", sa.Date()),
        sa.Column("session_order", sa.String(160)),
        sa.Column("session_expires_at", sa.DateTime()),
    )
    op.create_table(
        "pi_deliveries",
        sa.Column("delivery_id", sa.String(36), primary_key=True),
        sa.Column("tenant_key", sa.String(128), nullable=False),
        sa.Column("team_id", sa.String(128), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("message_id", sa.String(128)),
    )
    op.add_column("artifacts", sa.Column("canonical_data", sa.JSON()))
    op.add_column("artifacts", sa.Column("session_key", sa.String(128)))
    op.create_index(
        "ix_artifact_team_lookup", "artifacts",
        ["tenant_key", "team_id", "artifact_type", "business_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_artifact_team_lookup", table_name="artifacts")
    op.drop_column("artifacts", "session_key")
    op.drop_column("artifacts", "canonical_data")
    op.drop_table("pi_deliveries")
    op.drop_table("pi_conversations")
    op.drop_table("pi_teams")
