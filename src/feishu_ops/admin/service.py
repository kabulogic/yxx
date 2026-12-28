from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import PurePath
from typing import Any, NoReturn

import httpx
from fastapi import HTTPException
from openpyxl import Workbook, load_workbook  # type: ignore[import-untyped]
from openpyxl.utils.datetime import from_excel  # type: ignore[import-untyped]
from openpyxl.worksheet.datavalidation import DataValidation  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from feishu_ops.admin.feishu import FeishuAdminClient
from feishu_ops.admin.schemas import (
    AnchorBatchImportRequest,
    AnchorCreateRequest,
    AnchorImportRequest,
    AnchorMappingConfirmRequest,
    AnchorMappingNewRequest,
    AnchorUpdateRequest,
    FeishuAppRegisterRequest,
    FeishuAppUpdateRequest,
    GrantCreateRequest,
    GrantUpdateRequest,
    TeamAnchorCreateRequest,
    TeamAnchorUpdateRequest,
    TeamCreateRequest,
    TeamUpdateRequest,
    TenantUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from feishu_ops.admin.security import sign_payload
from feishu_ops.application.pi_business import (
    ARTIFACT_LABELS,
    GROUP_LABELS,
    submission_snapshot,
)
from feishu_ops.config import Settings, get_settings
from feishu_ops.integrations.feishu.apps import (
    decrypt_app_secret,
    encrypt_app_secret,
    normalize_app_id,
    normalize_app_secret,
    validate_feishu_app,
)
from feishu_ops.persistence.models import (
    AlertModel,
    AnchorModel,
    AnchorPerformanceDailyModel,
    AuditLogModel,
    FeishuTenantAppModel,
    NotificationSettingModel,
    PerformanceDailySummaryModel,
    PermissionGrantModel,
    PiTeamModel,
    ReviewDecisionModel,
    SupportCycleModel,
    TeamAnchorModel,
    TenantModel,
    UserModel,
)
from feishu_ops.skills.operations import TIER_LABELS

ROLES = frozenset({"director", "supervisor", "operator"})
ADMIN_ROLES = frozenset({"director", "supervisor"})
USER_STATUSES = frozenset({"active", "disabled"})
ANCHOR_STATUSES = frozenset({"trial", "active", "suspended", "terminated"})
GENDERS = frozenset({"male", "female", "unknown"})
PHOTO_PATTERN = re.compile(r"^data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)$")
TEAM_SCOPE_MODES = frozenset({"all", "owned", "teams"})
GRANT_SUBJECT_TYPES = frozenset({"user", "role"})
DATASETS = (
    "team_profile",
    "performance",
    "sessions",
    "traffic",
    "fans",
    "anchors",
    "anchor_support",
    "audit",
    "config",
)
ACTIONS = ("read", "upload", "analyze", "confirm", "approve", "manage")
DEFAULT_OPERATOR_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "team_profile": ("read",),
    "performance": ("upload",),
    "sessions": ("read", "upload", "analyze"),
    "traffic": ("read", "upload", "analyze", "confirm"),
    "fans": ("upload",),
    "anchors": ("read", "confirm"),
}
SENSITIVE_DATASETS: dict[str, str] = {
    "performance": "查看业绩与财务数据",
    "fans": "查看粉丝明细",
    "anchor_support": "查看扶持与审批数据",
}
SENSITIVE_ACTIONS = ["read", "analyze"]


def _fail(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def record_audit(
    session: Session,
    *,
    tenant_key: str,
    action: str,
    actor: UserModel | None = None,
    actor_role: str | None = None,
    team_id: str | None = None,
    dataset: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    decision: str = "allow",
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLogModel(
            tenant_key=tenant_key,
            actor_id=actor.user_id if actor is not None else None,
            actor_role=actor.role if actor is not None else actor_role,
            team_id=team_id,
            dataset=dataset,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            decision=decision,
            detail=detail or {},
        )
    )


def _clean_aliases(values: list[str]) -> list[str]:
    return [value.strip() for value in values if value and value.strip()]


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def verify_platform_password(
    *,
    username: str,
    password: str,
    admin_username: str,
    admin_password: str,
    admin_password_hash: str,
) -> bool:
    if not admin_username or not (admin_password or admin_password_hash):
        return False
    if not hmac.compare_digest(username, admin_username):
        return False
    if admin_password_hash:
        return hmac.compare_digest(_sha256(password), admin_password_hash.lower())
    return hmac.compare_digest(password, admin_password)


def _tenant_or_404(session: Session, tenant_key: str) -> TenantModel:
    tenant = session.get(TenantModel, tenant_key)
    if tenant is None:
        _fail(404, "公司不存在")
    return tenant


def _user_or_404(session: Session, tenant_key: str, user_id: str) -> UserModel:
    user = session.get(UserModel, (tenant_key, user_id))
    if user is None:
        _fail(404, "用户不存在")
    return user


def _team_or_404(session: Session, tenant_key: str, team_id: str) -> PiTeamModel:
    team = session.get(PiTeamModel, (tenant_key, team_id))
    if team is None:
        _fail(404, "团队不存在")
    return team


def _anchor_or_404(session: Session, tenant_key: str, anchor_id: str) -> AnchorModel:
    anchor = session.get(AnchorModel, (tenant_key, anchor_id))
    if anchor is None:
        _fail(404, "主播不存在")
    return anchor


def _is_team_owner(session: Session, user: UserModel, team_id: str | None) -> bool:
    if not team_id:
        return False
    team = session.get(PiTeamModel, (user.tenant_key, team_id))
    return team is not None and team.owner_operator_id == user.user_id


def _grant_matches(
    session: Session,
    user: UserModel,
    grant: PermissionGrantModel,
    action: str,
    team_id: str | None,
) -> bool:
    if action not in grant.actions:
        return False
    if grant.team_scope_mode == "all":
        return True
    if grant.team_scope_mode == "owned":
        return _is_team_owner(session, user, team_id)
    if grant.team_scope_mode == "teams":
        return bool(team_id and team_id in (grant.team_ids or []))
    return False


def can(
    session: Session,
    user: UserModel,
    dataset: str,
    action: str,
    team_id: str | None = None,
) -> bool:
    if user.status != "active":
        return False
    if user.role == "director":
        return True
    if user.role == "supervisor":
        if action == "approve":
            return False
        return team_id in accessible_team_ids(session, user)
    default_actions = DEFAULT_OPERATOR_PERMISSIONS.get(dataset, ())
    if action in default_actions and _is_team_owner(session, user, team_id):
        return True
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == user.tenant_key,
            PermissionGrantModel.active.is_(True),
            PermissionGrantModel.dataset == dataset,
        )
    ).all()
    for grant in grants:
        subject_matches = (
            grant.subject_type == "user" and grant.subject_id == user.user_id
        ) or (
            grant.subject_type == "role" and grant.subject_id == user.role
        )
        if subject_matches and _grant_matches(session, user, grant, action, team_id):
            return True
    return False


def accessible_team_ids(session: Session, user: UserModel) -> list[str]:
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == user.tenant_key)
    ).all()
    all_ids = [team.team_id for team in teams]
    if user.status != "active":
        return []
    if user.role == "director":
        return all_ids
    if user.role == "supervisor":
        managed = set(session.scalars(
            select(UserModel.user_id).where(
                UserModel.tenant_key == user.tenant_key,
                UserModel.manager_id == user.user_id,
                UserModel.role == "operator",
            )
        ).all())
        return sorted({
            team.team_id for team in teams
            if team.owner_operator_id == user.user_id or team.owner_operator_id in managed
        })
    accessible = {team.team_id for team in teams if team.owner_operator_id == user.user_id}
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == user.tenant_key,
            PermissionGrantModel.active.is_(True),
        )
    ).all()
    for grant in grants:
        subject_matches = (
            grant.subject_type == "user" and grant.subject_id == user.user_id
        ) or (
            grant.subject_type == "role" and grant.subject_id == user.role
        )
        if not subject_matches:
            continue
        if grant.team_scope_mode == "all":
            return all_ids
        if grant.team_scope_mode == "teams":
            accessible.update(set(grant.team_ids or []) & set(all_ids))
    return sorted(accessible)


def _grant_to_dict(grant: PermissionGrantModel) -> dict[str, Any]:
    return {
        "grant_id": grant.grant_id,
        "subject_type": grant.subject_type,
        "subject_id": grant.subject_id,
        "dataset": grant.dataset,
        "actions": list(grant.actions or []),
        "team_scope_mode": grant.team_scope_mode,
        "team_ids": list(grant.team_ids or []),
        "active": grant.active,
        "created_by": grant.created_by,
        "created_at": grant.created_at.isoformat() if grant.created_at else None,
    }


def _team_to_dict(
    team: PiTeamModel,
    *,
    owner_name: str | None = None,
    anchor_count: int | None = None,
) -> dict[str, Any]:
    return {
        "team_id": team.team_id,
        "name": team.name,
        "live_room": team.live_room,
        "shift": team.shift,
        "aliases": list(team.aliases or []),
        "owner_operator_id": team.owner_operator_id,
        "owner_operator_name": owner_name,
        "guarantee_sound_waves": team.guarantee_sound_waves,
        "reminder_operator_id": team.reminder_operator_id,
        "reminder_chat_id": team.reminder_chat_id,
        "active": team.active,
        "status": "active" if team.active else "inactive",
        "anchor_count": anchor_count,
        "created_at": team.created_at.isoformat() if team.created_at else None,
    }


def _anchor_photo_url(anchor: AnchorModel) -> str | None:
    if not anchor.photo_data:
        return None
    version = int(anchor.updated_at.timestamp()) if anchor.updated_at else 0
    return f"/api/admin/anchors/{anchor.anchor_id}/photo?v={version}"


