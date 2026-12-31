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
| `operator_permissions` | 未配置管理大群时，缺报私聊收件人需要目标团队的 `submission/send` 权限。 |

配置完成后，运营人员向机器人发送 `当前团队：团队名`。收到确认后可上传表格或截图。团队选择随人员和会话保存。截图请先上传带开播时间的单场流量明细，收到确认后在同一会话上传同场粉丝列表。完整业务结果私发给发起人。

群消息只发到「通知设置」里配置的运营大群：缺报卡片和业绩喜报（图片）发到该群；团队不再单独绑定飞书群。通知群按公司读取后台配置（表 `notification_settings`），不再有全局环境变量回退；未配置时，缺报回退到团队的 `reminder_operator_id`，喜报回退到上传人私聊。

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

Celery Beat 按 `TIMEZONE=Asia/Shanghai` 每天早上 09:00 检查各启用团队前一日的业绩表、场次列表和同场三类截图。按团队、日期和缺项去重，缺报卡片发到后台「通知设置」配置的运营大群（未配置时回退到 `reminder_operator_id` 私聊）。团队不再单独绑定飞书群，团队管理的列表、详情和表单都不再展示或录入飞书群。有明确补报需求时，可向 `feishu_ops.check_pi_missing_submissions` 任务传入 `YYYY-MM-DD` 重查。

迁移前的素材识别记录可用于查看来源。用于分析和缺报校验的业务数据需通过 Pi 归档并确认团队和业务日期。首轮上线可补传同团队近三天的场次和首次送礼素材。粉丝截图的稳定身份、打赏数值、历史覆盖或列表完整性不足时，卡片会标记返场复送率待确认。

## 数据和密钥

原始文件保存于对象存储，结构化结果保存于 PostgreSQL。备份策略和数据保留周期由管理员配置。生产环境应使用独立的飞书密钥、模型 API Key、数据库密码和对象存储凭证。

## Web 管理后台

管理后台与现有 API 同进程提供，路径为 `http://<api-host>:8000/admin/`。

### 首次配置

在 `.env` 中配置（密钥不要提交到代码库）：

```text
ADMIN_USERNAME=admin
ADMIN_PASSWORD=          # 开发环境可用明文；正式环境请使用 ADMIN_PASSWORD_HASH
ADMIN_PASSWORD_HASH=     # ADMIN_PASSWORD 的 SHA-256 十六进制值（二选一）
ADMIN_SESSION_SECRET=    # 登录 Cookie 签名密钥，生产环境必须设置为随机长字符串
ADMIN_OAUTH_REDIRECT_URI=  # 可选，默认使用请求地址 + /api/auth/feishu/callback
ADMIN_COOKIE_SECURE=false  # 生产 HTTPS 环境设为 true
ADMIN_DEV_LOGIN=false      # 仅开发环境可临时设为 true，用于按用户切换登录
```

1. 执行数据库迁移：`docker compose run --rm api alembic upgrade head`。
2. 打开后台，使用平台管理员账号登录。
3. 在【公司管理】创建公司并录入初始总监（可先不填飞书 open_id）。
4. 总监用飞书 OAuth 登录：需要在飞书开放平台配置网页应用回调地址
   `https://<api-host>/api/auth/feishu/callback`；未绑定时可由后台生成 15 分钟有效的绑定链接。
5. 总监在后台维护运营、团队、主播、飞书群和权限。

### 飞书授权登录与自动开通

- `ADMIN_AUTO_PROVISION=true`（默认）时，首次用飞书授权登录会自动识别 `tenant_key`：
  - 公司尚未创建：自动创建公司（公司名取飞书企业名称），把当前飞书用户设为总监；
  - 公司已存在且只有唯一一个未绑定且姓名与飞书显示名一致的启用用户：自动绑定该用户（总监录入运营姓名后，运营可直接用飞书登录，无需再发绑定链接）。
- 如果姓名不一致或存在重名，仍返回“未绑定”，由总监生成绑定链接或修改用户姓名后重试。
- 平台管理员手动创建公司时仍需填写 `tenant_key`；可以直接让总监先飞书登录自动创建。

### 开发登录

