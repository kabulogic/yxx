# Feishu Pi Agent 改造技术规格

## 1. 规格定位

本规格将新的业务需求转化为可实施的技术契约。它约束模块接口、数据结构、状态、Tool、卡片行为、调度和验收方式。

产品范围以以下五类每日输入为准。

- 业绩表 CSV。
- 当日场次列表 CSV。
- 单场流量明细截图。
- 首次送礼粉丝截图。
- 点赞打赏粉丝截图。

系统采用现有 Python Feishu Gateway 加独立 Node.js Pi Agent Runtime 的部署方式。Pi 负责意图、Session、Skill 和 Tool 编排。Python 负责确定性解析、历史查询、权限、审计和飞书交付。部署目标主机为 `118.145.206.50`，远端项目目录为 `/root/project/yxx`。

## 2. 系统边界

### 2.1 Feishu Gateway

Gateway 必须负责以下事项。

- 接收和验证飞书事件。
- 取得 `tenant_key`、`open_id`、`union_id`、`chat_id` 和 `message_id`。
- 使用 `message_id` 实现事件幂等。
- 下载文件或图片并创建 Artifact。
- 构造 AgentRequest。
- 解析 Session。
- 发送和更新飞书卡片。
- 接收并校验卡片动作。

Gateway 不负责趋势判断、粉丝筛选和业务建议生成。

### 2.2 Pi Agent Runtime

Pi Runtime 必须负责以下事项。

- 恢复或创建 Pi Session。
- 加载系统上下文和 Skill。
- 识别用户意图。
- 选择一个或多个 Skill。
- 规划 Tool 调用。
- 读取 Tool 结构化结果。
- 生成业务结论和卡片内容。

### 2.3 Harness Tool

Harness Tool 必须负责以下事项。

- 为 Pi 提供 Artifact 的受控访问。
- 调用表格解析和视觉理解能力。
- 查询团队前面三天的历史数据。
- 提供统一的结构化结果入库接口。
- 生成喜报图片。
- 发送和更新结果卡片。

## 3. 部署结构

```text
feishu-gateway，Python
  ├─ FastAPI 事件接口
  ├─ Artifact Ingestor
  ├─ Session Resolver
  ├─ AgentRequest Builder
  └─ Feishu Card Delivery
          ↓ RPC 或内部 HTTP
pi-agent-service，Node.js
  ├─ Pi SessionManager
  ├─ ResourceLoader
  ├─ Skill Catalog
  ├─ Tool Registry
  └─ Agent Event Stream
          ↓
python-harness-tools
  ├─ CSV Adapter
  ├─ Screenshot Adapter
  ├─ History Query Adapter
  ├─ Deterministic Calculation Adapter
  └─ Persistence Adapter
          ↓
PostgreSQL、Redis、Celery、对象存储
```

## 3.1 现有部署环境

当前服务器为 `118.145.206.50`，项目位于 `/root/project/yxx`。Docker Compose 已配置以下服务。

| 服务 | 作用 |
| --- | --- |
| `api` | FastAPI 飞书事件接口 |
| `worker` | Celery Worker |
| `beat` | Celery Beat 定时调度 |
| `event_listener` | 飞书长连接事件监听 |
| `postgres` | PostgreSQL 16 |
| `redis` | Redis 任务队列和状态后端 |
| `minio` | SeaweedFS Mini 提供的 S3 兼容对象存储 |

Pi Agent Service 需要作为新的 Compose 服务部署在同一主机，通过 Compose 网络访问现有服务。Python Gateway 和 Worker 继续使用服务器上的 `.env`，不复制或提交密钥。

## 3.2 模型服务配置

Pi Agent Runtime 和 Python Harness Tool 使用服务器当前配置的火山引擎 Ark OpenAI 兼容服务。

```text
MODEL_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
MODEL_NAME=doubao-seed-2-1-lite-260915
MODEL_TIMEOUT_SECONDS=120
MODEL_MAX_RETRIES=2
MODEL_RETRY_BACKOFF_SECONDS=1
VISION_CONFIDENCE_THRESHOLD=0.85
```

`MODEL_API_KEY` 只从 `/root/project/yxx/.env` 或容器运行环境注入。代码、Pi Session、ToolCall、卡片和日志不得保存该密钥。

新服务必须读取同一组模型环境变量，确保 Pi Runtime 与 Python Harness Tool 使用一致的模型服务。

