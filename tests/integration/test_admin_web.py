import base64
from datetime import date
from io import BytesIO

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from feishu_ops.config import Settings
from feishu_ops.main import create_app
from feishu_ops.persistence.models import (
    AnchorModel,
    AnchorPerformanceDailyModel,
    AuditLogModel,
    Base,
    PiTeamModel,
    TeamAnchorModel,
    UserModel,
)


def session_factory(db_path):
    engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def settings() -> Settings:
    return Settings(
        admin_username="admin",
        admin_password="admin-pass",
        admin_session_secret="test-session-secret",
        admin_dev_login=True,
        admin_public_base_url="https://admin.example",
    )


async def login_platform(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/auth/platform-login",
        json={"username": "admin", "password": "admin-pass"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


async def login_user(client: httpx.AsyncClient, tenant_key: str, user_id: str) -> str:
    response = await client.post(
        "/api/auth/dev-login",
        json={"tenant_key": tenant_key, "user_id": user_id},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


def auth_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


@pytest.mark.asyncio
async def test_admin_web_full_flow(tmp_path) -> None:
    factory = session_factory(tmp_path / "admin.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as platform_client:
        csrf = await login_platform(platform_client)
        created = await platform_client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={
                "name": "半糖-X",
                "tenant_key": "tenant-1",
                "director_name": "张三",
            },
        )
        assert created.status_code == 200, created.text
        director_id = created.json()["director"]["user_id"]
        director_bind = await platform_client.post(
            "/api/platform/tenants/tenant-1/director/bind-link",
            headers=auth_headers(csrf),
        )
        assert director_bind.status_code == 200
        assert director_bind.json()["url"].startswith("https://admin.example/api/auth/feishu/authorize?bind_token=")

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director_client:
        csrf = await login_user(director_client, "tenant-1", director_id)

        me = await director_client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["role"] == "director"
        assert me.json()["tenant_name"] == "半糖-X"

        # CSRF is required for mutating requests.
        missing_csrf = await director_client.post(
            "/api/admin/users", json={"name": "李四"},
        )
        assert missing_csrf.status_code == 403

        user_response = await director_client.post(
            "/api/admin/users",
            headers=auth_headers(csrf),
            json={"name": "李四", "feishu_open_id": "ou-lisi"},
        )
        assert user_response.status_code == 200, user_response.text
        operator = user_response.json()
        assert operator["role"] == "operator"
        assert operator["feishu_open_id"] == "ou-lisi"
        assert operator["manager_id"] == director_id

        bind_link = await director_client.post(
            f"/api/admin/users/{operator['user_id']}/bind-link",
            headers=auth_headers(csrf),
        )
        assert bind_link.status_code == 200, bind_link.text
        assert bind_link.json()["url"].startswith("https://admin.example/api/auth/feishu/authorize?bind_token=")

        team_response = await director_client.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={
                "name": "团1",
                "live_room": "星光直播间",
                "shift": "晚班",
                "owner_operator_id": operator["user_id"],
                "aliases": ["258-X", "半糖-X"],
            },
        )
        assert team_response.status_code == 200, team_response.text
        team = team_response.json()
        assert team["owner_operator_id"] == operator["user_id"]
        assert team["live_room"] == "星光直播间"
        assert team["shift"] == "晚班"
        dashboard = await director_client.get("/api/admin/dashboard")
        assert dashboard.status_code == 200, dashboard.text
        board = dashboard.json()
        assert set(board) >= {"month", "performance", "alerts", "missing"}
        assert board["performance"][0]["team_name"] == "团1"
        assert board["missing"]["teams"][0]["team_name"] == "团1"

        sample_photo = "data:image/png;base64," + base64.b64encode(
            b"\x89PNG\r\n\x1a\nfake-anchor-photo"
        ).decode()
        anchor_response = await director_client.post(
            "/api/admin/anchors",
            headers=auth_headers(csrf),
            json={
                "stage_name": "沉星",
                "real_name": "苏星",
                "gender": "female",
                "photo": sample_photo,
                "aliases": ["苏星（沉星）"],
                "first_live_date": "2026-11-02",
            },
        )
        assert anchor_response.status_code == 200, anchor_response.text
        anchor = anchor_response.json()
        assert anchor["gender"] == "female"
        assert anchor["photo_url"]
        assert anchor["first_live_date"] == "2026-11-02"
        update_live = await director_client.patch(
            f"/api/admin/anchors/{anchor['anchor_id']}",
            headers=auth_headers(csrf),
            json={"first_live_date": "2026-11-03"},
        )
        assert update_live.status_code == 200, update_live.text
        assert update_live.json()["first_live_date"] == "2026-11-03"
        future_live = await director_client.patch(
            f"/api/admin/anchors/{anchor['anchor_id']}",
            headers=auth_headers(csrf),
            json={"first_live_date": "2099-01-01"},
        )
        assert future_live.status_code == 400
        photo_response = await director_client.get(anchor["photo_url"])
        assert photo_response.status_code == 200
        assert photo_response.headers["content-type"] == "image/png"
        assert photo_response.content.startswith(b"\x89PNG")

        add_anchor = await director_client.post(
            f"/api/admin/teams/{team['team_id']}/anchor",
            headers=auth_headers(csrf),
            json={
                "anchor_id": anchor["anchor_id"],
                "first_live_date": "2026-11-02",
                "joined_at": "2026-11-02",
            },
        )
        assert add_anchor.status_code == 200, add_anchor.text
        assert add_anchor.json()["anchors"][0]["first_live_date"] == "2026-11-02"
        assert add_anchor.json()["anchors"][0]["photo_url"]

        grant_response = await director_client.post(
            f"/api/admin/users/{operator['user_id']}/permissions",
            headers=auth_headers(csrf),
            json={
                "dataset": "fans",
                "actions": ["read", "analyze"],
                "team_scope_mode": "teams",
                "team_ids": [team["team_id"]],
            },
        )
        assert grant_response.status_code == 200, grant_response.text
        grant_id = grant_response.json()["grant_id"]

        permissions = await director_client.get(
            f"/api/admin/users/{operator['user_id']}/permissions"
        )
        assert permissions.status_code == 200
        data = permissions.json()
        assert data["director"] is False
        assert data["grants"][0]["dataset"] == "fans"
        assert data["defaults"]["anchors"] == ["read", "confirm"]

        with factory() as session:
            from feishu_ops.persistence.repositories import OperatorPermissionRepository

            repo = OperatorPermissionRepository(session)
            assert repo.authorize("tenant-1", "ou-lisi", "artifact", "analyze", team["team_id"])
            assert repo.authorize("tenant-1", "ou-lisi", "screenshots", "write", team["team_id"])

        # Pending anchor mapping: rows with anchor_id NULL can be confirmed by the director.
        with factory() as session:
            session.add(
                AnchorPerformanceDailyModel(
                    tenant_key="tenant-1",
                    team_id=team["team_id"],
                    biz_date=date(2026, 11, 2),
                    anchor_id=None,
                    anchor_raw_name="苏星（沉星）",
                    is_main_account=False,
                    live_hours=7,
                    wave=77091,
                )
            )
            session.commit()

        pending = await director_client.get("/api/admin/anchor-mappings/pending")
        assert pending.status_code == 200, pending.text
        assert pending.json()[0]["anchor_raw_name"] == "苏星（沉星）"

        confirm = await director_client.post(
            "/api/admin/anchor-mappings/confirm",
            headers=auth_headers(csrf),
            json={
                "team_id": team["team_id"],
                "anchor_raw_name": "苏星（沉星）",
                "anchor_id": anchor["anchor_id"],
            },
        )
        assert confirm.status_code == 200, confirm.text
        assert confirm.json()["matched"] == 1

        audit = await director_client.get("/api/admin/audit-logs")
        assert audit.status_code == 200
        actions = [item["action"] for item in audit.json()]
        assert "manage" in actions

    # Operators cannot access the web admin at all.
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as operator_client:
        denied_login = await operator_client.post(
            "/api/auth/dev-login",
            json={"tenant_key": "tenant-1", "user_id": operator["user_id"]},
        )
        assert denied_login.status_code == 403

    with factory() as session:
        team_row = session.get(PiTeamModel, ("tenant-1", team["team_id"]))
        assert team_row is not None
        assert team_row.aliases == ["258-X", "半糖-X"]
        anchor_row = session.get(AnchorModel, ("tenant-1", anchor["anchor_id"]))
        assert anchor_row is not None
        assert "苏星（沉星）" in anchor_row.aliases
        mapping_rows = session.scalars(select(AnchorPerformanceDailyModel)).all()
        assert mapping_rows[0].anchor_id == anchor["anchor_id"]
        links = session.scalars(select(TeamAnchorModel)).all()
        assert len(links) == 1
        users = session.scalars(select(UserModel)).all()
        assert len(users) == 2
        audits = session.scalars(select(AuditLogModel)).all()
        assert audits
        # Unused import guard for grant id reference in state checks.
        assert grant_id


@pytest.mark.asyncio
async def test_admin_web_ui_and_owner_transfer(tmp_path) -> None:
    factory = session_factory(tmp_path / "admin.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/admin/")
        assert page.status_code == 200
        assert "宝宝秀传媒" in page.text
        script = await client.get("/admin/static/admin.js")
        assert script.status_code == 200
        assert "renderLogin" in script.text

        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "公司A", "tenant_key": "tenant-a", "director_name": "总监A"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-a", director_id)
        op1 = (await director.post(
            "/api/admin/users", headers=auth_headers(csrf), json={"name": "运营1"},
        )).json()
        op2 = (await director.post(
            "/api/admin/users", headers=auth_headers(csrf), json={"name": "运营2"},
        )).json()
        team = (await director.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={"name": "团A", "owner_operator_id": op1["user_id"]},
        )).json()

        blocked = await director.patch(
            f"/api/admin/users/{op1['user_id']}",
            headers=auth_headers(csrf),
            json={"status": "disabled"},
        )
        assert blocked.status_code == 400
        assert "转交" in blocked.json()["detail"]

        transferred = await director.patch(
            f"/api/admin/teams/{team['team_id']}",
            headers=auth_headers(csrf),
            json={"owner_operator_id": op2["user_id"]},
        )
        assert transferred.status_code == 200
        assert transferred.json()["owner_operator_id"] == op2["user_id"]

        disabled = await director.patch(
            f"/api/admin/users/{op1['user_id']}",
            headers=auth_headers(csrf),
            json={"status": "disabled"},
        )
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "disabled"

        # Duplicate Feishu binding is rejected.
        first = await director.patch(
            f"/api/admin/users/{op1['user_id']}",
            headers=auth_headers(csrf),
            json={"feishu_open_id": "ou-same"},
        )
        assert first.status_code == 200
        second = await director.patch(
            f"/api/admin/users/{op2['user_id']}",
            headers=auth_headers(csrf),
            json={"feishu_open_id": "ou-same"},
        )
        assert second.status_code == 409


def test_feishu_auto_provision_and_name_binding(tmp_path) -> None:
    from feishu_ops.admin import service

    factory = session_factory(tmp_path / "auto.db")
    with factory() as session:
        user, tenant, created = service.provision_or_login_by_feishu(
            session,
            tenant_key="tenant-auto",
            open_id="ou-director-auto",
            display_name="王总",
            company_name="自动创建公司",
        )
        assert created is True
        assert tenant.name == "自动创建公司"
        assert user.role == "director"
        assert user.feishu_open_id == "ou-director-auto"

        again, _, created_again = service.provision_or_login_by_feishu(
            session,
            tenant_key="tenant-auto",
            open_id="ou-director-auto",
            display_name="王总",
        )
        assert created_again is False
        assert again.user_id == user.user_id

        operator = UserModel(
            tenant_key="tenant-auto",
            user_id="usr-operator-auto",
            name="小李",
            role="operator",
            manager_id=user.user_id,
            status="active",
        )
        session.add(operator)
        session.commit()

        bound, _, bound_created = service.provision_or_login_by_feishu(
            session,
            tenant_key="tenant-auto",
            open_id="ou-operator-auto",
            display_name="小李",
        )
        assert bound_created is True
        assert bound is not None
        assert bound.user_id == operator.user_id
        assert bound.feishu_open_id == "ou-operator-auto"

        unknown, _, unknown_created = service.provision_or_login_by_feishu(
            session,
            tenant_key="tenant-auto",
            open_id="ou-unknown",
            display_name="陌生人",
        )
        assert unknown is None
        assert unknown_created is False


@pytest.mark.asyncio
async def test_delete_user(tmp_path) -> None:
    factory = session_factory(tmp_path / "delete-user.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "公司B", "tenant_key": "tenant-b", "director_name": "总监B"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-b", director_id)
        operator = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "运营A"},
            )
        ).json()
        team = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "团B", "owner_operator_id": operator["user_id"]},
            )
        ).json()
        blocked = await director.delete(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
        )
        assert blocked.status_code == 400
        assert "负责人" in blocked.json()["detail"]

        other = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "运营B"},
            )
        ).json()
        transferred = await director.patch(
            f"/api/admin/teams/{team['team_id']}",
            headers=auth_headers(csrf),
            json={"owner_operator_id": other["user_id"]},
        )
        assert transferred.status_code == 200
        deleted_operator = await director.delete(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
        )
        assert deleted_operator.status_code == 200
        assert deleted_operator.json()["deleted"] is True
        remaining = await director.get("/api/admin/users")
        assert operator["user_id"] not in [u["user_id"] for u in remaining.json()]

        # Cannot delete self (director cannot be deleted via this endpoint either).
        self_delete = await director.delete(
            f"/api/admin/users/{director_id}",
            headers=auth_headers(csrf),
        )
        assert self_delete.status_code == 400


