"""Add gender and photo to anchors."""

import sqlalchemy as sa
from alembic import op

revision = "0010_anchor_gender_photo"
down_revision = "0009_team_live_room_shift"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "anchors",
        sa.Column("gender", sa.String(16), nullable=False, server_default="unknown"),
    )
    op.add_column("anchors", sa.Column("photo_data", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("anchors", "photo_data")
    op.drop_column("anchors", "gender")
