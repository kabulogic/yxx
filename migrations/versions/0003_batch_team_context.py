"""Add explicit team context to analysis batches."""

import sqlalchemy as sa
from alembic import op

revision = "0003_batch_team_context"
down_revision = "0002_alert_routing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingest_batches", sa.Column("team_name", sa.String(length=256), nullable=True))
    op.add_column("ingest_batches", sa.Column("team_source", sa.String(length=32), nullable=True))
    op.add_column(
        "ingest_batches",
        sa.Column("team_status", sa.String(length=32), nullable=False, server_default="pending"),
    )
    op.create_index("ix_ingest_batches_team_name", "ingest_batches", ["team_name"])


def downgrade() -> None:
    op.drop_index("ix_ingest_batches_team_name", table_name="ingest_batches")
    op.drop_column("ingest_batches", "team_status")
    op.drop_column("ingest_batches", "team_source")
    op.drop_column("ingest_batches", "team_name")
