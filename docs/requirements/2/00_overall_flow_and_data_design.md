# 飞书运营分析系统：整体流程与数据设计（精简版）

> 状态：设计草案（2026-12-21）
> 范围：多租户公司组织关系、三维权限、素材接入、4 个运营 Skill、飞书交付与审计。
> 原则：只保留核心表和核心字段；能用现有表/审计覆盖的不新增表；后续有明确需求再加。
> 配套 Web 管理后台设计见 [05_admin_web_design.md](./05_admin_web_design.md)。

## 1. 范围与取舍

### 1.1 核心业务

- 一个租户 = 一家公司。
- 公司下设总监（全权限）和多个运营；运营负责多个团；一个团有且只有一个负责人；团与主播多对多。
- 权限按三个维度控制：**团范围、操作动作、业务数据维度**。
- 素材：单日场次 CSV、月度业绩 XLSX、单场截图（流量明细 + 点赞打赏 + 首次送礼）。
- Skill：`anchor_support_guard`、`session_traffic_funnel`、`session_fan_retention_ops`、`screenshot_ingest`。
- 流程：飞书上传 → 识别/校验/确认 → 写标准事实 → Skill 分析 → 飞书卡片/审批 → 审计。

### 1.2 有意不新增的表

| 需求 | 处理方式 |
| --- | --- |
| 团负责人变更历史 | 写 `audit_logs`（记录变更前后负责人）；当前负责人看 `teams.owner_operator_id` |
| 独立审批表 | 审批状态/审批人/审批时间直接放 `support_cycles` |
| 字段级提取证据、人工确认流水 | 原始结果放 `artifacts.canonical_data`，确认记录写 `artifacts.confirmed_by/at` + `audit_logs` |
| 规则/阈值配置表 | 放应用配置（YAML/env），全局统一、不做团级覆盖；`skill_runs` 保存本次使用的配置快照 |
| 预警表、任务表 | 预警结果写 `review_decisions`，卡片投递写 `deliveries`；当前不引入任务表，后续有明确运营跟进闭环需求再加 |
| 主播列名映射表 | 复用 `anchors.stage_name` / `real_name` / `aliases` 作为列名字典；未匹配的原始列名保留在 `anchor_performance_daily.anchor_raw_name`（`anchor_id IS NULL`）作为待确认队列，确认后回写 `anchors.aliases`，不新增表 |
| 数据粒度/PII 开关、显式 deny | 固定策略：总监全量；运营仅授权团；卡片默认脱敏 |
| 团队别名表 | 放 `teams.aliases` JSONB |

## 2. 组织与权限

### 2.1 关系

```text
Tenant 公司 (tenant_key)
 ├── users：role = director（全权限） / operator（manager_id 指向总监）
 ├── teams：owner_operator_id 唯一负责人
 ├── anchors：公司级主播身份
 ├── team_anchors：团-主播多对多，first_live_date 按团
 ├── permission_grants：三维权限
 └── 业务事实表：带 tenant_key + team_id
```

规则：

1. 总监全权限（本租户）：全部团、全部数据集、全部动作。
2. 运营默认只能操作自己负责的团；可按团额外授权。
3. `teams.owner_operator_id NOT NULL`：一个团有且仅有一个负责人；运营可负责多个团。
4. 主播是公司级身份，一个主播可属于多个团；不同团的数据互相隔离。
5. 业务数据以 `tenant_key + team_id` 为归属边界。

### 2.2 权限三维度

| 维度 | 取值 |
| --- | --- |
| 团队范围 | `all`（全部团）/ `owned`（自己负责的团）/ `teams`（指定团列表） |
| 业务数据维度 `dataset` | `team_profile`、`performance`、`sessions`、`traffic`、`fans`、`anchors`、`anchor_support`、`audit`、`config` |
| 操作动作 `action` | `read`、`upload`、`analyze`、`confirm`、`approve`、`manage` |

### 2.3 默认授权

| 角色 | 团队范围 | 数据集与动作 |
| --- | --- | --- |
| 总监 | all | 全部数据集、全部动作 |
| 运营 | owned | 基础默认：`team_profile`: read；`sessions`: read/upload/analyze；`traffic`: read/upload/analyze/confirm；`anchors`: read/confirm（确认本团上传时的主播列名映射，不能新增/改主播档案）；`performance`/`fans` 仅允许上传（默认不可查看敏感明细）。敏感开关（默认关闭，总监按运营开启）：查看业绩与财务数据 `performance`: read/analyze；查看粉丝明细 `fans`: read/analyze；查看扶持与审批数据 `anchor_support`: read/analyze。默认无 `approve`、`manage`、`audit`、`config` |

审批：超额档/特批档统一由总监审批，**不引入“运营主管”角色**。

权限页面简化为“角色默认权限 + 3 个敏感数据开关”：运营团队范围固定为本人负责的团；总监可勾选是否允许该运营查看业绩与财务、粉丝明细、扶持与审批数据；`audit`/`config` 仍仅总监可访问。

### 2.4 判定

```text
can(actor, dataset, action, team_id):
  1. actor 属于该 tenant 且 active
  2. actor.role == director -> true
  3. 取 actor 或 actor.role 的有效 grants
  4. dataset 匹配、action 在 actions 中、team 范围匹配：
       all 或 owned（team.owner_operator_id == actor.user_id）或 team_id ∈ team_ids
  5. 命中任一 grant -> true，否则 false
```

- `tenant_key`、`operator_id`、`team_id` 由服务端从飞书事件和会话上下文解析，不接受 LLM/工具入参指定。
- 每次工具调用先校验权限；查询 SQL 固定带 `tenant_key`，并按授权团集合过滤。
- 越权拒绝写 `audit_logs`；不向用户泄露其他团信息。
- 主播属于多个团时，运营只能看到其在授权团内的数据；跨团汇总只聚合授权团。

## 3. 数据库约定

| 约定 | 内容 |
| --- | --- |
| 数据库 | PostgreSQL 15+ |
| 时区 | 业务日期按 `Asia/Shanghai`；时间字段用 `TIMESTAMPTZ`（UTC） |
| 隔离 | 除 `tenants` 外所有表带 `tenant_key`；事实表带 `team_id` |
| 用户标识 | `users.user_id` 是公司内内部用户 ID；飞书 open_id 只存 `users.feishu_open_id`；业务表里的 `operator_id`/`uploaded_by`/`actor_id` 等均引用内部 `user_id`；飞书事件先按 `tenant_key + feishu_open_id` 解析用户 |
| 枚举 | `VARCHAR` + `CHECK`（不用 PG 原生 ENUM），代码侧维护同一份字典 |
| JSONB | 仅用于可变结构：`payload`、`canonical_data`、`aliases`、`team_ids`、`actions`、`activity_tags`、`metrics_snapshot` |
| 删除 | 主数据用 `status` 归档；事实/审计不可物理删除 |
| 来源标注 | 飞书事件 / 用户选择 / 主数据 / 素材提取 / 规则计算 / 人工确认 / 系统生成 |

