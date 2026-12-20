---
name: screenshot_ingest
version: v1.0
triggers:
  - 上传单场流量明细截图（`直播场次详情`）
  - 上传观众贡献截图（`点赞打赏` tab 或 `首次送礼` tab）
inputs:
  required_context:
    - guild_id
    - team_name          # 必填预留字段：团名（若图中无法识别，须弹飞书下拉框让运营补选）
    - session_date       # 归属场次日期，格式 YYYY-MM-DD（可从开播时间自动提取或人工确认）
  artifacts:
    - img_traffic_detail # 直播场次详情截图
    - img_like_reward    # 观众贡献 -> 点赞打赏 列表截图（支持多张翻页/重叠截图）
    - img_first_gift     # 观众贡献 -> 首次送礼 列表截图（支持多张翻页/重叠截图）
tools_allowed:
  - classify_screenshot        # 识别截图类型并给出置信度
  - extract_traffic_detail     # 提取流量明细结构化 JSON
  - extract_fan_contrib_list   # 提取粉丝列表结构化 JSON（区分 like_reward / first_gift）
  - stage_to_db                # 写入暂存表并执行多页截图去重
  - commit_to_prod_tables      # 人工确认后写入对应正式表
  - send_feishu_card           # 返回识别预览与入库确认卡片
output_schema: ingest_preview_card_v1
human_in_the_loop:
  require_confirm_before_write: true
  confirm_actions:
    - commit_to_prod_tables
---

# 1. 图片分类与分表路由规则
每次收到截图时，先判定截图左上角标题与高亮 Tab，严格路由至对应目标表：

1. **流量明细图**（左上角含 `直播场次详情`，含 `营收指标` / `流量指标` / `互动指标`）
   - 目标正式表：`session_traffic_detail`
2. **点赞打赏粉丝图**（左上角含 `观众贡献`，且蓝色高亮 Tab 为 `点赞打赏`）
   - 目标正式表：`fan_like_reward_log`
3. **首次送礼粉丝图**（左上角含 `观众贡献`，且蓝色高亮 Tab 为 `首次送礼`）
   - 目标正式表：`fan_first_gift_log`

> 若截图模糊、不是以上三类或置信度低于 `0.85`，直接通过飞书卡片打回提示重传，禁止猜测入库。

---

# 2. 表一字段提取规范：`session_traffic_detail`（流量明细）
- **归属与基础信息**：
  - `guild_id`：公会ID（来自上下文）
  - `team_name`：**团名（必填预留字段；图中通常只有直播间标题，优先从上下文读取，缺失时置空并强制提醒运营补选）**
  - `room_title`：直播间标题（如 `新茶第一天上市。。。。`）
  - `session_pass_status`：场次达标状态（如 `不达标` / `达标`）
  - `agent_name`：经纪人名称
  - `start_time` / `end_time`：开播时间、关播时间（标准格式 `YYYY-MM-DD HH:MM:SS`）
  - `duration_text` / `duration_sec`：直播时长原文及换算后的总秒数
- **营收指标**：
  - `wave_income`（收获音浪，整数）、`gift_users`（送礼人数）、`gift_rate`（送礼率，存小数如 `0.09`）
  - `member_income`（会员收入，元）、`star_guard_income`（星守护收入）
- **流量指标**：
  - `exposure_users`（曝光人数，“1.9万”需标准化为 `19000`，同时保留原文备份或标记约数）、`enter_users`（进房人数）、`enter_rate`（进房率，存小数如 `0.042`）
  - `avg_online_users`（平均在线人数）、`peak_online_users`（最高在线人数）
- **互动指标**：
  - `avg_watch_minutes`（人均停留时长，分钟，浮点）、`comment_users`（评论人数）、`like_count`（点赞次数）
  - `new_fans`（新增粉丝）、`share_count`（分享次数）、`join_fan_club_users`（加粉丝团人数）
- **环比对比字段（可选存 JSON）**：`compare_last_7_sessions`（各项指标下方的“较近7场 +/-”数值）

---

