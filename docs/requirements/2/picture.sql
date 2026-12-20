-- 建议在 PostgreSQL 15+ 下执行
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. 粉丝身份映射与脱敏表（明文/别名仅存库，不进 LLM Prompt）
CREATE TABLE IF NOT EXISTS fan_identity_map (
    fan_uid              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    guild_id             VARCHAR(64) NOT NULL,
    platform             VARCHAR(32) NOT NULL DEFAULT 'douyin',
    platform_user_id     VARCHAR(128),                  -- 平台UID（截图无展示时可为空）
    latest_nickname      VARCHAR(256) NOT NULL,
    nickname_aliases     JSONB NOT NULL DEFAULT '[]'::jsonb,
    nickname_hash        VARCHAR(128) NOT NULL,           -- 脱敏检索/匹配用
    gender               VARCHAR(16) NOT NULL DEFAULT 'unknown', -- male / female / unknown
    age                  SMALLINT,
    region               VARCHAR(128),
    is_fan               BOOLEAN NOT NULL DEFAULT FALSE,
    first_seen_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fan_guild_uid UNIQUE (guild_id, platform, platform_user_id)
);

CREATE INDEX IF NOT EXISTS idx_fan_map_guild_hash ON fan_identity_map (guild_id, nickname_hash);

-- 2. 截图表一：流量明细（预留团名 team_name）
CREATE TABLE IF NOT EXISTS session_traffic_detail (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,        -- 必填预留字段：团名
    session_id              VARCHAR(128) NOT NULL,        -- 建议 team_name + start_time
    session_date            DATE NOT NULL,
    room_title              VARCHAR(256),
    session_pass_status     VARCHAR(32),                  -- 达标 / 不达标
    agent_name              VARCHAR(128),
    start_time              TIMESTAMPTZ,
    end_time                TIMESTAMPTZ,
    duration_text           VARCHAR(64),
    duration_sec            INTEGER,
    wave_income             BIGINT NOT NULL DEFAULT 0,    -- 收获音浪
    gift_users              INTEGER NOT NULL DEFAULT 0,
    gift_rate               NUMERIC(8,4),                 -- 如 0.0900
    member_income           NUMERIC(12,2) NOT NULL DEFAULT 0,
    star_guard_income       NUMERIC(12,2) NOT NULL DEFAULT 0,
    exposure_users          BIGINT NOT NULL DEFAULT 0,    -- 曝光人数（1.9万 -> 19000）
    enter_users             INTEGER NOT NULL DEFAULT 0,
    enter_rate              NUMERIC(8,4),
    avg_online_users        INTEGER,
    peak_online_users       INTEGER,
    avg_watch_minutes       NUMERIC(8,2),
    comment_users           INTEGER NOT NULL DEFAULT 0,
    like_count              BIGINT NOT NULL DEFAULT 0,
    new_fans                INTEGER NOT NULL DEFAULT 0,
    share_count             INTEGER NOT NULL DEFAULT 0,
    join_fan_club_users     INTEGER NOT NULL DEFAULT 0,
    compare_last_7_sessions JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_file_hash        VARCHAR(128),
    confirmed_by            VARCHAR(128),
    confirmed_at            TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_traffic_guild_session UNIQUE (guild_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_traffic_guild_team_date ON session_traffic_detail (guild_id, team_name, session_date);

-- 3. 截图暂存去重表（多页滚动截图先入此表合并去重）
CREATE TABLE IF NOT EXISTS fan_ingest_staging (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,
    session_id              VARCHAR(128) NOT NULL,
    session_date            DATE NOT NULL,
    source_tab              VARCHAR(32) NOT NULL,         -- like_reward | first_gift
    rank_no                 INTEGER NOT NULL,
    raw_page_no             INTEGER,
    user_id                 VARCHAR(128),
    nickname                VARCHAR(256) NOT NULL,
    is_nickname_truncated   BOOLEAN NOT NULL DEFAULT FALSE,
    wealth_level            INTEGER,
    is_level_hidden         BOOLEAN NOT NULL DEFAULT FALSE,
    contribution_value      BIGINT NOT NULL DEFAULT 0,
    watch_minutes           INTEGER NOT NULL DEFAULT 0,
    like_count              BIGINT NOT NULL DEFAULT 0,
    comment_count           INTEGER,
    accompany_days_15d      SMALLINT NOT NULL DEFAULT 0,
    accompany_total_15d     SMALLINT NOT NULL DEFAULT 0,
    gender                  VARCHAR(16) NOT NULL DEFAULT 'unknown',
    age                     SMALLINT,
    region                  VARCHAR(128),
    is_fan                  BOOLEAN NOT NULL DEFAULT FALSE,
    activity_tags           JSONB NOT NULL DEFAULT '[]'::jsonb,
    ocr_confidence          NUMERIC(4,3),
    status                  VARCHAR(32) NOT NULL DEFAULT 'staged', -- staged | confirmed | rejected
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_staging_dedup UNIQUE (guild_id, session_id, source_tab, rank_no, nickname)
);

-- 4. 截图表二：观众贡献 - 点赞打赏明细
CREATE TABLE IF NOT EXISTS fan_like_reward_log (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,
    session_id              VARCHAR(128) NOT NULL,
    session_date            DATE NOT NULL,
    fan_uid                 UUID REFERENCES fan_identity_map(fan_uid),
    rank_no                 INTEGER NOT NULL,
    user_id                 VARCHAR(128),
    nickname                VARCHAR(256) NOT NULL,
    is_nickname_truncated   BOOLEAN NOT NULL DEFAULT FALSE,
    wealth_level            INTEGER,
    is_level_hidden         BOOLEAN NOT NULL DEFAULT FALSE,
    contribution_value      BIGINT NOT NULL DEFAULT 0,
    watch_minutes           INTEGER NOT NULL DEFAULT 0,
    like_count              BIGINT NOT NULL DEFAULT 0,
    comment_count           INTEGER,
    accompany_days_15d      SMALLINT NOT NULL DEFAULT 0,
    accompany_total_15d     SMALLINT NOT NULL DEFAULT 0,
    gender                  VARCHAR(16) NOT NULL DEFAULT 'unknown',
    age                     SMALLINT,
    region                  VARCHAR(128),
    is_fan                  BOOLEAN NOT NULL DEFAULT FALSE,
    activity_tags           JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_like_reward_dedup UNIQUE (guild_id, session_id, rank_no, nickname)
);

CREATE INDEX IF NOT EXISTS idx_like_reward_fan_date ON fan_like_reward_log (guild_id, fan_uid, session_date);

-- 5. 截图表三：观众贡献 - 首次送礼明细（独立分表）
CREATE TABLE IF NOT EXISTS fan_first_gift_log (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,
    session_id              VARCHAR(128) NOT NULL,
    session_date            DATE NOT NULL,
    fan_uid                 UUID REFERENCES fan_identity_map(fan_uid),
    rank_no                 INTEGER NOT NULL,
    user_id                 VARCHAR(128),
    nickname                VARCHAR(256) NOT NULL,
    is_nickname_truncated   BOOLEAN NOT NULL DEFAULT FALSE,
    wealth_level            INTEGER,
    is_level_hidden         BOOLEAN NOT NULL DEFAULT FALSE,
    contribution_value      BIGINT NOT NULL DEFAULT 0,
    watch_minutes           INTEGER NOT NULL DEFAULT 0,
    like_count              BIGINT NOT NULL DEFAULT 0,
    comment_count           INTEGER,
    accompany_days_15d      SMALLINT NOT NULL DEFAULT 0,
    accompany_total_15d     SMALLINT NOT NULL DEFAULT 0,
    gender                  VARCHAR(16) NOT NULL DEFAULT 'unknown',
    age                     SMALLINT,
    region                  VARCHAR(128),
    is_fan                  BOOLEAN NOT NULL DEFAULT FALSE,
    activity_tags           JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_first_gift_dedup UNIQUE (guild_id, session_id, rank_no, nickname)
);

CREATE INDEX IF NOT EXISTS idx_first_gift_fan_date ON fan_first_gift_log (guild_id, fan_uid, session_date);

-- 6. CSV 业务表一：团播每日业绩与保底监控
CREATE TABLE IF NOT EXISTS performance_daily_summary (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,
    biz_date                DATE NOT NULL,
    live_hours              NUMERIC(6,2),
    total_wave              BIGINT NOT NULL DEFAULT 0,
    anchor_breakdown        JSONB NOT NULL DEFAULT '{}'::jsonb, -- 各主播音浪（脱敏/映射后）
    remark_raw              TEXT,                           -- 团休 / 合播 / 划转备注
    guarantee_target_wave   BIGINT,                         -- 对应保底音浪线（可由配置表回填）
    risk_level              VARCHAR(16) DEFAULT 'green',    -- green / yellow / red
    hit_congrats_300k       BOOLEAN NOT NULL DEFAULT FALSE,
    confirmed_by            VARCHAR(128),
    confirmed_at            TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_perf_guild_team_date UNIQUE (guild_id, team_name, biz_date)
);

-- 7. CSV 业务表二：单日场次列表（用于前 3 天流量趋势对比）
CREATE TABLE IF NOT EXISTS daily_session_list (
    id                      BIGSERIAL PRIMARY KEY,
    guild_id                VARCHAR(64) NOT NULL,
    team_name               VARCHAR(128) NOT NULL,
    biz_date                DATE NOT NULL,
    room_title              VARCHAR(256),
    start_time              TIMESTAMPTZ NOT NULL,
    end_time                TIMESTAMPTZ,
    duration_sec            INTEGER NOT NULL DEFAULT 0,
    exposure_users          BIGINT NOT NULL DEFAULT 0,
    exposure_count          BIGINT NOT NULL DEFAULT 0,
    enter_users             INTEGER NOT NULL DEFAULT 0,
    enter_count             INTEGER NOT NULL DEFAULT 0,
    gift_users              INTEGER NOT NULL DEFAULT 0,
    gift_count              INTEGER NOT NULL DEFAULT 0,
    avg_watch_sec           NUMERIC(10,2),
    pk_count                INTEGER NOT NULL DEFAULT 0,
    new_fans                INTEGER NOT NULL DEFAULT 0,
    wave_火力               BIGINT NOT NULL DEFAULT 0,
    cover_click_rate        NUMERIC(8,4) DEFAULT 0,
    client_type             VARCHAR(32),
    acu                     INTEGER,
    comment_users           INTEGER NOT NULL DEFAULT 0,
    like_count              BIGINT NOT NULL DEFAULT 0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_session_list_dedup UNIQUE (guild_id, team_name, start_time)
);

CREATE INDEX IF NOT EXISTS idx_session_list_trend ON daily_session_list (guild_id, team_name, biz_date);