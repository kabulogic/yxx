# 多飞书组织接入指南（每公司一个企业自建应用）

> 适用场景：一套 118 服务服务多个飞书组织（多家公司），由各公司在自己组织内创建**企业自建应用（机器人）**，平台按 `tenant_key` 隔离数据、获取 token、处理事件和发送消息。
>
> 不需要 ISV 商店应用资质、应用中心上架审核或保证金。

## 1. 架构

```text
客户 A 飞书组织                         客户 B 飞书组织
自建应用 A（App ID/Secret A）          自建应用 B（App ID/Secret B）
  └─ 长连接 / OAuth 登录                 └─ 长连接 / OAuth 登录
                 \                         /
                  └── 118 服务（同一套）──┘
                           │
              数据库按 tenant_key 隔离公司 A / B
```

- 每家公司对应一个 `tenant_key` 和一个自建应用；
- 平台在 `feishu_tenant_apps` 表保存 `tenant_key → app_id / app_secret（加密）`；
- 每家公司独立配置通知群、用户、团队、主播、权限和业务数据；
- 当前主公司也已迁移为平台中的公司专属应用记录。

## 2. 新客户公司接入步骤

### 2.1 客户飞书管理员配置自建应用

1. 登录客户公司的 <https://open.feishu.cn/app>；
2. 创建**企业自建应用**，添加**机器人**能力；
3. 配置机器人菜单：`上传素材`，推送事件 Key 为 `upload_materials`；
4. 申请权限：
   - `im:message.p2p_msg:readonly`
   - `im:message.group_at_msg:readonly`
   - `im:message:send_as_bot`
   - `im:message:readonly`
   - `im:resource`
   - `im:chat:readonly`
   - `contact:user.base:readonly`
   - `contact:department.base:readonly`
   - `contact:department.organize:readonly`
   - `tenant:tenant:readonly`（强烈建议：平台用于自动识别 `tenant_key` 和公司名称）
5. 事件订阅选择「使用长连接接收事件」，添加：
   - `im.message.receive_v1`
   - `application.bot.menu_v6`
   - `card.action.trigger`
6. 安全设置 → 重定向 URL 添加：
   ```text
   https://118.145.206.50/api/auth/feishu/callback
   ```
7. 发布应用版本，由客户公司管理员审核通过；
8. 创建运营大群，把机器人拉进群。

### 2.2 平台管理员录入

平台管理员登录后台 →【公司管理】→「+ 接入飞书自建应用」，填写：

- App ID
- App Secret
- 总监姓名（已有总监可留空）
- 公司名称（可选，默认取飞书企业名称）
- tenant_key（可选；应用已开通 `tenant:tenant:readonly` 时可留空自动识别）

平台会：

1. 用 App ID/Secret 验证应用凭据；
2. 读取飞书企业信息，得到 `tenant_key`、公司名称（没有该权限时需手动填写 tenant_key 和公司名称）；
3. 创建/关联公司；
4. 创建/保留总监；
5. 加密保存 App Secret（`FEISHU_CREDENTIAL_KEY`）。

已存在的公司也可以点击「配置飞书应用」更新 App ID/Secret。

### 2.3 事件监听自动加载

`event_listener` 会定期读取数据库中的公司应用配置（默认每 10 秒，`FEISHU_EVENT_RELOAD_SECONDS` 可调），自动：

- 为新接入的公司启动新的长连接进程；
- 停止已删除/停用公司的连接；
- 在 App ID/Secret 变化时重启对应连接；
- 在公司停用后停止其连接。

新接入公司通常无需手动重启 `event_listener`；如需立即生效可执行 `docker compose restart event_listener`。

### 2.4 绑定总监

平台管理 → 公司行 →「生成总监绑定链接」，发给客户公司总监，15 分钟内用飞书授权绑定并登录。

也可以让总监打开登录页，选择公司后用本公司飞书账号授权登录（若总监姓名与平台录入一致且尚未绑定，会自动绑定）。

## 3. 登录与事件路由

### 3.1 登录

- 登录页会列出已配置飞书应用的公司；
- 选择公司后跳转 `/api/auth/feishu/authorize?tenant=<tenant_key>`；
- 平台按公司取 `app_id` 发起 OAuth；
- 签名 state 中带 `tenant_key`；
- 回调使用该公司的 app_id/secret 换取用户信息；
- 校验飞书返回的 `tenant_key` 与 state 一致后登录。

绑定链接中已经带 `tenant_key`，直接使用绑定链接对应的公司应用。

### 3.2 事件监听