仅当 `ADMIN_DEV_LOGIN=true` 时，登录页会出现“开发登录”，可选择已有用户直接进入后台。该开关禁止在生产环境开启。

### 后台数据表

迁移 `0006_admin_web` 新增：`tenants`、`users`、`anchors`、`team_anchors`、`permission_grants`、`audit_logs`、`anchor_performance_daily`、`support_cycles`、`review_decisions`，并为 `pi_teams` 增加 `owner_operator_id`、`aliases`、`created_at`、`updated_at`（团队管理复用 `pi_teams`，保证飞书机器人选团立即可见）。

### HTTPS 对外开放（无域名）

当前 `118.145.206.50` 环境使用自签名证书在 `443` 暴露管理后台，API 的 `8000` 只绑定 `127.0.0.1`：

- `admin-proxy`（nginx）监听 `443`，配置见 `deploy/nginx/admin.conf`。
- 证书位于部署主机 `deploy/certs/admin.{crt,key}`（自签名，CN/SAN 为 `118.145.206.50`，不进代码库）。
- `.env` 需设置：
  ```text
  ADMIN_PUBLIC_BASE_URL=https://118.145.206.50
  ADMIN_OAUTH_REDIRECT_URI=https://118.145.206.50/api/auth/feishu/callback
  ADMIN_COOKIE_SECURE=true
  ```
- 飞书开放平台应用需要把重定向地址加入白名单：`https://118.145.206.50/api/auth/feishu/callback`。
- 浏览器首次访问会提示自签名证书不受信任，手动信任后即可使用；后续绑定域名可换为 Let's Encrypt 证书。
- 重新生成证书命令：
  ```bash
  cd /root/project/yxx
  mkdir -p deploy/certs && chmod 700 deploy/certs
  openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes \
    -keyout deploy/certs/admin.key -out deploy/certs/admin.crt \
    -subj "/CN=118.145.206.50" \
    -addext "subjectAltName=IP:118.145.206.50" \
    -addext "keyUsage=digitalSignature,keyEncipherment" \
    -addext "extendedKeyUsage=serverAuth"
  chmod 600 deploy/certs/admin.key
  ```
- 更新后启动：`docker compose up -d api admin-proxy`。

## 运营 Skill 2.0（数据库迁移 0007/0008）

迁移 `0008_widen_artifact_ids` 将运营表的 `artifact_id`/`source_artifact_id` 扩到 128 字符，避免 ZIP 归档生成的 `artifact-<sha256>`（73 字符）写库失败。

迁移 `0007_operations_skills` 新增以下正式事实表，并在 CSV/XLSX/截图上传流程中自动落库：

- `daily_session_list`（单日场次 CSV）
- `session_traffic_detail`（流量明细截图）
- `fan_identity_map`、`fan_ingest_staging`、`fan_like_reward_log`、`fan_first_gift_log`（粉丝截图）
- `performance_daily_summary`（XLSX 每日业绩汇总；主播明细写入 `anchor_performance_daily`）

已接入的运营 Skill：

- `session_traffic_funnel`：单日场次 CSV 上传后生成 4 天趋势、5% 评论/送礼及格线、45–75 分钟有效场次、4 档流量池和主持钩子话术。
- `session_fan_retention_ops`：流量/粉丝截图后生成返场复送率、潜力粉丝、时长诊断和 ≥10000 音浪用户的近 7 天趋势。
- `anchor_support_guard`：XLSX 上传或每日 09:00 定时任务执行 30 天扶持周期、45/60 天研判；结果写入 `support_cycles` / `review_decisions`；命中窗口时给团队负责人发送淘汰提示，待审批的扶持周期给总监发送带【通过/驳回】按钮的审批卡，点击后更新周期状态并写审计。
- `screenshot_ingest`：截图识别字段扩展到流量明细和粉丝明细的正式表字段；多页滚动截图按唯一键去重后写入 staging 与正式表（人工预览确认卡片流程可作为后续增强）。

### 机器人自由查询

用户在自己的权限范围内可以用自然语言查询数据。模型只输出受控的 `data_query`（白名单数据集、日期、团队名、session_id、主播名），后端按 `tenant_key + operator_id + team_id` 重新做权限校验后查询数据库，绝不执行模型生成的 SQL。支持：

