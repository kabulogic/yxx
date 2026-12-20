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
docker compose up -d api worker beat event_listener pi-agent
```

`event_listener` 使用飞书长连接接收消息。启动前在飞书应用中选择「使用长连接接收事件」，并发布应用版本。文本交给 Pi 对话，CSV、XLSX 和图片交给 Pi 识别并归档。

## 健康检查

```text
GET http://localhost:8000/healthz
```

返回状态必须包含 `status=ok` 和 `timezone=Asia/Shanghai`。

## 飞书配置

在本地 `.env` 中填写应用 ID、应用密钥、事件加密 Key、模型服务地址、模型 API Key 和模型名称。`.env` 已被 Git 忽略，密钥不得写入代码、示例文件或日志。

Pi 的接入和业务 Skill 从 `pi-runtime/resources/skills/` 加载。团队和权限按飞书事件的 `tenant_key` 配置。操作员和运营总监使用该飞书应用下的 `open_id`。

| 表 | 配置项 |
| --- | --- |
| `pi_teams` | 配置 `tenant_key`、稳定的 `team_id`、飞书选队时输入的 `name`、`active=true`。可填写当月同口径的 `guarantee_sound_waves`。 |
| `operator_permissions` | 按租户、人员和 `team_scope` 授予 `artifact/analyze`。 |
| `operator_permissions` | 为需要归档和接收分析的运营人员分别配置 `performance`、`sessions`、`screenshots` 的 `write`、`read`、`send`。 |
| `pi_teams` | 缺报收件人使用 `reminder_operator_id`。如需转发到经确认的同租户管理群，同时填写 `reminder_chat_id`。 |
| `operator_permissions` | 缺报收件人需要目标团队的 `submission/send` 权限。 |

配置完成后，运营人员向机器人发送 `当前团队：团队名`。收到确认后可上传表格或截图。团队选择随人员和会话保存。截图请先上传带开播时间的单场流量明细，收到确认后在同一会话上传同场粉丝列表。完整业务结果私发给发起人。喜报使用飞书消息图片上传权限。

可将本地素材文件夹压成 ZIP 后作为一个飞书文件发送。Pi 按内容识别包内的表格和图片，同场的多页粉丝截图合并分析。一个包包含多场时，请把每场的流量明细和粉丝截图放在各自的子文件夹。每包最多 60 个文件，ZIP 最大 32 MB，解压后最大 64 MB，单个素材最大 8 MB。直接发飞书文件夹时，机器人会提示改发 ZIP。飞书的文件夹事件只提供名称和 Key，开放接口无法通过该 Key 下载目录内容。

事件订阅地址使用

```text
https://<public-host>/feishu/events
```

在飞书开放平台的应用机器人配置中新增底部菜单项「上传素材」，选择推送事件，事件 Key 为 `upload_materials`。在「事件订阅」中添加「机器人自定义菜单事件」`application.bot.menu_v6`，在「回调订阅」中选择使用长连接并添加「卡片回传交互」`card.action.trigger`。发布应用版本后，在机器人私聊点击菜单即可填写团名。确认后原卡片会显示当前账号可提交的素材，附件从同一个聊天输入框上传。

## 迁移和发布

发布前先执行

```bash
alembic upgrade head
pytest -q
ruff check .
mypy src
```

## 失败任务处理

查看 Worker 日志和 AgentRun 状态定位失败。附件识别失败时，通过飞书重新上传以重试。历史批次可通过 `batch_id` 查询，其中 `partial_failed` 或 `failed` 表示旧任务当时的执行结果。


## 日志定位

日志应包含 `batch_id`、`message_id`、阶段名称、Skill 名称、模型版本和飞书消息 ID。重点查看以下事件

- `RESOURCE_DOWNLOAD_FAILED`
- `PARSE_FAILED`
- `VALIDATION_FAILED`
- `MODEL_FAILED`
- `DELIVERY_FAILED`

## 定时报告

Celery Beat 按 `TIMEZONE=Asia/Shanghai` 每天 20:00 检查各启用团队当日的业绩表、场次列表和同场三类截图。按团队、日期和缺项去重，通过各团队配置的总监或管理群发送缺报卡片。有明确补报需求时，可向 `feishu_ops.check_pi_missing_submissions` 任务传入 `YYYY-MM-DD` 重查。

迁移前的素材识别记录可用于查看来源。用于分析和缺报校验的业务数据需通过 Pi 归档并确认团队和业务日期。首轮上线可补传同团队近三天的场次和首次送礼素材。粉丝截图的稳定身份、打赏数值、历史覆盖或列表完整性不足时，卡片会标记返场复送率待确认。

## 数据和密钥

原始文件保存于对象存储，结构化结果保存于 PostgreSQL。备份策略和数据保留周期由管理员配置。生产环境应使用独立的飞书密钥、模型 API Key、数据库密码和对象存储凭证。
