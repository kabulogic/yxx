"""Add anchor-level first live date and backfill from team relationships."""

import sqlalchemy as sa
from alembic import op

revision = "0017_anchor_first_live_date"
down_revision = "0016_legacy_asset_skill_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("anchors", sa.Column("first_live_date", sa.Date(), nullable=True))
    op.execute(
        "UPDATE anchors SET first_live_date = ("
        "SELECT MIN(team_anchors.first_live_date) FROM team_anchors "
        "WHERE team_anchors.tenant_key = anchors.tenant_key "
        "AND team_anchors.anchor_id = anchors.anchor_id "
        "AND team_anchors.first_live_date IS NOT NULL"
        ") WHERE first_live_date IS NULL"
    )


def downgrade() -> None:
    op.drop_column("anchors", "first_live_date")