@pytest.mark.asyncio
async def test_director_can_change_user_role(tmp_path) -> None:
    factory = session_factory(tmp_path / "role-change.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "公司C", "tenant_key": "tenant-c", "director_name": "总监C"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-c", director_id)
        operator = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "运营C"},
            )
        ).json()
        promoted = await director.patch(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
            json={"role": "director"},
        )
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["role"] == "director"
        assert promoted.json()["manager_id"] is None

        # Director can create another director directly.
        second = await director.post(
            "/api/admin/users",
            headers=auth_headers(csrf),
            json={"name": "总监D", "role": "director"},
        )
        assert second.status_code == 200, second.text
        assert second.json()["role"] == "director"
        assert second.json()["manager_id"] is None

        demoted = await director.patch(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
            json={"role": "operator", "manager_id": director_id},
        )
        assert demoted.status_code == 200, demoted.text
        assert demoted.json()["role"] == "operator"
        assert demoted.json()["manager_id"] == director_id

        # A team owner cannot be promoted to director until the team is transferred.
        owner = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "运营E"},
            )
        ).json()
        await director.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={"name": "团C", "owner_operator_id": owner["user_id"]},
        )
        blocked = await director.patch(
            f"/api/admin/users/{owner['user_id']}",
            headers=auth_headers(csrf),
            json={"role": "director"},
        )
        assert blocked.status_code == 400
        assert "负责人" in blocked.json()["detail"]


