from __future__ import annotations

import time
from collections.abc import Callable, Generator
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from feishu_ops.admin import service
from feishu_ops.admin.feishu import FeishuAdminClient
from feishu_ops.admin.schemas import (
    AnchorBatchImportRequest,
    AnchorCreateRequest,
    AnchorImportRequest,
    AnchorMappingConfirmRequest,
    AnchorMappingNewRequest,
    AnchorUpdateRequest,
    DevLoginRequest,
    DirectorCreateRequest,
    FeishuAppRegisterRequest,
    FeishuAppUpdateRequest,
    GrantCreateRequest,
    GrantUpdateRequest,
    NotificationSettingsRequest,
    PlatformLoginRequest,
    SensitivePermissionsRequest,
    TeamAnchorCreateRequest,
    TeamAnchorTransferRequest,
    TeamAnchorUpdateRequest,
    TeamCreateRequest,
    TeamUpdateRequest,
    TenantCreateRequest,
    TenantUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from feishu_ops.admin.security import (
    COOKIE_NAME,
    Principal,
    create_session_token,
    new_csrf_token,
    principal_from_request,
    require_csrf,
    session_secret,
    sign_payload,
    verify_payload,
)
from feishu_ops.config import Settings
from feishu_ops.integrations.feishu.apps import (
    FeishuAppError,
    list_login_tenants,
    resolve_tenant_app,
)
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.persistence.models import TenantModel, UserModel


def create_admin_router(
    settings: Settings,
    session_factory: Callable[[], Session] | None = None,
) -> APIRouter:
    if session_factory is None:
        engine = create_database_engine(settings.database_url)
        session_factory = create_session_factory(engine)
    make_session = session_factory
    secret = session_secret(settings)

    def db_session() -> Generator[Session, None, None]:
        with make_session() as session:
            yield session

    def tenant_feishu_client(session: Session, tenant_key: str) -> FeishuAdminClient:
        try:
            credentials = resolve_tenant_app(session, tenant_key, settings)
        except FeishuAppError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FeishuAdminClient(
            settings, app_id=credentials.app_id, app_secret=credentials.app_secret,
        )

    def current_principal(request: Request) -> Principal:
        return principal_from_request(request, secret)

    def current_user(
        session: Session = Depends(db_session),
        principal: Principal = Depends(current_principal),
    ) -> UserModel:
        if principal.kind != "user" or not principal.tenant_key or not principal.user_id:
            raise HTTPException(status_code=403, detail="仅公司账号可访问")
        user = session.get(UserModel, (principal.tenant_key, principal.user_id))
        if user is None or user.status != "active":
            raise HTTPException(status_code=401, detail="账号已失效")
        if user.role not in service.ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="后台仅对运营总监和运营主管开放")
        tenant = session.get(TenantModel, user.tenant_key)
        if tenant is not None and tenant.status != "active":
            raise HTTPException(status_code=403, detail="该公司已停用")
        return user

    def platform_principal(principal: Principal = Depends(current_principal)) -> Principal:
        if principal.kind != "platform_admin":
            raise HTTPException(status_code=403, detail="仅平台管理员可访问")
        return principal

    def csrf_guard(request: Request) -> None:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            principal = principal_from_request(request, secret)
            require_csrf(request, principal)

    def require_director(user: UserModel) -> None:
        if user.role != "director":
            raise HTTPException(status_code=403, detail="仅总监可执行该操作")

    def require_admin_role(user: UserModel) -> None:
        if user.role not in service.ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="后台仅对运营总监和运营主管开放")

    def require_team_access(session: Session, user: UserModel, team_id: str) -> None:
        if user.role == "director":
            return
        if team_id not in service.accessible_team_ids(session, user):
            raise HTTPException(status_code=403, detail="无权访问该团队")

    def set_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=8 * 3600,
            httponly=True,
            secure=settings.admin_cookie_secure,
            samesite="lax",
            path="/",
        )

    def make_user_token(user: UserModel) -> tuple[str, Principal]:
        return create_session_token(
            kind="user",
            tenant_key=user.tenant_key,
            user_id=user.user_id,
            role=user.role,
            csrf=new_csrf_token(),
            secret=secret,
        )

    def user_payload(user: UserModel) -> dict[str, Any]:
        return {
            "authenticated": True,
            "kind": "user",
            "tenant_key": user.tenant_key,
            "user_id": user.user_id,
            "name": user.name,
            "role": user.role,
            "csrf_token": None,
        }

    auth_router = APIRouter(prefix="/api/auth")
    admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(csrf_guard)])
    platform_router = APIRouter(prefix="/api/platform", dependencies=[Depends(csrf_guard)])

    # ---------------------------------------------------------------- auth
    @auth_router.get("/config")
    def auth_config(session: Session = Depends(db_session)) -> dict[str, Any]:
        tenants = list_login_tenants(session, settings)
        return {
            "platform_login": bool(
                settings.admin_username
                and (settings.admin_password or settings.admin_password_hash)
            ),
            "dev_login": bool(settings.admin_dev_login),
            "feishu_oauth": bool(tenants),
            "feishu_tenants": tenants,
            "auto_provision": bool(settings.admin_auto_provision),
        }

    @auth_router.post("/platform-login")
    def platform_login(payload: PlatformLoginRequest, response: Response) -> dict[str, Any]:
        if not service.verify_platform_password(
            username=payload.username,
            password=payload.password,
            admin_username=settings.admin_username,
            admin_password=settings.admin_password,
            admin_password_hash=settings.admin_password_hash,
        ):
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        token, principal = create_session_token(
            kind="platform_admin",
            tenant_key=None,
            user_id=None,
            role="platform_admin",
            csrf=new_csrf_token(),
            secret=secret,
        )
        set_cookie(response, token)
        return {
            "authenticated": True,
            "kind": "platform_admin",
            "username": settings.admin_username,
            "csrf_token": principal.csrf,
        }

    @auth_router.post("/logout")
    def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    @auth_router.get("/me")
    def me(
        request: Request,
        session: Session = Depends(db_session),
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        if principal.kind == "platform_admin":
            return {
                "authenticated": True,
                "kind": "platform_admin",
                "username": settings.admin_username,
                "csrf_token": principal.csrf,
            }
        if not principal.tenant_key or not principal.user_id:
            raise HTTPException(status_code=401, detail="登录信息无效")
        user = session.get(UserModel, (principal.tenant_key, principal.user_id))
        if user is None or user.status != "active":
            raise HTTPException(status_code=401, detail="账号已失效")
        if user.role not in service.ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="后台仅对运营总监和运营主管开放")
        tenant = session.get(TenantModel, user.tenant_key)
        if tenant is not None and tenant.status != "active":
            raise HTTPException(status_code=403, detail="该公司已停用")
        data = user_payload(user)
        data["csrf_token"] = principal.csrf
        data["tenant_name"] = tenant.name if tenant else user.tenant_key
        data["tenant_status"] = tenant.status if tenant else None
        return data

    @auth_router.get("/feishu/authorize")
    def feishu_authorize(
        request: Request,
        bind_token: str | None = None,
        tenant: str | None = None,
        session: Session = Depends(db_session),
    ) -> RedirectResponse:
        state_payload: dict[str, Any] = {
            "k": "oauth",
            "exp": int(time.time()) + 10 * 60,
        }
        bound_tenant: str | None = None
        if bind_token:
            bound = verify_payload(bind_token, secret)
            if bound is None or bound.get("k") != "bind":
                raise HTTPException(status_code=400, detail="绑定链接无效或已过期")
            bound_tenant = str(bound.get("t") or "") or None
            state_payload["b"] = bind_token
        tenant_key = (tenant or "").strip() or bound_tenant
        if not tenant_key:
            available = list_login_tenants(session, settings)
            if len(available) == 1:
                tenant_key = available[0]["tenant_key"]
            else:
                raise HTTPException(status_code=400, detail="请先选择公司")
        if bound_tenant and tenant_key != bound_tenant:
            raise HTTPException(status_code=400, detail="绑定链接与所选公司不一致")
        try:
            credentials = resolve_tenant_app(session, tenant_key, settings)
        except FeishuAppError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not (credentials.app_id and credentials.app_secret):
            raise HTTPException(status_code=503, detail="飞书应用未配置")
        state_payload["t"] = tenant_key
        state = sign_payload(state_payload, secret)
        redirect_uri = settings.admin_oauth_redirect_uri or (
            (settings.admin_public_base_url or str(request.base_url)).rstrip("/")
            + "/api/auth/feishu/callback"
        )
        client = FeishuAdminClient(
            settings, app_id=credentials.app_id, app_secret=credentials.app_secret,
        )
        return RedirectResponse(client.authorize_url(redirect_uri, state), status_code=302)

    @auth_router.get("/feishu/callback", name="feishu_callback")
    def feishu_callback(
        code: str | None = None,
        state: str | None = None,
        session: Session = Depends(db_session),
    ) -> RedirectResponse:
        if not code or not state:
            return RedirectResponse("/admin/?error=oauth", status_code=302)
        state_payload = verify_payload(state, secret)
        if state_payload is None or state_payload.get("k") != "oauth":
            return RedirectResponse("/admin/?error=oauth_state", status_code=302)
        state_tenant = state_payload.get("t")
        if not isinstance(state_tenant, str) or not state_tenant:
            return RedirectResponse("/admin/?error=oauth_state", status_code=302)
        try:
            credentials = resolve_tenant_app(session, state_tenant, settings)
        except FeishuAppError:
            return RedirectResponse("/admin/?error=oauth_app", status_code=302)
        client = FeishuAdminClient(
            settings, app_id=credentials.app_id, app_secret=credentials.app_secret,
        )
        try:
            info = client.exchange_code(code)
        except Exception:  # noqa: BLE001 - external API boundary
            return RedirectResponse("/admin/?error=oauth_exchange", status_code=302)
        open_id = info.get("open_id")
        tenant_key = info.get("tenant_key")
        if not isinstance(open_id, str) or not isinstance(tenant_key, str):
            return RedirectResponse("/admin/?error=oauth_user", status_code=302)
        if tenant_key != state_tenant:
            return RedirectResponse("/admin/?error=oauth_tenant", status_code=302)
        tenant_row = session.get(TenantModel, tenant_key)
        if tenant_row is not None and tenant_row.status != "active":
            return RedirectResponse("/admin/?error=tenant_disabled", status_code=302)
        bind_token = state_payload.get("b")
        if isinstance(bind_token, str):
            bound = verify_payload(bind_token, secret)
            if bound is None or bound.get("k") != "bind":
                return RedirectResponse("/admin/?error=bind_expired", status_code=302)
            bind_tenant = bound.get("t")
            bind_user_id = bound.get("u")
            if not isinstance(bind_tenant, str) or not isinstance(bind_user_id, str):
                return RedirectResponse("/admin/?error=bind_invalid", status_code=302)
            if bind_tenant != state_tenant:
                return RedirectResponse("/admin/?error=bind_tenant", status_code=302)
            user = session.get(UserModel, (bind_tenant, bind_user_id))
            if user is None or user.status != "active":
                return RedirectResponse("/admin/?error=bind_user", status_code=302)
            if tenant_key != bind_tenant:
                return RedirectResponse("/admin/?error=bind_tenant", status_code=302)
            other = service.authenticate_user_by_open_id(session, bind_tenant, open_id)
            if other is not None and other.user_id != user.user_id:
                return RedirectResponse("/admin/?error=bind_conflict", status_code=302)
            user.feishu_open_id = open_id
            service.record_audit(
                session,
                tenant_key=bind_tenant,
                action="bind_feishu",
                actor=user,
                resource_type="user",
                resource_id=user.user_id,
            )
            session.commit()
            if user.role not in service.ADMIN_ROLES:
                return RedirectResponse("/admin/?bound=1", status_code=302)
            token, _ = make_user_token(user)
            response = RedirectResponse("/admin/?bound=1", status_code=302)
            set_cookie(response, token)
            return response
        if settings.admin_auto_provision:
            company_name = ""
            try:
                company_name = str(client.tenant_info().get("name") or "")
            except Exception:  # noqa: BLE001 - company name is best-effort
                company_name = ""
            user, _tenant, _provisioned = service.provision_or_login_by_feishu(
                session,
                tenant_key=tenant_key,
                open_id=open_id,
                display_name=str(info.get("name") or ""),
                company_name=company_name,
            )
        else:
            user = service.authenticate_user_by_open_id(session, tenant_key, open_id)
        if user is None:
            return RedirectResponse("/admin/?error=unbound", status_code=302)
        if user.role not in service.ADMIN_ROLES:
            return RedirectResponse("/admin/?error=admin_only", status_code=302)
        token, _ = make_user_token(user)
        response = RedirectResponse("/admin/", status_code=302)
        set_cookie(response, token)
        return response

    @auth_router.get("/dev-users")
    def dev_users(session: Session = Depends(db_session)) -> list[dict[str, Any]]:
        if not settings.admin_dev_login:
            raise HTTPException(status_code=404, detail="未开启开发登录")
        users = session.query(UserModel).filter(
            UserModel.status == "active", UserModel.role.in_(list(service.ADMIN_ROLES)),
        ).all()
        tenants = {tenant.tenant_key: tenant for tenant in session.query(TenantModel).all()}
        return [
            {
                "tenant_key": user.tenant_key,
                "tenant_name": tenants[user.tenant_key].name if user.tenant_key in tenants else user.tenant_key,
                "user_id": user.user_id,
                "name": user.name,
                "role": user.role,
                "feishu_bound": bool(user.feishu_open_id),
            }
            for user in users
        ]

    @auth_router.post("/dev-login")
    def dev_login(payload: DevLoginRequest, response: Response, session: Session = Depends(db_session)) -> dict[str, Any]:
        if not settings.admin_dev_login:
            raise HTTPException(status_code=404, detail="未开启开发登录")
        user = session.get(UserModel, (payload.tenant_key, payload.user_id))
        if user is None or user.status != "active":
            raise HTTPException(status_code=401, detail="用户不存在或已停用")
        tenant = session.get(TenantModel, user.tenant_key)
        if tenant is not None and tenant.status != "active":
            raise HTTPException(status_code=403, detail="该公司已停用")
        if user.role not in service.ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="后台仅对运营总监和运营主管开放")
        token, principal = make_user_token(user)
        set_cookie(response, token)
        data = user_payload(user)
        data["csrf_token"] = principal.csrf
        return data

    # ---------------------------------------------------------------- platform
    @platform_router.get("/tenants")
    def platform_tenants(
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> list[dict[str, Any]]:
        return service.list_tenants(session, settings)

    @platform_router.post("/tenants")
    def platform_create_tenant(
        payload: TenantCreateRequest,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        return service.create_tenant(
            session,
            name=payload.name,
            tenant_key=payload.tenant_key,
            director_name=payload.director_name,
            director_open_id=payload.director_open_id,
            platform_username=settings.admin_username,
        )

    @platform_router.patch("/tenants/{tenant_key}")
    def platform_update_tenant(
        tenant_key: str,
        payload: TenantUpdateRequest,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        return service.update_tenant(
            session, tenant_key, payload,
            fields_set=set(payload.model_fields_set),
            platform_username=settings.admin_username,
        )

    @platform_router.post("/feishu-apps")
    def platform_register_feishu_app(
        payload: FeishuAppRegisterRequest,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        return service.register_feishu_app(
            session, payload, settings, platform_username=settings.admin_username,
        )

    @platform_router.put("/tenants/{tenant_key}/feishu-app")
    def platform_save_tenant_feishu_app(
        tenant_key: str,
        payload: FeishuAppUpdateRequest,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        return service.save_tenant_feishu_app(
            session, tenant_key, payload, settings, platform_username=settings.admin_username,
        )

    @platform_router.post("/tenants/{tenant_key}/director")
    def platform_create_director(
        tenant_key: str,
        payload: DirectorCreateRequest,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        return service.create_director(
            session, tenant_key, name=payload.name, feishu_open_id=payload.feishu_open_id,
        )

    @platform_router.post("/tenants/{tenant_key}/director/bind-link")
    def platform_director_bind_link(
        tenant_key: str,
        request: Request,
        session: Session = Depends(db_session),
        _: Principal = Depends(platform_principal),
    ) -> dict[str, Any]:
        director = session.query(UserModel).filter(
            UserModel.tenant_key == tenant_key,
            UserModel.role == "director",
            UserModel.status == "active",
        ).first()
        if director is None:
            raise HTTPException(status_code=404, detail="该公司还没有总监")
        return service.build_bind_link(
            session,
            tenant_key,
            director.user_id,
            base_url=settings.admin_public_base_url or str(request.base_url),
            secret=secret,
            actor=None,
            actor_role="platform_admin",
        )

    # ---------------------------------------------------------------- users
    @admin_router.get("/dashboard")
    def admin_dashboard(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        today = datetime.now(ZoneInfo(settings.timezone)).date()
        return service.dashboard_overview(session, user, today)

    @admin_router.get("/users")
    def admin_users(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        users = service.list_users(session, user.tenant_key)
        if user.role == "supervisor":
            users = [
                item for item in users
                if item["user_id"] == user.user_id
                or (item["role"] == "operator" and item["manager_id"] == user.user_id)
            ]
        return users

    @admin_router.post("/users")
    def admin_create_user(
        payload: UserCreateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.create_user(session, user.tenant_key, payload, user)

    @admin_router.patch("/users/{user_id}")
    def admin_update_user(
        user_id: str,
        payload: UserUpdateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.update_user(
            session,
            user.tenant_key,
            user_id,
            payload,
            fields_set=set(payload.model_fields_set),
            actor=user,
        )

    @admin_router.post("/users/{user_id}/bind-link")
    def admin_bind_link(
        user_id: str,
        request: Request,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.build_bind_link(
            session,
            user.tenant_key,
            user_id,
            base_url=settings.admin_public_base_url or str(request.base_url),
            secret=secret,
            actor=user,
        )

    @admin_router.post("/users/{user_id}/unbind")
    def admin_unbind_feishu(
        user_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.unbind_feishu(session, user.tenant_key, user_id, user)

    @admin_router.delete("/users/{user_id}")
    def admin_delete_user(
        user_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.delete_user(session, user.tenant_key, user_id, user)

    # ---------------------------------------------------------------- teams
    @admin_router.get("/teams")
    def admin_teams(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        accessible = None if user.role == "director" else service.accessible_team_ids(session, user)
        return service.list_teams(session, user.tenant_key, accessible)

    @admin_router.post("/teams")
    def admin_create_team(
        payload: TeamCreateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.create_team(session, user.tenant_key, payload, user)

    @admin_router.get("/teams/{team_id}")
    def admin_team_detail(
        team_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_team_access(session, user, team_id)
        return service.team_detail(session, user.tenant_key, team_id)

    @admin_router.patch("/teams/{team_id}")
    def admin_update_team(
        team_id: str,
        payload: TeamUpdateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_team_access(session, user, team_id)
        return service.update_team(
            session,
            user.tenant_key,
            team_id,
            payload,
            fields_set=set(payload.model_fields_set),
            actor=user,
        )

    @admin_router.post("/teams/{team_id}/anchor")
    def admin_add_team_anchor(
        team_id: str,
        payload: TeamAnchorCreateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_team_access(session, user, team_id)
        return service.add_team_anchor(session, user.tenant_key, team_id, payload, user)

    @admin_router.patch("/teams/{team_id}/anchor/{anchor_id}")
    def admin_update_team_anchor(
        team_id: str,
        anchor_id: str,
        payload: TeamAnchorUpdateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_team_access(session, user, team_id)
        return service.update_team_anchor(
            session,
            user.tenant_key,
            team_id,
            anchor_id,
            payload,
            fields_set=set(payload.model_fields_set),
            actor=user,
        )

    # ---------------------------------------------------------------- anchors
    @admin_router.get("/anchors/import-template")
    def admin_anchor_import_template(
        user: UserModel = Depends(current_user),
    ) -> Response:
        require_admin_role(user)
        return Response(
            content=service.build_anchor_import_template(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="anchor_import_template.xlsx"',
            },
        )

    @admin_router.post("/anchors/import")
    def admin_import_anchors(
        payload: AnchorImportRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.import_anchors(session, user.tenant_key, payload, user)

    @admin_router.post("/anchors/import-batch")
    def admin_import_anchor_files(
        payload: AnchorBatchImportRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.import_anchor_files(session, user.tenant_key, payload, user)

    @admin_router.post("/teams/{team_id}/anchor/{anchor_id}/transfer")
    def admin_transfer_team_anchor(
        team_id: str,
        anchor_id: str,
        payload: TeamAnchorTransferRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        require_team_access(session, user, team_id)
        return service.transfer_team_anchor(
            session, user.tenant_key, team_id, anchor_id, payload.to_team_id, user,
        )

    @admin_router.get("/anchors/{anchor_id}/photo")
    def admin_anchor_photo(
        anchor_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> Response:
        accessible = None if user.role in service.ADMIN_ROLES else service.accessible_team_ids(session, user)
        raw, mime_type = service.get_anchor_photo(
            session, user.tenant_key, anchor_id, accessible,
        )
        return Response(
            content=raw, media_type=mime_type,
            headers={"Cache-Control": "private, max-age=300"},
        )

    @admin_router.get("/anchors")
    def admin_anchors(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        accessible = None if user.role in service.ADMIN_ROLES else service.accessible_team_ids(session, user)
        return service.list_anchors(session, user.tenant_key, accessible)

    @admin_router.post("/anchors")
    def admin_create_anchor(
        payload: AnchorCreateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.create_anchor(session, user.tenant_key, payload, user)

    @admin_router.patch("/anchors/{anchor_id}")
    def admin_update_anchor(
        anchor_id: str,
        payload: AnchorUpdateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.update_anchor(
            session,
            user.tenant_key,
            anchor_id,
            payload,
            fields_set=set(payload.model_fields_set),
            actor=user,
        )

    @admin_router.get("/anchor-mappings/pending")
    def admin_pending_mappings(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        if user.role == "director":
            return service.list_pending_mappings(session, user.tenant_key, None)
        accessible = [
            team_id
            for team_id in service.accessible_team_ids(session, user)
            if service.can(session, user, "anchors", "confirm", team_id)
        ]
        return service.list_pending_mappings(session, user.tenant_key, accessible)

    @admin_router.post("/anchor-mappings/confirm")
    def admin_confirm_mapping(
        payload: AnchorMappingConfirmRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        if user.role != "director" and not service.can(
            session, user, "anchors", "confirm", payload.team_id,
        ):
            raise HTTPException(status_code=403, detail="无权确认该团队的主播映射")
        return service.confirm_mapping(session, user.tenant_key, payload, user)

    @admin_router.post("/anchor-mappings/new-anchor")
    def admin_new_anchor_from_mapping(
        payload: AnchorMappingNewRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.create_anchor_from_mapping(session, user.tenant_key, payload, user)

    # ---------------------------------------------------------------- permissions
    @admin_router.get("/permissions/defaults")
    def admin_permission_defaults(
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return {
            "datasets": list(service.DATASETS),
            "actions": list(service.ACTIONS),
            "operator_defaults": {
                key: list(value) for key, value in service.DEFAULT_OPERATOR_PERMISSIONS.items()
            },
            "team_scope_modes": sorted(service.TEAM_SCOPE_MODES),
        }

    @admin_router.get("/sensitive-permissions")
    def admin_list_sensitive_permissions(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        manager_id = user.user_id if user.role == "supervisor" else None
        items = service.list_operator_sensitive_permissions(
            session, user.tenant_key, manager_id,
        )
        return {"operators": items, "labels": service.SENSITIVE_DATASETS}

    @admin_router.get("/users/{user_id}/sensitive-permissions")
    def admin_sensitive_permissions(
        user_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        target = session.get(UserModel, (user.tenant_key, user_id))
        if target is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        if (
            user.role == "supervisor"
            and target.user_id != user.user_id
            and not (target.role == "operator" and target.manager_id == user.user_id)
        ):
            raise HTTPException(status_code=403, detail="运营主管只能查看自己管辖运营的权限")
        return {
            "user_id": target.user_id,
            "role": target.role,
            "permissions": service.sensitive_permission_state(session, target),
            "labels": service.SENSITIVE_DATASETS,
        }

    @admin_router.put("/users/{user_id}/sensitive-permissions")
    def admin_set_sensitive_permissions(
        user_id: str,
        payload: SensitivePermissionsRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_admin_role(user)
        return service.set_sensitive_permissions(
            session,
            user.tenant_key,
            user_id,
            {
                "performance": payload.performance,
                "fans": payload.fans,
                "anchor_support": payload.anchor_support,
            },
            user,
        )

    @admin_router.get("/users/{user_id}/permissions")
    def admin_user_permissions(
        user_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        target = session.get(UserModel, (user.tenant_key, user_id))
        if target is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        return service.effective_permissions(session, target)

    @admin_router.post("/users/{user_id}/permissions")
    def admin_create_grant(
        user_id: str,
        payload: GrantCreateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return service.create_grant(session, user.tenant_key, user_id, payload, user)

    @admin_router.patch("/permission-grants/{grant_id}")
    def admin_update_grant(
        grant_id: str,
        payload: GrantUpdateRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return service.update_grant(
            session,
            user.tenant_key,
            grant_id,
            payload,
            fields_set=set(payload.model_fields_set),
            actor=user,
        )

    @admin_router.delete("/permission-grants/{grant_id}")
    def admin_delete_grant(
        grant_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return service.delete_grant(session, user.tenant_key, grant_id, user)

    # ---------------------------------------------------------------- notification settings
    @admin_router.get("/notification-settings")
    def admin_notification_settings(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return service.notification_settings_view(session, user.tenant_key)

    @admin_router.put("/notification-settings")
    def admin_update_notification_settings(
        payload: NotificationSettingsRequest,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        try:
            chats = service.list_chats(tenant_feishu_client(session, user.tenant_key))
        except HTTPException:
            chats = None
        if chats is not None and not any(
            item.get("chat_id") == payload.chat_id for item in chats
        ):
            raise HTTPException(
                status_code=400,
                detail="机器人不在该群中，请确认 chat_id，或先把机器人拉进该群",
            )
        return service.save_notification_setting(
            session, user.tenant_key, payload.chat_id, payload.chat_name, user,
            payload.celebration_threshold,
        )

    # ---------------------------------------------------------------- audit
    @admin_router.get("/audit-logs")
    def admin_audit_logs(
        limit: int = 100,
        action: str | None = None,
        team_id: str | None = None,
        actor_id: str | None = None,
        decision: str | None = None,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        require_director(user)
        return service.list_audit_logs(
            session,
            user.tenant_key,
            limit=limit,
            action=action,
            team_id=team_id,
            actor_id=actor_id,
            decision=decision,
        )

    # ---------------------------------------------------------------- feishu
    @admin_router.get("/feishu/chats")
    def admin_feishu_chats(
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        require_admin_role(user)
        return service.list_chats(tenant_feishu_client(session, user.tenant_key))

    @admin_router.get("/feishu/users")
    def admin_feishu_users(
        query: str = "",
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> list[dict[str, Any]]:
        require_admin_role(user)
        return service.list_feishu_users(tenant_feishu_client(session, user.tenant_key), query)

    @admin_router.post("/feishu/chats/{chat_id}/test-message")
    def admin_feishu_test(
        chat_id: str,
        session: Session = Depends(db_session),
        user: UserModel = Depends(current_user),
    ) -> dict[str, Any]:
        require_director(user)
        return service.send_test_message(tenant_feishu_client(session, user.tenant_key), chat_id)

    root = APIRouter()
    root.include_router(auth_router)
    root.include_router(admin_router)
    root.include_router(platform_router)
    return root
