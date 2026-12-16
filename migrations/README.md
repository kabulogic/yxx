# 数据库迁移

## 本地迁移

激活虚拟环境并设置 `DATABASE_URL` 后运行

```bash
alembic upgrade head
```

回滚一个版本

```bash
alembic downgrade -1
```

## Docker Compose

Compose 中的 API 和 Worker 使用 PostgreSQL 服务作为数据库。首次启动后执行

```bash
docker compose run --rm api alembic upgrade head
```

迁移脚本位于 `migrations/versions/`。任何表结构变化都必须新增迁移文件，并在集成测试中验证。
