# 飞书机器人 AI 运营分析方案

## 1. 方案范围

本方案实现以下业务闭环

- 运营人员在飞书中与机器人单聊，或在群聊中 `@` 机器人。
- 运营人员上传每日 Excel 文件和重点截图。
- 后端自动解析 Excel、识别图片内容并完成数据校验。
- AI 运营总监执行四类 Skill，生成诊断、经营简报、粉丝维护任务和违规预警。
- 结果通过飞书消息卡片发送给运营人员、老板和对应管理群。
- 每天 10:00 自动推送经营决策报告，高风险事件实时推送。

本文按“Excel 附件和图片截图”作为主要输入场景。若用户发送飞书云文档或电子表格链接，需要增加云文档权限校验和文档读取分支。

## 2. 需求流程映射

### 输入

- 每日导出的 Excel
  - 团队明细
  - 账号每日数据
  - 团队列表
  - 违规明细
- 重点截图
  - 活跃下降粉丝
  - 纪念日
  - 单场流量
  - 团员贡献
  - 进房渠道数字

### 处理

- Excel 解析器自动清洗字段，校验重复日期，计算入库率、比例和均值。
- 多模态模型读取截图，提取粉丝等级、粉丝变化、流量和渠道数字。
- 标准化校验层统一不同来源的数据。
- AI 运营总监执行四个版本化 Skill。

### 输出

- 上传后快速返回接收确认卡片。
- 处理完成后发送今日行动指令和粉丝维护任务。
- 每日 10:00 推送老板经营决策报告。
- 高风险粉丝、违规和连续未达标事件实时 @ 对应运营管理群。

## 3. 总体架构

```mermaid
flowchart LR
    U[运营人员]
    F[飞书自建应用机器人]
    E[事件接收服务]
    Q[任务队列]
    W[分析 Worker]
    X[Excel 读取工具]
    V[多模态模型]
    N[标准化与校验]
    S[四类运营 Skill]
    C[飞书卡片和告警]
    T[10:00 定时任务]

    U --> F
    F --> E
    E --> Q
    Q --> W
    W --> X
    W --> V
    X --> N
    V --> N
    N --> S
    S --> C
    C --> F
    T --> S
```

选型为飞书企业自建应用机器人。机器人负责消息和附件传输，后端负责异步处理、模型调用、规则判断和结果发送。

群机器人 Webhook 的能力范围是出站推送，无法承载本方案所需的用户消息事件和附件处理。

## 4. 飞书应用配置

在飞书开发者后台创建企业自建应用，并开启机器人能力。

### 应用权限

第一版建议申请以下权限

- `im:message.p2p_msg:readonly`，接收用户发给机器人的单聊消息。
- `im:message.group_at_msg:readonly`，接收群聊中 @ 机器人的消息。
- `im:message:send_as_bot`，以应用身份发送消息。

如果需要接收群聊中的全部消息，再申请群消息相关权限。权限应按实际场景逐步增加。

### 事件订阅

- `im.message.receive_v1`，接收用户或机器人发送给当前机器人的消息。
- `card.action.trigger`，接收飞书卡片按钮操作。

应用发布后，测试用户需要处于应用可用范围内，机器人需要加入目标群聊。

## 5. 飞书接口映射

| 用途 | 方法 | 接口 |
| --- | --- | --- |
| 获取租户凭证 | POST | `/open-apis/auth/v3/tenant_access_token/internal` |
| 接收机器人消息 | 事件 | `im.message.receive_v1` |
| 获取指定消息内容 | GET | `/open-apis/im/v1/messages/{message_id}` |
| 下载文件或图片 | GET | `/open-apis/im/v1/messages/{message_id}/resources/{file_key}?type=file\|image` |
| 发送单聊消息 | POST | `/open-apis/im/v1/messages?receive_id_type=open_id` |
| 回复原消息 | POST | `/open-apis/im/v1/messages/{message_id}/reply` |
| 更新消息卡片 | PATCH | `/open-apis/im/v1/messages/{message_id}` |

官方文档