## 3.3 Pi Workspace

Pi Agent Service 需要独立 Workspace。Workspace 用于保存静态系统资源、Skill、租户上下文、Session 文件和受控的运行临时文件。

```text
/data/pi-workspaces/
  resources/
    skills/
    prompts/
  tenants/
    {tenant_key}/
      .pi/
      SYSTEM.md
      AGENTS.md
  sessions/
    {tenant_key}/{conversation_id}/
  runs/
    {run_id}/
```

Workspace 使用 Docker volume 挂载到 Pi Agent Service。租户目录按 `tenant_key` 隔离，会话目录按 `conversation_id` 进一步隔离。用户输入不能构造 Workspace 路径。

原始 CSV、图片和生成报告继续保存在对象存储。Workspace 保存 Artifact 引用、摘要、Skill 资源、Session 记录和受控临时文件。长期业务数据、操作人员权限和审计记录保存在 PostgreSQL。

### 3.4 普通对话和文件透传

Gateway 将以下内容透传给 Pi。

- 用户文本和当前会话摘要。
- `tenant_key`、`operator_id`、`open_id`、`union_id` 和 `chat_id`。
- 附件 Artifact 引用、文件名、媒体类型和业务日期候选值。
- 回复目标和已有进度卡片 ID。

Pi 可以直接生成普通文本回复，也可以调用数据摄取 Skill、业务 Skill 或交付 Tool。文件内容通过 Artifact Tool 受控读取，原始本地路径和对象存储密钥不进入 Pi 上下文。

## 4. AgentRequest 契约

```json
{
  "run_id": "run-20261219-001",
  "conversation_id": "tenant-001:p2p:ou-001",
  "tenant_key": "tenant-001",
  "operator_id": "ou-001",
  "user_id": "ou-001",
  "open_id": "ou-001",
  "union_id": null,
  "chat_id": "oc-001",
  "chat_type": "p2p",
  "message_id": "om-001",
  "message": "分析今天的流量和潜力粉丝",
  "business_date": "2026-12-19",
  "team_id": "team-001",
  "attachments": [
    {
      "artifact_id": "artifact-001",
      "artifact_type": "traffic_detail_image",
      "file_name": "单场流量明细.png",
      "content_type": "image/png",
      "size_bytes": 123456,
      "sha256": "..."
    }
  ],
  "permissions": ["fan_analysis:read"],
  "reply_context": {
    "reply_to_message_id": "om-001",
    "progress_message_id": null
  }
}
```

约束如下。

- `operator_id` 直接取自飞书事件 `event.sender.sender_id.open_id`。`tenant_key + operator_id` 构成租户内操作人员身份。
- `run_id`、`conversation_id`、`tenant_key` 和用户身份由服务端生成或注入。
- `business_date` 经过服务端时区转换。
- `team_id` 由文件、用户配置或会话上下文确定，无法确定时进入确认流程。
- `attachments` 只引用 Artifact，不包含本地路径和临时下载地址。
- 模型生成的 Tool 输入不能覆盖服务端注入的身份和权限字段。

`operator_id` 是每次 Tool 调用的必填字段。Gateway 从飞书事件解析操作人员身份，Pi Runtime 携带该字段调用 Tool。Tool Gateway 必须校验调用参数中的 `operator_id` 与已认证上下文一致，缺失或不一致时返回授权错误。

飞书事件缺少 `open_id` 时，Gateway 将请求标记为身份待确认状态。该请求可以返回普通文本提示，但不能调用需要数据权限或业务副作用的 Tool。定时任务使用服务端配置的系统操作人员身份，并在审计中标记为系统触发。

## 5. Artifact 类型和状态

### 5.1 artifact_type

```text
performance_csv
session_list_csv
traffic_detail_image
first_gift_fans_image
like_tipping_fans_image
ocr_result
analysis_report
celebration_image
```

### 5.2 Artifact 字段

```text
artifact_id
tenant_key
team_id
source_message_id
uploaded_by
business_date
artifact_type
file_name
content_type
size_bytes
sha256
object_key
recognition_status
validation_status
created_at
```

### 5.3 识别状态

```text
pending
recognized
needs_confirmation
rejected
```

无法识别的文件不得进入 Skill 执行。

## 6. AgentRun 和任务状态

### 6.1 AgentRun

```text
created
planning
waiting_tool
waiting_approval
running
partial_failed
completed
failed
cancelled
```