def _anchor_to_dict(anchor: AnchorModel, teams: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    photo_url = _anchor_photo_url(anchor)
    return {
        "anchor_id": anchor.anchor_id,
        "stage_name": anchor.stage_name,
        "real_name": anchor.real_name,
        "gender": anchor.gender or "unknown",
        "photo_url": photo_url,
        "first_live_date": anchor.first_live_date.isoformat() if anchor.first_live_date else None,
        "aliases": list(anchor.aliases or []),
        "status": anchor.status,
        "teams": teams or [],
        "created_at": anchor.created_at.isoformat() if anchor.created_at else None,
    }


def _clean_photo(data_url: str) -> str:
    match = PHOTO_PATTERN.fullmatch(data_url.strip())
    if match is None:
        _fail(400, "主播照片格式不支持，请上传 PNG/JPG/WebP 图片")
    try:
        raw = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        _fail(400, "主播照片内容无法识别")
    if not raw:
        _fail(400, "主播照片不能为空")
    if len(raw) > 2 * 1024 * 1024:
        _fail(400, "主播照片不能超过 2MB")
    mime_type = match.group(1)
    return f"data:{mime_type};base64,{base64.b64encode(raw).decode('ascii')}"


def get_anchor_photo(
    session: Session, tenant_key: str, anchor_id: str, accessible_ids: list[str] | None = None,
) -> tuple[bytes, str]:
    anchor = _anchor_or_404(session, tenant_key, anchor_id)
    if accessible_ids is not None:
        link = session.scalars(select(TeamAnchorModel).where(
            TeamAnchorModel.tenant_key == tenant_key,
            TeamAnchorModel.anchor_id == anchor_id,
            TeamAnchorModel.team_id.in_(accessible_ids or ["__none__"]),
        )).first()
        if link is None:
            _fail(404, "主播不存在")
    if not anchor.photo_data:
        _fail(404, "未设置主播照片")
    match = PHOTO_PATTERN.fullmatch(anchor.photo_data)
    if match is None:
        _fail(404, "主播照片不存在")
    try:
        raw = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        _fail(404, "主播照片不存在")
    return raw, match.group(1)


def _user_to_dict(user: UserModel, teams: list[PiTeamModel]) -> dict[str, Any]:
    managed = [
        {"team_id": team.team_id, "name": team.name}
        for team in teams
        if team.owner_operator_id == user.user_id
    ]
    return {
        "user_id": user.user_id,
        "name": user.name,
        "role": user.role,
        "manager_id": user.manager_id,
        "feishu_open_id": user.feishu_open_id,
        "feishu_bound": bool(user.feishu_open_id),
        "status": user.status,
        "managed_teams": managed,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def tenant_to_dict(
    tenant: TenantModel,
    *,
    user_count: int = 0,
    director_name: str | None = None,
    director_user_id: str | None = None,
    director_bound: bool = False,
) -> dict[str, Any]:
    return {
        "tenant_key": tenant.tenant_key,
        "name": tenant.name,
        "status": tenant.status,
        "user_count": user_count,
        "director_name": director_name,
        "director_user_id": director_user_id,
        "director_bound": director_bound,
        "created_at": tenant.created_at.isoformat() if tenant.created_at else None,
    }


def list_tenants(session: Session, settings: Settings | None = None) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    tenants = session.scalars(select(TenantModel).order_by(TenantModel.created_at)).all()
    result = []
    for tenant in tenants:
        users = session.scalars(
            select(UserModel).where(UserModel.tenant_key == tenant.tenant_key)
        ).all()
        director = next((u for u in users if u.role == "director" and u.status == "active"), None)
        item = tenant_to_dict(
            tenant,
            user_count=len(users),
            director_name=director.name if director else None,
            director_user_id=director.user_id if director else None,
            director_bound=bool(director and director.feishu_open_id),
        )
        app_row = session.get(FeishuTenantAppModel, tenant.tenant_key)
        item["feishu_app"] = (
            {"app_id": app_row.app_id, "status": app_row.status, "source": "tenant"}
            if app_row is not None else None
        )
        result.append(item)
    return result


def register_feishu_app(
    session: Session,
    payload: FeishuAppRegisterRequest,
    settings: Settings,
    platform_username: str | None = None,
) -> dict[str, Any]:
    """Register a company's own Feishu self-built app and create/bind the company."""
    app_id = normalize_app_id(payload.app_id)
    app_secret = normalize_app_secret(payload.app_secret)
    if not app_id or not app_secret:
        _fail(400, "请填写 App ID 和 App Secret")
    if not app_id.startswith("cli_"):
        _fail(400, "App ID 格式不正确：请只填写以 cli_ 开头的 App ID，不要包含“app id”等文字")
    try:
        info = validate_feishu_app(settings, app_id, app_secret)
    except Exception as exc:  # noqa: BLE001 - external API boundary
        _fail(400, f"无法验证飞书应用凭据：{exc}")
    detected_tenant = str(info.get("tenant_key") or "").strip()
    manual_tenant = (payload.tenant_key or "").strip()
    if detected_tenant and manual_tenant and detected_tenant != manual_tenant:
        _fail(400, "填写的 tenant_key 与飞书应用实际所属公司不一致")
    tenant_key = detected_tenant or manual_tenant
    if not tenant_key:
        _fail(
            400,
            "无法获取该应用的 tenant_key。请为应用开通 tenant:tenant:readonly 权限，"
            "或在页面手动填写 tenant_key",
        )
    other_app = session.scalars(
        select(FeishuTenantAppModel).where(
            FeishuTenantAppModel.app_id == app_id,
            FeishuTenantAppModel.tenant_key != tenant_key,
        )
    ).first()
    if other_app is not None:
        _fail(409, "该 App ID 已绑定其他公司")
    tenant = session.get(TenantModel, tenant_key)
    created_tenant = False
    if tenant is None:
        name = (
            (payload.name or "").strip()
            or str(info.get("name") or "").strip()
            or f"{tenant_key}公司"
        )
        tenant = TenantModel(tenant_key=tenant_key, name=name, status="active")
        session.add(tenant)
        created_tenant = True
    director = session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == tenant_key,
            UserModel.role == "director",
            UserModel.status == "active",
        )
    ).first()
    created_director = False
    if director is None:
        director_name = (payload.director_name or "").strip()
        if not director_name:
            _fail(400, "新公司需要填写总监姓名（如该公司已有总监可留空）")
        director = UserModel(
            tenant_key=tenant_key,
            user_id=new_id("usr"),
            feishu_open_id=(payload.director_open_id or "").strip() or None,
            name=director_name,
            role="director",
            manager_id=None,
            status="active",
        )
        session.add(director)
        created_director = True
    app_row = session.get(FeishuTenantAppModel, tenant_key)
    if app_row is None:
        app_row = FeishuTenantAppModel(
            tenant_key=tenant_key,
            app_id=app_id,
            app_secret_encrypted=encrypt_app_secret(settings, app_secret),
            status="active",
        )
        session.add(app_row)
    else:
        app_row.app_id = app_id
        app_row.app_secret_encrypted = encrypt_app_secret(settings, app_secret)
        app_row.status = "active"
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor_role="platform_admin",
        dataset="config",
        resource_type="feishu_app",
        resource_id=tenant_key,
        detail={
            "app_id": app_id,
            "created_tenant": created_tenant,
            "created_director": created_director,
        },
    )
    session.commit()
    user_count = session.scalar(
        select(func.count()).select_from(UserModel).where(UserModel.tenant_key == tenant_key)
    ) or 0
    return {
        "tenant": tenant_to_dict(
            tenant,
            user_count=int(user_count),
            director_name=director.name if director else None,
            director_user_id=director.user_id if director else None,
            director_bound=bool(director and director.feishu_open_id),
        ),
        "director": _user_to_dict(director, []) if director is not None else None,
        "feishu_app": {
            "tenant_key": tenant_key, "app_id": app_row.app_id,
            "status": app_row.status, "source": "tenant",
        },
    }


def save_tenant_feishu_app(
    session: Session,
    tenant_key: str,
    payload: FeishuAppUpdateRequest,
    settings: Settings,
    platform_username: str | None = None,
) -> dict[str, Any]:
    """Update an existing company's Feishu app credentials."""
    tenant = _tenant_or_404(session, tenant_key)
    existing = session.get(FeishuTenantAppModel, tenant_key)
    app_id = normalize_app_id(payload.app_id)
    if not app_id:
        _fail(400, "请填写 App ID")
    if not app_id.startswith("cli_"):
        _fail(400, "App ID 格式不正确：请只填写以 cli_ 开头的 App ID，不要包含“app id”等文字")
    secret = normalize_app_secret(payload.app_secret or "") or None
    if secret is None:
        if existing is not None and existing.app_id == app_id:
            secret = decrypt_app_secret(settings, existing.app_secret_encrypted)
        else:
            _fail(400, "首次配置或更换 App ID 时需要填写 App Secret")
    other = session.scalars(
        select(FeishuTenantAppModel).where(
            FeishuTenantAppModel.app_id == app_id,
            FeishuTenantAppModel.tenant_key != tenant_key,
        )
    ).first()
    if other is not None:
        _fail(409, "该 App ID 已绑定其他公司")
    try:
        info = validate_feishu_app(settings, app_id, secret)
    except Exception as exc:  # noqa: BLE001 - external API boundary
        _fail(400, f"无法验证飞书应用凭据：{exc}")
    detected = str(info.get("tenant_key") or "").strip()
    if detected and detected != tenant_key:
        _fail(400, "该飞书应用不属于当前公司")
    if existing is None:
        existing = FeishuTenantAppModel(
            tenant_key=tenant_key, app_id=app_id,
            app_secret_encrypted=encrypt_app_secret(settings, secret), status="active",
        )
        session.add(existing)
    else:
        existing.app_id = app_id
        existing.app_secret_encrypted = encrypt_app_secret(settings, secret)
        existing.status = "active"
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor_role="platform_admin",
        dataset="config",
        resource_type="feishu_app",
        resource_id=tenant_key,
        detail={"app_id": app_id, "updated": True},
    )
    session.commit()
    return {
        "tenant": tenant_to_dict(tenant),
        "feishu_app": {
            "tenant_key": tenant_key, "app_id": existing.app_id,
            "status": existing.status, "source": "tenant",
        },
    }


def update_tenant(
    session: Session,
    tenant_key: str,
    payload: TenantUpdateRequest,
    *,
    fields_set: set[str],
    platform_username: str | None = None,
) -> dict[str, Any]:
    tenant = _tenant_or_404(session, tenant_key)
    before = {"name": tenant.name, "status": tenant.status}
    if "name" in fields_set and payload.name is not None:
        name = payload.name.strip()
        if not name:
            _fail(400, "公司名称不能为空")
        tenant.name = name
    if "status" in fields_set and payload.status is not None:
        if payload.status not in {"active", "disabled"}:
            _fail(400, "公司状态只能是 active 或 disabled")
        tenant.status = payload.status
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor_role="platform_admin",
        dataset="config",
        resource_type="tenant",
        resource_id=tenant_key,
        detail={
            "before": before,
            "after": {"name": tenant.name, "status": tenant.status},
        },
    )
    session.commit()
    return tenant_to_dict(tenant)


def create_tenant(
    session: Session,
    *,
    name: str,
    tenant_key: str,
    director_name: str,
    director_open_id: str | None,
    platform_username: str | None = None,
) -> dict[str, Any]:
    if session.get(TenantModel, tenant_key) is not None:
        _fail(409, "公司 tenant_key 已存在")
    tenant = TenantModel(tenant_key=tenant_key, name=name, status="active")
    session.add(tenant)
    director = UserModel(
        tenant_key=tenant_key,
        user_id=new_id("usr"),
        feishu_open_id=director_open_id or None,
        name=director_name,
        role="director",
        manager_id=None,
        status="active",
    )
    session.add(director)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor_role="platform_admin",
        dataset="config",
        resource_type="tenant",
        resource_id=tenant_key,
        detail={"created": {"name": name, "director_name": director_name}},
    )
    session.commit()
    return {
        "tenant": tenant_to_dict(tenant, user_count=1, director_name=director.name),
        "director": _user_to_dict(director, []),
    }


def create_director(
    session: Session, tenant_key: str, *, name: str, feishu_open_id: str | None
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    existing = session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == tenant_key,
            UserModel.role == "director",
            UserModel.status == "active",
        )
    ).first()
    if existing is not None:
        _fail(409, "该公司已有总监")
    if feishu_open_id and _open_id_in_use(session, tenant_key, feishu_open_id):
        _fail(409, "飞书账号已绑定其他用户")
    director = UserModel(
        tenant_key=tenant_key,
        user_id=new_id("usr"),
        feishu_open_id=feishu_open_id or None,
        name=name,
        role="director",
        manager_id=None,
        status="active",
    )
    session.add(director)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor_role="platform_admin",
        dataset="config",
        resource_type="user",
        resource_id=director.user_id,
        detail={"role": "director", "name": name},
    )
    session.commit()
    return _user_to_dict(director, [])


def provision_or_login_by_feishu(
    session: Session,
    *,
    tenant_key: str,
    open_id: str,
    display_name: str,
    company_name: str | None = None,
) -> tuple[UserModel | None, TenantModel, bool]:
    """Login by Feishu OAuth, auto-provisioning the first company/user.

    - Existing bound user: return it.
    - Unknown tenant: create the tenant and bind the first Feishu user as director.
    - Existing tenant with an unbound active user whose name exactly matches the
      Feishu display name (unique match): bind that user.
    - Otherwise return None so the caller can show the "unbound" error.
    """
    existing = authenticate_user_by_open_id(session, tenant_key, open_id)
    tenant = session.get(TenantModel, tenant_key)
    if tenant is not None and tenant.status != "active":
        return None, tenant, False
    if tenant is None:
        resolved_name = (company_name or "").strip() or f"{display_name.strip() or '新用户'}的公司"
        tenant = TenantModel(tenant_key=tenant_key, name=resolved_name, status="active")
        session.add(tenant)
        user = UserModel(
            tenant_key=tenant_key,
            user_id=new_id("usr"),
            feishu_open_id=open_id,
            name=(display_name or "总监").strip(),
            role="director",
            manager_id=None,
            status="active",
        )
        session.add(user)
        record_audit(
            session,
            tenant_key=tenant_key,
            action="manage",
            actor=user,
            dataset="config",
            resource_type="tenant",
            resource_id=tenant_key,
            detail={
                "auto_provisioned": True,
                "tenant_name": resolved_name,
                "director_name": user.name,
            },
        )
        session.commit()
        return user, tenant, True
    if existing is not None:
        return existing, tenant, False
    unbound = session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == tenant_key,
            UserModel.status == "active",
            UserModel.feishu_open_id.is_(None),
        )
    ).all()
    name = (display_name or "").strip()
    matches = [user for user in unbound if user.name == name]
    if len(matches) == 1:
        user = matches[0]
        user.feishu_open_id = open_id
        record_audit(
            session,
            tenant_key=tenant_key,
            action="bind_feishu",
            actor=user,
            resource_type="user",
            resource_id=user.user_id,
            detail={"auto_bound_by_name": True},
        )
        session.commit()
        return user, tenant, True
    return None, tenant, False