@pytest.mark.asyncio
async def test_sensitive_permissions_switches(tmp_path) -> None:
    from feishu_ops.admin import service as admin_service

    factory = session_factory(tmp_path / "sensitive.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "公司D", "tenant_key": "tenant-d", "director_name": "总监D"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-d", director_id)
        operator = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "运营D"},
            )
        ).json()
        team = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "团D", "owner_operator_id": operator["user_id"]},
            )
        ).json()
        initial = await director.get(
            f"/api/admin/users/{operator['user_id']}/sensitive-permissions"
        )
        assert initial.status_code == 200, initial.text
        assert initial.json()["permissions"] == {
            "performance": False, "fans": False, "anchor_support": False,
        }
        updated = await director.put(
            f"/api/admin/users/{operator['user_id']}/sensitive-permissions",
            headers=auth_headers(csrf),
            json={"performance": True, "fans": False, "anchor_support": True},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["permissions"] == {
            "performance": True, "fans": False, "anchor_support": True,
        }
        overview = await director.get("/api/admin/sensitive-permissions")
        assert overview.status_code == 200
        row = next(item for item in overview.json()["operators"] if item["user_id"] == operator["user_id"])
        assert row["permissions"] == {
            "performance": True, "fans": False, "anchor_support": True,
        }
        assert row["managed_teams"][0]["team_id"] == team["team_id"]

    with factory() as session:
        user = session.get(UserModel, ("tenant-d", operator["user_id"]))
        assert user is not None
        assert admin_service.can(session, user, "performance", "read", team["team_id"])
        assert admin_service.can(session, user, "anchor_support", "read", team["team_id"])
        assert not admin_service.can(session, user, "fans", "read", team["team_id"])
        # Basic permissions remain available without the sensitive switch.
        assert admin_service.can(session, user, "sessions", "read", team["team_id"])
        assert admin_service.can(session, user, "anchors", "read", team["team_id"])


@pytest.mark.asyncio
async def test_supervisor_role_scope(tmp_path) -> None:
    factory = session_factory(tmp_path / "supervisor.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "公司S", "tenant_key": "tenant-s", "director_name": "总监S"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-s", director_id)
        supervisor = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "主管S", "role": "supervisor"},
            )
        ).json()
        assert supervisor["role"] == "supervisor"
        assert supervisor["manager_id"] == director_id

        other = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "其他运营"},
            )
        ).json()
        own_team = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "主管自己的团", "owner_operator_id": supervisor["user_id"]},
            )
        ).json()
        other_team = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "其他团", "owner_operator_id": other["user_id"]},
            )
        ).json()
        director_team = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "主管自己名下团", "owner_operator_id": supervisor["user_id"]},
            )
        ).json()

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as supervisor_client:
        csrf = await login_user(supervisor_client, "tenant-s", supervisor["user_id"])
        operator_response = await supervisor_client.post(
            "/api/admin/users",
            headers=auth_headers(csrf),
            json={"name": "主管的运营"},
        )
        assert operator_response.status_code == 200, operator_response.text
        operator = operator_response.json()
        assert operator["role"] == "operator"
        assert operator["manager_id"] == supervisor["user_id"]

        # Supervisor cannot create another supervisor or director.
        denied_role = await supervisor_client.post(
            "/api/admin/users",
            headers=auth_headers(csrf),
            json={"name": "越权主管", "role": "supervisor"},
        )
        assert denied_role.status_code == 403

        users = await supervisor_client.get("/api/admin/users")
        assert users.status_code == 200, users.text
        user_ids = {item["user_id"] for item in users.json()}
        assert user_ids == {supervisor["user_id"], operator["user_id"]}

        # Put the managed operator in charge of the second team.
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as director2:
            csrf2 = await login_user(director2, "tenant-s", director_id)
            managed_team = await director2.patch(
                f"/api/admin/teams/{own_team['team_id']}",
                headers=auth_headers(csrf2),
                json={"owner_operator_id": operator["user_id"]},
            )
            assert managed_team.status_code == 200, managed_team.text

        teams = await supervisor_client.get("/api/admin/teams")
        assert teams.status_code == 200, teams.text
        visible = {item["team_id"] for item in teams.json()}
        assert visible == {own_team["team_id"], director_team["team_id"]}
        assert other_team["team_id"] not in visible

        # Supervisor can create anchors and edit teams in scope.
        anchor_response = await supervisor_client.post(
            "/api/admin/anchors",
            headers=auth_headers(csrf),
            json={"stage_name": "主管新建主播", "gender": "male"},
        )
        assert anchor_response.status_code == 200, anchor_response.text
        anchor = anchor_response.json()
        edited_team = await supervisor_client.patch(
            f"/api/admin/teams/{director_team['team_id']}",
            headers=auth_headers(csrf),
            json={"shift": "白班", "live_room": "主管直播间"},
        )
        assert edited_team.status_code == 200, edited_team.text
        assert edited_team.json()["shift"] == "白班"

        # Out-of-scope team and director-only features are denied.
        denied_team = await supervisor_client.patch(
            f"/api/admin/teams/{other_team['team_id']}",
            headers=auth_headers(csrf),
            json={"live_room": "越权"},
        )
        assert denied_team.status_code == 403
        denied_audit = await supervisor_client.get("/api/admin/audit-logs")
        assert denied_audit.status_code == 403

        # Supervisor can create a team under themselves or a managed operator.
        created_team = await supervisor_client.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={"name": "主管新建团", "owner_operator_id": operator["user_id"]},
        )
        assert created_team.status_code == 200, created_team.text
        assert created_team.json()["owner_operator_id"] == operator["user_id"]
        denied_team_create = await supervisor_client.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={"name": "越权团", "owner_operator_id": other["user_id"]},
        )
        assert denied_team_create.status_code == 403

        # Supervisor manages managed operators only, never themselves or others.
        edited_operator = await supervisor_client.patch(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
            json={"name": "主管修改的运营"},
        )
        assert edited_operator.status_code == 200, edited_operator.text
        assert edited_operator.json()["name"] == "主管修改的运营"
        denied_edit_self = await supervisor_client.patch(
            f"/api/admin/users/{supervisor['user_id']}",
            headers=auth_headers(csrf),
            json={"name": "改自己"},
        )
        assert denied_edit_self.status_code == 403
        denied_edit_other = await supervisor_client.patch(
            f"/api/admin/users/{other['user_id']}",
            headers=auth_headers(csrf),
            json={"name": "越权修改"},
        )
        assert denied_edit_other.status_code == 403
        denied_role = await supervisor_client.patch(
            f"/api/admin/users/{operator['user_id']}",
            headers=auth_headers(csrf),
            json={"role": "supervisor"},
        )
        assert denied_role.status_code == 403

        # Supervisor can manage sensitive permissions of managed operators.
        operators_overview = await supervisor_client.get("/api/admin/sensitive-permissions")
        assert operators_overview.status_code == 200, operators_overview.text
        overview_ids = {item["user_id"] for item in operators_overview.json()["operators"]}
        assert overview_ids == {operator["user_id"]}
        permission_update = await supervisor_client.put(
            f"/api/admin/users/{operator['user_id']}/sensitive-permissions",
            headers=auth_headers(csrf),
            json={"performance": True, "fans": False, "anchor_support": True},
        )
        assert permission_update.status_code == 200, permission_update.text
        assert permission_update.json()["permissions"] == {
            "performance": True, "fans": False, "anchor_support": True,
        }
        own_permission_update = await supervisor_client.put(
            f"/api/admin/users/{supervisor['user_id']}/sensitive-permissions",
            headers=auth_headers(csrf),
            json={"performance": True, "fans": True, "anchor_support": True},
        )
        assert own_permission_update.status_code == 403
        foreign_permission_update = await supervisor_client.put(
            f"/api/admin/users/{other['user_id']}/sensitive-permissions",
            headers=auth_headers(csrf),
            json={"performance": True, "fans": True, "anchor_support": True},
        )
        assert foreign_permission_update.status_code == 403

    with factory() as session:
        saved = session.get(AnchorModel, ("tenant-s", anchor["anchor_id"]))
        assert saved is not None