## 4. 数据表

### 4.1 表清单（23 张）

| 分层 | 表 | 用途 |
| --- | --- | --- |
| 组织权限 | `tenants` | 公司/租户 |
| 组织权限 | `users` | 总监/运营用户 |
| 组织权限 | `teams` | 团、唯一负责人、别名 |
| 组织权限 | `anchors` | 主播档案 |
| 组织权限 | `team_anchors` | 团-主播多对多、各团首播日 |
| 组织权限 | `permission_grants` | 三维权限 |
| 组织权限 | `conversation_contexts` | 当前团/当前场次 |
| 接入 | `message_events` | 飞书消息幂等 |
| 接入 | `ingest_batches` | 上传批次 |
| 接入 | `artifacts` | 原始素材与提取结果 |
| 事实 | `daily_session_list` | 单日场次列表（CSV） |
| 事实 | `session_traffic_detail` | 单场流量明细（截图） |
| 事实 | `fan_identity_map` | 粉丝公司级身份 |
| 事实 | `fan_ingest_staging` | 粉丝截图暂存去重 |
| 事实 | `fan_like_reward_log` | 点赞打赏明细 |
| 事实 | `fan_first_gift_log` | 首次送礼明细 |
| 事实 | `anchor_performance_daily` | 主播每日业绩（XLSX） |
| 事实 | `performance_daily_summary` | 团每日业绩汇总 |
| 分析输出 | `support_cycles` | 扶持周期/档位/审批 |
| 分析输出 | `review_decisions` | 45/60 天研判 |
| 分析输出 | `skill_runs` | Skill 运行记录 |
| 分析输出 | `deliveries` | 飞书卡片投递 |
| 分析输出 | `audit_logs` | 审计 |

### 4.2 枚举字典

| 枚举名 | 取值 |
| --- | --- |
| `tenant_status` | `active` / `suspended` / `archived` |
| `user_role` | `director` / `operator` |
| `user_status` | `active` / `disabled` |
| `team_status` | `active` / `inactive` / `archived` |
| `anchor_status` | `trial` / `active` / `suspended` / `terminated`（试播 / 在播 / 停播 / 解约） |
| `subject_type` | `user` / `role` |
| `dataset` | `team_profile` / `performance` / `sessions` / `traffic` / `fans` / `anchors` / `anchor_support` / `audit` / `config` |
| `action` | `read` / `upload` / `analyze` / `confirm` / `approve` / `manage` |
| `team_scope_mode` | `all` / `owned` / `teams` |
| `batch_status` | `collecting` / `ready` / `queued` / `extracting` / `validating` / `analyzing` / `completed` / `partial_failed` / `failed` / `cancelled` |
| `artifact_type` | `performance_xlsx` / `performance_csv` / `session_list_csv` / `traffic_detail_image` / `like_tipping_fans_image` / `first_gift_fans_image` / `unknown` |
| `recognition_status` | `pending` / `recognized` / `low_confidence` / `failed` |
| `validation_status` | `pending` / `valid` / `invalid` / `confirmed` |
| `session_pass_status` | `pass` / `fail` / `unknown` |
| `gender` | `male` / `female` / `unknown` |
| `fan_source_tab` | `like_reward` / `first_gift` |
| `staging_status` | `staged` / `confirmed` / `rejected` |
| `support_tier` | `basic` / `standard` / `excess` / `special` |
| `support_status` | `calculated` / `pending_approval` / `approved` / `rejected` / `cancelled` |
| `review_result` | `elimination_hint` / `pass_observation` / `normal` |
| `skill_trigger` | `upload` / `schedule` / `manual` |
| `skill_status` | `queued` / `running` / `succeeded` / `failed` |
| `delivery_kind` | `daily_report` / `traffic_diagnosis` / `fan_retention` / `performance` / `support_approval` / `elimination_alert` / `missing_data` |
| `delivery_recipient_type` | `chat` / `user` |
| `delivery_status` | `pending` / `sent` / `failed` |

### 4.3 组织与权限

#### `tenants` 公司

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 飞书租户 key，隔离键 | PK | 飞书事件 |
| `name` | VARCHAR(256) | 否 | — | 公司名称 | | 主数据 |
| `status` | VARCHAR(16) | 否 | `'active'` | 公司状态 | CHECK `tenant_status` | 主数据 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

#### `users` 用户

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | PK；FK→`tenants` | 主数据 |
| `user_id` | VARCHAR(64) | 否 | — | 公司内用户唯一 ID（服务端生成；不是飞书 open_id） | PK | 系统生成 |
| `feishu_open_id` | VARCHAR(128) | 是 | NULL | 关联的飞书账号 open_id | UK(`tenant_key`,`feishu_open_id`) WHERE NOT NULL | 飞书绑定 |
| `name` | VARCHAR(128) | 否 | — | 显示名 | | 主数据/飞书事件 |
| `role` | VARCHAR(16) | 否 | `'operator'` | 角色 | CHECK `user_role` | 主数据 |
| `manager_id` | VARCHAR(64) | 是 | NULL | 运营所属总监的 `user_id`；总监为 NULL | 复合 FK→`users(tenant_key,user_id)` | 主数据 |
| `status` | VARCHAR(16) | 否 | `'active'` | 状态 | CHECK `user_status` | 主数据 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：PK(`tenant_key`,`user_id`)；UK(`tenant_key`,`feishu_open_id`) WHERE `feishu_open_id IS NOT NULL`；IX(`tenant_key`,`manager_id`)。
说明：Web 后台先录入用户（此时可没有飞书账号），再通过 OAuth/绑定流程写入 `feishu_open_id`；一个飞书 open_id 只能绑定一个用户。

#### `teams` 团

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | PK；FK→`tenants` | 主数据 |
| `team_id` | VARCHAR(64) | 否 | — | 团唯一标识 | PK | 系统生成 |
| `name` | VARCHAR(128) | 否 | — | 团名 | UK(`tenant_key`,`name`) | 主数据 |
| `owner_operator_id` | VARCHAR(128) | 否 | — | 唯一负责人（`users.user_id`） | 复合 FK→`users(tenant_key,user_id)`；必须是同租户 operator | 主数据 |
| `status` | VARCHAR(16) | 否 | `'active'` | 团状态 | CHECK `team_status` | 主数据 |
| `aliases` | JSONB | 否 | `'[]'` | 别名数组（如 `258-X`、`半糖-X`） | 租户内别名唯一（应用层校验） | 主数据/素材标题 |
| `guarantee_sound_waves` | BIGINT | 是 | NULL | 保底音浪目标 | CHECK >= 0 | 主数据 |
| `reminder_chat_id` | VARCHAR(128) | 是 | NULL | 推送群 chat_id | | 主数据 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：PK(`tenant_key`,`team_id`)；IX(`tenant_key`,`owner_operator_id`)；负责人变更写 `audit_logs`。

