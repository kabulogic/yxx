# 飞书机器人 AI 运营分析运行手册

## 启动服务

本地开发

```powershell
.\.venv\Scripts\python.exe -m uvicorn feishu_ops.main:app --reload
```

完整依赖环境

```bash
docker compose up -d postgres redis minio
docker compose run --rm api alembic upgrade head
docker compose up -d api worker beat event_listener

`event_listener` 使用飞书长连接接收消息，不需要公网回调地址。启动前需要在飞书应用中选择「使用长连接接收事件」，并发布应用版本。
```

## 健康检查

```text
GET http://localhost:8000/healthz
```

返回状态必须包含 `status=ok` 和 `timezone=Asia/Shanghai`。

## 飞书配置

在本地 `.env` 中填写应用 ID、应用密钥、事件加密 Key、模型服务地址、模型 API Key 和模型名称。`.env` 已被 Git 忽略，密钥不得写入代码、示例文件或日志。

运营管理群和老板日报接收人通过以下配置设置。`FEISHU_MANAGEMENT_CHAT_ID` 是机器人所在管理群的 `chat_id`，`FEISHU_BOSS_OPEN_IDS` 使用逗号分隔的老板 `open_id`。

```env
FEISHU_MANAGEMENT_CHAT_ID=oc_xxx
FEISHU_BOSS_OPEN_IDS=ou_xxx,ou_yyy
```

AI 运营技能从 `docs/markdown/` 加载。需要使用其他目录时，在 `.env` 中设置 `SKILLS_PATH`，目录中的每个文件都应以 `# SKILL-编号：标题` 开头。

事件订阅地址使用

```text
https://<public-host>/feishu/events
```

卡片回调地址使用

```text
https://<public-host>/feishu/card-actions
```

## 迁移和发布

发布前先执行

```bash
alembic upgrade head
pytest -q
ruff check .
mypy src
```

## 失败批次处理

批次进入 `partial_failed` 或 `failed` 后，先查看批次日志中的失败阶段和错误码。资源下载失败最多重试 3 次，模型调用失败最多重试 2 次。已完成阶段会被复用，不会重复下载或重复发送结果。

可以使用 `重新分析 batch_id` 重新提交批次。低置信度图片字段需要先通过飞书确认卡片修正，再重新执行校验和 Skill。

## 日志定位

日志应包含 `batch_id`、`message_id`、阶段名称、Skill 名称、模型版本和飞书消息 ID。重点查看以下事件

- `RESOURCE_DOWNLOAD_FAILED`
- `PARSE_FAILED`
- `VALIDATION_FAILED`
- `MODEL_FAILED`
- `DELIVERY_FAILED`

## 定时报告

Celery Beat 按 `Asia/Shanghai` 时区每天 10:00 调度经营报告。报告只读取状态为 `completed` 的批次。不完整批次会在卡片中显示缺失信息，并等待补传或重新分析。

## 数据和密钥

原始文件保存于对象存储，结构化结果保存于 PostgreSQL。备份策略和数据保留周期由管理员配置。生产环境应使用独立的飞书密钥、模型 API Key、数据库密码和对象存储凭证。