@pytest.mark.asyncio
async def test_anchor_excel_import(tmp_path) -> None:
    factory = session_factory(tmp_path / "anchor-import.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "导入公司", "tenant_key": "tenant-import", "director_name": "导入总监"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-import", director_id)
        team1 = (
            await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "导入团1", "owner_operator_id": director_id},
            )
        )
        # Team owner must be an operator, so create one first for team creation.
        if team1.status_code != 200:
            operator = (
                await director.post(
                    "/api/admin/users",
                    headers=auth_headers(csrf),
                    json={"name": "导入运营"},
                )
            ).json()
            team1 = await director.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "导入团1", "owner_operator_id": operator["user_id"]},
            )
        assert team1.status_code == 200, team1.text
        team2 = await director.post(
            "/api/admin/teams",
            headers=auth_headers(csrf),
            json={"name": "导入团2", "owner_operator_id": operator["user_id"]},
        )
        assert team2.status_code == 200, team2.text

        # Existing anchor should be updated by art name.
        existing = (
            await director.post(
                "/api/admin/anchors",
                headers=auth_headers(csrf),
                json={"stage_name": "已有主播", "real_name": "旧名", "gender": "male", "status": "trial"},
            )
        ).json()

        template = await director.get("/api/admin/anchors/import-template")
        assert template.status_code == 200
        assert "spreadsheetml" in template.headers["content-type"]
        assert "attachment" in template.headers["content-disposition"]
        template_book = load_workbook(BytesIO(template.content))
        template_headers = [cell for cell in next(template_book.worksheets[0].iter_rows(values_only=True))]
        assert template_headers[:6] == ["艺名", "真实姓名", "性别", "状态", "所属团", "首播日期"]
        assert "照片URL" not in template_headers
        validations = template_book.worksheets[0].data_validations.dataValidation
        formulas = {item.formula1 for item in validations}
        assert '"男,女"' in formulas
        assert '"试播,在播,停播,解约"' in formulas
        template_book.close()

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "主播导入"
        sheet.append(["艺名", "真实姓名", "性别", "状态", "所属团", "首播日期", "照片URL"])
        sheet.append(["导入主播A", "张三", "男", "在播", "导入团1", "2026-12-01", ""])
        sheet.append(["导入主播B", "李四", "女", "试播", "导入团1、导入团2", "2026/12/02", ""])
        sheet.append(["已有主播", "新名", "男", "停播", "导入团2", "", ""])
        sheet.append(["缺少性别", "王五", "", "试播", "导入团1", "", ""])
        sheet.append(["未知团主播", "赵六", "男", "试播", "不存在团", "", ""])
        buffer = BytesIO()
        workbook.save(buffer)
        response = await director.post(
            "/api/admin/anchors/import",
            headers=auth_headers(csrf),
            json={
                "filename": "anchors.xlsx",
                "content_base64": base64.b64encode(buffer.getvalue()).decode(),
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["created"] == 2
        assert result["updated"] == 1
        assert result["failed"] == 2
        assert {item["row"] for item in result["errors"]} == {5, 6}

        anchors = await director.get("/api/admin/anchors")
        assert anchors.status_code == 200
        by_name = {item["stage_name"]: item for item in anchors.json()}
        assert by_name["导入主播A"]["gender"] == "male"
        assert by_name["导入主播A"]["status"] == "active"
        assert by_name["导入主播A"]["first_live_date"] == "2026-12-01"
        assert by_name["导入主播B"]["first_live_date"] == "2026-12-02"
        assert by_name["导入主播A"]["teams"][0]["first_live_date"] == "2026-12-01"
        assert by_name["导入主播B"]["teams"][0]["name"] in {"导入团1", "导入团2"}
        assert {team["first_live_date"] for team in by_name["导入主播B"]["teams"]} == {"2026-12-02"}
        assert by_name["已有主播"]["real_name"] == "新名"
        assert by_name["已有主播"]["status"] == "suspended"

    with factory() as session:
        anchor = session.get(AnchorModel, ("tenant-import", existing["anchor_id"]))
        assert anchor is not None and anchor.real_name == "新名"


@pytest.mark.asyncio
async def test_anchor_batch_import_excel_and_images(tmp_path) -> None:
    factory = session_factory(tmp_path / "anchor-batch.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "批量导入公司", "tenant_key": "tenant-batch", "director_name": "批量总监"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-batch", director_id)
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["艺名", "真实姓名", "性别", "状态", "所属团", "照片URL"])
        sheet.append(["Excel主播", "真名", "男", "在播", "", ""])
        buffer = BytesIO()
        workbook.save(buffer)
        photo_data_url = "data:image/png;base64," + base64.b64encode(
            b"\x89PNG\r\n\x1a\nfake-photo"
        ).decode()
        response = await director.post(
            "/api/admin/anchors/import-batch",
            headers=auth_headers(csrf),
            json={
                "files": [
                    {"filename": "anchors.xlsx", "content_base64": base64.b64encode(buffer.getvalue()).decode()},
                    {"filename": "Excel主播.png", "data_url": photo_data_url},
                    {"filename": "图片建档.jpg", "data_url": photo_data_url},
                ],
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["created"] == 2
        assert result["updated"] == 0
        assert result["photos"] == 2
        assert result["failed"] == 0

        anchors = await director.get("/api/admin/anchors")
        assert anchors.status_code == 200
        by_name = {item["stage_name"]: item for item in anchors.json()}
        assert by_name["Excel主播"]["real_name"] == "真名"
        assert by_name["Excel主播"]["photo_url"]
        assert by_name["Excel主播"]["gender"] == "male"
        assert by_name["图片建档"]["photo_url"]
        assert by_name["图片建档"]["gender"] == "unknown"

        # Image-only upload: existing anchor gets a new photo, a new image name creates an anchor.
        image_only = await director.post(
            "/api/admin/anchors/import-batch",
            headers=auth_headers(csrf),
            json={
                "files": [
                    {"filename": "Excel主播.png", "data_url": photo_data_url},
                    {"filename": "仅图片主播.webp", "data_url": photo_data_url},
                ],
            },
        )
        assert image_only.status_code == 200, image_only.text
        image_result = image_only.json()
        assert image_result["created"] == 1
        assert image_result["photos"] == 2
        assert image_result["failed"] == 0

        anchors = await director.get("/api/admin/anchors")
        names = {item["stage_name"] for item in anchors.json()}
        assert {"Excel主播", "图片建档", "仅图片主播"} <= names


@pytest.mark.asyncio
async def test_notification_settings_configured_by_director_only(tmp_path) -> None:
    from feishu_ops.application.notification_settings import resolve_management_chat_id

    factory = session_factory(tmp_path / "notify.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "通知公司", "tenant_key": "tenant-n", "director_name": "通知总监"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-n", director_id)
        supervisor = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "通知主管", "role": "supervisor"},
            )
        ).json()
        initial = await director.get("/api/admin/notification-settings")
        assert initial.status_code == 200, initial.text
        assert initial.json()["chat_id"] is None
        assert initial.json()["source"] == "none"
        assert initial.json()["celebration_threshold"] == 300000

        invalid = await director.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "bad-id"},
        )
        assert invalid.status_code == 400

        saved = await director.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "oc_notify_group", "chat_name": "运营大群"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["chat_id"] == "oc_notify_group"
        assert saved.json()["chat_name"] == "运营大群"
        assert saved.json()["source"] == "database"
        assert saved.json()["celebration_threshold"] == 300000

        fetched = await director.get("/api/admin/notification-settings")
        assert fetched.status_code == 200
        assert fetched.json()["chat_id"] == "oc_notify_group"

        threshold_saved = await director.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "oc_notify_group", "chat_name": "运营大群", "celebration_threshold": 500000},
        )
        assert threshold_saved.status_code == 200, threshold_saved.text
        assert threshold_saved.json()["celebration_threshold"] == 500000
        threshold_kept = await director.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "oc_notify_group", "chat_name": "运营大群"},
        )
        assert threshold_kept.status_code == 200
        assert threshold_kept.json()["celebration_threshold"] == 500000
        negative = await director.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "oc_notify_group", "celebration_threshold": -1},
        )
        assert negative.status_code == 422

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as supervisor_client:
        csrf = await login_user(supervisor_client, "tenant-n", supervisor["user_id"])
        denied_get = await supervisor_client.get("/api/admin/notification-settings")
        assert denied_get.status_code == 403
        denied_put = await supervisor_client.put(
            "/api/admin/notification-settings",
            headers=auth_headers(csrf),
            json={"chat_id": "oc_other"},
        )
        assert denied_put.status_code == 403

    with factory() as session:
        assert resolve_management_chat_id(session, "tenant-n") == "oc_notify_group"
        # No global env fallback: a company without its own setting has no chat.
        assert resolve_management_chat_id(session, "tenant-other") is None