`event_listener` 为每个公司应用启动一个 `lark.ws.Client`：

- 连接 A 对应 App A / 公司 A；
- 连接 B 对应 App B / 公司 B；
- 收到事件后校验 `header.app_id` 和 `header.tenant_key` 必须与连接所属应用一致；
- 消息、菜单事件、卡片回调都按 `tenant_key` 处理；
- Worker 使用事件中的 `tenant_key` 查公司应用配置，获取 token 后回复/发群。

### 3.3 定时任务

- 缺报提醒、扶持周期提醒、喜报等按团队所属公司分别构造 FeishuClient；
- 通知群从各公司 `notification_settings` 读取；
- 各公司通知群只读取本公司 `notification_settings`，没有全局环境变量回退。

## 4. 环境变量

全局默认飞书应用已移除，每家公司必须在平台配置自己的飞书应用。环境变量只保留：

```text
FEISHU_CREDENTIAL_KEY=<Fernet 密钥>   # 加密保存各公司 App Secret，必须固定
```

说明：

- `FEISHU_CREDENTIAL_KEY`：用于加密 `feishu_tenant_apps.app_secret_encrypted`；生成后不要随意更换，否则已保存的应用密钥无法解密；
- 生成 Fernet 密钥：
  ```bash
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_GLOBAL_APP_TENANT_KEY` / `FEISHU_MANAGEMENT_CHAT_ID` 已废弃，不再参与登录、机器人、事件和通知；
- 各公司自己的通知群在后台【通知设置】配置，没有全局回退；
- 现有主公司已迁移为 `feishu_tenant_apps` 中的一条公司专属应用记录。

## 5. 数据库

新增：

- `feishu_tenant_apps`：公司飞书自建应用配置（App Secret 加密）；
- `message_events.tenant_key`、`alerts.tenant_key`：旧表补租户字段；
- 迁移：`0014_feishu_tenant_apps`、`0015_tenant_scoping_legacy`。

## 6. 验证清单

- [ ] 登录页能看到所有已接入公司；
- [ ] 选择公司后 OAuth 跳转地址中 `app_id` 为该公司的 App ID；
- [ ] 用该公司总监飞书账号授权后能登录对应公司；
- [ ] 用其他公司账号登录会被拒绝（tenant 不匹配）；
- [ ] 公司 A 的机器人消息收到公司 A 的回复；
- [ ] 公司 B 的机器人消息收到公司 B 的回复；
- [ ] 公司 A/B 缺报、喜报发到各自运营大群；
- [ ] 公司 A 的总监看不到公司 B 的团队/主播/告警；
- [ ] 停用公司或飞书应用后无法登录、机器人不工作；
- [ ] `event_listener` 日志同时出现多个 `app_id` 的长连接启动记录；
- [ ] 新增/停用/修改公司应用后，`event_listener` 自动启停对应连接（无需重启）。

## 7. 注意事项

- App Secret 是敏感凭据：只通过平台管理后台录入，已加密存储；不要写日志或提交 Git；
- 新公司接入或更新应用后，`event_listener` 会自动加载（默认 10 秒内）；
- 如果公司管理员重置了 App Secret，需要在平台「配置飞书应用」更新；`event_listener` 会自动检测到变更并重启对应连接；
- 如果应用没有开通 `tenant:tenant:readonly`，平台无法自动识别 `tenant_key`/公司名，需要手动填写 `tenant_key`；登录时仍会校验飞书返回的 `tenant_key`；
- 每个公司需要自行在飞书开放平台发布应用版本；权限、事件、菜单改动后必须重新发布。


## 8. 常见问题：飞书提示“没有 XX 的使用权限”

绑定链接或 OAuth 登录时，如果页面显示：

```text
你没有“XX”的使用权限
当前登录账号为某某，下列账号均无权限
```

这是飞书的**应用可用范围**问题，不是本系统后台权限问题。请公司飞书管理员：

1. 打开飞书管理后台 → 工作台/应用管理 → 找到对应应用（如「AI运营」）；
2. 进入该应用的「可用范围 / 可见范围」；
3. 把需要使用的员工或部门加入可用范围，保存；
4. 如果应用版本发布时设置了“仅部分员工可见”，需要重新发布版本或调整范围；
5. 让员工重新打开绑定链接/登录。

注意：

- 运营（operator）账号绑定成功后不会进入后台，只用于飞书机器人；这是正常设计；
- 如果运营需要登录后台，需要把角色改为运营主管或运营总监；
- 通讯录权限范围只影响后台选人/读取通讯录，不等同于应用可用范围。