- 旧版归档：`performance` / `sessions` / `traffic` / `first_gift` / `engagement`
- 新版事实表：`daily_sessions` / `traffic_detail` / `fans` / `anchor_performance` / `performance_summary` / `support` / `reviews` / `anchors` / `team_profile`
- 直接诊断：`funnel`（场次流量漏斗）、`fan_retention`（粉丝留存复盘）
- `team` 可填团队名/别名，`"all"` 表示权限范围内所有团队；省略时优先当前团队。可查询团队会通过 `chat_query_context.accessible_teams` 提供给模型，但最终权限以后端校验为准。

## Pi 会话记忆与群聊上下文（2026-12-23）

- Pi 服务新增会话存储 `pi-agent-service/src/session_store.mjs`，聊天请求按 `conversation_id` 持久化到 `/data/pi-workspaces/sessions`（默认 TTL 7 天、最多保留 20 条消息）。
- 会话键沿用现有 `conversation_id`：
  - 私聊：`{tenant_key}:p2p:{operator_open_id}`
  - 群聊：`{tenant_key}:group:{chat_id}`
- 只有聊天查询请求（`chat_query_context`）读写会话历史；附件识别、业务分析保持无状态。
- 每轮聊天上下文包含 `permission_signature`（角色 + 三个敏感开关）；Pi 保存的 `fingerprint` 包含当前团队、可查询团队和权限签名，三者任一变化会自动丢弃旧历史，避免权限变更或切换团队后继续使用旧上下文。
- 群聊团队绑定单独存储：`pi_conversations` 使用 `operator_id="__group__"` 存放群维度当前团队；群内数据查询仅允许查询群绑定团队的非敏感数据集，敏感或跨团查询需在私聊进行。
- 会话重置接口：`POST http://pi-agent:8090/agent/session/reset`，Body 支持 `{"conversation_id": "..."}`、`{"tenant_key": "...", "operator_id": "..."}` 或 `{"all": true}`。清空业务数据时可同时调用该接口清理会话历史。

## 三级角色与后台访问（2026-12-24）

- `director`（总监）：平台/公司超级管理员，拥有后台与机器人全部功能；仅总监可管理权限、审计日志、创建/编辑/删除用户、创建团队、审批扶持档位。
- `supervisor`（运营主管）：可登录后台；拥有主播管理全部功能（新增/编辑/查询/照片/批量导入）；团队管理可查看、新建并编辑本人名下及自己管辖运营名下的团队；用户管理只能查看、新增和管理自己管辖的运营（含编辑、启停用、绑定/解绑飞书、删除、配置三个敏感数据开关），不能修改自身账号和权限，不能创建/管理主管或总监；无法访问审计日志。
- `operator`（运营）：不开放后台登录，仅通过飞书机器人上传素材和查询权限范围内的数据。
- 运营的所属上级可为总监或运营主管；运营主管的所属上级只能为总监。
- 团队带团运营可以是运营或运营主管；运营主管只能把团队分配给自己或自己管辖的运营。
- 后台接口在 `current_user` 统一拒绝非总监/运营主管角色；权限、审计、用户编辑/删除等接口仍要求总监。

## 主播 Excel 批量导入（2026-12-24）

后台【主播管理】提供【下载导入模板】和【批量导入】。模板字段：

- `艺名`（必填）
- `真实姓名`
- `性别`（男/女；新建必填，更新时留空表示不改）
- `状态`（试播/在播/停播/解约；新建留空默认试播）
- `所属团`（多个用顿号、逗号或斜杠分隔；仅新增团队关系，不移除已有关系）
- `首播日期`（选填，YYYY-MM-DD；写入主播档案的首播日期，留空表示不修改；所属团仍按该列新增团关系）
- 性别、状态列在模板中已设置下拉枚举（男/女；试播/在播/停播/解约），另有“选项”工作表可参考
- 模板不含照片列；照片请随图片文件一起批量导入（文件名=艺名）或在后台单独上传
- 单张原始照片最大 20MB（PNG/JPG/WebP），前端自动压缩到 600px JPEG 后保存

