import json
from datetime import date, datetime
from unittest.mock import patch

import httpx
import pytest
from lark_oapi.api.application.v6 import P2ApplicationBotMenuV6
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from feishu_ops.admin import service
from feishu_ops.admin.feishu import FeishuAdminClient
from feishu_ops.admin.service import dashboard_overview
from feishu_ops.application.notification_settings import resolve_management_chat_id
from feishu_ops.config import Settings
from feishu_ops.integrations.feishu.apps import (
    FeishuAppCredentials,
    FeishuAppError,
    decrypt_app_secret,
    encrypt_app_secret,
    list_login_tenants,
    list_runtime_apps,
    resolve_tenant_app,
)
from feishu_ops.integrations.feishu.auth import TenantTokenProvider
from feishu_ops.integrations.feishu.long_connection import LongConnectionListener
from feishu_ops.main import create_app
from feishu_ops.persistence.models import (
    AlertModel,
    Base,
    FeishuTenantAppModel,
    NotificationSettingModel,
    PiTeamModel,
    TenantModel,
    UserModel,
)
from feishu_ops.scheduler.pi_missing_submissions import send_missing_submissions


def session_factory(db_path):
    engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def settings(**overrides) -> Settings:
    values = {
        "admin_username": "admin",
        "admin_password": "admin-pass",
        "admin_session_secret": "test-session-secret",
        "admin_dev_login": True,
        "admin_public_base_url": "https://admin.example",
        "feishu_credential_key": "",
    }
    values.update(overrides)
    return Settings(**values)