def _open_id_in_use(session: Session, tenant_key: str, open_id: str) -> bool:
    existing = session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == tenant_key,
            UserModel.feishu_open_id == open_id,
        )
    ).first()
    return existing is not None


def list_users(session: Session, tenant_key: str) -> list[dict[str, Any]]:
    users = session.scalars(
        select(UserModel).where(UserModel.tenant_key == tenant_key).order_by(UserModel.created_at)
    ).all()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    names = {user.user_id: user.name for user in users}
    result = []
    for user in users:
        item = _user_to_dict(user, list(teams))
        item["manager_name"] = names.get(user.manager_id) if user.manager_id else None
        result.append(item)
    return result


def _can_manage_operator(actor: UserModel, target: UserModel) -> bool:
    return (
        actor.role == "supervisor"
        and actor.status == "active"
        and target.role == "operator"
        and target.manager_id == actor.user_id
        and target.user_id != actor.user_id
    )


def _require_manage_user(actor: UserModel, target: UserModel) -> None:
    if actor.role == "director" and actor.status == "active":
        return
    if actor.role == "supervisor" and actor.status == "active":
        if target.user_id == actor.user_id:
            _fail(403, "运营主管不能修改自己的账号")
        if not _can_manage_operator(actor, target):
            _fail(403, "运营主管只能管理自己管辖的运营")
        return
    _fail(403, "仅总监和运营主管可以管理用户")


def create_user(
    session: Session, tenant_key: str, payload: UserCreateRequest, actor: UserModel
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    if actor.role not in ADMIN_ROLES:
        _fail(403, "仅总监和运营主管可以新建用户")
    if payload.role not in ROLES:
        _fail(400, "角色只能是 director、supervisor 或 operator")
    if actor.role == "supervisor" and payload.role != "operator":
        _fail(403, "运营主管只能新建运营")
    if payload.feishu_open_id and _open_id_in_use(session, tenant_key, payload.feishu_open_id):
        _fail(409, "飞书账号已绑定其他用户")
    manager_id: str | None = None
    if payload.role == "operator":
        manager_id = payload.manager_id
        if actor.role == "supervisor":
            manager_id = actor.user_id
        if manager_id is None:
            director = session.scalars(
                select(UserModel).where(
                    UserModel.tenant_key == tenant_key,
                    UserModel.role == "director",
                    UserModel.status == "active",
                )
            ).first()
            if director is None:
                _fail(400, "公司尚未配置总监")
            manager_id = director.user_id
        manager = _user_or_404(session, tenant_key, manager_id)
        if manager.role not in {"director", "supervisor"} or manager.status != "active":
            _fail(400, "所属上级必须是在职总监或运营主管")
    elif payload.role == "supervisor":
        manager_id = payload.manager_id or actor.user_id
        manager = _user_or_404(session, tenant_key, manager_id)
        if manager.role != "director" or manager.status != "active":
            _fail(400, "运营主管的所属上级必须是本公司在职总监")
    else:
        if actor.role != "director":
            _fail(403, "仅总监可以设置总监角色")
        manager_id = None
    user = UserModel(
        tenant_key=tenant_key,
        user_id=new_id("usr"),
        feishu_open_id=payload.feishu_open_id or None,
        name=payload.name.strip(),
        role=payload.role,
        manager_id=manager_id,
        status="active",
    )
    session.add(user)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="user",
        resource_id=user.user_id,
        detail={"created": {"name": user.name, "role": user.role, "manager_id": manager_id}},
    )
    session.commit()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    return _user_to_dict(user, list(teams))


def update_user(
    session: Session,
    tenant_key: str,
    user_id: str,
    payload: UserUpdateRequest,
    *,
    fields_set: set[str],
    actor: UserModel,
) -> dict[str, Any]:
    user = _user_or_404(session, tenant_key, user_id)
    _require_manage_user(actor, user)
    if actor.role == "supervisor":
        if "role" in fields_set and payload.role is not None and payload.role != user.role:
            _fail(403, "运营主管不能修改运营角色")
        if "manager_id" in fields_set and payload.manager_id not in {None, actor.user_id}:
            _fail(403, "运营主管只能管理自己名下的运营")
        fields_set = fields_set - {"role", "manager_id"}
    before: dict[str, Any] = {}
    if "name" in fields_set and payload.name is not None:
        if not payload.name.strip():
            _fail(400, "姓名不能为空")
        before["name"] = user.name
        user.name = payload.name.strip()
    if "role" in fields_set and payload.role is not None:
        new_role = payload.role
        if new_role not in ROLES:
            _fail(400, "角色只能是 director、supervisor 或 operator")
        if new_role != user.role:
            if user.user_id == actor.user_id:
                _fail(400, "不能修改自己的角色")
            if user.role == "supervisor" and new_role == "operator":
                managed = session.scalars(
                    select(UserModel).where(
                        UserModel.tenant_key == tenant_key,
                        UserModel.manager_id == user.user_id,
                        UserModel.role == "operator",
                        UserModel.status == "active",
                    )
                ).first()
                if managed is not None:
                    _fail(400, "该运营主管仍管辖运营，请先转交")
            if new_role == "director":
                owned = session.scalars(
                    select(PiTeamModel).where(
                        PiTeamModel.tenant_key == tenant_key,
                        PiTeamModel.owner_operator_id == user.user_id,
                    )
                ).first()
                if owned is not None:
                    _fail(400, "该运营/主管仍是团队负责人，请先转交负责人后再设为总监")
                before["role"] = user.role
                user.role = "director"
                user.manager_id = None
            else:
                if user.role == "director" and user.status == "active":
                    other_director = session.scalars(
                        select(UserModel).where(
                            UserModel.tenant_key == tenant_key,
                            UserModel.role == "director",
                            UserModel.status == "active",
                            UserModel.user_id != user.user_id,
                        )
                    ).first()
                    if other_director is None:
                        _fail(400, "公司必须保留一个启用中的总监")
                before["role"] = user.role
                user.role = new_role
                manager = (
                    session.get(UserModel, (tenant_key, user.manager_id))
                    if user.manager_id
                    else None
                )
                allowed_roles = {"director"} if new_role == "supervisor" else {"director", "supervisor"}
                if manager is None or manager.role not in allowed_roles or manager.status != "active":
                    if actor.role == "supervisor":
                        user.manager_id = actor.user_id
                    else:
                        director = session.scalars(
                            select(UserModel).where(
                                UserModel.tenant_key == tenant_key,
                                UserModel.role == "director",
                                UserModel.status == "active",
                            )
                        ).first()
                        user.manager_id = director.user_id if director is not None else None
    if user.role == "director":
        if "manager_id" in fields_set:
            user.manager_id = None
    elif "manager_id" in fields_set:
        if payload.manager_id is None:
            _fail(400, "运营/运营主管必须指定所属上级")
        else:
            manager = _user_or_404(session, tenant_key, payload.manager_id)
            allowed_roles = {"director"} if user.role == "supervisor" else {"director", "supervisor"}
            if manager.role not in allowed_roles or manager.status != "active":
                _fail(400, "所属上级角色不符合要求")
            before["manager_id"] = user.manager_id
            user.manager_id = payload.manager_id
    if "status" in fields_set and payload.status is not None:
        if payload.status not in USER_STATUSES:
            _fail(400, "用户状态只能是 active 或 disabled")
        if payload.status == "disabled":
            if user.user_id == actor.user_id:
                _fail(400, "不能停用自己")
            owned = session.scalars(
                select(PiTeamModel).where(
                    PiTeamModel.tenant_key == tenant_key,
                    PiTeamModel.owner_operator_id == user.user_id,
                    PiTeamModel.active.is_(True),
                )
            ).first()
            if owned is not None:
                _fail(400, "该运营仍负责启用中的团队，请先转交负责人")
            if user.role == "supervisor":
                managed = session.scalars(
                    select(UserModel).where(
                        UserModel.tenant_key == tenant_key,
                        UserModel.manager_id == user.user_id,
                        UserModel.role == "operator",
                        UserModel.status == "active",
                    )
                ).first()
                if managed is not None:
                    _fail(400, "该运营主管仍管辖运营，请先转交")
            if user.role == "director":
                other_director = session.scalars(
                    select(UserModel).where(
                        UserModel.tenant_key == tenant_key,
                        UserModel.role == "director",
                        UserModel.status == "active",
                        UserModel.user_id != user.user_id,
                    )
                ).first()
                if other_director is None:
                    _fail(400, "公司必须保留一个启用中的总监")
        before["status"] = user.status
        user.status = payload.status
    if "feishu_open_id" in fields_set:
        open_id = payload.feishu_open_id.strip() if payload.feishu_open_id else None
        if open_id:
            existing = session.scalars(
                select(UserModel).where(
                    UserModel.tenant_key == tenant_key,
                    UserModel.feishu_open_id == open_id,
                    UserModel.user_id != user.user_id,
                )
            ).first()
            if existing is not None:
                _fail(409, "飞书账号已绑定其他用户")
        before["feishu_open_id"] = user.feishu_open_id
        user.feishu_open_id = open_id or None
    status_before = before.get("status", user.status)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="user",
        resource_id=user.user_id,
        detail={"before": before, "after_status": status_before},
    )
    session.commit()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    return _user_to_dict(user, list(teams))


def build_bind_link(
    session: Session,
    tenant_key: str,
    user_id: str,
    *,
    base_url: str,
    secret: str,
    actor: UserModel | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    user = _user_or_404(session, tenant_key, user_id)
    if actor is not None:
        _require_manage_user(actor, user)
    expires = int(time.time()) + 15 * 60
    token = sign_payload(
        {"k": "bind", "t": tenant_key, "u": user.user_id, "exp": expires}, secret,
    )
    url = f"{base_url.rstrip('/')}/api/auth/feishu/authorize?bind_token={token}"
    record_audit(
        session,
        tenant_key=tenant_key,
        action="bind_link",
        actor=actor,
        actor_role=actor_role,
        resource_type="user",
        resource_id=user.user_id,
        detail={"expires_at": expires},
    )
    session.commit()
    return {"url": url, "expires_in": 900}


def unbind_feishu(
    session: Session, tenant_key: str, user_id: str, actor: UserModel
) -> dict[str, Any]:
    user = _user_or_404(session, tenant_key, user_id)
    _require_manage_user(actor, user)
    old = user.feishu_open_id
    user.feishu_open_id = None
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        resource_type="user",
        resource_id=user.user_id,
        detail={"unbind_open_id": old},
    )
    session.commit()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    return _user_to_dict(user, list(teams))


def _validate_owner(session: Session, tenant_key: str, owner_id: str) -> UserModel:
    owner = _user_or_404(session, tenant_key, owner_id)
    if owner.role not in {"operator", "supervisor"} or owner.status != "active":
        _fail(400, "带团运营必须是本公司的在职运营或运营主管")
    return owner


def _validate_team_name_and_aliases(
    session: Session,
    tenant_key: str,
    name: str,
    aliases: list[str],
    *,
    exclude_team_id: str | None = None,
) -> list[str]:
    cleaned = _clean_aliases(aliases)
    if len(set(cleaned)) != len(cleaned):
        _fail(400, "团队别名不能重复")
    if name in cleaned:
        _fail(400, "团队别名不能与团名相同")
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    for other in teams:
        if other.team_id == exclude_team_id:
            continue
        if other.name == name:
            _fail(409, "团队名称已存在")
        other_aliases = set(other.aliases or [])
        if cleaned and (set(cleaned) & other_aliases or name in other_aliases or other.name in cleaned):
            _fail(409, f"团队别名与团队「{other.name}」冲突")
    return cleaned


def _team_anchor_counts(session: Session, tenant_key: str) -> dict[str, int]:
    rows = session.execute(
        select(TeamAnchorModel.team_id, TeamAnchorModel.anchor_id).where(
            TeamAnchorModel.tenant_key == tenant_key,
            TeamAnchorModel.is_active.is_(True),
        )
    ).all()
    counts: dict[str, int] = {}
    for team_id, _ in rows:
        counts[team_id] = counts.get(team_id, 0) + 1
    return counts


