"""Add per-tenant Feishu self-built app credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0014_feishu_tenant_apps"
down_revision = "0013_celebration_threshold"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feishu_tenant_apps",
        sa.Column("tenant_key", sa.String(64), primary_key=True),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("app_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("app_id", name="uq_feishu_tenant_apps_app_id"),
    )


def downgrade() -> None:
    op.drop_table("feishu_tenant_apps")