导入规则：按艺名匹配已有主播并更新；不存在的创建；未填性别的新记录和未知团队会按行报错；单次最多 2000 行、文件最大 5MB。

- 批量导入弹窗支持一次选择多个 `.xlsx` 和图片（jpg/jpeg/png/webp）。仅 Excel 时按艺名新建/更新主播信息；仅图片时以图片文件名（去扩展名）作为艺名建档（性别未知、状态试播）；两者同时上传时 Excel 更新信息、图片按艺名补充或替换照片。
- 主播列表支持列筛选：照片（有/无）、艺名（有/无）、真实姓名（有/无）、性别、所属团（有/无/具体团）、状态；可与顶部模糊搜索叠加。


## 通知设置（2026-12-25）

- 左侧菜单新增「通知设置」，仅总监可见可改；运营主管看不到菜单，接口返回 403。
- 页面只有一个「通知群」下拉和保存按钮，用于配置缺报提醒和业绩喜报的目标运营大群。
- 群下拉来源：机器人已加入的飞书群（`GET /api/admin/feishu/chats`）；接口不可用时自动换成手工填写 `chat_id` 输入框。
- 接口：`GET /api/admin/notification-settings`、`PUT /api/admin/notification-settings`。
- 存储：`notification_settings` 表（每个公司一条）；`source` 为 `database` / `env` / `none`。
- 读取优先级：后台配置 > 私聊回退（已移除全局环境变量回退）。
- 保存时写入审计日志（`resource_type=notification_setting`）。

## 团队-主播关系状态与换团（2026-12-25）

- `team_anchors` 新增 `status`（`active` 在团 / `transferred` 换团 / `suspended` 停播 / `terminated` 解约）和 `transfer_team_id`（换团去向团）。
- 团队详情主播列表列调整为：主播、入团日期、离团日期、状态、操作；入团日期取团-主播关系的 `joined_at`。
- 状态展示：在团、换团（去向团名）、停播、解约。历史已离团且无去向的记录迁移后状态为解约。
- 操作列增加【换团】：只有状态为在团的记录可换团；确认后原团记录状态改为「换团（目标团）」、离团日期更新为当天；目标团新增（或重新启用）该主播为在团，入团日期为当天。
- 换团范围：运营主管只能换到自己可见的团（自己名下及自己管辖运营名下的团）；总监可换到任意启用团。
- 编辑团-主播关系时可设置状态为在团/停播/解约（已换团记录不可改状态），选择在团会清空离团日期；停播/解约默认将离团日期设为当天。
- 接口：`POST /api/admin/teams/{team_id}/anchor/{anchor_id}/transfer`，body `{ "to_team_id": "..." }`。


## 后台登录权限（2026-12-25）

- 后台仅支持运营总监（`director`）和运营主管（`supervisor`）登录；运营（`operator`）账号禁止登录后台，仅使用飞书机器人。
- 拦截点：`/api/auth/me`、全部 `/api/admin/*` 接口按当前数据库角色校验（即使持有旧 Cookie 或被改角色也以数据库为准）；飞书 OAuth 回调、飞书绑定回调、开发登录均检查角色；登录页有明确提示。
- 运营账号尝试登录返回 403「后台仅对运营总监和运营主管开放」；飞书 OAuth 登录会跳转到登录页并提示。

## 单日场次喜报与阈值配置（2026-12-26）

- 运营在机器人端上传单日场次列表 CSV 后，系统汇总 `daily_session_list` 中该业务日的音浪合计；超过喜报阈值时触发喜报图片并发送到运营大群。
- 业绩表上传的喜报判断同样使用该阈值（替换原先写死的 300000）。
- 幂等：按 `tenant_key + team_id + 业务日期` 使用固定 delivery key，已发送（有 message_id）则不重复发送；未发送的会重新排队。
- 通知设置页面新增【喜报阈值（音浪）】输入，默认 `300000`，保存到 `notification_settings.celebration_threshold`；只在通知设置中配置，页面保留「通知群 + 喜报阈值 + 保存」。
- 喜报图片：1080×1920 竖版海报，背景使用 `src/feishu_ops/delivery/assets/celebration_bg.jpg`，顶部圆形奖杯来自 `celebration_trophy.png`，字体为 `celebration_font.ttf`（Droid Sans Fallback）；文案包含「喜报」「热烈祝贺」、团名、日期、单日总音浪。海报下半区文案已整体放大，并移除底部“单日音浪突破 …，再创佳绩！”一行。
- 迁移 `0013_celebration_threshold` 为 `notification_settings` 增加 `celebration_threshold` 字段（默认 300000）。