def _tenants_user_names(session: Session, tenant_key: str) -> dict[str, str]:
    users = session.scalars(
        select(UserModel).where(UserModel.tenant_key == tenant_key)
    ).all()
    return {user.user_id: user.name for user in users}


def list_teams(
    session: Session, tenant_key: str, accessible_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    query = select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    if accessible_ids is not None:
        if not accessible_ids:
            return []
        query = query.where(PiTeamModel.team_id.in_(accessible_ids))
    teams = session.scalars(query.order_by(PiTeamModel.name)).all()
    names = _tenants_user_names(session, tenant_key)
    counts = _team_anchor_counts(session, tenant_key)
    return [
        _team_to_dict(
            team,
            owner_name=names.get(team.owner_operator_id or ""),
            anchor_count=counts.get(team.team_id, 0),
        )
        for team in teams
    ]


def create_team(
    session: Session, tenant_key: str, payload: TeamCreateRequest, actor: UserModel
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    name = payload.name.strip()
    aliases = _validate_team_name_and_aliases(session, tenant_key, name, payload.aliases)
    owner = _validate_owner(session, tenant_key, payload.owner_operator_id)
    if actor.role == "supervisor":
        if owner.user_id != actor.user_id and not (
            owner.role == "operator" and owner.manager_id == actor.user_id
        ):
            _fail(403, "运营主管只能新建本人或自己管辖运营名下的团队")
    elif actor.role != "director":
        _fail(403, "仅总监和运营主管可以新建团队")
    if payload.guarantee_sound_waves is not None and payload.guarantee_sound_waves < 0:
        _fail(400, "保底音浪不能为负数")
    team = PiTeamModel(
        tenant_key=tenant_key,
        team_id=new_id("team"),
        name=name,
        live_room=(payload.live_room or "").strip() or None,
        shift=(payload.shift or "").strip() or None,
        active=bool(payload.active),
        guarantee_sound_waves=payload.guarantee_sound_waves,
        reminder_operator_id=None,
        reminder_chat_id=None,
        owner_operator_id=payload.owner_operator_id,
        aliases=aliases,
    )
    session.add(team)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        team_id=team.team_id,
        resource_type="team",
        resource_id=team.team_id,
        detail={"created": {"name": name, "owner_operator_id": payload.owner_operator_id}},
    )
    session.commit()
    names = _tenants_user_names(session, tenant_key)
    return _team_to_dict(team, owner_name=names.get(team.owner_operator_id or ""), anchor_count=0)


def update_team(
    session: Session,
    tenant_key: str,
    team_id: str,
    payload: TeamUpdateRequest,
    *,
    fields_set: set[str],
    actor: UserModel,
) -> dict[str, Any]:
    team = _team_or_404(session, tenant_key, team_id)
    before: dict[str, Any] = {}
    if "name" in fields_set and payload.name is not None:
        name = payload.name.strip()
        aliases = payload.aliases if "aliases" in fields_set and payload.aliases is not None else list(team.aliases or [])
        _validate_team_name_and_aliases(
            session, tenant_key, name, aliases, exclude_team_id=team.team_id,
        )
        before["name"] = team.name
        team.name = name
    elif "aliases" in fields_set and payload.aliases is not None:
        team.aliases = _validate_team_name_and_aliases(
            session, tenant_key, team.name, payload.aliases, exclude_team_id=team.team_id,
        )
    if "live_room" in fields_set:
        before["live_room"] = team.live_room
        team.live_room = (payload.live_room or "").strip() or None
    if "shift" in fields_set:
        before["shift"] = team.shift
        team.shift = (payload.shift or "").strip() or None
    if "owner_operator_id" in fields_set and payload.owner_operator_id is not None:
        owner = _validate_owner(session, tenant_key, payload.owner_operator_id)
        if (
            actor.role == "supervisor" and owner.user_id != actor.user_id
            and owner.manager_id != actor.user_id
        ):
            _fail(403, "运营主管只能把团队分配给本人或自己管辖的运营")
        before["owner_operator_id"] = team.owner_operator_id
        team.owner_operator_id = payload.owner_operator_id
    if "guarantee_sound_waves" in fields_set:
        if payload.guarantee_sound_waves is not None and payload.guarantee_sound_waves < 0:
            _fail(400, "保底音浪不能为负数")
        before["guarantee_sound_waves"] = team.guarantee_sound_waves
        team.guarantee_sound_waves = payload.guarantee_sound_waves
    if "active" in fields_set and payload.active is not None:
        before["active"] = team.active
        team.active = payload.active
    if before:
        record_audit(
            session,
            tenant_key=tenant_key,
            action="manage",
            actor=actor,
            dataset="config",
            team_id=team.team_id,
            resource_type="team",
            resource_id=team.team_id,
            detail={"before": before},
        )
    session.commit()
    names = _tenants_user_names(session, tenant_key)
    counts = _team_anchor_counts(session, tenant_key)
    return _team_to_dict(
        team, owner_name=names.get(team.owner_operator_id or ""),
        anchor_count=counts.get(team.team_id, 0),
    )


def team_detail(session: Session, tenant_key: str, team_id: str) -> dict[str, Any]:
    team = _team_or_404(session, tenant_key, team_id)
    names = _tenants_user_names(session, tenant_key)
    team_names = {
        item.team_id: item.name
        for item in session.scalars(
            select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
        ).all()
    }
    rows = session.execute(
        select(TeamAnchorModel, AnchorModel)
        .join(
            AnchorModel,
            (TeamAnchorModel.tenant_key == AnchorModel.tenant_key)
            & (TeamAnchorModel.anchor_id == AnchorModel.anchor_id),
        )
        .where(
            TeamAnchorModel.tenant_key == tenant_key,
            TeamAnchorModel.team_id == team_id,
        )
        .order_by(AnchorModel.stage_name)
    ).all()
    anchors = [
        {
            "anchor_id": anchor.anchor_id,
            "stage_name": anchor.stage_name,
            "real_name": anchor.real_name,
            "aliases": list(anchor.aliases or []),
            "status": anchor.status,
            "photo_url": _anchor_photo_url(anchor),
            "first_live_date": link.first_live_date.isoformat() if link.first_live_date else None,
            "joined_at": link.joined_at.isoformat() if link.joined_at else None,
            "left_at": link.left_at.isoformat() if link.left_at else None,
            "is_active": link.is_active,
            "team_status": link.status,
            "transfer_team_id": link.transfer_team_id,
            "transfer_team_name": team_names.get(link.transfer_team_id or ""),
        }
        for link, anchor in rows
    ]
    data = _team_to_dict(
        team,
        owner_name=names.get(team.owner_operator_id or ""),
        anchor_count=sum(1 for item in anchors if item["is_active"]),
    )
    data["anchors"] = anchors
    return data


def _visible_anchor_links(links: list[TeamAnchorModel]) -> list[TeamAnchorModel]:
    """Return the current team(s), or the last team for terminated anchors.

    Transferred/suspended/terminated historical links must not all appear in the
    anchor management "所属团" column. Active/suspended links are current; when
    there is none, keep the most recent terminated/transferred link.
    """
    if not links:
        return []
    current = [
        link for link in links
        if link.status in {"active", "suspended"} or link.is_active
    ]
    if current:
        return current
    return [
        max(
            links,
            key=lambda link: (
                link.left_at or link.joined_at or date.min,
                link.joined_at or date.min,
            ),
        )
    ]


def list_anchors(
    session: Session, tenant_key: str, accessible_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    anchors = session.scalars(
        select(AnchorModel).where(AnchorModel.tenant_key == tenant_key).order_by(AnchorModel.stage_name)
    ).all()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    team_by_id = {team.team_id: team for team in teams}
    links = session.scalars(
        select(TeamAnchorModel).where(TeamAnchorModel.tenant_key == tenant_key)
    ).all()
    links_by_anchor: dict[str, list[TeamAnchorModel]] = {}
    for link in links:
        links_by_anchor.setdefault(link.anchor_id, []).append(link)
    result = []
    for anchor in anchors:
        anchor_links = _visible_anchor_links(links_by_anchor.get(anchor.anchor_id, []))
        if accessible_ids is not None:
            anchor_links = [link for link in anchor_links if link.team_id in accessible_ids]
            if not anchor_links:
                continue
        team_items = [
            {
                "team_id": link.team_id,
                "name": team_by_id[link.team_id].name if link.team_id in team_by_id else link.team_id,
                "first_live_date": link.first_live_date.isoformat() if link.first_live_date else None,
                "joined_at": link.joined_at.isoformat() if link.joined_at else None,
                "left_at": link.left_at.isoformat() if link.left_at else None,
                "is_active": link.is_active,
                "team_status": link.status,
                "transfer_team_name": (
                    team_by_id[link.transfer_team_id].name
                    if link.transfer_team_id in team_by_id else None
                ),
            }
            for link in anchor_links
        ]
        result.append(_anchor_to_dict(anchor, team_items))
    return result


def create_anchor(
    session: Session, tenant_key: str, payload: AnchorCreateRequest, actor: UserModel
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    if payload.status not in ANCHOR_STATUSES:
        _fail(400, "主播状态不合法")
    if payload.gender not in GENDERS:
        _fail(400, "主播性别不合法")
    if payload.first_live_date and payload.first_live_date > date.today():
        _fail(400, "首播日期不能晚于今天")
    anchor = AnchorModel(
        tenant_key=tenant_key,
        anchor_id=new_id("anc"),
        stage_name=payload.stage_name.strip(),
        real_name=(payload.real_name or "").strip() or None,
        gender=payload.gender,
        photo_data=_clean_photo(payload.photo) if payload.photo else None,
        first_live_date=payload.first_live_date,
        aliases=_clean_aliases(payload.aliases),
        status=payload.status,
    )
    session.add(anchor)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        resource_type="anchor",
        resource_id=anchor.anchor_id,
        detail={"created": {"stage_name": anchor.stage_name}},
    )
    session.commit()
    return _anchor_to_dict(anchor, [])


def update_anchor(
    session: Session,
    tenant_key: str,
    anchor_id: str,
    payload: AnchorUpdateRequest,
    *,
    fields_set: set[str],
    actor: UserModel,
) -> dict[str, Any]:
    anchor = _anchor_or_404(session, tenant_key, anchor_id)
    before: dict[str, Any] = {}
    if "stage_name" in fields_set and payload.stage_name is not None:
        before["stage_name"] = anchor.stage_name
        anchor.stage_name = payload.stage_name.strip()
    if "real_name" in fields_set:
        before["real_name"] = anchor.real_name
        anchor.real_name = (payload.real_name or "").strip() or None
    if "gender" in fields_set and payload.gender is not None:
        if payload.gender not in GENDERS:
            _fail(400, "主播性别不合法")
        before["gender"] = anchor.gender
        anchor.gender = payload.gender
    if "photo_remove" in fields_set and payload.photo_remove:
        before["photo"] = "removed"
        anchor.photo_data = None
    elif "photo" in fields_set and payload.photo is not None:
        before["photo"] = "updated"
        anchor.photo_data = _clean_photo(payload.photo)
    if "first_live_date" in fields_set:
        if payload.first_live_date and payload.first_live_date > date.today():
            _fail(400, "首播日期不能晚于今天")
        before["first_live_date"] = anchor.first_live_date.isoformat() if anchor.first_live_date else None
        anchor.first_live_date = payload.first_live_date
    if "aliases" in fields_set and payload.aliases is not None:
        before["aliases"] = list(anchor.aliases or [])
        anchor.aliases = _clean_aliases(payload.aliases)
    if "status" in fields_set and payload.status is not None:
        if payload.status not in ANCHOR_STATUSES:
            _fail(400, "主播状态不合法")
        before["status"] = anchor.status
        anchor.status = payload.status
    if before:
        record_audit(
            session,
            tenant_key=tenant_key,
            action="manage",
            actor=actor,
            dataset="anchors",
            resource_type="anchor",
            resource_id=anchor.anchor_id,
            detail={"before": before},
        )
    session.commit()
    return _anchor_to_dict(anchor, [])


def add_team_anchor(
    session: Session,
    tenant_key: str,
    team_id: str,
    payload: TeamAnchorCreateRequest,
    actor: UserModel,
) -> dict[str, Any]:
    _team_or_404(session, tenant_key, team_id)
    anchor = _anchor_or_404(session, tenant_key, payload.anchor_id)
    if payload.first_live_date and payload.first_live_date > date.today():
        _fail(400, "首播日期不能晚于今天")
    joined = payload.joined_at or date.today()
    if payload.first_live_date and payload.first_live_date > joined:
        _fail(400, "首播日期不能晚于加入日期")
    if payload.first_live_date and anchor.first_live_date is None:
        # 兼容旧接口：团队接口传入的首播日期同步到主播档案。
        anchor.first_live_date = payload.first_live_date
    link = session.get(TeamAnchorModel, (tenant_key, team_id, payload.anchor_id))
    new_status = "active" if payload.is_active else "terminated"
    if link is None:
        link = TeamAnchorModel(
            tenant_key=tenant_key,
            team_id=team_id,
            anchor_id=payload.anchor_id,
            first_live_date=payload.first_live_date,
            joined_at=joined,
            is_active=payload.is_active,
            status=new_status,
            left_at=None if payload.is_active else date.today(),
        )
        session.add(link)
    else:
        if link.status == "transferred" and payload.is_active:
            link.transfer_team_id = None
        link.first_live_date = payload.first_live_date
        link.joined_at = joined
        link.is_active = payload.is_active
        link.status = new_status
        link.left_at = None if payload.is_active else (link.left_at or date.today())
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        team_id=team_id,
        resource_type="team_anchor",
        resource_id=payload.anchor_id,
        detail={"team_id": team_id, "first_live_date": str(payload.first_live_date)},
    )
    session.commit()
    return team_detail(session, tenant_key, team_id)


def update_team_anchor(
    session: Session,
    tenant_key: str,
    team_id: str,
    anchor_id: str,
    payload: TeamAnchorUpdateRequest,
    *,
    fields_set: set[str],
    actor: UserModel,
) -> dict[str, Any]:
    _team_or_404(session, tenant_key, team_id)
    anchor = _anchor_or_404(session, tenant_key, anchor_id)
    link = session.get(TeamAnchorModel, (tenant_key, team_id, anchor_id))
    if link is None:
        _fail(404, "该主播不在团内")
    if "first_live_date" in fields_set:
        if payload.first_live_date and payload.first_live_date > date.today():
            _fail(400, "首播日期不能晚于今天")
        if payload.first_live_date and anchor.first_live_date is None:
            anchor.first_live_date = payload.first_live_date
        link.first_live_date = payload.first_live_date
    if "joined_at" in fields_set and payload.joined_at is not None:
        link.joined_at = payload.joined_at
    status_changed = False
    if "status" in fields_set and payload.status is not None:
        if payload.status not in {"active", "suspended", "terminated"}:
            _fail(400, "在团状态只能设置为 在团、停播 或 解约")
        if link.status == "transferred" and payload.status != "transferred":
            _fail(400, "已换团的主播关系不能直接修改状态")
        status_changed = payload.status != link.status
        link.status = payload.status
    if "is_active" in fields_set and payload.is_active is not None:
        if link.status == "transferred":
            _fail(400, "已换团的主播关系不能直接修改状态")
        if payload.is_active:
            status_changed = status_changed or link.status != "active"
            link.status = "active"
        elif link.status == "active":
            link.status = "terminated"
            status_changed = True
    if status_changed:
        link.is_active = link.status == "active"
        if link.status == "active":
            link.left_at = None
            link.transfer_team_id = None
        elif link.left_at is None:
            link.left_at = date.today()
    if "left_at" in fields_set and payload.left_at is not None and link.status != "active":
        link.left_at = payload.left_at
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        team_id=team_id,
        resource_type="team_anchor",
        resource_id=anchor_id,
        detail={
            "active": link.is_active, "status": link.status, "left_at": str(link.left_at),
        },
    )
    session.commit()
    return team_detail(session, tenant_key, team_id)


