> **注意（2026-12-27 更新）**：全局默认飞书应用已移除。现在每家公司必须在平台管理 → 公司管理 →「+ 接入飞书自建应用」配置自己的飞书应用；本文档中 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_MANAGEMENT_CHAT_ID` 等全局配置方式已不适用。最新多组织接入步骤请以 `docs/feishu-multi-tenant-self-built-apps.md` 为准。

# 飞书组织切换操作指南（118 环境）

> 目标：把当前 118 环境从测试飞书组织完整切换到真实飞书组织，包括飞书应用、机器人、权限、数据清理、后台初始化与验证。
>
> 适用环境：`118.145.206.50`，部署目录 `/root/project/yxx`，管理后台 `https://118.145.206.50/admin/`。

## 0. 一页速查

1. 在真实飞书组织里创建**企业自建应用**，添加**机器人**能力。
2. 开通权限并发布应用版本。
3. 配置机器人菜单 `上传素材`（事件 Key：`upload_materials`）。
4. 事件订阅选**长连接**，添加 `im.message.receive_v1`、`application.bot.menu_v6`、`card.action.trigger`。
5. 安全设置里加入重定向 URL：`https://118.145.206.50/api/auth/feishu/callback`。
6. 真实组织里建运营大群，把新机器人拉进群。
7. 118 上备份 → 停服务 → 清空旧测试数据 → 改 `.env` → 启动 → 检查健康。
8. 用真实组织飞书账号打开后台做首次 OAuth 登录：自动创建公司并成为运营总监。
9. 后台新增运营主管/运营、团队、主播，配置权限和通知设置。
10. 按第 8 节清单验证机器人和后台。

## 1. 数据隔离说明

- 数据按 `tenant_key` 隔离；真实组织 `tenant_key` 与当前测试组织（`18467755661f1cbb`）不同。
- 旧测试数据保留时真实组织也看不到；但本文档按“不保留旧数据”处理。
- 不在 `tenant_key` 隔离范围内、切换时必须同步修改的全局配置：
  - `.env` 的 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`
  - `.env` 的 `FEISHU_MANAGEMENT_CHAT_ID`
  - `ADMIN_*` 相关部署级配置
- 飞书自建应用属于创建它的组织，不能跨组织复用；切换组织需要在新组织创建应用（或使用支持跨租户的商店应用）。

## 2. 切换前准备清单

- [ ] 真实飞书组织管理员账号（可创建、发布应用）
- [ ] 新应用的 App ID / App Secret
- [ ] 真实组织内的运营大群（群内已加入机器人）
- [ ] 服务器 SSH 权限（118）
- [ ] 后台平台管理员账号密码（当前 `.env` 的 `ADMIN_USERNAME` / `ADMIN_PASSWORD`）
- [ ] 已确认旧测试数据可以不保留
- [ ] 已备份 118 数据库和对象存储

## 3. 飞书开放平台配置（真实组织）

进入 <https://open.feishu.cn/app>。

### 3.1 创建应用

1. 「创建企业自建应用」，填写名称（如「运营助手」）和图标。
2. 「凭证与基础信息」记录 `App ID`、`App Secret`。
3. 「添加应用能力」→ 添加**机器人**。
4. 如果控制台要求 OAuth 登录使用网页应用能力，可同时添加**网页应用**。

### 3.2 权限开通

在「权限管理」申请以下权限。权限名称以控制台实际文案为准，可按括号内标识搜索。

| 权限标识 | 控制台名称（参考） | 用途 | 是否必须 |
|---|---|---|---|
| `im:message.p2p_msg:readonly` | 读取用户发给机器人的单聊消息 | 私聊发消息给机器人 | 必须 |
| `im:message.group_at_msg:readonly` | 接收群聊中 @机器人 的消息 | 群里 @机器人 发指令 | 必须（用群功能时） |
| `im:message:send_as_bot` | 以应用的身份发消息 | 机器人发文本/卡片/图片 | 必须 |
| `im:message:readonly` | 获取单聊、群组消息 | 读取消息、下载消息资源 | 推荐/必须 |
| `im:resource` | 获取与上传图片或文件资源 | 下载用户上传的文件；上传喜报图片 | 必须 |
| `im:chat:readonly` | 获取群组信息 | 后台【通知设置】群下拉、团队页读群列表 | 推荐（缺省时可手工填 chat_id） |
| `contact:user.base:readonly` | 获取用户基本信息 | 通讯录选人、OAuth 用户信息、按姓名自动绑定 | 必须（后台选人/OAuth） |
| `contact:department.base:readonly` | 获取部门基础信息 | 通讯录选人、部门遍历 | 必须（后台选人） |
| `contact:department.organize:readonly` | 获取通讯录部门组织架构信息 | 遍历部门树 | 推荐（缺省可能选不到下级部门员工） |
| `tenant:tenant:readonly` | 获取企业信息 | 自动创建公司时读取企业名称 | 可选（没有会回退为“某某的公司”） |

说明：

- 权限列表如控制台提示缺少其他权限，按提示补开即可。
- **通讯录权限范围**：在「权限管理 → 数据权限」把需要使用后台/机器人的人员和部门纳入范围。
- **应用可用范围**：在飞书管理后台把应用可用范围设置为真实组织的相关人员/部门。

### 3.3 机器人菜单

在「应用能力 → 机器人」或机器人配置中：

1. 配置机器人名称、头像。
2. 新增消息菜单：
   - 菜单名称：`上传素材`
   - 菜单动作：推送事件
   - 事件 Key：`upload_materials`

### 3.4 事件订阅与回调

在「事件与回调」中：

1. 事件订阅方式选择：**使用长连接接收事件**。
2. 订阅事件：
   - `im.message.receive_v1`（接收消息）
   - `application.bot.menu_v6`（机器人自定义菜单事件）
3. 回调订阅：
   - `card.action.trigger`（卡片回传交互：审批按钮、选队表单等）

> 提示：长连接模式下不需要把事件地址暴露到公网，118 的 `event_listener` 使用 App ID/Secret 主动连接飞书。
> 如果使用 HTTP 事件地址，需要配置 `https://118.145.206.50/feishu/events` 及 `FEISHU_EVENT_ENCRYPT_KEY`，本项目默认使用长连接。