#### `anchors` 主播

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | PK；FK→`tenants` | 主数据 |
| `anchor_id` | VARCHAR(64) | 否 | — | 主播在公司内的唯一业务 ID（服务端生成，非平台账号 ID、非飞书用户 ID） | PK | 系统生成 |
| `stage_name` | VARCHAR(128) | 否 | — | 艺名 | IX | 主数据 |
| `real_name` | VARCHAR(128) | 是 | NULL | 真实姓名 | | 主数据 |
| `aliases` | JSONB | 否 | `'[]'` | 别名/历史昵称数组，同时作为 XLSX 主播列名字典（如 `苏星（沉星）`） | | 主数据 |
| `status` | VARCHAR(16) | 否 | `'active'` | 状态 | CHECK `anchor_status` | 主数据 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：PK(`tenant_key`,`anchor_id`)；IX(`tenant_key`,`stage_name`)。
说明：`anchor_id` 是公司内主播档案的主键，用于关联 `team_anchors`、`anchor_performance_daily`、`support_cycles`、`review_decisions`；由总监在 Web 后台主播档案中创建，录入 `stage_name`、`real_name`、`aliases`（别名包含 XLSX 中的主播列名）。上传 XLSX 时按当前租户的 `stage_name`/`real_name`/`aliases` 做标准化后的唯一匹配：命中唯一主播才自动写 `anchor_id`；无匹配或匹配到多个主播时写 NULL 进入“待确认映射”，不能用姓名直接当主键（会重名、改名、换团）。

#### `team_anchors` 团-主播关系

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | PK；FK→`tenants` | 主数据 |
| `team_id` | VARCHAR(64) | 否 | — | 团 | PK；复合 FK→`teams` | 主数据 |
| `anchor_id` | VARCHAR(64) | 否 | — | 主播 | PK；复合 FK→`anchors` | 主数据 |
| `first_live_date` | DATE | 是 | NULL | 该团口径首播日期（30/45/60 天窗口基准） | | 主数据/推导 |
| `joined_at` | DATE | 否 | CURRENT_DATE | 加入该团日期 | | 主数据 |
| `left_at` | DATE | 是 | NULL | 离开该团日期；NULL=仍在团 | CHECK `>= joined_at` | 主数据 |
| `is_active` | BOOLEAN | 否 | true | 当前是否在团 | | 主数据 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：PK(`tenant_key`,`team_id`,`anchor_id`)；IX(`tenant_key`,`anchor_id`)；`first_live_date` 缺失时进入“待补齐首播日期”，不参与 30/45/60 天研判。