def transfer_team_anchor(
    session: Session,
    tenant_key: str,
    team_id: str,
    anchor_id: str,
    to_team_id: str,
    actor: UserModel,
) -> dict[str, Any]:
    if actor.role not in ADMIN_ROLES or actor.status != "active":
        _fail(403, "仅总监和运营主管可以换团")
    _team_or_404(session, tenant_key, team_id)
    _anchor_or_404(session, tenant_key, anchor_id)
    link = session.get(TeamAnchorModel, (tenant_key, team_id, anchor_id))
    if link is None:
        _fail(404, "该主播不在团内")
    if not link.is_active or link.status != "active":
        _fail(400, "只有状态为“在团”的主播可以换团")
    if to_team_id == team_id:
        _fail(400, "目标团不能是当前团")
    target = _team_or_404(session, tenant_key, to_team_id)
    if not target.active:
        _fail(400, "目标团已停用")
    if actor.role == "supervisor" and to_team_id not in accessible_team_ids(session, actor):
        _fail(403, "运营主管只能将主播更换到自己管辖的团")
    existing = session.get(TeamAnchorModel, (tenant_key, to_team_id, anchor_id))
    if existing is not None and existing.is_active:
        _fail(400, "该主播已在目标团")
    today = date.today()
    link.status = "transferred"
    link.transfer_team_id = to_team_id
    link.is_active = False
    link.left_at = today
    if existing is None:
        session.add(TeamAnchorModel(
            tenant_key=tenant_key,
            team_id=to_team_id,
            anchor_id=anchor_id,
            first_live_date=None,
            joined_at=today,
            is_active=True,
            status="active",
        ))
    else:
        existing.status = "active"
        existing.is_active = True
        existing.left_at = None
        existing.transfer_team_id = None
        existing.joined_at = today
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        team_id=team_id,
        resource_type="team_anchor",
        resource_id=anchor_id,
        detail={
            "action": "transfer", "from_team_id": team_id, "to_team_id": to_team_id,
            "transfer_date": today.isoformat(),
        },
    )
    session.commit()
    return team_detail(session, tenant_key, team_id)


def list_pending_mappings(
    session: Session, tenant_key: str, accessible_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    query = select(AnchorPerformanceDailyModel).where(
        AnchorPerformanceDailyModel.tenant_key == tenant_key,
        AnchorPerformanceDailyModel.anchor_id.is_(None),
    )
    if accessible_ids is not None:
        if not accessible_ids:
            return []
        query = query.where(AnchorPerformanceDailyModel.team_id.in_(accessible_ids))
    rows = session.scalars(
        query.order_by(
            AnchorPerformanceDailyModel.biz_date.desc(),
            AnchorPerformanceDailyModel.team_id,
            AnchorPerformanceDailyModel.anchor_raw_name,
        )
    ).all()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    names = {team.team_id: team.name for team in teams}
    return [
        {
            "id": row.id,
            "team_id": row.team_id,
            "team_name": names.get(row.team_id, row.team_id),
            "biz_date": row.biz_date.isoformat(),
            "anchor_raw_name": row.anchor_raw_name,
            "is_main_account": row.is_main_account,
            "wave": row.wave,
            "source_artifact_id": row.source_artifact_id,
        }
        for row in rows
    ]


def _append_alias(session: Session, anchor: AnchorModel, raw_name: str) -> None:
    aliases = list(anchor.aliases or [])
    if raw_name not in aliases:
        aliases.append(raw_name)
        anchor.aliases = aliases


def confirm_mapping(
    session: Session, tenant_key: str, payload: AnchorMappingConfirmRequest, actor: UserModel
) -> dict[str, Any]:
    _team_or_404(session, tenant_key, payload.team_id)
    anchor = _anchor_or_404(session, tenant_key, payload.anchor_id)
    link = session.get(TeamAnchorModel, (tenant_key, payload.team_id, anchor.anchor_id))
    if link is None:
        _fail(400, "该主播未加入该团，请先在团队详情添加主播")
    rows = session.scalars(
        select(AnchorPerformanceDailyModel).where(
            AnchorPerformanceDailyModel.tenant_key == tenant_key,
            AnchorPerformanceDailyModel.team_id == payload.team_id,
            AnchorPerformanceDailyModel.anchor_raw_name == payload.anchor_raw_name,
            AnchorPerformanceDailyModel.anchor_id.is_(None),
        )
    ).all()
    if not rows:
        _fail(404, "没有待确认的映射记录")
    for row in rows:
        row.anchor_id = anchor.anchor_id
    _append_alias(session, anchor, payload.anchor_raw_name)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        team_id=payload.team_id,
        resource_type="anchor_mapping",
        resource_id=anchor.anchor_id,
        detail={"anchor_raw_name": payload.anchor_raw_name, "rows": len(rows)},
    )
    session.commit()
    return {
        "matched": len(rows),
        "anchor_id": anchor.anchor_id,
        "anchor_raw_name": payload.anchor_raw_name,
        "team_id": payload.team_id,
    }


def create_anchor_from_mapping(
    session: Session, tenant_key: str, payload: AnchorMappingNewRequest, actor: UserModel
) -> dict[str, Any]:
    _team_or_404(session, tenant_key, payload.team_id)
    rows = session.scalars(
        select(AnchorPerformanceDailyModel).where(
            AnchorPerformanceDailyModel.tenant_key == tenant_key,
            AnchorPerformanceDailyModel.team_id == payload.team_id,
            AnchorPerformanceDailyModel.anchor_raw_name == payload.anchor_raw_name,
            AnchorPerformanceDailyModel.anchor_id.is_(None),
        )
    ).all()
    if not rows:
        _fail(404, "没有待确认的映射记录")
    anchor = AnchorModel(
        tenant_key=tenant_key,
        anchor_id=new_id("anc"),
        stage_name=payload.stage_name.strip(),
        real_name=(payload.real_name or "").strip() or None,
        aliases=[payload.anchor_raw_name],
        status="active",
    )
    session.add(anchor)
    link = session.get(TeamAnchorModel, (tenant_key, payload.team_id, anchor.anchor_id))
    if link is None:
        session.add(
            TeamAnchorModel(
                tenant_key=tenant_key,
                team_id=payload.team_id,
                anchor_id=anchor.anchor_id,
                first_live_date=None,
                joined_at=date.today(),
                is_active=True,
            )
        )
    for row in rows:
        row.anchor_id = anchor.anchor_id
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        team_id=payload.team_id,
        resource_type="anchor",
        resource_id=anchor.anchor_id,
        detail={"created_from_mapping": payload.anchor_raw_name, "rows": len(rows)},
    )
    session.commit()
    return {
        "matched": len(rows),
        "anchor": _anchor_to_dict(anchor, []),
    }


def create_grant(
    session: Session,
    tenant_key: str,
    user_id: str,
    payload: GrantCreateRequest,
    actor: UserModel,
) -> dict[str, Any]:
    target = _user_or_404(session, tenant_key, user_id)
    if target.role == "director":
        _fail(400, "总监拥有全部权限，无需单独授权")
    if target.role != "operator":
        _fail(400, "只有运营可以配置权限")
    if target.status != "active":
        _fail(400, "不能给已停用的用户授权")
    if payload.dataset not in DATASETS:
        _fail(400, "未知的数据集")
    actions = list(dict.fromkeys(payload.actions))
    if not actions or any(action not in ACTIONS for action in actions):
        _fail(400, "动作不合法")
    if payload.team_scope_mode not in TEAM_SCOPE_MODES:
        _fail(400, "团队范围模式不合法")
    team_ids = list(dict.fromkeys(payload.team_ids))
    if payload.team_scope_mode == "teams":
        if not team_ids:
            _fail(400, "指定团模式必须选择至少一个团")
        existing_ids = set(
            session.scalars(
                select(PiTeamModel.team_id).where(
                    PiTeamModel.tenant_key == tenant_key,
                    PiTeamModel.team_id.in_(team_ids),
                )
            ).all()
        )
        if set(team_ids) - existing_ids:
            _fail(400, "指定的团不存在")
    else:
        team_ids = []
    grant = PermissionGrantModel(
        grant_id=str(uuid.uuid4()),
        tenant_key=tenant_key,
        subject_type="user",
        subject_id=target.user_id,
        dataset=payload.dataset,
        actions=actions,
        team_scope_mode=payload.team_scope_mode,
        team_ids=team_ids,
        active=True,
        created_by=actor.user_id,
    )
    session.add(grant)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="permission_grant",
        resource_id=grant.grant_id,
        detail={
            "subject_id": target.user_id,
            "dataset": grant.dataset,
            "actions": grant.actions,
            "team_scope_mode": grant.team_scope_mode,
            "team_ids": grant.team_ids,
        },
    )
    session.commit()
    return _grant_to_dict(grant)