@pytest.mark.asyncio
async def test_team_anchor_status_and_transfer_scope(tmp_path) -> None:
    from datetime import date

    factory = session_factory(tmp_path / "transfer.db")
    app = create_app(settings(), admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "转移公司", "tenant_key": "tenant-t", "director_name": "转移总监"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-t", director_id)
        supervisor = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "转移主管", "role": "supervisor"},
            )
        ).json()
        other_operator = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "其他运营"},
            )
        ).json()

    team_b_id = ""
    team_c_id = ""
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as supervisor_client:
        csrf = await login_user(supervisor_client, "tenant-t", supervisor["user_id"])
        managed_operator = (
            await supervisor_client.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "主管运营"},
            )
        ).json()
        anchor = (
            await supervisor_client.post(
                "/api/admin/anchors",
                headers=auth_headers(csrf),
                json={"stage_name": "转移主播", "gender": "male"},
            )
        ).json()
        team_a = (
            await supervisor_client.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "A团", "owner_operator_id": supervisor["user_id"]},
            )
        ).json()
        team_b = (
            await supervisor_client.post(
                "/api/admin/teams",
                headers=auth_headers(csrf),
                json={"name": "B团", "owner_operator_id": managed_operator["user_id"]},
            )
        ).json()
        team_b_id = team_b["team_id"]
        add = await supervisor_client.post(
            f"/api/admin/teams/{team_a['team_id']}/anchor",
            headers=auth_headers(csrf),
            json={"anchor_id": anchor["anchor_id"], "first_live_date": "2026-12-01"},
        )
        assert add.status_code == 200, add.text
        assert add.json()["anchors"][0]["team_status"] == "active"

        # Supervisor cannot transfer to a team outside their scope.
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as director2:
            csrf2 = await login_user(director2, "tenant-t", director_id)
            team_c = (
                await director2.post(
                    "/api/admin/teams",
                    headers=auth_headers(csrf2),
                    json={"name": "C团", "owner_operator_id": other_operator["user_id"]},
                )
            ).json()
            team_c_id = team_c["team_id"]
        denied_transfer = await supervisor_client.post(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor['anchor_id']}/transfer",
            headers=auth_headers(csrf),
            json={"to_team_id": team_c_id},
        )
        assert denied_transfer.status_code == 403

        # Supervisor transfers to a team owned by a managed operator.
        transfer = await supervisor_client.post(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor['anchor_id']}/transfer",
            headers=auth_headers(csrf),
            json={"to_team_id": team_b_id},
        )
        assert transfer.status_code == 200, transfer.text
        source_anchor = transfer.json()["anchors"][0]
        assert source_anchor["team_status"] == "transferred"
        assert source_anchor["transfer_team_name"] == "B团"
        assert source_anchor["left_at"] == date.today().isoformat()
        assert source_anchor["is_active"] is False
        target_detail = await supervisor_client.get(f"/api/admin/teams/{team_b_id}")
        assert target_detail.status_code == 200
        target_anchor = target_detail.json()["anchors"][0]
        assert target_anchor["anchor_id"] == anchor["anchor_id"]
        assert target_anchor["team_status"] == "active"
        assert target_anchor["is_active"] is True
        assert target_anchor["first_live_date"] is None
        listed = await supervisor_client.get("/api/admin/anchors")
        assert listed.status_code == 200
        listed_anchor = next(
            item for item in listed.json() if item["anchor_id"] == anchor["anchor_id"]
        )
        assert [team["name"] for team in listed_anchor["teams"]] == ["B团"]

        # A transferred link cannot be transferred again.
        second = await supervisor_client.post(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor['anchor_id']}/transfer",
            headers=auth_headers(csrf),
            json={"to_team_id": team_b_id},
        )
        assert second.status_code == 400

        # Status editing: suspended / terminated / active.
        anchor2 = (
            await supervisor_client.post(
                "/api/admin/anchors",
                headers=auth_headers(csrf),
                json={"stage_name": "状态主播", "gender": "female"},
            )
        ).json()
        await supervisor_client.post(
            f"/api/admin/teams/{team_a['team_id']}/anchor",
            headers=auth_headers(csrf),
            json={"anchor_id": anchor2["anchor_id"]},
        )
        suspended = await supervisor_client.patch(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor2['anchor_id']}",
            headers=auth_headers(csrf),
            json={"status": "suspended"},
        )
        assert suspended.status_code == 200, suspended.text
        rows = {item["anchor_id"]: item for item in suspended.json()["anchors"]}
        assert rows[anchor2["anchor_id"]]["team_status"] == "suspended"
        assert rows[anchor2["anchor_id"]]["is_active"] is False
        assert rows[anchor2["anchor_id"]]["left_at"] == date.today().isoformat()
        terminated = await supervisor_client.patch(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor2['anchor_id']}",
            headers=auth_headers(csrf),
            json={"status": "terminated"},
        )
        assert terminated.status_code == 200
        listed_after_terminate = await supervisor_client.get("/api/admin/anchors")
        listed_anchor2 = next(
            item for item in listed_after_terminate.json()
            if item["anchor_id"] == anchor2["anchor_id"]
        )
        assert [team["name"] for team in listed_anchor2["teams"]] == ["A团"]
        back_active = await supervisor_client.patch(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor2['anchor_id']}",
            headers=auth_headers(csrf),
            json={"status": "active"},
        )
        assert back_active.status_code == 200
        rows = {item["anchor_id"]: item for item in back_active.json()["anchors"]}
        assert rows[anchor2["anchor_id"]]["team_status"] == "active"
        assert rows[anchor2["anchor_id"]]["is_active"] is True
        assert rows[anchor2["anchor_id"]]["left_at"] is None
        invalid_status = await supervisor_client.patch(
            f"/api/admin/teams/{team_a['team_id']}/anchor/{anchor2['anchor_id']}",
            headers=auth_headers(csrf),
            json={"status": "transferred"},
        )
        assert invalid_status.status_code == 400

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-t", director_id)
        # Director can transfer an in-team anchor from B to C.
        moved = await director.post(
            f"/api/admin/teams/{team_b_id}/anchor/{anchor['anchor_id']}/transfer",
            headers=auth_headers(csrf),
            json={"to_team_id": team_c_id},
        )
        assert moved.status_code == 200, moved.text
        source = moved.json()["anchors"][0]
        assert source["team_status"] == "transferred"
        assert source["transfer_team_name"] == "C团"
        target = await director.get(f"/api/admin/teams/{team_c_id}")
        assert target.status_code == 200
        assert target.json()["anchors"][0]["team_status"] == "active"


