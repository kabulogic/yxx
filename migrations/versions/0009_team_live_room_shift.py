"""Add live room and shift to teams."""

import sqlalchemy as sa
from alembic import op

revision = "0009_team_live_room_shift"
down_revision = "0008_widen_artifact_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pi_teams", sa.Column("live_room", sa.String(128), nullable=True))
    op.add_column("pi_teams", sa.Column("shift", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("pi_teams", "shift")
    op.drop_column("pi_teams", "live_room")
