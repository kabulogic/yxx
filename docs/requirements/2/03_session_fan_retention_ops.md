---
name: session_fan_retention_ops
version: v1.0
domain: guild_operations
triggers:
  - 接收到当场流量数据截图（已入库 `session_traffic_detail`）与本场点赞打赏粉丝截图（已入库 `fan_like_reward_log`）
inputs:
  required_context:
    - guild_id
    - team_name               # 必填：团名
    - session_id              # 必填：当场唯一标识
    - session_date            # 必填：场次日期，格式 YYYY-MM-DD
  configurable_params:
    first_gift_lookback_days: 3           # 向前调取首次送礼的天数（固定 3 天）
    potential_first_gift_min_wave: 1000   # 潜力粉丝首礼阈值（> 1000 音浪）
    whale_session_wave_threshold: 10000   # 重点大哥单场消费阈值（10,000 音浪）
    whale_trend_lookback_days: 7          # 重点大哥消费趋势回看天数（7 天）
    short_session_min_sec: 2700           # 45 分钟（2700 秒）
    short_session_max_sec: 4500           # 75 分钟（4500 秒）
    long_session_min_sec: 7200            # 120 分钟（7200 秒）
    traffic_pool_tiers:
      cold_start_max: 4000                # 0 - 4,000：冷启动阶段
      primary_max: 10000                  # 4,000 - 10,000：初级流量池
      intermediate_max: 50000             # 10,000 - 50,000：中级流量池
                                          # > 50,000：高级流量池
tools_allowed:
  - query_session_traffic_detail   # 查询当场流量、时长、音浪与进房指标
  - query_fan_like_reward_log      # 查询本场及近 7 天该团点赞打赏明细（含 fan_uid / 昵称）
  - query_fan_first_gift_log       # 查询该团前 3 天的首次送礼明细
  - send_feishu_card               # 输出飞书复盘与重点粉丝跟进卡片
human_in_the_loop:
  require_confirm_before_action: false
---

# 1. 目标与边界
本 Skill 负责在单场流量数据与点赞打赏截图入库后，完成**返场复送率核算、潜力粉丝挖掘、分时长（45～75 分钟 / >120 分钟）流量与音浪转化诊断，以及单场消费 ≥ 10,000 音浪用户的近 7 天消费趋势分析**。
- 不负责截图 OCR 识别、多页去重与底层落库（交由 `screenshot_ingest` Skill 处理）。
- 若存在 `is_nickname_truncated = true` 或 `fan_uid` 为空的记录，优先按 `fan_uid` 关联；无法精确关联时仅标注“昵称截断待核对”，严禁强行合并错认。

# 2. 返场复送率与潜力粉丝名单

## 2.1 返场复送率计算
1. 调用 `query_fan_first_gift_log`，拉取 `[session_date - 3d, session_date - 1d]` 内该团（`guild_id + team_name`）的**首次送礼去重用户集合**（记为 `first_gift_users_3d`）。
2. 调用 `query_fan_like_reward_log`，拉取本场（`session_id`）的**有贡献/送礼用户集合**（记为 `current_gift_users`，`contribution_value > 0`）。
3. **返场复送人数** = `first_gift_users_3d` 与 `current_gift_users` 的交集人数。
4. **返场复送率** = `返场复送人数 / count(first_gift_users_3d)`（分母为 0 时输出“前 3 天无首礼基线”）。

## 2.2 潜力粉丝名单筛选（满足其一即入选）
- **高价值首礼潜客**：前 3 天或本场首次送礼记录中，单场贡献值 **> `1,000` 音浪**；
- **返场消费递增潜客**：命中 `返场复送人数` 且本场 `contribution_value` **> 其前 3 天首次送礼时的 `contribution_value`**。
- 输出时附带：**脱敏/展示昵称、财富等级（`is_level_hidden` 标 `**`）、入选原因（首礼>1000 / 返场递增）、前次→本场音浪对比、陪伴次数、是否粉丝**，便于运营直接私信维护。

# 3. 分时长流量评级与音浪转化诊断
从 `session_traffic_detail` 读取本场 `duration_sec`（直播总秒数）、`exposure_users`（曝光人数）、`wave_income`（收获音浪）、`enter_users`（进房人数）、`gift_users`（送礼人数）：

## 3.1 45 分钟～75 分钟场次（`2700 <= duration_sec <= 4500`）
计算 `单小时曝光人数 = exposure_users / (duration_sec / 3600)`，按以下 4 档输出场次评级：

| 单小时曝光人数区间 | 流量池阶段 | 核心优化重心 |
| :--- | :--- | :--- |
| `0 ~ 4,000` | **冷启动阶段** | 重点在**内容调整**与**优化停留** |
| `4,000 ~ 10,000` | **初级流量池** | **优化停留的同时，优化评论与送礼数据** |
| `10,000 ~ 50,000` | **中级流量池** | **重点关注评论和送礼数据是否达标** |
| `> 50,000` | **高级流量池** | **重点关注粉丝回访率与送礼率** |

## 3.2 超过 120 分钟的长场次（`duration_sec > 7200`）
必须计算并输出**每小时音浪转化率**相关指标：
- **每小时音浪产出** = `wave_income / (duration_sec / 3600)`
- **每小时单进房音浪转化（UV 价值）** = `(wave_income / enter_users) / (duration_sec / 3600)`（或同时展示总 `音浪/进房人数` 与 `每小时音浪产出`，若 `enter_users == 0` 则置 `null`）
- 提示运营关注长场次中后段的体力衰减与互动效率波动。

> 若场次时长在 `75 ~ 120 分钟` 或 `< 45 分钟`，仅做常规基础指标展示，并标注“未落入 45～75 分钟评级区间或 >120 分钟长场区间”。

# 4. 本场消费 ≥ 10,000 音浪用户近 7 天消费趋势
1. 在本场 `fan_like_reward_log` 中筛选 `contribution_value >= 10000` 的用户。
2. 对每位达标用户，调用 `query_fan_like_reward_log` 拉取其在 `[session_date - 6d, session_date]` 内**本团（`guild_id + team_name`）**的全部场次消费记录。
3. 按时间正序整理每日/每场消费金额，并输出简明**趋势说明**：
   - **持续上升 / 爆发**：近 7 天呈递增趋势或本场创 7 日新高；
   - **稳定核心**：近 7 天多次到场且消费波动平缓；
   - **高位回落 / 预警**：较近 7 天峰值明显下滑，提示运营重点情绪维系；
   - **首次大额到场**：近 7 天此前无本团消费记录，提示