# 3. 表二 & 表三字段提取规范：粉丝行为明细
`fan_like_reward_log`（点赞打赏表）与 `fan_first_gift_log`（首次送礼表）**分开入两张表**，但共用以下标准化字段结构：

| 字段名 | 类型 | 说明与清洗规则 |
| :--- | :--- | :--- |
| `guild_id` | string | 公会 ID（上下文注入） |
| `team_name` | string | 团名（上下文注入，关联对应流量场次） |
| `session_id` | string | 关联场次唯一键（如 `team_name + start_time`） |
| `session_date` | date | 场次日期 `YYYY-MM-DD` |
| `source_tab` | string | 固定值：`like_reward` 或 `first_gift` |
| `rank_no` | int | 列表左侧排名序号（如 `1`, `21`, `56`） |
| `user_id` | string/null | **用户 ID**（图中若未展示抖音号/UID 则置 `null`，禁止编造；若后端已匹配到内部 `fan_uid` 则由代码回填） |
| `nickname` | string | 原始昵称（保留表情与截断 `...`，便于人工核对） |
| `is_nickname_truncated` | bool | 昵称是否含 `...` 截断（是则标记 `true`） |
| `wealth_level` | int/null | 财富/荣誉等级（紫色徽章数字；若显示 `**` 隐藏则置 `null`，并记 `is_level_hidden = true`） |
| `is_level_hidden` | bool | 等级是否为 `**` |
| `contribution_value` | int | 贡献值（整数） |
| `watch_minutes` | int | 观看时长（提取分钟整数，如 `6分钟` -> `6`） |
| `like_count` | int | 点赞次数（整数） |
| `comment_count` | int/null | 评论次数（整数；若显示 `-` 则置 `null`） |
| `accompany_days_15d` | int | 近15天陪伴次数分子（如 `2/8` -> `2`） |
| `accompany_total_15d` | int | 近15天陪伴次数分母（如 `2/8` -> `8`） |
| `gender` | string | 性别（`♂` -> `male`，`♀` -> `female`，无图标 -> `unknown`） |
| `age` | int/null | 年龄（如 `25岁` -> `25`；无标签置 `null`；若出现明显异常值如 `103岁`、`99岁`、`84岁` 原样保留并交由分析层过滤） |
| `region` | string/null | 地区（如 `长沙`、`成都`、`巴黎`；无标签置 `null`） |
| `is_fan` | bool | 是否是粉丝（含灰色 `粉丝` 标签为 `true`，否则为 `false`） |
| `activity_tags` | array[string] | 蓝色标签列表（如 `["近7天在直播间活跃"]`、`["近7天打赏过你"]`、`["贡献值较上一场增长100.00%"]`） |
| `raw_page_no` | int/null | 截图底部高亮页码（用于核对是否漏页） |

---

# 4. 多图去重与异常校验（落库前必做）
1. **滚动截图去重**：多张截图存在上下行重叠时，以 `(session_id, source_tab, rank_no, nickname)` 作为暂存表唯一去重键，合并保留字段最完整的一条。
2. **截断/缺页提醒**：
   - 若多张截图之间的 `rank_no` 出现断号（例如缺了第 7～20 名），在预览卡片顶部明确提示：“检测到排名断号：`7-20`，请确认是否漏传截图”；
   - 若顶部/底部某行被截断（如仅露出头像或半行文字），不强行入库，提示忽略该残缺行（通常会在相邻截图完整出现）。

---

# 5. 输出规范与确认卡点（飞书卡片）
- **严禁输出中间 OCR 原始文本、推理过程、SQL 或内部字段名**。
- 先发预览卡片给运营，展示：
  - 识别类型与目标归属（`团名`、`开播时间`、`场次日期`）；
  - 本次有效入库条数、自动去重条数、是否存在断号/漏页；
  - 关键摘要（如流量图的核心 4 个指标；粉丝图的 Top 3 贡献与潜力新粉提示）；
  - 按钮：【确认入库】 / 【补选团名】 / 【重新上传】。
- 运营点击【确认入库】后，调用 `commit_to_prod_tables` 写入正式表。