AgentRun 必须记录 `run_id`、请求消息、会话、租户、用户、业务日期、团队、当前 Skill、当前 Tool、最终结果引用、错误分类和时间字段。

### 6.2 ToolCall

```text
queued
running
succeeded
retrying
waiting_approval
failed
cancelled
```

ToolCall 必须记录输入摘要、输出摘要、重试次数、耗时和幂等键。原始截图和模型密钥不得写入日志。

### 6.3 SubmissionStatus

每日数据组使用以下状态。

```text
missing
received
recognized
validated
failed
```

三轮数据的状态由以下数据组组成。

```text
performance
sessions
fan_and_traffic_screenshots
```

默认情况下，`fan_and_traffic_screenshots` 必须同时包含三类截图。

## 7. 数据模型

### 7.1 daily_submissions

```text
submission_id
tenant_key
team_id
business_date
data_group
status
received_artifact_ids
missing_artifact_types
last_checked_at
created_at
updated_at
```

唯一约束为 `tenant_key + team_id + business_date + data_group`。

### 7.2 performance_records

保存业绩表的标准化记录，至少包含日期、月份、团队、当日音浪、月度累计音浪、目标和保底目标。

### 7.3 session_records

保存场次列表标准化记录，至少包含场次 ID、团队、账号、开始时间、结束时间和流量指标。

### 7.4 fan_evidence

保存截图识别出的粉丝字段、来源 Artifact、证据文本、置信度、匹配状态和报告日期。

### 7.5 historical_metrics

保存或索引团队前面三天的首次送礼和流量场次数据。历史查询必须按租户、团队和日期过滤。

### 7.6 skill_runs

保存 Skill 名称、版本、输入摘要、模型版本、状态、输出摘要和错误。

### 7.7 tasks

保存潜力粉丝维护任务和运营优化任务。任务至少包含对象、负责人、优先级、截止时间和状态。

### 7.8 reminder_deliveries

保存缺报提醒的幂等键、报告日、团队、缺少数据组、接收对象、飞书消息 ID 和发送状态。

### 7.9 operator_permissions

保存操作人员角色、数据集访问范围和可执行动作。权限表是 Tool 层授权的唯一业务来源。

```text
permission_id
tenant_key
operator_id
role
dataset
actions
team_scope
active
effective_from
effective_until
created_at
updated_at
```

`actions` 至少支持 `read`、`analyze`、`write`、`send`、`manage`。`team_scope` 支持单个团队、团队集合和全租户范围。

## 8. Tool 契约

### 8.1 ToolDefinition

```typescript
type ToolDefinition = {
  name: string;
  description: string;
  inputSchema: object;
  outputSchema: object;
  sideEffect: "read" | "compute" | "write";
  requiresApproval: boolean;
  timeoutSeconds: number;
  requiredContext: ["tenant_key", "operator_id", "run_id"];
};
```

所有 Tool 的输入 Schema 都必须包含以下必填字段。

```json
{
  "tenant_key": "tenant-001",
  "operator_id": "operator-001",
  "run_id": "run-20261219-001",
  "input": {}
}
```

Tool 执行顺序固定为身份校验、权限查询、团队范围校验、数据集校验、参数校验和业务执行。权限拒绝发生后，后续模型调用和业务副作用都停止。

### 8.2 Artifact Tool

#### inspect_artifact

输入必须包含 `operator_id` 和 `artifact_id`。Tool 先检查操作人员是否拥有该 Artifact 所属数据集和团队的 `read` 或 `analyze` 权限，再输出文件名、媒体类型、大小、哈希、来源、内容摘要和安全检查结果。

#### understand_artifact

输入必须包含 `operator_id`、`artifact_id`、业务日期、团队候选值和期望数据主题。Tool 先完成 `analyze` 权限校验，再根据 Artifact 类型调用 CSV 解析器、视觉模型或文本模型，输出数据组判断、字段映射、结构化候选数据、证据和置信度。

`understand_artifact` 是通用文件理解 Tool。业绩表、场次列表和三类截图通过输入主题和 Skill 上下文区分，系统不为每种文件建立独立的读取 Tool。

### 8.3 数据查询和持久化 Tool

#### query_business_data

输入必须包含 `operator_id`、租户、团队、日期范围和查询主题。Tool 查询 `operator_permissions`，要求操作人员拥有目标数据集的 `read` 或 `analyze` 权限，并且团队在 `team_scope` 内。输出受权限过滤的结构化数据。