def list_grants(session: Session, tenant_key: str, user_id: str) -> list[dict[str, Any]]:
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == tenant_key,
            PermissionGrantModel.subject_type == "user",
            PermissionGrantModel.subject_id == user_id,
        ).order_by(PermissionGrantModel.created_at)
    ).all()
    return [_grant_to_dict(grant) for grant in grants]


def effective_permissions(session: Session, user: UserModel) -> dict[str, Any]:
    if user.role == "director":
        return {
            "user_id": user.user_id,
            "role": user.role,
            "director": True,
            "defaults": {},
            "grants": [],
            "team_scope_default": "all",
        }
    return {
        "user_id": user.user_id,
        "role": user.role,
        "director": False,
        "defaults": {key: list(value) for key, value in DEFAULT_OPERATOR_PERMISSIONS.items()},
        "grants": list_grants(session, user.tenant_key, user.user_id),
        "team_scope_default": "owned",
    }


def update_grant(
    session: Session,
    tenant_key: str,
    grant_id: str,
    payload: GrantUpdateRequest,
    *,
    fields_set: set[str],
    actor: UserModel,
) -> dict[str, Any]:
    grant = session.get(PermissionGrantModel, grant_id)
    if grant is None or grant.tenant_key != tenant_key:
        _fail(404, "授权记录不存在")
    before: dict[str, Any] = {}
    if "actions" in fields_set and payload.actions is not None:
        actions = list(dict.fromkeys(payload.actions))
        if not actions or any(action not in ACTIONS for action in actions):
            _fail(400, "动作不合法")
        before["actions"] = list(grant.actions or [])
        grant.actions = actions
    if "team_scope_mode" in fields_set and payload.team_scope_mode is not None:
        if payload.team_scope_mode not in TEAM_SCOPE_MODES:
            _fail(400, "团队范围模式不合法")
        before["team_scope_mode"] = grant.team_scope_mode
        grant.team_scope_mode = payload.team_scope_mode
    if "team_ids" in fields_set and payload.team_ids is not None:
        team_ids = list(dict.fromkeys(payload.team_ids))
        if grant.team_scope_mode == "teams" and not team_ids:
            _fail(400, "指定团模式必须选择至少一个团")
        if team_ids:
            existing_ids = set(
                session.scalars(
                    select(PiTeamModel.team_id).where(
                        PiTeamModel.tenant_key == tenant_key,
                        PiTeamModel.team_id.in_(team_ids),
                    )
                ).all()
            )
            if set(team_ids) - existing_ids:
                _fail(400, "指定的团不存在")
        before["team_ids"] = list(grant.team_ids or [])
        grant.team_ids = team_ids if grant.team_scope_mode == "teams" else []
    if "active" in fields_set and payload.active is not None:
        before["active"] = grant.active
        grant.active = payload.active
    if before:
        record_audit(
            session,
            tenant_key=tenant_key,
            action="manage",
            actor=actor,
            dataset="config",
            resource_type="permission_grant",
            resource_id=grant.grant_id,
            detail={"before": before},
        )
    session.commit()
    return _grant_to_dict(grant)


def delete_grant(session: Session, tenant_key: str, grant_id: str, actor: UserModel) -> dict[str, Any]:
    grant = session.get(PermissionGrantModel, grant_id)
    if grant is None or grant.tenant_key != tenant_key:
        _fail(404, "授权记录不存在")
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="permission_grant",
        resource_id=grant.grant_id,
        detail={"deleted": _grant_to_dict(grant)},
    )
    session.delete(grant)
    session.commit()
    return {"grant_id": grant_id, "deleted": True}


def list_audit_logs(
    session: Session,
    tenant_key: str,
    *,
    limit: int = 100,
    action: str | None = None,
    team_id: str | None = None,
    actor_id: str | None = None,
    decision: str | None = None,
) -> list[dict[str, Any]]:
    query = select(AuditLogModel).where(AuditLogModel.tenant_key == tenant_key)
    if action:
        query = query.where(AuditLogModel.action == action)
    if team_id:
        query = query.where(AuditLogModel.team_id == team_id)
    if actor_id:
        query = query.where(AuditLogModel.actor_id == actor_id)
    if decision:
        query = query.where(AuditLogModel.decision == decision)
    rows = session.scalars(
        query.order_by(AuditLogModel.created_at.desc(), AuditLogModel.id.desc()).limit(min(limit, 500))
    ).all()
    users = session.scalars(
        select(UserModel).where(UserModel.tenant_key == tenant_key)
    ).all()
    names = {user.user_id: user.name for user in users}
    return [
        {
            "id": row.id,
            "tenant_key": row.tenant_key,
            "actor_id": row.actor_id,
            "actor_name": names.get(row.actor_id or "", row.actor_role or ""),
            "actor_role": row.actor_role,
            "team_id": row.team_id,
            "dataset": row.dataset,
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "decision": row.decision,
            "detail": row.detail,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def delete_user(
    session: Session, tenant_key: str, user_id: str, actor: UserModel
) -> dict[str, Any]:
    user = _user_or_404(session, tenant_key, user_id)
    if user.user_id == actor.user_id:
        _fail(400, "不能删除自己")
    if user.role == "director":
        _fail(403, "总监账号请由平台管理员处理")
    _require_manage_user(actor, user)
    if user.role == "supervisor":
        managed = session.scalars(
            select(UserModel).where(
                UserModel.tenant_key == tenant_key,
                UserModel.manager_id == user.user_id,
                UserModel.role == "operator",
                UserModel.status == "active",
            )
        ).first()
        if managed is not None:
            _fail(400, "该运营主管仍管辖运营，请先转交")
    owned = session.scalars(
        select(PiTeamModel).where(
            PiTeamModel.tenant_key == tenant_key,
            PiTeamModel.owner_operator_id == user.user_id,
        )
    ).first()
    if owned is not None:
        _fail(400, "该用户仍是团队负责人，请先转交负责人")
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == tenant_key,
            PermissionGrantModel.subject_type == "user",
            PermissionGrantModel.subject_id == user.user_id,
        )
    ).all()
    grant_ids = [grant.grant_id for grant in grants]
    for grant in grants:
        session.delete(grant)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="delete",
        actor=actor,
        dataset="config",
        resource_type="user",
        resource_id=user.user_id,
        detail={"name": user.name, "role": user.role, "deleted_grants": grant_ids},
    )
    session.delete(user)
    session.commit()
    return {"user_id": user_id, "deleted": True}


def authenticate_user_by_open_id(
    session: Session, tenant_key: str, open_id: str
) -> UserModel | None:
    return session.scalars(
        select(UserModel).where(
            UserModel.tenant_key == tenant_key,
            UserModel.feishu_open_id == open_id,
            UserModel.status == "active",
        )
    ).first()


def list_chats(client: FeishuAdminClient) -> list[dict[str, Any]]:
    try:
        return client.list_chats()
    except Exception as exc:  # noqa: BLE001 - external API boundary
        _fail(
            502,
            f"获取飞书群列表失败：{exc}。请确认应用已开通群信息读取权限"
            "（im:chat:readonly / im:chat / im:chat.group_info:readonly 任一），"
            "且机器人已在目标群内。",
        )


def list_feishu_users(client: FeishuAdminClient, query: str = "") -> list[dict[str, Any]]:
    try:
        users = client.list_contact_users()
    except Exception as exc:  # noqa: BLE001 - external API boundary
        _fail(
            502,
            f"读取飞书通讯录失败：{exc}。请确认应用已开通通讯录读取权限"
            "（如 contact:user.base:readonly、contact:department.base:readonly），"
            "通讯录权限范围覆盖相关员工，并已发布应用版本。",
        )
    keyword = query.strip().lower()
    if keyword:
        users = [
            item for item in users
            if keyword in item["name"].lower() or keyword in item["open_id"].lower()
        ]
    return users[:200]


def send_test_message(client: FeishuAdminClient, chat_id: str) -> dict[str, Any]:
    try:
        return client.send_text(chat_id, "运营后台测试消息：机器人与群绑定正常。")
    except Exception as exc:  # noqa: BLE001 - external API boundary
        _fail(502, f"发送测试消息失败：{exc}")


def decide_support_cycle(
    session: Session,
    tenant_key: str,
    *,
    team_id: str,
    anchor_id: str,
    cycle_no: int,
    approve: bool,
    actor: UserModel,
) -> dict[str, Any]:
    if actor.role != "director" or actor.status != "active":
        _fail(403, "仅在职总监可以审批扶持档位")
    cycle = session.scalars(
        select(SupportCycleModel).where(
            SupportCycleModel.tenant_key == tenant_key,
            SupportCycleModel.team_id == team_id,
            SupportCycleModel.anchor_id == anchor_id,
            SupportCycleModel.cycle_no == cycle_no,
        )
    ).first()
    if cycle is None:
        _fail(404, "扶持周期不存在")
    if cycle.status != "pending_approval":
        return {
            "status": cycle.status,
            "already_decided": True,
            "message": "该扶持周期已经处理过了",
        }
    cycle.status = "approved" if approve else "rejected"
    cycle.approver_id = actor.user_id
    cycle.approved_at = datetime.now(UTC).replace(tzinfo=None)
    record_audit(
        session,
        tenant_key=tenant_key,
        action="approve" if approve else "reject",
        actor=actor,
        dataset="anchor_support",
        team_id=team_id,
        resource_type="support_cycle",
        resource_id=f"{team_id}:{anchor_id}:{cycle_no}",
        detail={
            "approve": approve,
            "support_amount": float(cycle.support_amount),
            "tier": cycle.tier,
            "cycle_no": cycle_no,
            "anchor_id": anchor_id,
        },
    )
    session.commit()
    return {
        "status": cycle.status,
        "already_decided": False,
        "message": "已通过扶持档位审批" if approve else "已驳回扶持档位审批",
    }


def sensitive_permission_state(session: Session, user: UserModel) -> dict[str, bool]:
    if user.role == "director":
        return {dataset: True for dataset in SENSITIVE_DATASETS}
    if user.role != "operator":
        return {dataset: False for dataset in SENSITIVE_DATASETS}
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == user.tenant_key,
            PermissionGrantModel.subject_type == "user",
            PermissionGrantModel.subject_id == user.user_id,
            PermissionGrantModel.dataset.in_(list(SENSITIVE_DATASETS)),
            PermissionGrantModel.active.is_(True),
        )
    ).all()
    return {
        dataset: any(
            grant.dataset == dataset and "read" in (grant.actions or [])
            for grant in grants
        )
        for dataset in SENSITIVE_DATASETS
    }


def set_sensitive_permissions(
    session: Session,
    tenant_key: str,
    user_id: str,
    flags: dict[str, bool],
    actor: UserModel,
) -> dict[str, Any]:
    target = _user_or_404(session, tenant_key, user_id)
    if actor.status != "active":
        _fail(403, "账号不可用")
    if actor.role == "supervisor":
        if target.user_id == actor.user_id:
            _fail(403, "运营主管不能修改自身的权限")
        if target.role != "operator" or target.manager_id != actor.user_id:
            _fail(403, "运营主管只能管理自己管辖运营的权限")
    elif actor.role != "director":
        _fail(403, "仅总监和运营主管可以配置敏感权限")
    if target.role == "director":
        _fail(400, "总监拥有全部权限，无需配置敏感权限")
    if target.role != "operator":
        _fail(400, "只有运营可以配置敏感权限")
    if target.status != "active":
        _fail(400, "不能给已停用的用户配置权限")
    changed: dict[str, Any] = {}
    for dataset, enabled in flags.items():
        if dataset not in SENSITIVE_DATASETS:
            _fail(400, "未知的敏感数据集")
        grants = session.scalars(
            select(PermissionGrantModel).where(
                PermissionGrantModel.tenant_key == tenant_key,
                PermissionGrantModel.subject_type == "user",
                PermissionGrantModel.subject_id == target.user_id,
                PermissionGrantModel.dataset == dataset,
            )
        ).all()
        if enabled:
            if not grants:
                grant = PermissionGrantModel(
                    grant_id=str(uuid.uuid4()),
                    tenant_key=tenant_key,
                    subject_type="user",
                    subject_id=target.user_id,
                    dataset=dataset,
                    actions=list(SENSITIVE_ACTIONS),
                    team_scope_mode="owned",
                    team_ids=[],
                    active=True,
                    created_by=actor.user_id,
                )
                session.add(grant)
                changed[dataset] = "enabled"
            else:
                keep = grants[0]
                keep.actions = sorted(set(keep.actions or []) | set(SENSITIVE_ACTIONS))
                keep.team_scope_mode = "owned"
                keep.team_ids = []
                keep.active = True
                for extra in grants[1:]:
                    session.delete(extra)
                changed[dataset] = "enabled"
        else:
            for grant in grants:
                session.delete(grant)
            changed[dataset] = "disabled"
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="user",
        resource_id=target.user_id,
        detail={"sensitive_permissions": changed},
    )
    session.commit()
    return {
        "user_id": target.user_id,
        "role": target.role,
        "permissions": sensitive_permission_state(session, target),
    }


