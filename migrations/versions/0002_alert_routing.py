"""Add operator identity and alert routing records."""

import sqlalchemy as sa
from alembic import op

revision = "0002_alert_routing"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingest_batches",
        sa.Column("operator_open_id", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ix_ingest_batches_operator_open_id",
        "ingest_batches",
        ["operator_open_id"],
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("batch_id", sa.String(length=128), nullable=False),
        sa.Column("skill_name", sa.String(length=128), nullable=False),
        sa.Column("subject_id", sa.String(length=128)),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("owner_open_id", sa.String(length=128)),
        sa.Column("management_chat_id", sa.String(length=128)),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("message_id", sa.String(length=128)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_alerts_batch_id", "alerts", ["batch_id"])


def downgrade() -> None:
    op.drop_index("ix_alerts_batch_id", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_ingest_batches_operator_open_id", table_name="ingest_batches")
    op.drop_column("ingest_batches", "operator_open_id")
