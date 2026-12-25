"""Add celebration threshold to notification settings."""

import sqlalchemy as sa
from alembic import op

revision = "0013_celebration_threshold"
down_revision = "0012_team_anchor_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_settings",
        sa.Column(
            "celebration_threshold", sa.BigInteger(), nullable=False, server_default="300000",
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_settings", "celebration_threshold")