@pytest.mark.asyncio
async def test_operator_cookie_cannot_access_admin(tmp_path) -> None:
    from feishu_ops.admin.security import (
        COOKIE_NAME,
        create_session_token,
        new_csrf_token,
        session_secret,
    )

    factory = session_factory(tmp_path / "operator-cookie.db")
    app_settings = settings()
    app = create_app(app_settings, admin_session_factory=factory)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await login_platform(client)
        created = await client.post(
            "/api/platform/tenants",
            headers=auth_headers(csrf),
            json={"name": "登录控制公司", "tenant_key": "tenant-login", "director_name": "登录总监"},
        )
        assert created.status_code == 200
        director_id = created.json()["director"]["user_id"]

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as director:
        csrf = await login_user(director, "tenant-login", director_id)
        operator = (
            await director.post(
                "/api/admin/users",
                headers=auth_headers(csrf),
                json={"name": "不能登录的运营"},
            )
        ).json()

    token, _ = create_session_token(
        kind="user",
        tenant_key="tenant-login",
        user_id=operator["user_id"],
        role="operator",
        csrf=new_csrf_token(),
        secret=session_secret(app_settings),
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", cookies={COOKIE_NAME: token},
    ) as operator_client:
        me = await operator_client.get("/api/auth/me")
        assert me.status_code == 403
        assert "运营总监和运营主管" in me.json()["detail"]
        teams = await operator_client.get("/api/admin/teams")
        assert teams.status_code == 403
        notify = await operator_client.get("/api/admin/notification-settings")
        assert notify.status_code == 403
        dev = await operator_client.post(
            "/api/auth/dev-login",
            json={"tenant_key": "tenant-login", "user_id": operator["user_id"]},
        )
        assert dev.status_code == 403