async def login_platform(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/auth/platform-login", json={"username": "admin", "password": "admin-pass"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


def auth_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


@pytest.mark.asyncio
async def test_platform_registers_feishu_app_and_login_tenant(tmp_path, monkeypatch) -> None:
    factory = session_factory(tmp_path / "multi.db")
    app_settings = settings()
    app = create_app(app_settings, admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)
    calls: list[tuple[str, str]] = []

    def fake_validate(_settings, app_id, app_secret):
        calls.append((app_id, app_secret))
        return {"tenant_key": "org-real", "name": "真实公司"}

    monkeypatch.setattr(service, "validate_feishu_app", fake_validate)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as platform:
        csrf = await login_platform(platform)
        created = await platform.post(
            "/api/platform/feishu-apps",
            headers=auth_headers(csrf),
            json={
                "app_id": "cli_real",
                "app_secret": "secret-real",
                "director_name": "真实总监",
            },
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["tenant"]["tenant_key"] == "org-real"
        assert body["tenant"]["name"] == "真实公司"
        assert body["director"]["role"] == "director"
        assert body["feishu_app"]["app_id"] == "cli_real"
        assert calls == [("cli_real", "secret-real")]

        listed = await platform.get("/api/platform/tenants")
        assert listed.status_code == 200
        row = listed.json()[0]
        assert row["feishu_app"]["app_id"] == "cli_real"
        assert row["feishu_app"]["source"] == "tenant"

        bind = await platform.post(
            "/api/platform/tenants/org-real/director/bind-link", headers=auth_headers(csrf),
        )
        assert bind.status_code == 200, bind.text
        assert bind.json()["url"].startswith(
            "https://admin.example/api/auth/feishu/authorize?bind_token="
        )

        # Same App ID cannot be registered for another company.
        monkeypatch.setattr(
            service, "validate_feishu_app",
            lambda _settings, _app_id, _secret: {"tenant_key": "org-other", "name": "别家公司"},
        )
        duplicate = await platform.post(
            "/api/platform/feishu-apps",
            headers=auth_headers(csrf),
            json={
                "app_id": "cli_real", "app_secret": "secret-real", "director_name": "别家总监",
            },
        )
        assert duplicate.status_code == 409

    with factory() as session:
        row = session.get(FeishuTenantAppModel, "org-real")
        assert row is not None
        assert row.app_secret_encrypted != "secret-real"
        assert decrypt_app_secret(app_settings, row.app_secret_encrypted) == "secret-real"
        tenant = session.get(TenantModel, "org-real")
        assert tenant is not None and tenant.name == "真实公司"
        user = session.scalars(select(UserModel).where(UserModel.tenant_key == "org-real")).first()
        assert user is not None and user.name == "真实总监" and user.feishu_open_id is None

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as public:
        config = await public.get("/api/auth/config")
        assert config.status_code == 200
        body = config.json()
        assert body["feishu_oauth"] is True
        assert [item["tenant_key"] for item in body["feishu_tenants"]] == ["org-real"]


def test_tenant_app_resolution_prefers_tenant_and_restricts_global_fallback(tmp_path) -> None:
    factory = session_factory(tmp_path / "resolve.db")
    app_settings = settings()
    with factory() as session:
        session.add_all([
            TenantModel(tenant_key="org-a", name="A公司", status="active"),
            TenantModel(tenant_key="org-b", name="B公司", status="active"),
            TenantModel(tenant_key="org-c", name="C公司", status="active"),
        ])
        session.add(FeishuTenantAppModel(
            tenant_key="org-b", app_id="cli_b",
            app_secret_encrypted=encrypt_app_secret(app_settings, "secret-b"),
            status="active",
        ))
        session.commit()
        with pytest.raises(FeishuAppError):
            resolve_tenant_app(session, "org-a", app_settings)
        creds_b = resolve_tenant_app(session, "org-b", app_settings)
        assert creds_b.app_id == "cli_b" and creds_b.app_secret == "secret-b"
        assert creds_b.source == "tenant"
        with pytest.raises(FeishuAppError):
            resolve_tenant_app(session, "org-c", app_settings)
        login = list_login_tenants(session, app_settings)
        assert {item["tenant_key"] for item in login} == {"org-b"}
        runtime = list_runtime_apps(session, app_settings)
        assert [item.app_id for item in runtime] == ["cli_b"]

        session.get(FeishuTenantAppModel, "org-b").status = "disabled"
        session.commit()
        with pytest.raises(FeishuAppError):
            resolve_tenant_app(session, "org-b", app_settings)


@pytest.mark.asyncio
async def test_token_provider_and_admin_client_use_explicit_app_credentials() -> None:
    requests: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"code": 0, "tenant_access_token": "tok", "expire": 7200})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TenantTokenProvider(
            Settings(), client, app_id="cli_b", app_secret="secret-b",
        )
        assert await provider.get_token() == "tok"
    assert requests == [{"app_id": "cli_b", "app_secret": "secret-b"}]

    sync_requests: list[dict] = []

    def sync_handler(request: httpx.Request) -> httpx.Response:
        sync_requests.append(json.loads(request.content))
        return httpx.Response(200, json={"code": 0, "tenant_access_token": "tok", "expire": 7200})

    admin_client = FeishuAdminClient(
        Settings(), transport=httpx.MockTransport(sync_handler),
        app_id="cli_b", app_secret="secret-b",
    )
    assert admin_client.tenant_access_token() == "tok"
    assert sync_requests == [{"app_id": "cli_b", "app_secret": "secret-b"}]
    assert "app_id=cli_b" in admin_client.authorize_url("https://admin.example/cb", "state")


def test_long_connection_rejects_events_from_another_tenant(tmp_path) -> None:
    factory = session_factory(tmp_path / "ws.db")
    app_settings = settings()
    apps = [
        FeishuAppCredentials("app-1", "secret-1", "tenant-a", "tenant"),
        FeishuAppCredentials("app-2", "secret-2", "tenant-b", "tenant"),
    ]
    listener = LongConnectionListener(app_settings, factory, apps=apps)

    def menu(app_id: str, tenant_key: str) -> P2ApplicationBotMenuV6:
        return P2ApplicationBotMenuV6({
            "header": {
                "app_id": app_id, "tenant_key": tenant_key, "event_id": "menu-1",
            },
            "event": {
                "event_key": "upload_materials",
                "operator": {"operator_id": {"open_id": "ou-1"}},
            },
        })

    with patch("feishu_ops.integrations.feishu.long_connection.celery_app.send_task") as enqueue:
        listener.handle_bot_menu(menu("app-1", "tenant-b"), app=apps[0])
        enqueue.assert_not_called()
        listener.handle_bot_menu(menu("app-2", "tenant-b"), app=apps[0])
        enqueue.assert_not_called()
        listener.handle_bot_menu(menu("app-1", "tenant-a"), app=apps[0])
        enqueue.assert_called_once_with(
            "feishu_ops.send_upload_form", args=["tenant-a", "ou-1", "menu-1"],
        )


