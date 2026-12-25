"""Add notification settings table."""

import sqlalchemy as sa
from alembic import op

revision = "0011_notification_settings"
down_revision = "0010_anchor_gender_photo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_settings",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("management_chat_id", sa.String(128), nullable=True),
        sa.Column("management_chat_name", sa.String(256), nullable=True),
        sa.Column("updated_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("notification_settings")