#### `permission_grants` 权限授予

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `grant_id` | VARCHAR(36) | 否 | — | 授权记录 ID | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants`；IX | 主数据 |
| `subject_type` | VARCHAR(16) | 否 | — | 主体类型：用户/角色 | CHECK `subject_type` | 主数据 |
| `subject_id` | VARCHAR(128) | 否 | — | 用户 `user_id` 或角色名 | 应用层校验 | 主数据 |
| `dataset` | VARCHAR(32) | 否 | — | 业务数据维度 | CHECK `dataset` | 主数据 |
| `actions` | JSONB | 否 | `'[]'` | 允许的动作数组 | 元素∈`action` | 主数据 |
| `team_scope_mode` | VARCHAR(16) | 否 | `'owned'` | 团队范围模式 | CHECK `team_scope_mode` | 主数据 |
| `team_ids` | JSONB | 否 | `'[]'` | 指定团列表（仅 `teams` 模式使用） | 元素为 `team_id` | 主数据 |
| `active` | BOOLEAN | 否 | true | 是否启用 | | 主数据 |
| `created_by` | VARCHAR(128) | 否 | — | 授权人 | | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：IX(`tenant_key`,`subject_type`,`subject_id`)；同一主体可有多条授权，按“任一命中”规则合并；总监不依赖 grant。

#### `conversation_contexts` 会话上下文

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | PK | 飞书事件 |
| `operator_id` | VARCHAR(128) | 否 | — | 运营 `user_id`（内部用户 ID） | PK | 飞书事件 |
| `conversation_id` | VARCHAR(256) | 否 | — | 飞书会话 ID | PK | 飞书事件 |
| `current_team_id` | VARCHAR(64) | 是 | NULL | 当前选中的团 | 复合 FK→`teams` | 用户选择 |
| `current_session_id` | VARCHAR(128) | 是 | NULL | 当前场次（来自流量明细截图） | | 素材提取 |
| `current_session_date` | DATE | 是 | NULL | 当前场次日期 | | 素材提取 |
| `selection_order` | VARCHAR(160) | 否 | — | 最近选择排序键（防旧消息覆盖） | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

### 4.4 接入

#### `message_events` 飞书消息

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 飞书事件 |
| `message_id` | VARCHAR(128) | 否 | — | 飞书消息 ID（幂等键） | UK | 飞书事件 |
| `payload` | JSONB | 否 | — | 原始事件 JSON | | 飞书事件 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 接收时间 | | 系统生成 |

#### `ingest_batches` 上传批次

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `batch_id` | VARCHAR(64) | 否 | — | 批次 ID | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 飞书事件 |
| `chat_id` | VARCHAR(128) | 是 | NULL | 来源群 | | 飞书事件 |
| `conversation_id` | VARCHAR(256) | 否 | — | 会话 ID | | 飞书事件 |
| `operator_id` | VARCHAR(128) | 否 | — | 上传人 `user_id` | 复合 FK→`users` | 飞书事件 |
| `team_id` | VARCHAR(64) | 否 | — | 上传前选定的团 | 复合 FK→`teams` | 用户选择 |
| `status` | VARCHAR(16) | 否 | `'collecting'` | 批次状态 | CHECK `batch_status` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约定：上传前必须选定团队；批次不绑定单一业务日期，日期/月份/场次存在各 `artifacts` 上。

#### `artifacts` 原始素材

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `artifact_id` | VARCHAR(64) | 否 | — | 素材 ID | PK | 系统生成 |
| `batch_id` | VARCHAR(64) | 否 | — | 所属批次 | FK→`ingest_batches` | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 飞书事件 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `uploaded_by` | VARCHAR(128) | 否 | — | 上传人 | 复合 FK→`users` | 飞书事件 |
| `source_message_id` | VARCHAR(128) | 否 | — | 来源消息 ID | | 飞书事件 |
| `artifact_type` | VARCHAR(32) | 否 | — | 素材类型 | CHECK `artifact_type` | 识别 |
| `file_name` | VARCHAR(512) | 否 | — | 文件名 | | 飞书事件 |
| `sha256` | VARCHAR(64) | 否 | — | 文件哈希 | IX | 系统生成 |
| `object_key` | VARCHAR(1024) | 否 | — | 对象存储 key | | 系统生成 |
| `business_date` | DATE | 是 | NULL | 日粒度业务日期 | | 素材提取 |
| `business_month` | CHAR(7) | 是 | NULL | 月粒度 `YYYY-MM` | CHECK 格式 | 素材提取 |
| `session_id` | VARCHAR(128) | 是 | NULL | 场次 ID | | 素材提取 |
| `recognition_status` | VARCHAR(16) | 否 | `'pending'` | 识别状态 | CHECK `recognition_status` | 系统生成 |
| `validation_status` | VARCHAR(16) | 否 | `'pending'` | 校验状态 | CHECK `validation_status` | 系统生成 |
| `confidence` | NUMERIC(4,3) | 是 | NULL | 整体识别置信度 0–1 | CHECK 0–1 | 规则计算 |
| `canonical_data` | JSONB | 是 | NULL | 提取结果中间态（含字段证据/置信度） | | 素材提取 |
| `confirmed_by` | VARCHAR(128) | 是 | NULL | 人工确认人 | | 人工确认 |
| `confirmed_at` | TIMESTAMPTZ | 是 | NULL | 确认时间 | | 人工确认 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：IX(`tenant_key`,`team_id`,`artifact_type`,`business_date`)；IX(`tenant_key`,`team_id`,`session_id`)；IX(`tenant_key`,`sha256`)。
说明：`canonical_data` 仅作原始证据，Skill 不直接读取，必须读标准事实表；低置信度/断号等人工确认写 `confirmed_by/at` 和 `audit_logs`。

### 4.5 标准业务事实

#### `daily_session_list` 单日场次列表（CSV）

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `biz_date` | DATE | 否 | — | 业务日期（取行内开播日期） | IX | 素材提取 |
| `room_title` | VARCHAR(256) | 是 | NULL | 直播间标题 | | 素材提取 |
| `start_time` | TIMESTAMPTZ | 否 | — | 开播时间 | UK 组成部分 | 素材提取 |
| `end_time` | TIMESTAMPTZ | 是 | NULL | 关播时间 | | 素材提取 |
| `duration_sec` | INTEGER | 否 | 0 | 直播时长（秒） | CHECK >= 0 | 素材提取 |
| `exposure_users` | BIGINT | 否 | 0 | 曝光人数 | CHECK >= 0 | 素材提取 |
| `exposure_count` | BIGINT | 否 | 0 | 曝光次数 | CHECK >= 0 | 素材提取 |
| `enter_users` | INTEGER | 否 | 0 | 进房人数 | CHECK >= 0 | 素材提取 |
| `enter_count` | INTEGER | 否 | 0 | 进房次数 | CHECK >= 0 | 素材提取 |
| `gift_users` | INTEGER | 否 | 0 | 打赏人数 | CHECK >= 0 | 素材提取 |
| `gift_count` | INTEGER | 否 | 0 | 打赏次数 | CHECK >= 0 | 素材提取 |
| `avg_watch_sec` | NUMERIC(10,2) | 是 | NULL | 人均观看时长（秒） | CHECK >= 0 | 素材提取 |
| `pk_count` | INTEGER | 否 | 0 | PK 次数 | CHECK >= 0 | 素材提取 |
| `new_fans` | INTEGER | 否 | 0 | 新增粉丝 | CHECK >= 0 | 素材提取 |
| `wave` | BIGINT | 否 | 0 | 音浪（CSV `音浪(火力)`） | CHECK >= 0 | 素材提取 |
| `cover_click_rate` | NUMERIC(8,4) | 否 | 0 | 封面点击率（小数） | CHECK 0–1 | 素材提取 |
| `client_type` | VARCHAR(32) | 是 | NULL | 开播端 | | 素材提取 |
| `acu` | INTEGER | 是 | NULL | ACU | CHECK >= 0 | 素材提取 |
| `comment_users` | INTEGER | 否 | 0 | 评论人数 | CHECK >= 0 | 素材提取 |
| `like_count` | BIGINT | 否 | 0 | 点赞次数 | CHECK >= 0 | 素材提取 |
| `source_artifact_id` | VARCHAR(64) | 否 | — | 来源素材 | FK→`artifacts` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`start_time`)；IX(`tenant_key`,`team_id`,`biz_date`)。
CSV 必需按 GBK 解码；多行必须同一天，否则打回。

#### `session_traffic_detail` 单场流量明细（截图）

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `session_id` | VARCHAR(128) | 否 | — | 场次 ID（团队+开播时间） | UK 组成部分 | 规则计算 |
| `session_date` | DATE | 否 | — | 场次日期 | IX | 素材提取 |
| `room_title` | VARCHAR(256) | 是 | NULL | 直播间标题 | | 素材提取 |
| `session_pass_status` | VARCHAR(16) | 是 | NULL | 场次是否达标 | CHECK `session_pass_status` | 素材提取 |
| `agent_name` | VARCHAR(128) | 是 | NULL | 经纪人 | | 素材提取 |
| `start_time` | TIMESTAMPTZ | 否 | — | 开播时间 | | 素材提取 |
| `end_time` | TIMESTAMPTZ | 是 | NULL | 关播时间 | | 素材提取 |
| `duration_text` | VARCHAR(64) | 是 | NULL | 时长原文 | | 素材提取 |
| `duration_sec` | INTEGER | 否 | 0 | 直播时长（秒） | CHECK >= 0 | 素材提取 |
| `wave_income` | BIGINT | 否 | 0 | 收获音浪 | CHECK >= 0 | 素材提取 |
| `gift_users` | INTEGER | 否 | 0 | 送礼人数 | CHECK >= 0 | 素材提取 |
| `gift_rate` | NUMERIC(8,4) | 是 | NULL | 送礼率（小数） | CHECK 0–1 | 素材提取/计算 |
| `member_income` | NUMERIC(12,2) | 否 | 0 | 会员收入（元） | CHECK >= 0 | 素材提取 |
| `star_guard_income` | NUMERIC(12,2) | 否 | 0 | 星守护收入 | CHECK >= 0 | 素材提取 |
| `exposure_users` | BIGINT | 否 | 0 | 曝光人数 | CHECK >= 0 | 素材提取 |
| `enter_users` | INTEGER | 否 | 0 | 进房人数 | CHECK >= 0 | 素材提取 |
| `enter_rate` | NUMERIC(8,4) | 是 | NULL | 进房率（小数） | CHECK 0–1 | 素材提取/计算 |
| `avg_online_users` | INTEGER | 是 | NULL | 平均在线人数 | CHECK >= 0 | 素材提取 |
| `peak_online_users` | INTEGER | 是 | NULL | 最高在线人数 | CHECK >= 0 | 素材提取 |
| `avg_watch_minutes` | NUMERIC(8,2) | 是 | NULL | 人均停留时长（分钟） | CHECK >= 0 | 素材提取 |
| `comment_users` | INTEGER | 否 | 0 | 评论人数 | CHECK >= 0 | 素材提取 |
| `like_count` | BIGINT | 否 | 0 | 点赞次数 | CHECK >= 0 | 素材提取 |
| `new_fans` | INTEGER | 否 | 0 | 新增粉丝 | CHECK >= 0 | 素材提取 |
| `share_count` | INTEGER | 否 | 0 | 分享次数 | CHECK >= 0 | 素材提取 |
| `join_fan_club_users` | INTEGER | 否 | 0 | 加粉丝团人数 | CHECK >= 0 | 素材提取 |
| `compare_last_7_sessions` | JSONB | 否 | `'{}'` | “较近7场”对比原文快照 | | 素材提取 |
| `source_artifact_id` | VARCHAR(64) | 否 | — | 来源截图 | FK→`artifacts` | 系统生成 |
| `confidence` | NUMERIC(4,3) | 是 | NULL | 整体置信度 0–1 | CHECK 0–1 | 规则计算 |
| `confirmed_by` | VARCHAR(128) | 是 | NULL | 确认人 | | 人工确认 |
| `confirmed_at` | TIMESTAMPTZ | 是 | NULL | 确认时间 | | 人工确认 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`session_id`)；IX(`tenant_key`,`team_id`,`session_date`)。

#### `fan_identity_map` 粉丝身份（公司级）

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `fan_uid` | UUID | 否 | gen_random_uuid() | 公司内粉丝 ID | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `platform_user_id` | VARCHAR(128) | 是 | NULL | 平台用户 ID（截图通常为空） | UK(`tenant_key`,`platform_user_id`) WHERE NOT NULL | 素材提取 |
| `latest_nickname` | VARCHAR(256) | 否 | — | 最新昵称 | | 素材提取 |
| `nickname_aliases` | JSONB | 否 | `'[]'` | 历史昵称数组 | | 素材提取 |
| `nickname_hash` | VARCHAR(128) | 否 | — | 昵称哈希（匹配用） | IX | 规则计算 |
| `gender` | VARCHAR(16) | 否 | `'unknown'` | 性别 | CHECK `gender` | 素材提取 |
| `age` | SMALLINT | 是 | NULL | 年龄（异常值原样保留） | CHECK >= 0 | 素材提取 |
| `region` | VARCHAR(128) | 是 | NULL | 地区 | | 素材提取 |
| `is_fan` | BOOLEAN | 否 | false | 是否粉丝 | | 素材提取 |
| `first_seen_at` | TIMESTAMPTZ | 否 | now() | 首次出现 | | 系统生成 |
| `last_seen_at` | TIMESTAMPTZ | 否 | now() | 最近出现 | | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：PK(`fan_uid`)；UK(`tenant_key`,`fan_uid`)（支持复合外键）；UK(`tenant_key`,`platform_user_id`) WHERE `platform_user_id IS NOT NULL`。
说明：截图没有平台用户 ID 时只能按昵称+哈希匹配；匹配不到不编造 ID。

#### `fan_ingest_staging` 粉丝截图暂存

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `artifact_id` | VARCHAR(64) | 否 | — | 来源截图 | FK→`artifacts` | 系统生成 |
| `session_id` | VARCHAR(128) | 否 | — | 场次 ID | | 规则计算 |
| `session_date` | DATE | 否 | — | 场次日期 | | 素材提取 |
| `source_tab` | VARCHAR(16) | 否 | — | 点赞打赏/首次送礼 | CHECK `fan_source_tab` | 素材提取 |
| `rank_no` | INTEGER | 否 | — | 排名 | CHECK > 0 | 素材提取 |
| `raw_page_no` | INTEGER | 是 | NULL | 截图页码 | | 素材提取 |
| `user_id` | VARCHAR(128) | 是 | NULL | 图中用户 ID（通常为空） | | 素材提取 |
| `nickname` | VARCHAR(256) | 否 | — | 昵称 | | 素材提取 |
| `is_nickname_truncated` | BOOLEAN | 否 | false | 昵称是否截断 | | 规则计算 |
| `wealth_level` | INTEGER | 是 | NULL | 财富/荣誉等级 | | 素材提取 |
| `is_level_hidden` | BOOLEAN | 否 | false | 等级是否隐藏 `**` | | 素材提取 |
| `contribution_value` | BIGINT | 否 | 0 | 贡献值 | CHECK >= 0 | 素材提取 |
| `watch_minutes` | INTEGER | 否 | 0 | 观看时长（分钟） | CHECK >= 0 | 素材提取 |
| `like_count` | BIGINT | 否 | 0 | 点赞次数 | CHECK >= 0 | 素材提取 |
| `comment_count` | INTEGER | 是 | NULL | 评论次数；`-` 为 NULL | CHECK >= 0 | 素材提取 |
| `accompany_days_15d` | SMALLINT | 否 | 0 | 近15天陪伴分子 | CHECK >= 0 | 素材提取 |
| `accompany_total_15d` | SMALLINT | 否 | 0 | 近15天陪伴分母 | CHECK >= 0 | 素材提取 |
| `gender` | VARCHAR(16) | 否 | `'unknown'` | 性别 | CHECK `gender` | 素材提取 |
| `age` | SMALLINT | 是 | NULL | 年龄 | CHECK >= 0 | 素材提取 |
| `region` | VARCHAR(128) | 是 | NULL | 地区 | | 素材提取 |
| `is_fan` | BOOLEAN | 否 | false | 是否粉丝 | | 素材提取 |
| `activity_tags` | JSONB | 否 | `'[]'` | 活动标签数组 | | 素材提取 |
| `ocr_confidence` | NUMERIC(4,3) | 是 | NULL | OCR 置信度 0–1 | CHECK 0–1 | 规则计算 |
| `status` | VARCHAR(16) | 否 | `'staged'` | 暂存状态 | CHECK `staging_status` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`session_id`,`source_tab`,`rank_no`,`nickname`)；IX(`artifact_id`)。

#### `fan_like_reward_log` 与 `fan_first_gift_log` 粉丝明细

两表字段一致，分别固定 `source_tab='like_reward'` / `'first_gift'`。

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `session_id` | VARCHAR(128) | 否 | — | 场次 ID | UK 组成部分 | 规则计算 |
| `session_date` | DATE | 否 | — | 场次日期 | IX | 素材提取 |
| `artifact_id` | VARCHAR(64) | 否 | — | 来源截图 | FK→`artifacts` | 系统生成 |
| `source_tab` | VARCHAR(16) | 否 | 固定值 | 来源 Tab | CHECK `fan_source_tab` | 素材提取 |
| `fan_uid` | UUID | 是 | NULL | 关联粉丝身份 | 复合 FK(`tenant_key`,`fan_uid`) | 规则计算 |
| `rank_no` | INTEGER | 否 | — | 排名 | CHECK > 0 | 素材提取 |
| `user_id` | VARCHAR(128) | 是 | NULL | 图中用户 ID（通常为空） | | 素材提取 |
| `nickname` | VARCHAR(256) | 否 | — | 昵称 | | 素材提取 |
| `is_nickname_truncated` | BOOLEAN | 否 | false | 昵称是否截断 | | 规则计算 |
| `wealth_level` | INTEGER | 是 | NULL | 等级 | | 素材提取 |
| `is_level_hidden` | BOOLEAN | 否 | false | 等级隐藏 | | 素材提取 |
| `contribution_value` | BIGINT | 否 | 0 | 贡献值 | CHECK >= 0 | 素材提取 |
| `watch_minutes` | INTEGER | 否 | 0 | 观看时长（分钟） | CHECK >= 0 | 素材提取 |
| `like_count` | BIGINT | 否 | 0 | 点赞次数 | CHECK >= 0 | 素材提取 |
| `comment_count` | INTEGER | 是 | NULL | 评论次数 | CHECK >= 0 | 素材提取 |
| `accompany_days_15d` | SMALLINT | 否 | 0 | 近15天陪伴分子 | CHECK >= 0 | 素材提取 |
| `accompany_total_15d` | SMALLINT | 否 | 0 | 近15天陪伴分母 | CHECK >= 0 | 素材提取 |
| `gender` | VARCHAR(16) | 否 | `'unknown'` | 性别 | CHECK `gender` | 素材提取 |
| `age` | SMALLINT | 是 | NULL | 年龄 | CHECK >= 0 | 素材提取 |
| `region` | VARCHAR(128) | 是 | NULL | 地区 | | 素材提取 |
| `is_fan` | BOOLEAN | 否 | false | 是否粉丝 | | 素材提取 |
| `activity_tags` | JSONB | 否 | `'[]'` | 活动标签 | | 素材提取 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束（两表同构）：UK(`tenant_key`,`team_id`,`session_id`,`rank_no`,`nickname`)；IX(`tenant_key`,`team_id`,`fan_uid`,`session_date`)。

#### `anchor_performance_daily` 主播每日业绩（XLSX）

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `biz_date` | DATE | 否 | — | 业务日期 | UK 组成部分 | 素材提取 |
| `anchor_id` | VARCHAR(64) | 是 | NULL | 主播 ID；未映射时为 NULL | 复合 FK→`anchors` | 规则计算/人工确认 |
| `anchor_raw_name` | VARCHAR(128) | 否 | — | 表格中的主播列名 | UK 组成部分 | 素材提取 |
| `is_main_account` | BOOLEAN | 否 | false | 是否“主号”列 | | 素材提取 |
| `live_hours` | NUMERIC(6,2) | 是 | NULL | 开播时长（小时） | CHECK >= 0 | 素材提取 |
| `wave` | BIGINT | 否 | 0 | 业绩（音浪） | CHECK >= 0 | 素材提取 |
| `remark` | VARCHAR(512) | 是 | NULL | 当日备注（划转/合播/团休） | | 素材提取 |
| `source_artifact_id` | VARCHAR(64) | 否 | — | 来源 XLSX | FK→`artifacts` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`biz_date`,`anchor_raw_name`)；IX(`tenant_key`,`team_id`,`anchor_id`,`biz_date`)。`anchor_id IS NULL` 的行即“待确认映射”队列；在本团有 `anchors:confirm` 权限的运营或总监确认后，回填 `anchor_id`、把原始列名追加到 `anchors.aliases`，并回填同团同列名的历史行。

#### `performance_daily_summary` 团每日业绩汇总

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 用户选择 |
| `biz_date` | DATE | 否 | — | 业务日期 | UK 组成部分 | 素材提取 |
| `live_hours` | NUMERIC(6,2) | 是 | NULL | 当日开播时长（小时） | CHECK >= 0 | 素材提取 |
| `total_wave` | BIGINT | 否 | 0 | 当日总音浪 | CHECK >= 0 | 规则计算 |
| `main_account_wave` | BIGINT | 是 | NULL | 主号音浪 | CHECK >= 0 | 素材提取 |
| `remark_raw` | TEXT | 是 | NULL | 备注原文 | | 素材提取 |
| `guarantee_target_wave` | BIGINT | 是 | NULL | 保底音浪目标 | | 主数据/计算 |
| `risk_level` | VARCHAR(8) | 否 | `'green'` | 保底风险 | CHECK `green`/`yellow`/`red` | 规则计算 |
| `source_artifact_id` | VARCHAR(64) | 否 | — | 来源 XLSX | FK→`artifacts` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`biz_date`)；主播明细以 `anchor_performance_daily` 为唯一事实源。

### 4.6 分析与输出

#### `support_cycles` 扶持周期（含审批）

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 系统生成 |
| `anchor_id` | VARCHAR(64) | 否 | — | 主播 | 复合 FK→`anchors` | 主数据 |
| `cycle_no` | SMALLINT | 否 | — | 周期序号（1、2……） | CHECK >= 1；UK 组成部分 | 规则计算 |
| `cycle_start` | DATE | 否 | — | 周期开始 | | 规则计算 |
| `cycle_end` | DATE | 否 | — | 周期结束 | CHECK `>= cycle_start` | 规则计算 |
| `wave_total` | BIGINT | 否 | 0 | 周期音浪业绩 | CHECK >= 0 | 规则计算 |
| `support_amount` | NUMERIC(12,2) | 否 | 0 | 扶持金额（元） | CHECK >= 0 | 规则计算 |
| `tier` | VARCHAR(16) | 否 | — | 扶持档位 | CHECK `support_tier` | 规则计算 |
| `status` | VARCHAR(16) | 否 | `'calculated'` | 状态（含审批状态） | CHECK `support_status` | 系统生成 |
| `approver_id` | VARCHAR(128) | 是 | NULL | 审批人 | | 人工确认 |
| `approved_at` | TIMESTAMPTZ | 是 | NULL | 审批时间 | | 人工确认 |
| `calculated_at` | TIMESTAMPTZ | 否 | now() | 计算时间 | | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `updated_at` | TIMESTAMPTZ | 否 | now() | 更新时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`anchor_id`,`cycle_no`)；周期按 `team_anchors.first_live_date` 每 30 自然日切分；审批卡片投递记 `deliveries`。
状态流转：`calculated` →（超额/特批）`pending_approval` → `approved` / `rejected`；基础/达标档直接 `calculated`（无需审批）。审批人固定为总监（不设主管角色）。

#### `review_decisions` 45/60 天研判

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 系统生成 |
| `anchor_id` | VARCHAR(64) | 否 | — | 主播 | 复合 FK→`anchors` | 主数据 |
| `window_day` | SMALLINT | 否 | — | 研判窗口（45/60） | CHECK IN (45,60) | 规则计算 |
| `biz_date` | DATE | 否 | — | 研判基准日 | UK 组成部分 | 规则计算 |
| `result` | VARCHAR(16) | 否 | — | 研判结果 | CHECK `review_result` | 规则计算 |
| `reason` | VARCHAR(256) | 是 | NULL | 触发原因 | | 规则计算 |
| `metrics_snapshot` | JSONB | 否 | `'{}'` | 当时指标快照 | | 规则计算 |
| `notified_at` | TIMESTAMPTZ | 是 | NULL | 预警推送时间（幂等） | | 系统生成 |
| `idempotency_key` | VARCHAR(128) | 否 | — | 幂等键 | UK | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束：UK(`tenant_key`,`team_id`,`anchor_id`,`window_day`,`biz_date`)；UK(`idempotency_key`)；60 天窗口的“升档”判定与 `support_cycles` 联动。

#### `skill_runs` Skill 运行

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_id` | VARCHAR(64) | 否 | — | 运行 ID | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 系统生成 |
| `artifact_id` | VARCHAR(64) | 是 | NULL | 触发素材 | FK→`artifacts` | 系统生成 |
| `skill_name` | VARCHAR(64) | 否 | — | Skill 名称 | | 系统配置 |
| `skill_version` | VARCHAR(32) | 否 | — | Skill 版本 | | 系统配置 |
| `trigger_type` | VARCHAR(16) | 否 | — | 触发方式 | CHECK `skill_trigger` | 系统生成 |
| `operator_id` | VARCHAR(128) | 是 | NULL | 手动触发人 `user_id`；定时为 NULL | | 飞书事件 |
| `status` | VARCHAR(16) | 否 | `'queued'` | 运行状态 | CHECK `skill_status` | 系统生成 |
| `input_refs` | JSONB | 否 | `'[]'` | 输入引用 + 当次使用的阈值配置快照 | | 系统生成 |
| `output` | JSONB | 是 | NULL | 结果快照 | | 规则计算 |
| `error` | TEXT | 是 | NULL | 失败原因 | | 系统生成 |
| `started_at` | TIMESTAMPTZ | 是 | NULL | 开始时间 | | 系统生成 |
| `finished_at` | TIMESTAMPTZ | 是 | NULL | 结束时间 | | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |

约束：IX(`tenant_key`,`team_id`,`skill_name`,`created_at`)。Skill 只读标准事实表，不直接读原始截图。

#### `deliveries` 飞书卡片投递

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `delivery_id` | VARCHAR(36) | 否 | — | 投递 ID（幂等键） | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `team_id` | VARCHAR(64) | 否 | — | 归属团 | 复合 FK→`teams` | 系统生成 |
| `kind` | VARCHAR(32) | 否 | — | 内容类型 | CHECK `delivery_kind` | 规则计算 |
| `recipient_type` | VARCHAR(16) | 否 | — | 接收方类型 | CHECK `delivery_recipient_type` | 规则计算 |
| `recipient_id` | VARCHAR(128) | 否 | — | chat_id 或 open_id | | 规则计算 |
| `payload` | JSONB | 否 | `'{}'` | 卡片内容快照 | | 规则计算 |
| `message_id` | VARCHAR(128) | 是 | NULL | 飞书消息 ID | | 系统生成 |
| `status` | VARCHAR(16) | 否 | `'pending'` | 投递状态 | CHECK `delivery_status` | 系统生成 |
| `skill_run_id` | VARCHAR(64) | 是 | NULL | 来源运行 | FK→`skill_runs` | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 创建时间 | | 系统生成 |
| `sent_at` | TIMESTAMPTZ | 是 | NULL | 发送时间 | | 系统生成 |