def test_dashboard_alerts_are_scoped_to_current_tenant(tmp_path) -> None:
    factory = session_factory(tmp_path / "alerts.db")
    with factory() as session:
        user_a = UserModel(
            tenant_key="tenant-a", user_id="ua", name="A总监", role="director", status="active",
        )
        session.add_all([
            user_a,
            AlertModel(
                batch_id="batch-a", tenant_key="tenant-a", skill_name="s",
                risk_level="high", payload={"reason": "A告警"}, status="open",
            ),
            AlertModel(
                batch_id="batch-b", tenant_key="tenant-b", skill_name="s",
                risk_level="high", payload={"reason": "B告警"}, status="open",
            ),
        ])
        session.commit()
        result = dashboard_overview(session, user_a, date(2026, 12, 26))
        titles = [item["detail"] for item in result["alerts"] if item["kind"] == "alert"]
        assert titles == ["A告警"]


@pytest.mark.asyncio
async def test_missing_submissions_uses_per_tenant_feishu_clients(tmp_path) -> None:
    factory = session_factory(tmp_path / "reminders.db")
    day = date(2026, 12, 25)
    with factory() as session:
        for tenant in ("tenant-a", "tenant-b"):
            session.add(TenantModel(tenant_key=tenant, name=tenant, status="active"))
            session.add(PiTeamModel(
                tenant_key=tenant, team_id="t1", name=f"{tenant}团", active=True,
            ))
            session.add(NotificationSettingModel(
                tenant_key=tenant, management_chat_id=f"oc-{tenant}",
                updated_at=datetime(2026, 12, 25),
            ))
        session.commit()

    class FakeFeishu:
        def __init__(self, tenant: str) -> None:
            self.tenant = tenant
            self.messages: list[tuple] = []

        async def send_message(self, receive_id_type, receive_id, content, **kwargs):
            self.messages.append((receive_id_type, receive_id))
            return f"msg-{self.tenant}"

    clients: dict[str, FakeFeishu] = {}
    calls: list[str] = []

    def factory_for(tenant_key: str) -> FakeFeishu:
        calls.append(tenant_key)
        client = FakeFeishu(tenant_key)
        clients[tenant_key] = client
        return client

    sent = await send_missing_submissions(factory, factory_for, day)
    assert sent == 2
    assert set(calls) == {"tenant-a", "tenant-b"}
    assert clients["tenant-a"].messages == [("chat_id", "oc-tenant-a")]
    assert clients["tenant-b"].messages == [("chat_id", "oc-tenant-b")]

    with factory() as session:
        assert resolve_management_chat_id(session, "tenant-a") == "oc-tenant-a"