- [机器人开发教程](https://open.feishu.cn/document/develop-an-echo-bot/introduction)
- [接收消息事件](https://open.feishu.cn/document/server-docs/im-v1/message/events/receive)
- [获取指定消息的内容](https://open.feishu.cn/document/server-docs/im-v1/message/get)
- [获取消息中的资源文件](https://open.feishu.cn/document/server-docs/im-v1/message/get-2)
- [发送消息](https://open.feishu.cn/document/server-docs/im-v1/message/create)
- [回复消息](https://open.feishu.cn/document/server-docs/im-v1/message/reply)
- [卡片交互机器人教程](https://open.feishu.cn/document/develop-a-card-interactive-bot/introduction)

## 6. 消息接收服务

后端提供 HTTPS 接口，例如

```text
POST /feishu/events
```

接口处理顺序如下

1. 校验飞书事件签名。
2. 处理首次配置时的 `challenge`。
3. 解密事件内容。
4. 判断事件类型是否为 `im.message.receive_v1`。
5. 使用 `message_id` 做幂等去重。
6. 将完整事件写入数据库和任务队列。
7. 快速返回成功响应。

飞书可能重复推送同一条消息，因此幂等键使用 `message_id`。事件接收接口不执行 Excel 解析、OCR 或大模型调用，避免处理超时和重复执行。

## 7. 消息和附件解析

事件中的 `message.content` 通常是 JSON 字符串，需要再次解析。

### 支持的消息类型

- `text`，处理业务命令、日期和补充说明。
- `file`，处理 Excel、CSV 和压缩包。
- `image`，处理运营截图。
- `post`，兼容富文本消息。

文件消息读取 `file_key` 和 `file_name`。图片消息读取 `image_key`，然后调用消息资源接口下载。

### 上传批次

飞书会为每个文件单独推送一条消息，因此需要将多个文件关联到同一个分析批次。

推荐交互

```text
运营上传多个 Excel 和截图
运营发送：开始分析 2026-12-15
机器人回复：已收到 4 个文件和 3 张截图，开始处理
```

批次表建议保存以下字段

```text
batch_id
chat_id
operator_id
report_date
message_id
file_hash
file_type
processing_status
created_at
```

可以增加“最后一条附件上传后等待 30 至 60 秒自动开始”的便利模式。第一版建议保留“开始分析”命令，便于运营确认文件已上传完整。

## 8. AI 与数据处理分层

OCR 和 VLM 可以统一放入一个“文件提取 Skill”，由多模态模型完成图片理解和字段提取。Skill 负责编排，模型或工具负责实际提取。

### 8.1 图片提取 Skill

多模态模型直接接收截图，输出结构化 JSON

```json
{
  "source_id": "screenshot_001",
  "type": "screenshot",
  "fields": {
    "fan_level": "S级",
    "fan_change": -18,
    "room_traffic": 12500,
    "member_contribution": 3200
  },
  "evidence": [
    {
      "field": "fan_change",
      "value": "-18",
      "confidence": 0.94
    }
  ],
  "warnings": []
}
```

对于小字体、模糊数字和高风险指标，增加 OCR 二次校验。低于配置置信度的字段进入飞书人工确认卡片。

### 8.2 Excel 提取 Skill

Excel 由后端工具读取，大模型负责字段语义映射

```text
read_excel(file_id)
→ 读取工作表、表头、行数和单元格
→ 大模型识别字段含义和业务映射
→ 程序计算重复日期、比例、均值和环比
→ 输出统一数据结构
```

大模型不直接承担大规模行级计算。日期去重、比例、均值、环比和阈值判断由程序完成，保证结果可复算。

### 8.3 标准化与校验 Skill

负责以下工作

- 字段名称和类型统一。
- 日期、账号和团队关系校验。
- 重复数据检查。
- 数值范围检查。
- 多个来源的数据交叉验证。
- 低置信度字段生成待确认任务。

建议输出统一对象

```json
{
  "report_date": "2026-12-15",
  "team_metrics": [],
  "account_metrics": [],
  "violation_records": [],
  "screenshot_metrics": [],
  "source_messages": [],
  "parse_warnings": []
}
```

## 9. 四个业务 Skill

### Skill 1  老板经营简报

输入团队和账号的标准化数据，输出核心指标、团队对比、环比异常、红黑榜和管理决策建议。

### Skill 2  单场或每日诊断

输出账号问题、可能原因、Top 3 必做动作、执行时间、负责人和预计改善指标。

### Skill 3  重点粉丝防流失

输出粉丝风险等级、风险原因、分级维护话术、禁止踩线的沟通内容和粉丝维护任务。

### Skill 4  违规预警与团队追踪

输出违规类型、账号和团队、风险等级、处理时限、负责人、连续未达标次数和实时告警内容。

四个业务 Skill 只读取标准化 JSON，不直接重复读取原始 Excel 和图片。这样可以降低调用成本，保证多个 Skill 使用同一份数据。

## 10. 结果卡片设计

### 接收确认卡片

- 批次编号。
- 已收到的文件数量。
- 已识别的文件类型。
- 缺失文件。
- 当前处理状态。

### 处理结果卡片

- 今日核心指标。
- 异常指标。
- Top 3 行动建议。
- 粉丝维护任务。
- 违规预警。
- 查看明细、重新分析、确认处理按钮。

### 每日经营决策卡片

每天 10:00 发送到老板或管理群，包含团队整体情况、团队对比、重点账号、红黑榜和当日管理动作。

### 实时风险卡片

触发高风险粉丝、违规或连续未达标事件时发送到对应运营群，并 @ 负责人。卡片按钮通过 `card.action.trigger` 回调后端，后端更新任务状态并刷新卡片。

## 11. 任务队列和定时任务

上传后的处理过程拆成异步任务

```text
接收事件
→ 下载附件
→ 文件提取
→ 标准化校验
→ 生成指标
→ 执行四个 Skill
→ 发送结果卡片
→ 触发实时告警
```

每日 10:00 的定时任务执行以下步骤

1. 查询指定报告日期已完成的数据批次。
2. 汇总团队和账号指标。
3. 执行 Skill 1。
4. 查询未关闭的高风险任务和违规记录。
5. 向配置好的老板群或管理群发送经营决策卡片。

## 12. 数据表建议

- `message_events`，保存飞书原始事件和幂等状态。
- `ingest_batches`，保存一次上传批次。
- `assets`，保存原始文件和截图的对象存储地址。
- `extraction_results`，保存模型提取结果、置信度和证据。
- `daily_metrics`，保存标准化后的团队和账号指标。
- `skill_runs`，保存 Skill 版本、输入摘要和输出结果。
- `alerts`，保存告警等级、原因、接收群和处理状态。
- `tasks`，保存粉丝维护任务、负责人、截止时间和完成状态。

## 13. 推荐技术栈

- Python FastAPI，提供飞书事件接口和内部 API。
- `lark-oapi` Python SDK 或飞书 REST API。
- `pandas` 和 `openpyxl`，读取和计算 Excel。
- 多模态模型，处理截图和视觉语义。
- OCR 服务，处理数字密集或低清晰度截图。
- PostgreSQL，保存结构化业务数据。
- Redis 加 Celery、RQ 或 Temporal，执行异步任务。
- MinIO、S3 或云对象存储，保存原始文件和图片。
- 企业可用的大模型 API，执行字段映射、解释和运营 Skill。

## 14. 关键边界

- 机器人和消息必须处于同一会话中，才能读取消息资源。
- 测试用户必须处于应用可用范围内。
- 未使用 Range 分片时，文件资源通常需要小于 100 MB。
- 文件资源需要下载到后端或对象存储，模型不应直接依赖飞书临时资源地址。
- 发送飞书云文档链接时，机器人收到的是文本消息，需要额外调用云文档或电子表格 API，并检查文档读取权限。
- 生产环境保留原始文件、模型结果、校验结果和 Skill 版本，确保结果能够追溯。

## 15. 实施顺序

1. 创建自建应用，完成机器人、权限、事件订阅和单聊测试。
2. 实现消息接收、幂等、文件下载和接收确认卡片。
3. 实现批次管理和 Excel 标准化解析。
4. 接入多模态模型和 OCR 校验。
5. 实现标准化校验层。
6. 实现四个业务 Skill 的结构化输入输出。
7. 实现结果卡片、风险卡片和按钮回调。
8. 增加每天 10:00 定时推送。
9. 增加违规实时告警和任务追踪。

## 16. 验收标准

- 运营可以在单聊中上传 Excel 和截图。
- 机器人可以识别文件类型并返回接收确认卡片。
- 同一条飞书消息重复推送时不会重复分析。
- Excel 的重复日期、比例、均值和环比结果可复算。
- 图片中的关键数字带有置信度和来源证据。
- 低置信度结果可以通过飞书卡片人工确认。
- 四个 Skill 输出结构化结果和自然语言建议。
- 结果卡片能够查看、重跑和确认任务。
- 每天 10:00 能向指定管理群发送经营决策报告。
- 高风险粉丝和违规事件能够实时发送到对应运营群。