规则：`delivery_id` 幂等防重复发送；团队默认发 `teams.reminder_chat_id` 和负责人；总监接收汇总和审批卡。

#### `audit_logs` 审计

| 字段 | 类型 | 空 | 默认 | 含义 | 枚举 / 约束 | 来源 |
| --- | --- | --- | --- | --- | --- | --- |
| `id` | BIGSERIAL | 否 | 序列 | 自增主键 | PK | 系统生成 |
| `tenant_key` | VARCHAR(64) | 否 | — | 所属公司 | FK→`tenants` | 系统生成 |
| `actor_id` | VARCHAR(128) | 是 | NULL | 操作人 `user_id`；系统为 NULL | 复合 FK→`users` | 飞书事件 |
| `actor_role` | VARCHAR(16) | 是 | NULL | 操作人角色或 `system` | | 系统生成 |
| `team_id` | VARCHAR(64) | 是 | NULL | 涉及团 | | 系统生成 |
| `dataset` | VARCHAR(32) | 是 | NULL | 业务数据维度 | CHECK `dataset` | 系统生成 |
| `action` | VARCHAR(32) | 否 | — | 操作动作 | CHECK `action` | 系统生成 |
| `resource_type` | VARCHAR(32) | 是 | NULL | 资源类型（artifact/session/fan/team/approval…） | | 系统生成 |
| `resource_id` | VARCHAR(128) | 是 | NULL | 资源 ID | | 系统生成 |
| `decision` | VARCHAR(8) | 否 | — | 授权结果 | CHECK `allow`/`deny` | 系统生成 |
| `detail` | JSONB | 否 | `'{}'` | 上下文（前后值、失败原因） | | 系统生成 |
| `created_at` | TIMESTAMPTZ | 否 | now() | 记录时间 | | 系统生成 |