@pytest.mark.asyncio
async def test_oauth_authorize_uses_selected_tenant_app(tmp_path, monkeypatch) -> None:
    from urllib.parse import parse_qs, urlparse

    factory = session_factory(tmp_path / "oauth.db")
    app_settings = settings(admin_auto_provision=False)
    with factory() as session:
        session.add_all([
            TenantModel(tenant_key="org-a", name="A公司", status="active"),
            TenantModel(tenant_key="org-b", name="B公司", status="active"),
            FeishuTenantAppModel(
                tenant_key="org-a", app_id="cli_a",
                app_secret_encrypted=encrypt_app_secret(app_settings, "secret-a"),
                status="active",
            ),
            FeishuTenantAppModel(
                tenant_key="org-b", app_id="cli_b",
                app_secret_encrypted=encrypt_app_secret(app_settings, "secret-b"),
                status="active",
            ),
            UserModel(
                tenant_key="org-a", user_id="ua", name="A总监", role="director",
                status="active", feishu_open_id="ou-a",
            ),
        ])
        session.commit()

    app = create_app(app_settings, admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        no_tenant = await client.get("/api/auth/feishu/authorize")
        assert no_tenant.status_code == 400
        auth = await client.get("/api/auth/feishu/authorize?tenant=org-a")
        assert auth.status_code == 302
        location = auth.headers["location"]
        assert "app_id=cli_a" in location
        state = parse_qs(urlparse(location).query)["state"][0]

        def fake_exchange(self, code):
            return {"open_id": "ou-a", "tenant_key": "org-a", "name": "A总监"}

        monkeypatch.setattr(FeishuAdminClient, "exchange_code", fake_exchange)
        callback = await client.get(
            "/api/auth/feishu/callback", params={"code": "c1", "state": state},
        )
        assert callback.status_code == 302
        assert callback.headers["location"] == "/admin/"
        me = await client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["tenant_key"] == "org-a"
        assert me.json()["user_id"] == "ua"

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
        def wrong_exchange(self, code):
            return {"open_id": "ou-a", "tenant_key": "org-b", "name": "A总监"}

        monkeypatch.setattr(FeishuAdminClient, "exchange_code", wrong_exchange)
        callback = await other.get(
            "/api/auth/feishu/callback", params={"code": "c2", "state": state},
        )
        assert callback.status_code == 302
        assert callback.headers["location"] == "/admin/?error=oauth_tenant"
        me = await other.get("/api/auth/me")
        assert me.status_code == 401


@pytest.mark.asyncio
async def test_platform_rename_and_disable_tenant(tmp_path, monkeypatch) -> None:
    factory = session_factory(tmp_path / "tenant-lifecycle.db")
    app_settings = settings()
    app = create_app(app_settings, admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)
    monkeypatch.setattr(
        service, "validate_feishu_app",
        lambda _settings, _app_id, _secret: {"tenant_key": "org-real", "name": "真实公司"},
    )

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as platform:
        csrf = await login_platform(platform)
        created = await platform.post(
            "/api/platform/feishu-apps", headers=auth_headers(csrf),
            json={"app_id": "cli_real", "app_secret": "secret-real", "director_name": "真实总监"},
        )
        assert created.status_code == 200, created.text
        director_id = created.json()["director"]["user_id"]
        updated = await platform.patch(
            "/api/platform/tenants/org-real", headers=auth_headers(csrf),
            json={"name": "改名后的公司", "status": "disabled"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "改名后的公司"
        assert updated.json()["status"] == "disabled"
        invalid = await platform.patch(
            "/api/platform/tenants/org-real", headers=auth_headers(csrf),
            json={"status": "unknown"},
        )
        assert invalid.status_code == 400

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as public:
        config = await public.get("/api/auth/config")
        assert config.status_code == 200
        assert config.json()["feishu_tenants"] == []
        login = await public.post(
            "/api/auth/dev-login",
            json={"tenant_key": "org-real", "user_id": director_id},
        )
        assert login.status_code == 403
        assert "停用" in login.json()["detail"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as platform:
        csrf = await login_platform(platform)
        enabled = await platform.patch(
            "/api/platform/tenants/org-real", headers=auth_headers(csrf),
            json={"status": "active"},
        )
        assert enabled.status_code == 200
        assert enabled.json()["status"] == "active"
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as public:
        config = await public.get("/api/auth/config")
        assert [item["tenant_key"] for item in config.json()["feishu_tenants"]] == ["org-real"]


def test_app_id_and_secret_normalization() -> None:
    from feishu_ops.integrations.feishu.apps import normalize_app_id, normalize_app_secret

    assert normalize_app_id("app id cli_aba8e4c73d389cf7") == "cli_aba8e4c73d389cf7"
    assert normalize_app_id("  cli_abc123  ") == "cli_abc123"
    assert normalize_app_secret("  secret value  ") == "secretvalue"
