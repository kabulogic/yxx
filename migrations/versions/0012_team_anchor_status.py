"""Add status and transfer target to team anchors."""

import sqlalchemy as sa
from alembic import op

revision = "0012_team_anchor_status"
down_revision = "0011_notification_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "team_anchors",
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
    )
    op.add_column(
        "team_anchors",
        sa.Column("transfer_team_id", sa.String(64), nullable=True),
    )
    op.execute("UPDATE team_anchors SET status = 'terminated' WHERE is_active = FALSE")


def downgrade() -> None:
    op.drop_column("team_anchors", "transfer_team_id")
    op.drop_column("team_anchors", "status")