约束：IX(`tenant_key`,`created_at`)；IX(`tenant_key`,`actor_id`,`created_at`)；IX(`tenant_key`,`team_id`,`created_at`)。只追加。

## 5. 关键约束与单一事实源

### 5.1 唯一约束

| 表 | 唯一键 |
| --- | --- |
| `users` | (`tenant_key`,`user_id`)、(`tenant_key`,`feishu_open_id`) WHERE NOT NULL |
| `teams` | (`tenant_key`,`team_id`)、(`tenant_key`,`name`) |
| `anchors` | (`tenant_key`,`anchor_id`) |
| `team_anchors` | (`tenant_key`,`team_id`,`anchor_id`) |
| `daily_session_list` | (`tenant_key`,`team_id`,`start_time`) |
| `session_traffic_detail` | (`tenant_key`,`team_id`,`session_id`) |
| `fan_identity_map` | `fan_uid`、(`tenant_key`,`fan_uid`)、(`tenant_key`,`platform_user_id`) WHERE NOT NULL |
| `fan_ingest_staging` | (`tenant_key`,`team_id`,`session_id`,`source_tab`,`rank_no`,`nickname`) |
| `fan_like_reward_log` / `fan_first_gift_log` | (`tenant_key`,`team_id`,`session_id`,`rank_no`,`nickname`) |
| `anchor_performance_daily` | (`tenant_key`,`team_id`,`biz_date`,`anchor_raw_name`) |
| `performance_daily_summary` | (`tenant_key`,`team_id`,`biz_date`) |
| `support_cycles` | (`tenant_key`,`team_id`,`anchor_id`,`cycle_no`) |
| `review_decisions` | (`tenant_key`,`team_id`,`anchor_id`,`window_day`,`biz_date`)、`idempotency_key` |
| `deliveries` | `delivery_id`（主键即幂等键） |

