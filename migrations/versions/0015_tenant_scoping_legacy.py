"""Add tenant_key to legacy message_events and alerts tables."""

import sqlalchemy as sa
from alembic import op

revision = "0015_tenant_scoping_legacy"
down_revision = "0014_feishu_tenant_apps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("message_events", sa.Column("tenant_key", sa.String(64), nullable=True))
    op.create_index("ix_message_events_tenant_key", "message_events", ["tenant_key"])
    op.add_column("alerts", sa.Column("tenant_key", sa.String(64), nullable=True))
    op.create_index("ix_alerts_tenant_key", "alerts", ["tenant_key"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "UPDATE message_events SET tenant_key = payload->'header'->>'tenant_key' "
            "WHERE tenant_key IS NULL"
        )
    op.execute(
        "UPDATE alerts SET tenant_key = (SELECT tenant_key FROM ingest_batches "
        "WHERE ingest_batches.batch_id = alerts.batch_id) WHERE tenant_key IS NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_alerts_tenant_key", table_name="alerts")
    op.drop_column("alerts", "tenant_key")
    op.drop_index("ix_message_events_tenant_key", table_name="message_events")
    op.drop_column("message_events", "tenant_key")