def list_operator_sensitive_permissions(
    session: Session, tenant_key: str, manager_id: str | None = None,
) -> list[dict[str, Any]]:
    query = select(UserModel).where(
        UserModel.tenant_key == tenant_key,
        UserModel.role == "operator",
    )
    if manager_id is not None:
        query = query.where(UserModel.manager_id == manager_id)
    users = session.scalars(query.order_by(UserModel.created_at)).all()
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    grants = session.scalars(
        select(PermissionGrantModel).where(
            PermissionGrantModel.tenant_key == tenant_key,
            PermissionGrantModel.subject_type == "user",
            PermissionGrantModel.dataset.in_(list(SENSITIVE_DATASETS)),
            PermissionGrantModel.active.is_(True),
        )
    ).all()
    result: list[dict[str, Any]] = []
    for user in users:
        item = _user_to_dict(user, list(teams))
        item["permissions"] = {
            dataset: any(
                grant.subject_id == user.user_id
                and grant.dataset == dataset
                and "read" in (grant.actions or [])
                for grant in grants
            )
            for dataset in SENSITIVE_DATASETS
        }
        result.append(item)
    return result


def dashboard_overview(
    session: Session, user: UserModel, today: date,
) -> dict[str, Any]:
    tenant_key = user.tenant_key
    accessible = set(accessible_team_ids(session, user))
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key).order_by(PiTeamModel.name)
    ).all()
    team_names = {team.team_id: team.name for team in teams}
    anchors = session.scalars(
        select(AnchorModel).where(AnchorModel.tenant_key == tenant_key)
    ).all()
    anchor_names = {anchor.anchor_id: anchor.stage_name for anchor in anchors}

    month_start = today.replace(day=1)
    if today.month == 12:
        month_end = date(today.year + 1, 1, 1) - timedelta(days=1)
    else:
        month_end = date(today.year, today.month + 1, 1) - timedelta(days=1)
    performance: list[dict[str, Any]] = []
    for team in teams:
        if team.team_id not in accessible:
            continue
        if not can(session, user, "performance", "read", team.team_id):
            continue
        total = session.scalar(
            select(func.coalesce(func.sum(PerformanceDailySummaryModel.total_wave), 0)).where(
                PerformanceDailySummaryModel.tenant_key == tenant_key,
                PerformanceDailySummaryModel.team_id == team.team_id,
                PerformanceDailySummaryModel.biz_date >= month_start,
                PerformanceDailySummaryModel.biz_date <= month_end,
            )
        )
        total_wave = int(total or 0)
        target = team.guarantee_sound_waves
        performance.append({
            "team_id": team.team_id,
            "team_name": team.name,
            "total_wave": total_wave,
            "target_wave": target,
            "completion_rate": (total_wave / target) if target else None,
        })

    alerts: list[dict[str, Any]] = []
    for cycle in session.scalars(
        select(SupportCycleModel).where(
            SupportCycleModel.tenant_key == tenant_key,
            SupportCycleModel.status == "pending_approval",
        ).order_by(SupportCycleModel.cycle_end.desc())
    ).all():
        if (
            cycle.team_id not in accessible
            or not can(session, user, "anchor_support", "read", cycle.team_id)
        ):
            continue
        alerts.append({
            "kind": "support_approval",
            "level": "high",
            "team_id": cycle.team_id,
            "team_name": team_names.get(cycle.team_id, cycle.team_id),
            "anchor_name": anchor_names.get(cycle.anchor_id, cycle.anchor_id),
            "title": "扶持档位待审批",
            "detail": (
                f"第 {cycle.cycle_no} 周期 · "
                f"{TIER_LABELS.get(cycle.tier, cycle.tier)} · "
                f"{float(cycle.support_amount or 0):,.0f} 元 · "
                f"音浪 {int(cycle.wave_total or 0):,}"
            ),
            "date": cycle.cycle_end.isoformat(),
        })

    seen_reviews: set[tuple[str, str, int]] = set()
    for review in session.scalars(
        select(ReviewDecisionModel).where(
            ReviewDecisionModel.tenant_key == tenant_key,
            ReviewDecisionModel.result == "elimination_hint",
        ).order_by(ReviewDecisionModel.biz_date.desc())
    ).all():
        key = (review.team_id, review.anchor_id, review.window_day)
        if key in seen_reviews:
            continue
        seen_reviews.add(key)
        if (
            review.team_id not in accessible
            or not can(session, user, "anchor_support", "read", review.team_id)
        ):
            continue
        alerts.append({
            "kind": "review_elimination",
            "level": "high",
            "team_id": review.team_id,
            "team_name": team_names.get(review.team_id, review.team_id),
            "anchor_name": anchor_names.get(review.anchor_id, review.anchor_id),
            "title": f"{review.window_day} 天研判淘汰提示",
            "detail": review.reason or "近 7 日表现未达要求，请关注",
            "date": review.biz_date.isoformat(),
        })

    if user.role == "director":
        for alert in session.scalars(
            select(AlertModel).where(
                AlertModel.tenant_key == tenant_key,
                AlertModel.status == "open",
            ).order_by(
                AlertModel.created_at.desc()
            ).limit(10)
        ).all():
            payload = alert.payload or {}
            alerts.append({
                "kind": "alert",
                "level": alert.risk_level or "medium",
                "team_id": None,
                "team_name": "—",
                "anchor_name": None,
                "title": f"运营告警 · {alert.skill_name}",
                "detail": str(
                    payload.get("violation_type") or payload.get("reason")
                    or payload.get("action") or alert.subject_id or "请及时复核"
                ),
                "date": alert.created_at.date().isoformat() if alert.created_at else "",
            })
    alerts.sort(key=lambda item: item.get("date") or "", reverse=True)
    alerts.sort(key=lambda item: 0 if item["level"] == "high" else 1 if item["level"] == "medium" else 2)

    missing_day = today - timedelta(days=1)
    missing_teams: list[dict[str, Any]] = []
    for team in teams:
        if team.team_id not in accessible:
            continue
        if not can(session, user, "sessions", "read", team.team_id):
            continue
        required, _ = submission_snapshot(session, team, missing_day)
        missing = {group: types for group, types in required.items() if types}
        if not missing:
            continue
        missing_teams.append({
            "team_id": team.team_id,
            "team_name": team.name,
            "groups": [
                {
                    "group": group,
                    "label": GROUP_LABELS.get(group, group),
                    "types": [ARTIFACT_LABELS.get(kind, kind) for kind in types],
                }
                for group, types in sorted(missing.items())
            ],
        })

    return {
        "month": f"{today.year}-{today.month:02d}",
        "performance": performance,
        "alerts": alerts[:30],
        "missing": {"date": missing_day.isoformat(), "teams": missing_teams},
    }


ANCHOR_IMPORT_HEADERS = ["艺名", "真实姓名", "性别", "状态", "所属团", "首播日期"]
ANCHOR_IMPORT_HEADER_ALIASES = {
    "艺名": "艺名",
    "主播艺名": "艺名",
    "真实姓名": "真实姓名",
    "姓名": "真实姓名",
    "性别": "性别",
    "状态": "状态",
    "主播状态": "状态",
    "所属团": "所属团",
    "团队": "所属团",
    "首播日期": "首播日期",
    "首播时间": "首播日期",
    "照片URL": "照片URL",
    "照片": "照片URL",
    "主播照片": "照片URL",
}


def build_anchor_import_template() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "主播导入"
    sheet.append(ANCHOR_IMPORT_HEADERS)
    widths = [18, 16, 12, 14, 28, 14]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[chr(64 + index)].width = width
    for row in range(2, 2001):
        sheet.cell(row=row, column=6).number_format = "yyyy-mm-dd"
    gender_validation = DataValidation(
        type="list", formula1='"男,女"', allow_blank=True,
        showDropDown=False, showErrorMessage=True, showInputMessage=True,
        promptTitle="性别", prompt="请从下拉中选择：男 / 女",
        errorTitle="性别填写有误", error="性别只能填写 男 或 女",
    )
    status_validation = DataValidation(
        type="list", formula1='"试播,在播,停播,解约"', allow_blank=True,
        showDropDown=False, showErrorMessage=True, showInputMessage=True,
        promptTitle="状态", prompt="请从下拉中选择：试播 / 在播 / 停播 / 解约",
        errorTitle="状态填写有误", error="状态只能填写 试播、在播、停播、解约",
    )
    sheet.add_data_validation(gender_validation)
    sheet.add_data_validation(status_validation)
    gender_validation.add("C2:C2000")
    status_validation.add("D2:D2000")
    options = workbook.create_sheet("选项")
    options.append(["性别选项", "状态选项"])
    for gender, status in zip(
        ["男", "女", "", ""], ["试播", "在播", "停播", "解约"], strict=False,
    ):
        options.append([gender, status])
    options.column_dimensions["A"].width = 14
    options.column_dimensions["B"].width = 14
    guide = workbook.create_sheet("填写说明")
    guide.append(["字段", "说明"])
    for row in [
        ["艺名", "必填。已存在相同艺名的主播会更新资料；不存在则新建。"],
        ["真实姓名", "选填。"],
        ["性别", "从下拉枚举选择：男 / 女；新建主播必填，更新时留空表示不修改。"],
        ["状态", "从下拉枚举选择：试播 / 在播 / 停播 / 解约；新建时留空默认“试播”。"],
        ["所属团", "选填。多个团队用中文顿号、逗号或斜杠分隔；只加入所列团队，不移除已有团队。"],
        ["首播日期", "选填，格式 YYYY-MM-DD。写入主播档案的首播日期；留空表示不修改。"],
        ["照片", "Excel 模板不含照片字段。如需照片，请在批量导入时一起选择图片文件（文件名=艺名），或在主播管理中单独上传。"],
        ["导入规则", "按艺名匹配已有主播并更新；同一次导入中重复艺名按最后一行生效。"],
    ]:
        guide.append(row)
    guide.column_dimensions["A"].width = 16
    guide.column_dimensions["B"].width = 80
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _import_header(value: object) -> str:
    key = re.sub(r"\s+", "", str(value or "").strip())
    return ANCHOR_IMPORT_HEADER_ALIASES.get(key, key)


def _import_bool(value: str) -> str:
    text = value.strip()
    if text in {"男", "male", "M", "m"}:
        return "male"
    if text in {"女", "female", "F", "f"}:
        return "female"
    _fail(400, "性别只能填写 男 或 女")
    raise AssertionError("unreachable")


def _import_status(value: str) -> str:
    text = value.strip()
    mapping = {
        "试播": "trial", "在播": "active", "停播": "suspended", "解约": "terminated",
        "trial": "trial", "active": "active", "suspended": "suspended", "terminated": "terminated",
    }
    status = mapping.get(text)
    if status is None:
        _fail(400, "状态只能填写 试播、在播、停播、解约")
    assert status is not None
    return status


