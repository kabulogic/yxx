"""Widen artifact id columns for long archive ids."""

import sqlalchemy as sa
from alembic import op

revision = "0008_widen_artifact_ids"
down_revision = "0007_operations_skills"
branch_labels = None
depends_on = None

TABLES = {
    "anchor_performance_daily": "source_artifact_id",
    "daily_session_list": "source_artifact_id",
    "session_traffic_detail": "source_artifact_id",
    "performance_daily_summary": "source_artifact_id",
    "fan_ingest_staging": "artifact_id",
    "fan_like_reward_log": "artifact_id",
    "fan_first_gift_log": "artifact_id",
}


def upgrade() -> None:
    for table, column in TABLES.items():
        op.alter_column(
            table,
            column,
            existing_type=sa.String(64),
            type_=sa.String(128),
            existing_nullable=table != "fan_ingest_staging",
        )


def downgrade() -> None:
    for table, column in TABLES.items():
        op.alter_column(
            table,
            column,
            existing_type=sa.String(128),
            type_=sa.String(64),
            existing_nullable=table != "fan_ingest_staging",
        )