### 3.5 安全设置

「安全设置 → 重定向 URL」加入：

```text
https://118.145.206.50/api/auth/feishu/callback
```

118 当前是 IP 加自签证书，浏览器跳转时会出现证书提示，需手动信任。正式长期使用建议绑定域名并换受信任证书，同时更新本 URL 和 `.env` 中的 `ADMIN_PUBLIC_BASE_URL`、`ADMIN_OAUTH_REDIRECT_URI`。

### 3.6 发布应用

「版本管理与发布」→ 创建版本 → 申请发布 → 管理员审核 → 发布。
**权限、事件、机器人菜单等修改都需要重新发布版本才生效。**

## 4. 运营大群准备

1. 在真实组织里建“运营大群”。
2. 把新机器人拉进群。
3. 记录群 `chat_id`。获取方式：
   - 应用开通 `im:chat:readonly` 后，后台【通知设置】的下拉可以直接选；
   - 或调用飞书群列表接口（见 118 上 `GET /api/admin/feishu/chats`）；
   - 也可稍后在后台【通知设置】手工填。

缺报和喜报都发到这个运营大群：
- 优先读后台【通知设置】保存的群；
- 未保存时读 `.env` 的 `FEISHU_MANAGEMENT_CHAT_ID`。

## 5. 118 服务器切换操作

以下命令在 118 上执行。

### 5.1 备份

```bash
mkdir -p /root/backups/yxx
cd /root/project/yxx
docker compose exec -T postgres pg_dump -U postgres -d feishu_ops \
  > /root/backups/yxx/yxx_db_before_switch_$(date +%Y%m%d_%H%M).sql
docker compose exec -T api tar czf - -C /data feishu-ops-objects \
  > /root/backups/yxx/yxx_objects_before_switch_$(date +%Y%m%d_%H%M).tar.gz
```