### 5.2 单一事实源

| 事实 | 唯一来源 |
| --- | --- |
| 场次列表（CSV） | `daily_session_list` |
| 单场流量/时长（截图） | `session_traffic_detail` |
| 粉丝身份 | `fan_identity_map` |
| 粉丝明细 | `fan_like_reward_log` / `fan_first_gift_log` |
| 主播每日业绩 | `anchor_performance_daily` |
| 团每日业绩汇总 | `performance_daily_summary` |
| 扶持档位/金额/审批 | `support_cycles` |
| 45/60 天研判 | `review_decisions` |
| 权限 | `permission_grants` |
| 审计 | `audit_logs` |

## 6. 端到端流程

### 6.1 配置阶段（总监/管理员）

1. 建立公司 `tenants`；导入 `users`，指定总监和运营（`manager_id`）。
2. 建 `teams` 并指定唯一 `owner_operator_id`、别名、提醒群。
3. 建 `anchors`，用 `team_anchors` 绑定多个团并录入各团 `first_live_date`。
4. 为运营生成默认 `permission_grants`；按需追加指定团授权。
5. 阈值/公式放应用配置（如 `anchor_support_guard` 的 7000/20%/档位，`session_traffic_funnel` 的 5%/45–75 分钟），**全局统一、不做团级覆盖**。

### 6.2 日常流程

| 步骤 | 行为 | 写入/读取 |
| --- | --- | --- |
| 1 事件 | 飞书验签、`message_id` 幂等、识别租户/操作人 | `message_events`、`users` |
| 2 选团 | 运营选团，校验 read 权限，写当前团 | `conversation_contexts`、`teams` |
| 3 上传 | 分类素材、校验 upload 权限、存文件 | `ingest_batches`、`artifacts` |
| 4 提取 | CSV/XLSX/截图解析，取日期/月份/场次 | `artifacts.canonical_data` |
| 5 校验确认 | 日期一致、场次归属、断号、低置信度 → 人工确认 | `artifacts.confirmed_by/at`、`audit_logs` |
| 6 入库 | 写标准事实表，记录来源素材 | `daily_session_list`、`session_traffic_detail`、`fan_*`、`anchor_performance_daily`、`performance_daily_summary` |
| 7 分析 | 校验 analyze/read 权限，只读授权团事实 | `skill_runs` |
| 8 输出 | 算档/研判/审批/预警卡片 | `support_cycles`、`review_decisions`、`deliveries` |
| 9 审计 | 允许与拒绝均记录 | `audit_logs` |

素材归属规则：

- CSV：`biz_date` 取行内开播日期；同批多行必须同一天；GBK 解码。
- 截图：以流量明细的 `start_time` 生成 `session_id`/`session_date`；粉丝截图继承当前场次，并校验日期一致。
- XLSX：`business_month` 取表标题/文件名；主播列名先做去空白/统一括号等标准化，再用本租户 `anchors` 的 `stage_name`/`real_name`/`aliases` 匹配：唯一命中自动绑定 `anchor_id`；无命中或命中多个进入“待确认映射”，确认后回写 `aliases` 并回填；不猜、不强行绑定。
- 图像类型按标题+高亮 Tab 识别，置信度低于阈值/类型不明直接打回。
- 所有业务日期都不采用文件名或上传时间。

### 6.3 定时任务

- 每日 10:00 报告：按团发负责人，总监收全公司汇总。
- `anchor_support_guard` 每日扫描命中第 30/45/60 天的团-主播，幂等生成算档/研判/审批/预警。
- 素材缺失提醒按 `(team, day, group)` 检查。
- 负责人/权限/主播加入离开变更即时生效并写审计。

### 6.4 权限检查

```text
飞书事件 -> open_id 按 (tenant_key, feishu_open_id) 解析出 users.user_id
 -> 校验 users.status=active
 -> 解析当前 team_id -> can(actor, dataset, action, team_id)
 -> 通过：按 tenant_key + 授权团范围查询 -> 输出脱敏卡片 -> audit_logs
 -> 拒绝：audit_logs(decision=deny)，不泄露其他团数据
```

## 7. 与现有实现的映射

| 现状 | 目标 |
| --- | --- |
| `operator_permissions`（role/dataset/actions/team_scope） | 迁移为 `permission_grants`（增加 `subject_type`、`team_scope_mode`、`team_ids`） |
| 现有 `operator_id` 直接存飞书 open_id | `users` 增加内部 `user_id` + `feishu_open_id`；业务表改用内部 `user_id`，飞书事件先按 open_id 解析用户 |
| `pi_teams` 无负责人 | 继续复用 `pi_teams` 作为团队表，增加 `owner_operator_id`、`aliases`、`created_at`、`updated_at`（`reminder_chat_id` 已有） |
| 无主播/团-主播表 | 新增 `anchors`、`team_anchors`、`anchor_performance_daily` |
| `ingest_batches.report_date` 必填 | 批次不绑定日期，日期/月份/场次存 `artifacts` |
| `picture.sql` 用 `guild_id`/`team_name` | 统一为 `tenant_key` + `team_id` |
| 工具授权 `require(context, dataset, action)` | 增加 `team_id` 校验 |
| 无审计 | 新增 `audit_logs` |
| 无扶持/研判 | 新增 `support_cycles`、`review_decisions` |
| `message_events` 无租户 | 增加 `tenant_key` |
| `fan_ingest_staging` 用 `guild_id` | 统一 `tenant_key` + `team_id` |

## 8. 已确认（2026-12-21）

1. 审批：不引入主管角色，超额档/特批档均由总监审批。
2. 阈值/公式：应用配置、全局统一，不做团级覆盖。
3. 任务表：暂不引入。
4. 主播列名映射：总监在 Web 后台维护主播档案与别名（XLSX 列名）；XLSX 上传时自动匹配，未匹配/歧义进入待确认，本团运营（`anchors:confirm`）或总监确认。
