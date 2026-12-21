"""Operations skill canonical tables."""

import sqlalchemy as sa
from alembic import op

revision = "0007_operations_skills"
down_revision = "0006_admin_web"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_session_list",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("biz_date", sa.Date(), nullable=False),
        sa.Column("room_title", sa.String(256)),
        sa.Column("start_time", sa.DateTime(), nullable=False),
        sa.Column("end_time", sa.DateTime()),
        sa.Column("duration_sec", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("exposure_users", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("exposure_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("enter_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gift_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gift_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("avg_watch_sec", sa.Numeric(10, 2)),
        sa.Column("pk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("new_fans", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("wave", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cover_click_rate", sa.Numeric(8, 4), nullable=False, server_default="0"),
        sa.Column("client_type", sa.String(32)),
        sa.Column("acu", sa.Integer()),
        sa.Column("comment_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("like_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("source_artifact_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "start_time", name="uq_daily_session_list_start",
        ),
    )
    op.create_index(
        "ix_daily_session_list_lookup", "daily_session_list",
        ["tenant_key", "team_id", "biz_date"],
    )

    op.create_table(
        "session_traffic_detail",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("room_title", sa.String(256)),
        sa.Column("session_pass_status", sa.String(16)),
        sa.Column("agent_name", sa.String(128)),
        sa.Column("start_time", sa.DateTime(), nullable=False),
        sa.Column("end_time", sa.DateTime()),
        sa.Column("duration_text", sa.String(64)),
        sa.Column("duration_sec", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("wave_income", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("gift_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gift_rate", sa.Numeric(8, 4)),
        sa.Column("member_income", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("star_guard_income", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("exposure_users", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("enter_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enter_rate", sa.Numeric(8, 4)),
        sa.Column("avg_online_users", sa.Integer()),
        sa.Column("peak_online_users", sa.Integer()),
        sa.Column("avg_watch_minutes", sa.Numeric(8, 2)),
        sa.Column("comment_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("like_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("new_fans", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("share_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("join_fan_club_users", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("compare_last_7_sessions", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("source_artifact_id", sa.String(64)),
        sa.Column("confidence", sa.Numeric(4, 3)),
        sa.Column("confirmed_by", sa.String(128)),
        sa.Column("confirmed_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "session_id", name="uq_session_traffic_detail",
        ),
    )
    op.create_index(
        "ix_session_traffic_detail_date", "session_traffic_detail",
        ["tenant_key", "team_id", "session_date"],
    )

    op.create_table(
        "fan_identity_map",
        sa.Column("fan_uid", sa.String(36), primary_key=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("platform_user_id", sa.String(128)),
        sa.Column("latest_nickname", sa.String(256), nullable=False),
        sa.Column("nickname_aliases", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("nickname_hash", sa.String(128), nullable=False),
        sa.Column("gender", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("age", sa.Integer()),
        sa.Column("region", sa.String(128)),
        sa.Column("is_fan", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("first_seen_at", sa.DateTime()),
        sa.Column("last_seen_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_key", "platform_user_id", name="uq_fan_identity_platform"),
    )
    op.create_index("ix_fan_identity_nickname", "fan_identity_map", ["tenant_key", "nickname_hash"])

    op.create_table(
        "fan_ingest_staging",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("artifact_id", sa.String(64), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("source_tab", sa.String(16), nullable=False),
        sa.Column("rank_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("raw_page_no", sa.Integer()),
        sa.Column("user_id", sa.String(128)),
        sa.Column("nickname", sa.String(256), nullable=False),
        sa.Column("is_nickname_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("wealth_level", sa.Integer()),
        sa.Column("is_level_hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contribution_value", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("watch_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("like_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("comment_count", sa.Integer()),
        sa.Column("accompany_days_15d", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("accompany_total_15d", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gender", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("age", sa.Integer()),
        sa.Column("region", sa.String(128)),
        sa.Column("is_fan", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("activity_tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("ocr_confidence", sa.Numeric(4, 3)),
        sa.Column("status", sa.String(16), nullable=False, server_default="staged"),
        sa.Column("created_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "session_id", "source_tab", "rank_no", "nickname",
            name="uq_fan_ingest_staging",
        ),
    )

    for table, unique_name, index_name in (
        ("fan_like_reward_log", "uq_fan_like_reward_log", "ix_fan_like_reward_lookup"),
        ("fan_first_gift_log", "uq_fan_first_gift_log", "ix_fan_first_gift_lookup"),
    ):
        op.create_table(
            table,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_key", sa.String(64), nullable=False),
            sa.Column("team_id", sa.String(64), nullable=False),
            sa.Column("session_id", sa.String(128), nullable=False),
            sa.Column("session_date", sa.Date(), nullable=False),
            sa.Column("artifact_id", sa.String(64)),
            sa.Column("source_tab", sa.String(16), nullable=False),
            sa.Column("fan_uid", sa.String(36)),
            sa.Column("rank_no", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("user_id", sa.String(128)),
            sa.Column("nickname", sa.String(256), nullable=False),
            sa.Column("is_nickname_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("wealth_level", sa.Integer()),
            sa.Column("is_level_hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("contribution_value", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("watch_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("like_count", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("comment_count", sa.Integer()),
            sa.Column("accompany_days_15d", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("accompany_total_15d", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("gender", sa.String(16), nullable=False, server_default="unknown"),
            sa.Column("age", sa.Integer()),
            sa.Column("region", sa.String(128)),
            sa.Column("is_fan", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("activity_tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
            sa.Column("created_at", sa.DateTime()),
            sa.UniqueConstraint(
                "tenant_key", "team_id", "session_id", "rank_no", "nickname", name=unique_name,
            ),
        )
        op.create_index(
            index_name, table, ["tenant_key", "team_id", "fan_uid", "session_date"],
        )

    op.create_table(
        "performance_daily_summary",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_key", sa.String(64), nullable=False),
        sa.Column("team_id", sa.String(64), nullable=False),
        sa.Column("biz_date", sa.Date(), nullable=False),
        sa.Column("live_hours", sa.Numeric(6, 2)),
        sa.Column("total_wave", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("main_account_wave", sa.BigInteger()),
        sa.Column("remark_raw", sa.Text()),
        sa.Column("guarantee_target_wave", sa.BigInteger()),
        sa.Column("risk_level", sa.String(8), nullable=False, server_default="green"),
        sa.Column("source_artifact_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint(
            "tenant_key", "team_id", "biz_date", name="uq_performance_daily_summary",
        ),
    )


def downgrade() -> None:
    op.drop_table("performance_daily_summary")
    op.drop_index("ix_fan_first_gift_lookup", table_name="fan_first_gift_log")
    op.drop_table("fan_first_gift_log")
    op.drop_index("ix_fan_like_reward_lookup", table_name="fan_like_reward_log")
    op.drop_table("fan_like_reward_log")
    op.drop_table("fan_ingest_staging")
    op.drop_index("ix_fan_identity_nickname", table_name="fan_identity_map")
    op.drop_table("fan_identity_map")
    op.drop_index("ix_session_traffic_detail_date", table_name="session_traffic_detail")
    op.drop_table("session_traffic_detail")
    op.drop_index("ix_daily_session_list_lookup", table_name="daily_session_list")
    op.drop_table("daily_session_list")