### 5.2 停止应用服务

保留 postgres/redis 运行：

```bash
cd /root/project/yxx
docker compose stop api worker beat event_listener pi-agent admin-proxy
```

可选：清空 Redis 中遗留的旧任务队列（所有服务已停止时执行）：

```bash
docker compose exec -T redis redis-cli FLUSHDB
```

### 5.3 清空全部测试数据

保留表结构、保留 `alembic_version`：

```bash
cd /root/project/yxx
docker compose exec -T postgres psql -U postgres -d feishu_ops -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
TRUNCATE TABLE
  agent_runs, alerts, anchor_performance_daily, anchors, artifacts, assets, audit_logs,
  daily_session_list, daily_submissions, fan_first_gift_log, fan_identity_map,
  fan_ingest_staging, fan_like_reward_log, ingest_batches, message_events,
  notification_settings, operator_permissions, performance_daily_summary,
  permission_grants, pi_conversations, pi_deliveries, pi_teams, review_decisions,
  session_traffic_detail, skill_runs, support_cycles, team_anchors, tenants,
  tool_calls, users
RESTART IDENTITY CASCADE;
COMMIT;
SQL
```

清空上传文件：

```bash
docker compose exec -T api sh -c "find /data/feishu-ops-objects/assets /data/feishu-ops-objects/tenants -mindepth 1 -delete"
```

清空 Pi 会话历史：

```bash
docker compose exec -T pi-agent sh -c "find /data/pi-workspaces -mindepth 1 -delete"
```

### 5.4 修改 `.env`

编辑 `/root/project/yxx/.env`，至少修改：

```text
FEISHU_APP_ID=<真实组织新应用的 App ID>
FEISHU_APP_SECRET=<真实组织新应用的 App Secret>
FEISHU_MANAGEMENT_CHAT_ID=<真实组织运营大群 chat_id>
ADMIN_PUBLIC_BASE_URL=https://118.145.206.50
ADMIN_OAUTH_REDIRECT_URI=https://118.145.206.50/api/auth/feishu/callback
ADMIN_COOKIE_SECURE=true
ADMIN_DEV_LOGIN=false
ADMIN_AUTO_PROVISION=true
```

按需保留/确认：

```text
ADMIN_USERNAME=admin
ADMIN_PASSWORD=...            # 平台管理员密码，可按需修改；也可用 ADMIN_PASSWORD_HASH
ADMIN_SESSION_SECRET=...      # 建议保持随机长字符串；更换会让所有后台登录失效
MODEL_BASE_URL=...
MODEL_API_KEY=...
MODEL_NAME=...
FEISHU_BOSS_OPEN_IDS=         # 可选：老板日报接收人 open_id，多个逗号分隔
```

注意：

- 不要把 `.env` 提交到 Git 或发到群里。
- `FEISHU_EVENT_ENCRYPT_KEY` 在长连接模式下不强制；如果使用 HTTP 事件回调则需要与开放平台一致。
- 当前 118 的 `.env` 里 `FEISHU_MANAGEMENT_CHAT_ID` 是测试组织的群，必须换成真实组织群，或清空后在后台【通知设置】里配置。

### 5.5 启动与检查

```bash
cd /root/project/yxx
docker compose run --rm api alembic upgrade head
docker compose up -d api worker beat event_listener pi-agent admin-proxy
sleep 5
curl -sk https://127.0.0.1/healthz
docker compose ps
docker compose logs --tail=50 event_listener
```

期望：

- `healthz` 返回 `{"status":"ok",...}`
- `event_listener` 日志出现 `starting Feishu long connection`，无鉴权/连接错误；
- `pi-agent` 健康。

如果事件订阅在控制台保存时提示连接未建立，检查 `event_listener` 日志与 `FEISHU_APP_ID`/`FEISHU_APP_SECRET` 后重试保存。

## 6. 首次登录与后台初始化

### 6.1 飞书 OAuth 自动创建公司（推荐）