#### persist_canonical_data

输入必须包含 `operator_id`、数据集、Schema 版本、结构化记录、来源 Artifact 和幂等键。Tool 要求操作人员拥有目标数据集的 `write` 权限，再执行 Schema 校验、固定数据集映射、参数化写入和审计记录。

这是唯一的业务数据写入 Tool。模型不能传入任意 SQL、表名或数据库连接参数。

### 8.4 业务计算能力

返场复送率、场次流量趋势和业绩趋势由 Skill 调用受控的确定性计算模块完成。计算模块可以作为 `understand_artifact` 或 `query_business_data` 的内部实现，也可以作为 Pi Runtime 的内部函数，不需要向模型暴露多个业务专用 Tool。

业务计算结果必须返回数据质量、匹配质量和证据引用。分子、分母和中间计算值只保存在内部运行记录中，卡片渲染层过滤这些字段。

### 8.5 交付 Tool

#### generate_celebration_image

输入为团队、业务日期、当日合计音浪和文案主题。只有当当日合计音浪大于 300,000 时允许调用。

#### send_feishu_card

输入必须包含 `operator_id`、卡片类型、业务摘要和可执行动作。Tool 要求操作人员拥有对应团队和数据集的 `send` 权限，并过滤内部计算字段、模型提示词、原始 Tool 输入和中间结果。

#### send_feishu_image_card

输入必须包含 `operator_id`、喜报图片 Artifact 和简短文案。Tool 要求操作人员拥有对应团队的 `send` 权限，并记录消息 ID 和幂等键。

#### send_missing_submission_reminder

输入必须包含 `operator_id`、报告日、团队、缺失数据组和接收对象。Tool 要求操作人员拥有该团队的 `send` 或 `manage` 权限，并以报告日、团队和缺失状态生成幂等键。

## 9. Skill 技术规格

### 9.1 data-ingestion

数据摄取 Skill 负责所有 CSV 和图片的识别、解析、语义字段映射、质量判断和入库。

**处理流程**

```text
接收 Artifact
→ inspect_artifact
→ understand_artifact
→ 识别数据组和业务字段
→ 统一日期、团队、场次、账号和粉丝引用
→ 生成字段置信度和证据
→ persist_canonical_data
→ 返回数据组状态
```

Skill 输出必须包含 `artifact_type`、`business_date`、`team_id` 候选值、字段映射、结构化记录、数据质量和待确认项。

大模型负责内容理解、表头语义映射和图片字段识别。确定性代码负责文件安全检查、类型转换、去重、日期解析、Schema 校验和入库事务。

### 9.2 performance-trend

Skill 入口是 `performance_csv`。它必须依次执行读取、校验、趋势计算和风险解释。

输出结构如下。

```json
{
  "skill": "performance-trend",
  "business_date": "2026-12-19",
  "team_id": "team-001",
  "trend_status": "up|stable|down|insufficient_data",
  "guarantee_status": "achieved|on_track|at_risk|target_missing",
  "daily_sound_waves": 320000,
  "risk_points": ["..."],
  "recommendations": ["..."],
  "celebration_required": true,
  "data_quality": "valid|needs_confirmation|failed"
}
```

`daily_sound_waves > 300000` 时设置 `celebration_required=true`，并调用喜报图片 Tool。

### 9.3 return-gift-potential-fans

Skill 入口是流量明细截图和点赞打赏粉丝截图。首次送礼截图作为当前场次辅助输入。Skill 必须查询报告日前三天的首次送礼历史。

输出结构如下。

```json
{
  "skill": "return-gift-potential-fans",
  "business_date": "2026-12-19",
  "team_id": "team-001",
  "return_gift_status": "high|medium|low|insufficient_data|needs_confirmation",
  "return_gift_rate": 0.18,
  "match_quality": "high|medium|low",
  "potential_fans": [
    {
      "fan_key": "fan-001",
      "potential_level": "high",
      "evidence_summary": "...",
      "recommended_action": "..."
    }
  ],
  "data_quality": "valid|needs_confirmation|failed"
}
```

### 9.4 session-traffic-trend

Skill 入口是当日场次列表 CSV。Skill 必须查询报告日前三天的场次流量数据。

输出结构如下。