## 飞书组织切换

从测试组织切换到真实飞书组织的完整操作（新建应用、权限、事件订阅、清理数据、改 `.env`、首次登录与验证）见 `docs/feishu-organization-switch-guide.md`。

## 多飞书组织接入（每公司自建应用）

多组织接入方案、客户公司自建应用配置、平台录入、登录/事件路由、环境变量和验证清单见 `docs/feishu-multi-tenant-self-built-apps.md`。


## 多租户运行时说明（2026-12-27）

- 事件监听 `event_listener` 会为每个公司应用启动独立进程（飞书 SDK 使用全局事件循环，不能在一个进程里并发多条连接）。
- `event_listener` 默认每 10 秒读取一次 `feishu_tenant_apps` 与 `tenants.status`，自动启停/重启连接（`FEISHU_EVENT_RELOAD_SECONDS` 可调）。
- 平台管理 → 公司管理支持公司改名、停用/启用；停用后该公司无法登录、机器人事件不再处理，重新启用后自动恢复。
- 飞书 token 缓存使用 Redis 共享（键按 app_id + app_secret 哈希隔离），Redis 不可用时自动退回进程内缓存。
- 旧 v1 表 `assets` / `skill_runs` 已补 `tenant_key`，写入时按批次自动带公司字段。

## 业绩表上传预览与确认（2026-12-28）

- 运营上传业绩表（XLSX/CSV）后，机器人先返回「业绩表变更预览」卡片，不立即写数据库。
- 预览会将本次上传与数据库 `performance_daily_summary` / `anchor_performance_daily` 比对，列出新增日期、更新日期、新增/更新主播数据；确认按钮由上传人本人在机器人私聊点击。
- 确认后才执行入库、更新提交状态、生成月度业绩研判、扶持提醒和喜报；重复确认幂等。
- 模板中未来日期或空行若只有 0 且没有备注，不会作为业务日期；`artifact.business_date` 取最后一个有效业绩日期，避免「12月26日数据却归档到12月31日」。
- CSV 路径也会把 canonical 行写入 `performance_daily_summary.total_wave`。
- 相关任务：`feishu_ops.confirm_performance_import`；卡片动作：`confirm_performance_import`。


## 喜报触发与上传人权限（2026-12-28）

- 喜报是否生成只看当天总音浪是否超过公司阈值，不再依赖上传人的数据查看/分析权限。
- 上传人没有对应数据组的 read/send 权限时：分析卡片不会发给他，但超过阈值的喜报仍会发到公司运营大群。
- 喜报发送到通知设置里配置的运营大群；未配置群时才回退到上传人私聊。

## 喜报文案与换算（2026-12-28）

- 喜报发送为飞书富文本（post）消息：标题 `2026年12月25日喜报`，正文 `恭喜XXXX团单日突破6万🎉🎉🎉`，并附上喜报海报图片。飞书富文本不解析 `[撒花]` 文字表情码，因此使用 Unicode 表情。
- 换算规则：10 音浪 = 1 元，再按“万”向下取整。例如 62 万音浪 = 6.2 万元 → 突破 6 万；114 万音浪 = 11.4 万元 → 突破 11 万；101.1 万音浪 → 突破 10 万。
- 喜报图片包含团队、日期、单日音浪数字；不再显示底部阈值祝贺语。


## 主播首播日期与入团日期（2026-12-28）

- `anchors.first_live_date` 为**主播档案级**首播日期，主播管理列表和编辑表单可维护；30/45/60 天扶持周期以该日期为起始。
- 迁移 `0017_anchor_first_live_date` 从 `team_anchors.first_live_date` 回填：同一主播多个团时取最早的首播日期。
- `team_anchors.joined_at` 为**团内入团日期**；团队详情列、添加/编辑团-主播关系表单中的日期改为入团日期。
- 团队详情不再展示/编辑该团首播日期；旧的 `team_anchors.first_live_date` 字段保留兼容，但不再作为界面字段。
- 主播管理页照片头像支持点击放大预览；仅对已有照片显示可点击预览。