1. 浏览器打开 `https://118.145.206.50/admin/`（先信任自签证书）。
2. 点击「飞书授权登录」，用真实组织飞书账号授权。
3. 在 `ADMIN_AUTO_PROVISION=true` 下，系统会：
   - 用真实组织 `tenant_key` 自动创建公司（名称取飞书企业信息）；
   - 把当前飞书账号设为**运营总监**并绑定 open_id。
4. 登录后进入后台。

### 6.2 平台管理员手动创建公司（可选）

1. 平台管理员用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 登录后台。
2. 【公司管理】→ 新建公司，填写公司名、真实组织 `tenant_key`、总监姓名。
3. 生成总监绑定链接，发给总监在 15 分钟内用飞书授权绑定并登录。

> 最省事的是 6.1：让总监直接飞书 OAuth 首次登录，不需要手填 tenant_key。

### 6.3 后台初始化顺序

1. **用户管理**：新增运营主管、运营；绑定飞书（生成绑定链接或从通讯录选择）。
2. **团队管理**：新增团队、选择带团运营、填写直播间/班次。
3. **主播管理**：新增主播或批量导入（Excel + 图片）。
4. **用户管理 → 权限管理**：给运营打开需要的敏感数据开关（业绩与财务 / 粉丝明细 / 扶持与审批）。
5. **通知设置**：选择运营大群、填写喜报阈值（默认 300000 音浪）、保存。
6. 按需切换/配置各团队、主播的首播日期、团内主播等。

角色说明：

- **运营总监（director）**：超级管理员，后台全部功能；
- **运营主管（supervisor）**：拥有主播管理全部功能；团队管理可新建/管理自己及管辖运营名下的团；用户管理只能新建/管理自己管辖运营，可配置其敏感权限；不能修改自身权限；看不到审计日志；
- **运营（operator）**：不能登录后台，只通过飞书机器人上传素材和查询权限范围内数据；
- 后台登录仅支持运营总监和运营主管。

## 7. 机器人配置与验证

### 7.1 运营人员首次使用

1. 在飞书里搜索并打开新机器人（真实组织）。
2. 发送：`当前团队：<团队名>`，收到团队确认。
3. 在聊天输入框「＋」或拖拽上传 CSV / XLSX / 截图 / ZIP。

### 7.2 验证清单

- [ ] 私聊机器人发送文字，有回复；
- [ ] 发送 `当前团队：星光团`，收到确认；
- [ ] 上传单日场次列表 CSV，机器人回复分析卡片；
- [ ] 上传业绩表 / 流量截图 / 粉丝截图，能归档并回复；
- [ ] 当天音浪超过阈值的场次列表上传后，运营大群收到喜报图片；
- [ ] 同一天重复上传，不重复发送喜报；
- [ ] 次日 09:00 缺报检查发到运营大群（或手动触发任务验证）；
- [ ] 在运营大群 @机器人 发送 `当前团队：团队名` 后可查询非敏感数据；敏感或跨团查询提示去私聊；
- [ ] 运营总监、运营主管可登录后台，运营登录返回 403；
- [ ] 后台【通知设置】能看到当前群和喜报阈值并保存成功。

### 7.3 机器人菜单

在机器人私聊点击底部菜单「上传素材」，应弹出团名输入卡片；输入并确认后返回上传说明。
如果点击无反应：检查应用版本是否已发布、机器人菜单事件 Key 是否为 `upload_materials`、`application.bot.menu_v6` 是否订阅成功、`event_listener` 是否在线。

## 8. 常见问题排查

