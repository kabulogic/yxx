"""Add tenant_key to legacy assets and skill_runs tables."""

import sqlalchemy as sa
from alembic import op

revision = "0016_legacy_asset_skill_tenant"
down_revision = "0015_tenant_scoping_legacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assets", sa.Column("tenant_key", sa.String(64), nullable=True))
    op.create_index("ix_assets_tenant_key", "assets", ["tenant_key"])
    op.add_column("skill_runs", sa.Column("tenant_key", sa.String(64), nullable=True))
    op.create_index("ix_skill_runs_tenant_key", "skill_runs", ["tenant_key"])
    op.execute(
        "UPDATE assets SET tenant_key = (SELECT tenant_key FROM ingest_batches "
        "WHERE ingest_batches.batch_id = assets.batch_id) WHERE tenant_key IS NULL"
    )
    op.execute(
        "UPDATE skill_runs SET tenant_key = (SELECT tenant_key FROM ingest_batches "
        "WHERE ingest_batches.batch_id = skill_runs.batch_id) WHERE tenant_key IS NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_skill_runs_tenant_key", table_name="skill_runs")
    op.drop_column("skill_runs", "tenant_key")
    op.drop_index("ix_assets_tenant_key", table_name="assets")
    op.drop_column("assets", "tenant_key")