```json
{
  "skill": "session-traffic-trend",
  "business_date": "2026-12-19",
  "team_id": "team-001",
  "trend_status": "up|stable|down|volatile|insufficient_data",
  "focus_sessions": [
    {
      "session_id": "session-001",
      "risk_level": "high|medium|low",
      "summary": "...",
      "recommendation": "..."
    }
  ],
  "recommendations": ["..."],
  "data_quality": "valid|needs_confirmation|failed"
}
```

## 10. 卡片输出规格

### 10.1 视觉要求

- 使用统一品牌色、状态色和字体层级。
- 顶部展示标题、日期和团队。
- 使用指标区展示少量核心结果。
- 风险区使用高、中、低风险颜色和简短描述。
- 建议区使用最多三条优先动作。
- 卡片底部展示数据完整性状态和可执行按钮。

### 10.2 内容过滤

卡片渲染层必须删除以下内容。

- 计算公式。
- 逐步计算过程。
- 模型原始回复。
- Tool 名称和内部调用参数。
- 数据库表名和查询条件。
- 身份、密钥和内部路径。

### 10.3 允许展示的内容

- 数据日期和团队。
- 结论状态。
- 核心指标结果。
- 风险摘要。
- 潜力粉丝和场次的业务标识。
- 建议动作和截止时间。
- 数据质量提示。

## 11. 20:00 调度规格

### 11.1 调度时间

Celery Beat 使用 `Asia/Shanghai`，每天 20:00 调用 `check_daily_submission_task`。

### 11.2 检查流程

```text
读取已配置团队
→ 检查 performance 数据组
→ 检查 sessions 数据组
→ 检查 fan_and_traffic_screenshots 数据组
→ 生成缺报集合
→ 发送运营总监卡片
→ 保存 reminder_delivery
```

### 11.3 调度输入

调度任务接收 `business_date`。默认使用 Asia/Shanghai 当前日期。补报检查可以通过管理命令重新执行指定日期。

### 11.4 缺报规则

- 未上传有效文件属于缺报。
- 文件识别失败属于缺报。
- 日期不匹配属于缺报。
- 必需截图不完整属于缺报。
- 已完成且通过校验的数据组不属于缺报。

## 12. 安全、幂等和可观测性

### 12.1 权限

所有 Tool 调用必须携带 `operator_id`。Tool 层查询 `operator_permissions`，按 `tenant_key`、`operator_id`、数据集、动作和 `team_scope` 执行授权。

权限表中的角色可以配置为运营人员、运营总监和管理员等角色。角色名称只用于管理和审计，实际授权由数据集、动作和团队范围共同决定。

历史查询、文件理解、结果读取、结构化入库、任务创建和告警发送都必须经过 Tool 层授权。写入和发送类 Tool 需要额外检查人工确认状态。

每次授权必须写入审计记录，包含 `operator_id`、角色、数据集、团队、动作、授权结果、拒绝原因、run_id 和 tool_call_id。

### 12.2 幂等

以下动作必须支持幂等。

- 事件接收。
- Artifact 创建。
- Skill 启动。
- 喜报图片生成和发送。
- 缺报提醒发送。
- 卡片确认和任务状态更新。

### 12.3 可观测性

必须记录事件数量、文件识别成功率、截图低置信度比例、Skill 耗时、历史查询耗时、卡片发送成功率、喜报生成成功率和 20:00 缺报数量。

## 13. 改造阶段

### 阶段一，输入和数据组契约

新增 Artifact 类型、daily_submissions、AgentRequest、operator_permissions 和数据组识别。保留历史批次和资产记录。

### 阶段二，Pi 文本和卡片基础能力

接入独立 Pi Runtime、Session Resolver、卡片渲染层和内容过滤层。

### 阶段三，三个业务 Skill

将现有 Excel、图片和校验逻辑封装为 Tool，实现三个新 Skill 及其结构化输出。

### 阶段四，历史查询和定时缺报

实现前三天历史数据查询、20:00 调度、缺报卡片和提醒幂等。

### 阶段五，结果审计和灰度

补充 SkillRun、ToolCall、审计和运行恢复。飞书文本、文件和图片统一进入 Pi。Pi 失败时反馈当前状态。

## 14. 现有代码映射