| 现象 | 排查方向 |
|---|---|
| 点击「上传素材」无响应 | 机器人菜单事件 Key 是否 `upload_materials`；`application.bot.menu_v6` 是否添加；应用版本是否已发布；`event_listener` 日志是否收到事件 |
| OAuth 登录跳 `error=bind_tenant` | 绑定的飞书账号与后台公司 `tenant_key` 不一致，必须同组织 |
| OAuth 登录跳 `error=unbound` | 用户未绑定且姓名不匹配；让总监后台生成绑定链接 |
| 运营登录后台被拒 | 正常：后台只允许运营总监和运营主管 |
| 后台群列表读取失败 / 群下拉为空 | 应用是否开通 `im:chat:readonly`（或 `im:chat`）；机器人是否在群内；可在页面手工填 chat_id |
| 通讯录选人失败 | 开通通讯录权限；通讯录权限范围覆盖员工；应用版本已发布 |
| 机器人不回复 | `event_listener` 是否连接；App ID/Secret 是否新应用；应用可用范围是否包含该用户 |
| 上传附件没反应 | 看 `worker` 日志；是否有权限/识别失败；`FEISHU_APP_ID` 是否生效 |
| 缺报/喜报没发到群 | 后台【通知设置】或 `FEISHU_MANAGEMENT_CHAT_ID` 是否为真实群 chat_id；机器人是否在该群；`send_as_bot` 权限；`worker` 是否运行 |
| 喜报不触发 | 当日音浪合计是否 **大于** 阈值（严格大于）；阈值是否被改大；是否该团队/日期已发过 |
| 修改 `.env` 不生效 | `docker compose up -d` 后检查容器环境变量；必要时 `docker compose up -d --force-recreate api worker beat event_listener pi-agent admin-proxy` |
| 旧登录态/旧数据仍可见 | 浏览器清 Cookie；旧公司数据是否已清理；确认 `tenant_key` 与清理结果 |
| 事件订阅保存失败 | 长连接要求服务端在线，先启动 `event_listener` 再保存；检查 app id/secret 是否正确 |

## 9. 回滚方案

如果切换失败，按切换前备份恢复：

```bash
cd /root/project/yxx
docker compose stop api worker beat event_listener pi-agent admin-proxy
# 恢复数据库
docker compose exec -T postgres psql -U postgres -d feishu_ops < /root/backups/yxx/<db_backup>.sql
# 或先清理再恢复：
# docker compose exec -T postgres psql -U postgres -d feishu_ops -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
# docker compose exec -T postgres psql -U postgres -d feishu_ops < /root/backups/yxx/<db_backup>.sql
# 恢复对象存储
docker compose exec -T api tar xzf - -C /data < /root/backups/yxx/<objects_backup>.tar.gz
# 恢复旧 .env（尤其是旧 App ID/Secret/群 ID）
docker compose up -d api worker beat event_listener pi-agent admin-proxy
```

注意：备份恢复需要先把库清理干净（`DROP SCHEMA public CASCADE; CREATE SCHEMA public;` 会清掉所有表，包括 alembic_version），再用备份 SQL 恢复。

## 10. 参考配置文件清单

118 `.env` 当前键清单（不要提交真实值）：

```text
TIMEZONE
FEISHU_APP_ID
FEISHU_APP_SECRET
FEISHU_EVENT_ENCRYPT_KEY
FEISHU_MANAGEMENT_CHAT_ID
FEISHU_BOSS_OPEN_IDS
DATABASE_URL
REDIS_URL
OBJECT_STORE_BUCKET
MODEL_BASE_URL
MODEL_API_KEY
MODEL_NAME
MODEL_TIMEOUT_SECONDS
MODEL_MAX_RETRIES
MODEL_RETRY_BACKOFF_SECONDS
VISION_CONFIDENCE_THRESHOLD
ADMIN_USERNAME
ADMIN_PASSWORD
ADMIN_PASSWORD_HASH
ADMIN_SESSION_SECRET
ADMIN_OAUTH_REDIRECT_URI
ADMIN_PUBLIC_BASE_URL
ADMIN_DEV_LOGIN
ADMIN_COOKIE_SECURE
ADMIN_AUTO_PROVISION
```

## 11. 相关位置

- 部署目录：`/root/project/yxx`
- 管理后台：`https://118.145.206.50/admin/`
- 健康检查：`curl -sk https://127.0.0.1/healthz`
- 对象存储卷：`/data/feishu-ops-objects`
- Pi 会话卷：`/data/pi-workspaces`
- 备份目录：`/root/backups/yxx`
- 清理数据 SQL 清单与本文档第 5.3 节保持一致

---

文档版本：2026-12-26