def _import_photo(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    if text.startswith("data:image/"):
        return _clean_photo(text)
    if not text.lower().startswith(("http://", "https://")):
        _fail(400, "照片URL 必须是 http/https 图片地址或 data:image 数据")
    try:
        response = httpx.get(text, timeout=8.0, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        _fail(400, f"照片下载失败：{exc}")
        raise AssertionError("unreachable") from exc
    mime_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
        mime_type = "image/jpeg" if response.content.startswith(b"\xff\xd8") else "image/png"
    if len(response.content) > 2 * 1024 * 1024:
        _fail(400, "主播照片不能超过 2MB")
    encoded = base64.b64encode(response.content).decode("ascii")
    return _clean_photo(f"data:{mime_type};base64,{encoded}")


def _import_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            converted = from_excel(value)
        except Exception:  # noqa: BLE001 - invalid user workbook
            converted = None
        if isinstance(converted, datetime):
            return converted.date()
        if isinstance(converted, date):
            return converted
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%Y年%m月%d日"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    _fail(400, "首播日期格式不正确，请使用 YYYY-MM-DD")
    raise AssertionError("unreachable")


def import_anchors(
    session: Session, tenant_key: str, payload: Any, actor: UserModel,
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    suffix = PurePath(payload.filename).suffix.lower()
    if suffix != ".xlsx":
        _fail(400, "请上传 .xlsx 格式的 Excel 文件")
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except (binascii.Error, ValueError):
        _fail(400, "Excel 文件内容无法识别")
        raise AssertionError("unreachable")
    if len(content) > 5 * 1024 * 1024:
        _fail(400, "导入文件不能超过 5MB")
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - invalid user workbook
        _fail(400, "无法读取 Excel 文件，请使用模板重新填写")
        raise AssertionError("unreachable")
    if not workbook.worksheets:
        _fail(400, "Excel 中没有工作表")
    sheet = workbook.worksheets[0]
    rows = [list(row) for row in sheet.iter_rows(max_col=12, values_only=True)]
    workbook.close()
    header_index = None
    header_map: dict[str, int] = {}
    for index, row in enumerate(rows[:10]):
        mapping = {_import_header(cell): col for col, cell in enumerate(row) if _import_header(cell)}
        if "艺名" in mapping:
            header_index = index
            header_map = mapping
            break
    if header_index is None:
        _fail(400, "Excel 第一行需要包含“艺名”列，请下载模板填写")
    teams = session.scalars(
        select(PiTeamModel).where(PiTeamModel.tenant_key == tenant_key)
    ).all()
    team_lookup: dict[str, PiTeamModel] = {}
    for team in teams:
        team_lookup.setdefault(team.name.casefold(), team)
        for alias in team.aliases or []:
            team_lookup.setdefault(str(alias).casefold(), team)
    anchors = session.scalars(
        select(AnchorModel).where(AnchorModel.tenant_key == tenant_key)
    ).all()
    anchor_by_name: dict[str, AnchorModel] = {}
    for anchor in anchors:
        anchor_by_name.setdefault(anchor.stage_name.strip().casefold(), anchor)
    created = 0
    updated = 0
    errors: list[dict[str, Any]] = []
    imported_anchors: list[AnchorModel] = []

    def cell(row: list[Any], field: str) -> str:
        col = header_map.get(field)
        if col is None or col >= len(row) or row[col] is None:
            return ""
        return str(row[col]).strip()

    def raw_cell(row: list[Any], field: str) -> Any:
        col = header_map.get(field)
        if col is None or col >= len(row):
            return None
        return row[col]

    for row_offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        if row_offset > 2000:
            errors.append({"row": row_offset, "message": "单次最多导入 2000 行，请拆分后重试"})
            break
        if not any(str(value or "").strip() for value in row):
            continue
        try:
            stage_name = cell(row, "艺名")
            if not stage_name:
                _fail(400, "艺名不能为空")
            if len(stage_name) > 128:
                _fail(400, "艺名不能超过 128 个字符")
            real_name = cell(row, "真实姓名") or None
            if real_name and len(real_name) > 128:
                _fail(400, "真实姓名不能超过 128 个字符")
            gender_text = cell(row, "性别")
            status_text = cell(row, "状态")
            team_text = cell(row, "所属团")
            photo_text = cell(row, "照片URL")
            first_live_date = _import_date(raw_cell(row, "首播日期"))
            if first_live_date is not None and first_live_date > date.today():
                _fail(400, "首播日期不能晚于今天")
            team_names = [
                part.strip() for part in re.split(r"[,，、/|]", team_text) if part.strip()
            ]
            matched_teams: list[PiTeamModel] = []
            for team_name in team_names:
                team = team_lookup.get(team_name.casefold())
                if team is None:
                    _fail(400, f"所属团不存在：{team_name}")
                if team not in matched_teams:
                    matched_teams.append(team)
            gender_value = _import_bool(gender_text) if gender_text else None
            status_value = _import_status(status_text) if status_text else None
            photo_data = _import_photo(photo_text) if photo_text else None
            existing = anchor_by_name.get(stage_name.casefold())
            if existing is None:
                if gender_value is None:
                    _fail(400, "新建主播必须填写性别")
                anchor = AnchorModel(
                    tenant_key=tenant_key,
                    anchor_id=new_id("anc"),
                    stage_name=stage_name,
                    real_name=real_name,
                    gender=gender_value,
                    photo_data=photo_data,
                    first_live_date=first_live_date,
                    aliases=[],
                    status=status_value or "trial",
                )
                session.add(anchor)
                anchor_by_name[stage_name.casefold()] = anchor
                created += 1
            else:
                anchor = existing
                if real_name is not None:
                    anchor.real_name = real_name
                if gender_value is not None:
                    anchor.gender = gender_value
                if status_value is not None:
                    anchor.status = status_value
                if photo_data is not None:
                    anchor.photo_data = photo_data
                if first_live_date is not None:
                    anchor.first_live_date = first_live_date
                updated += 1
            for team in matched_teams:
                link = session.get(TeamAnchorModel, (tenant_key, team.team_id, anchor.anchor_id))
                if link is None:
                    session.add(TeamAnchorModel(
                        tenant_key=tenant_key,
                        team_id=team.team_id,
                        anchor_id=anchor.anchor_id,
                        first_live_date=first_live_date,
                        joined_at=datetime.now(UTC).replace(tzinfo=None).date(),
                        is_active=True,
                        status="active",
                    ))
                elif first_live_date is not None:
                    link.first_live_date = first_live_date
            imported_anchors.append(anchor)
        except HTTPException as exc:
            errors.append({"row": row_offset, "message": str(exc.detail)})
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        resource_type="anchor_import",
        resource_id=",".join(anchor.stage_name for anchor in imported_anchors[:5]) or "-",
        detail={"created": created, "updated": updated, "failed": len(errors)},
    )
    session.commit()
    return {
        "created": created,
        "updated": updated,
        "failed": len(errors),
        "errors": errors[:100],
    }


def import_anchor_files(
    session: Session, tenant_key: str, payload: AnchorBatchImportRequest, actor: UserModel,
) -> dict[str, Any]:
    _tenant_or_404(session, tenant_key)
    excel_files = [f for f in payload.files if PurePath(f.filename).suffix.lower() == ".xlsx"]
    image_files = [
        f for f in payload.files
        if PurePath(f.filename).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    ]
    unsupported = [
        f for f in payload.files
        if f not in excel_files and f not in image_files
    ]
    created = 0
    updated = 0
    photos = 0
    failed = len(unsupported)
    errors: list[dict[str, Any]] = [
        {"file": f.filename, "row": None, "message": "仅支持 .xlsx、.jpg、.jpeg、.png、.webp 文件"}
        for f in unsupported
    ]
    for file in excel_files:
        try:
            result = import_anchors(
                session, tenant_key,
                AnchorImportRequest(filename=file.filename, content_base64=file.content_base64 or ""),
                actor,
            )
        except HTTPException as exc:
            failed += 1
            errors.append({"file": file.filename, "row": None, "message": str(exc.detail)})
            continue
        created += result["created"]
        updated += result["updated"]
        failed += result["failed"]
        for error in result["errors"]:
            errors.append({
                "file": file.filename,
                "row": error.get("row"),
                "message": error.get("message", ""),
            })

    anchor_by_name: dict[str, AnchorModel] = {}
    if image_files:
        anchors = session.scalars(
            select(AnchorModel).where(AnchorModel.tenant_key == tenant_key)
        ).all()
        for anchor in anchors:
            anchor_by_name.setdefault(anchor.stage_name.strip().casefold(), anchor)
        seen_images: set[str] = set()
        for file in image_files:
            try:
                suffix = PurePath(file.filename).suffix.lower()
                stem = PurePath(file.filename).stem.strip()
                if not stem:
                    _fail(400, "图片文件名不能为空")
                if len(stem) > 128:
                    _fail(400, "图片文件名对应的艺名不能超过 128 个字符")
                key = stem.casefold()
                if key in seen_images:
                    _fail(400, "同一批图片中存在重名文件")
                seen_images.add(key)
                if file.data_url:
                    photo_data = _clean_photo(file.data_url)
                elif file.content_base64:
                    try:
                        raw = base64.b64decode(file.content_base64, validate=True)
                    except (binascii.Error, ValueError):
                        _fail(400, "图片内容无法识别")
                        raise AssertionError("unreachable")
                    if len(raw) > 2 * 1024 * 1024:
                        _fail(400, "主播照片不能超过 2MB")
                    mime_type = {
                        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".webp": "image/webp",
                    }[suffix]
                    photo_data = _clean_photo(
                        f"data:{mime_type};base64,{base64.b64encode(raw).decode('ascii')}"
                    )
                else:
                    _fail(400, "图片缺少内容")
                    raise AssertionError("unreachable")
                existing = anchor_by_name.get(key)
                if existing is not None:
                    existing.photo_data = photo_data
                else:
                    anchor = AnchorModel(
                        tenant_key=tenant_key,
                        anchor_id=new_id("anc"),
                        stage_name=stem,
                        real_name=None,
                        gender="unknown",
                        photo_data=photo_data,
                        aliases=[],
                        status="trial",
                    )
                    session.add(anchor)
                    anchor_by_name[key] = anchor
                    created += 1
                photos += 1
            except HTTPException as exc:
                failed += 1
                errors.append({"file": file.filename, "row": None, "message": str(exc.detail)})

    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="anchors",
        resource_type="anchor_batch_import",
        resource_id="anchor-batch-import",
        detail={
            "files": len(payload.files),
            "excel_files": len(excel_files),
            "image_files": len(image_files),
            "created": created,
            "updated": updated,
            "photos": photos,
            "failed": failed,
        },
    )
    session.commit()
    return {
        "created": created,
        "updated": updated,
        "photos": photos,
        "failed": failed,
        "errors": errors[:100],
    }


def notification_settings_view(session: Session, tenant_key: str) -> dict[str, Any]:
    row = session.get(NotificationSettingModel, tenant_key)
    database_chat = row.management_chat_id if row is not None else None
    threshold = (
        int(row.celebration_threshold)
        if row is not None and row.celebration_threshold is not None
        else 300_000
    )
    if database_chat:
        return {
            "chat_id": database_chat,
            "chat_name": row.management_chat_name if row is not None else None,
            "celebration_threshold": threshold,
            "source": "database",
        }
    return {
        "chat_id": None, "chat_name": None,
        "celebration_threshold": threshold, "source": "none",
    }


def save_notification_setting(
    session: Session,
    tenant_key: str,
    chat_id: str,
    chat_name: str | None,
    actor: UserModel,
    celebration_threshold: int | None = None,
) -> dict[str, Any]:
    if actor.role != "director" or actor.status != "active":
        _fail(403, "仅总监可以修改通知设置")
    value = (chat_id or "").strip()
    if not value.startswith("oc_") or len(value) > 128 or any(ch.isspace() for ch in value):
        _fail(400, "chat_id 格式不正确，应以 oc_ 开头")
    row = session.get(NotificationSettingModel, tenant_key)
    before = row.management_chat_id if row is not None else None
    now = datetime.now(UTC).replace(tzinfo=None)
    if row is None:
        row = NotificationSettingModel(tenant_key=tenant_key, updated_at=now)
        session.add(row)
    row.management_chat_id = value
    row.management_chat_name = (chat_name or "").strip() or None
    if celebration_threshold is not None:
        if celebration_threshold < 0:
            _fail(400, "喜报阈值不能为负数")
        row.celebration_threshold = celebration_threshold
    elif row.celebration_threshold is None:
        row.celebration_threshold = 300_000
    row.updated_by = actor.user_id
    row.updated_at = now
    record_audit(
        session,
        tenant_key=tenant_key,
        action="manage",
        actor=actor,
        dataset="config",
        resource_type="notification_setting",
        resource_id=tenant_key,
        detail={
            "before": before, "after": value,
            "celebration_threshold": int(row.celebration_threshold),
        },
    )
    session.commit()
    return notification_settings_view(session, tenant_key)
