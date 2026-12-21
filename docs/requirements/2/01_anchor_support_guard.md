---
name: anchor_support_guard
version: v1.0
domain: guild_operations
triggers:
  - 每日定时扫描主播开播天数（命中第 30 天周期结算、第 45 天研判窗口、第 60 天研判窗口）
  - 手动触发某主播/某团扶持核算与淘汰研判
inputs:
  required_context:
    - guild_id
    - team_name
    - biz_date                 # 研判基准日期，格式 YYYY-MM-DD
  configurable_params:
    support_formula:
      base_amount: 7000        # 扶持计算基数（元）
      wave_deduction_rate: 0.20 # 音浪业绩抵扣比例（20%）
      floor_amount: 0          # 扶持下限（元，防负数）
    cycle_days: 30             # 扶持计算周期（自然日）
    tier_thresholds:
      basic_max: 1500          # <= 1500 基础保底档
      standard_max: 2500       # 1501 - 2500 达标档
      excess_max: 4000         # 2501 - 4000 超额审批档（需运营主管确认）
                               # > 4000 特批档（需运营总监确认）
    window_day_1: 45           # 第一次研判窗口（开播第 45 天）
    window_day_2: 60           # 第二次研判窗口（开播第 60 天）
    recent_avg_days: 7         # 第 45 天研判对比的近 N 日均业绩
tools_allowed:
  - query_anchor_first_live_list   # 按 guild_id / team_name 查询主播首播日期与在播状态
  - query_anchor_wave_series       # 查询主播按日音浪业绩序列（已脱敏/映射）
  - upsert_support_cycle_record    # 写入/更新某周期扶持金额、档位与审批状态
  - record_review_decision         # 记录第 45/60 天研判结果（幂等防重推）
  - send_feishu_approval_card      # 推送审批卡（运营主管 / 运营总监）
  - send_feishu_alert_card         # 推送淘汰预警卡（对应运营）
human_in_the_loop:
  require_confirm_before_action: true
  confirm_actions:
    - approve_excess_support_tier    # 运营主管确认：超额审批档
    - approve_special_support_tier   # 运营总监确认：特批档
    - confirm_elimination_alert      # 确认淘汰预警并触发后续跟进
---

# 1. 目标与边界
本 Skill 负责主播**首 30 日保护期扶持算档、第 45 天与第 60 天淘汰研判窗口执行、分级审批流转与运营预警推送**。
- 缺少 `first_live_date` 的主播不进入窗口研判，单独列入“待补齐首播日期”清单。
- 同一主播在同一窗口期（如 `day_45`、`day_60`）已生成且未变更的研判记录，须幂等跳过，避免重复轰炸。

# 2. 扶持计算与分档规则
对每位主播按 `first_live_date` 切分 30 个自然日周期（周期 1：`[first_live_date, +29d]`；周期 2：`[+30d, +59d]`）：
1. **扶持金额计算**：
   - `support_amount = max(floor_amount, base_amount - cycle_wave_performance * wave_deduction_rate)`
2. **分档映射**：
   - `<= 1500` → `基础保底档`
   - `1501 ~ 2500` → `达标档`
   - `2501 ~ 4000` → `超额审批档`（**需运营主管确认**）
   - `> 4000` → `特批档`（**需运营总监确认**）
3. **首 30 日保护**：开播前 30 日（`elapsed_days <= 30`）**不触发淘汰**，仅完成算档与对应审批推送。

# 3. 研判窗口执行规则

## 3.1 第一次研判窗口（开播第 45 天）
- **筛选对象**：`elapsed_days == 45` 且周期 1 档位为 `超额审批档` 或 `特批档` 的主播。
- **对比口径**：
  - 计算近 7 日平均业绩（`[biz_date - 6d, biz_date]`，按有效开播/自然日口径与底层工具保持一致）。
  - 计算开播最初 30 日平均业绩（周期 1 合计 / 30 或有效天数均值，需与底层对齐）。
- **判定与推送**：
  - 若 `recent_7d_avg <= first_30d_avg`：标记 **淘汰提示（45天窗口未超首30日均值）**，推送对应运营。
  - 若 `recent_7d_avg > first_30d_avg`：标记 **通过观察**，无需淘汰提示。

## 3.2 第二次研判窗口（开播第 60 天）
- **筛选对象**：`elapsed_days == 60` 的**所有在播主播**。
- **对比口径**：比较 `cycle_2_tier`（第 2 个 30 日扶持档位）与 `cycle_1_tier`（第 1 个 30 日扶持档位）。
- **判定与推送**：
  - 按档位排序：`基础保底档(1) < 达标档(2) < 超额审批档(3) < 特批档(4)`。
  - 若 `cycle_2_tier > cycle_1_tier`（例如 `基础保底档 -> 达标档`）：标记 **淘汰提示（第2周期扶持升档）**，推送对应运营。
  - 否则：标记 **正常/持平或降档**，无需淘汰提示。

# 4. 审批与推送规范（飞书卡片）
- **超额审批档 / 特批档**：推送对应审批人卡片（主管/总监），附主播脱敏标识、周期区间、扶持金额、确认/驳回按钮。
- **淘汰提示**：推送对应运营卡片，明确写明**窗口类型（第45天/第60天）**、**触发原因**、**建议动作（约谈/调岗/淘汰复核）**。
- **严禁输出**：内部 SQL、计算公式推导链、脱敏前真实身份映射表。