| 目标能力 | 当前代码 | 改造方向 |
| --- | --- | --- |
| 事件接收 | `src/feishu_ops/api/feishu_events.py` | 增加 AgentRequest 和数据组上下文 |
| 文件接收 | `src/feishu_ops/application/agent_attachments.py` | 识别并保存 Artifact，后续接入 daily submission |
| Excel 解析 | `src/feishu_ops/extractors/excel.py` | 作为通用表格理解 Adapter，由 data-ingestion Skill 调用 |
| 图片识别 | `src/feishu_ops/extractors/image.py` | 作为通用视觉理解 Adapter，由 data-ingestion Skill 调用 |
| 标准化校验 | `src/feishu_ops/validation` | 增加数据组完整性和历史数据校验 |
| Skill 执行 | `src/feishu_ops/skills` | 增加 data-ingestion，并迁移三个业务 Pi Skill |
| 任务执行 | `src/feishu_ops/workers` | 增加 20:00 缺报任务和 AgentRun 状态 |
| 日报调度 | `src/feishu_ops/workers/celery_app.py` | 增加 `check_daily_submission_task` |
| 卡片输出 | `src/feishu_ops/delivery/cards.py` | 增加三类结果卡片、喜报和缺报卡片 |
| 数据持久化 | `src/feishu_ops/persistence` | 增加 submission、历史指标、提醒、操作人员权限和审计模型 |

## 15. 验收用例

### AC-001 业绩表分析

上传有效业绩表 CSV。系统识别月份和团队，生成月度趋势、保底完成状态、风险摘要和建议动作。

### AC-002 30 万音浪喜报

当日合计音浪为 300001。系统生成并发送喜报图片。重复执行同一 run 不重复发送。

### AC-003 返场复送分析

上传单场流量明细截图、首次送礼粉丝截图和点赞打赏粉丝截图。系统查询前三天历史首次送礼数据，生成返场复送状态和潜力粉丝卡片。

### AC-004 流量趋势分析

上传当日场次列表 CSV。系统查询前三天场次流量数据，生成整体趋势、重点场次和优化建议。

### AC-005 20:00 缺报

缺少场次列表数据时，20:00 向运营总监发送缺报卡片，并只列出缺少的数据组。

### AC-006 日期错误

上传日期不属于报告日的文件。系统将文件标记为失败或待确认，不进入 Skill 分析，也不将该数据组标记为完成。

### AC-007 低质量截图

截图中的粉丝身份无法稳定识别。系统返回待确认状态，不生成高可信度潜力粉丝任务。

### AC-008 计算过程隐藏

最终卡片只包含结论、指标、风险、建议和数据质量状态，不包含公式、工具调用、模型回复和内部查询条件。

### AC-009 Tool 权限

每次 Tool 调用都携带 `operator_id`。权限表授予操作人员目标数据集和团队的 `read`、`analyze`、`write` 或 `send` 动作时，Tool 执行成功。缺少权限时，Tool 返回授权错误，数据库和飞书发送接口没有副作用。

### AC-010 身份防篡改

模型省略 `operator_id` 或传入与 Gateway 身份不同的 `operator_id` 时，Tool Gateway 拒绝调用并记录审计日志。

## 16. 参考样例和测试夹具

仓库目录 `docs/requirements/` 已包含可用于开发的参考数据。

| 样例 | 对应能力 |
| --- | --- |
| `11月团播收益表.xlsx` | 月度业绩和音浪趋势字段发现 |
| `场次列表_2026-12-16 18_51.csv` | 场次列表和流量趋势字段发现 |
| `主播画像数据详情_2026-12-16 18_51.csv` | 历史业绩和账号指标字段发现 |
| `主播概览列表_2026-12-16 13_57.csv` | 主播与团队关系字段发现 |
| `anchor-list_26-12-16-18-49.csv` | 主播列表、运营负责人和账号属性字段发现 |
| `1797573978051.jpg`、`1797573987011.jpg` | 单场营收、流量和互动截图 |
| `1797573992478.jpg` | 首次送礼粉丝截图 |
| `1797573996219.jpg` | 点赞打赏粉丝截图 |

实现阶段应使用这些样例构造以下测试夹具。

- 不同文件名下的同一数据类型识别。
- 中文表头、别名表头和列顺序变化。
- 截图中的流量、首次送礼和点赞打赏字段识别。
- 样例数据入库后的前三天历史查询。
- 业绩趋势、返场复送率和场次趋势的结果校验。

月度业绩样例当前是 XLSX。生产需求指定业绩表 CSV，因此需要从该文件导出一份等价 CSV 作为生产格式测试夹具，或者在需求确认后将 XLSX 纳入正式输入范围。