## 机器人团队选择支持模糊输入（2026-12-28）

- `当前团队：258`、`团队：ink` 等输入支持按团队名或别名模糊匹配，忽略空格、大小写和常见分隔符。
- 如果只匹配到一个有权限的团队，直接确认；匹配到多个时，机器人会列出所有匹配团队（含别名），要求用户输入更完整的团名再次确认。
- 模糊匹配只返回当前账号有 `artifact analyze` 权限的启用团队；无匹配或无权限仍提示“团队不可用，请核对团队名称或联系管理员。”。
- 卡片表单里输入模糊团名时，会返回“请选择团队”卡片并保留输入框，重新输入完整团名即可。

## 群聊仅 @机器人 才回复（2026-12-28）

- 机器人在群聊（`chat_type != p2p`）默认忽略所有消息，不创建会话、不调用 Pi、不发送任何回复。
- 只有消息 `mentions` 中包含机器人自己的 `open_id` 时才处理；@其他成员、@所有人、普通群聊消息都不会触发。
- 机器人 `open_id` 通过飞书 `/open-apis/bot/v3/info` 获取并缓存。
- @机器人后的文本会去掉 `@_user_N` 占位符再解析；富文本 post 中的 `at` 元素会被忽略，不影响后续“当前团队：...”等指令。
- 群内附件消息同样遵守此规则：没有 @机器人 的附件不会处理。

## 保底研判类 Skills 暂停开关（2026-12-30）

- 环境变量 `DISABLED_ANALYSIS_SKILLS` 可临时停用自动研判 Skills，多个用英文逗号分隔。
- 当前 118 配置：`DISABLED_ANALYSIS_SKILLS=anchor_support_guard`（`performance-trend` 保留启用）。
- `performance-trend` 启用时：业绩表确认后会发送「月度业绩研判」卡片；当日超过阈值时仍正常生成喜报。
- 停用 `anchor_support_guard`：业绩表确认后不再计算/发送「主播扶持与淘汰研判」，每日 09:00 的定时任务也会直接跳过。
- 恢复时删除或修改 `.env` 中的 `DISABLED_ANALYSIS_SKILLS`，重启 `worker` 即可；无需改代码或迁移数据库。

## 多图富文本消息处理（2026-12-30）

- 飞书一次发送多张图片时会合并成一条 `message_type=post` 的消息，图片在 `content[].tag=img` 中；此前只读取文本，导致误回复“请发送文本…”。
- 现在会按顺序提取 post 中所有 `image_key`，逐张调用附件识别流程；每张图片生成独立 run/artifact，并带递增的 `post_image_index`，保证同场流量图在前、粉丝截图在后的会话上下文生效。
- 群聊中仍然要求该 post 消息 @机器人 才会处理；图片识别失败只提示对应图片，不影响其他图片。

## 多图富文本消息补充：files 数组（2026-12-31）

- 飞书把多张图片作为“文件”发送时，`post` 消息的 `content` 为空，图片位于 `content.files[]`（`file_key` / `file_name`，如 `ScreenShot_*.png`）。
- 现在同时支持 `content[].img` 和 `content.files[]`：图片文件走图片识别，其他文件（如 xlsx/csv）走文件识别；文件夹条目跳过。
- 同一批附件按顺序处理，使用递增的 `post_image_index` 保持会话顺序。

## 多图批次汇总回复（2026-12-31）

- 一个 `post` 批次包含多张图片时，不再每张发送一条「素材接收结果」，改为发送一条「本次上传结果」汇总卡。
- 汇总卡按素材类型统计数量，并汇总已归档、缺少同场流量明细、待确认类型、处理失败等状态；缺少场次图时只提示一次。
- 多图批次在识别/归档阶段暂不逐张排队分析；全部图片处理完后，按场次归并，选择最终代表图片（点赞打赏优先，其次首次送礼，再次场次流量），每个场次只生成一份分析卡。
- 单张图片上传仍保持原来的单条接收结果。
