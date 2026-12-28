from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlatformLoginRequest(StrictModel):
    username: str
    password: str


class DevLoginRequest(StrictModel):
    tenant_key: str
    user_id: str


class TenantCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=256)
    tenant_key: str = Field(min_length=1, max_length=64)
    director_name: str = Field(min_length=1, max_length=128)
    director_open_id: str | None = Field(default=None, max_length=128)


class DirectorCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    feishu_open_id: str | None = Field(default=None, max_length=128)


class TenantUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    status: str | None = Field(default=None, max_length=16)


class FeishuAppRegisterRequest(StrictModel):
    app_id: str = Field(min_length=1, max_length=128)
    app_secret: str = Field(min_length=1, max_length=256)
    tenant_key: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=256)
    director_name: str | None = Field(default=None, max_length=128)
    director_open_id: str | None = Field(default=None, max_length=128)


class FeishuAppUpdateRequest(StrictModel):
    app_id: str = Field(min_length=1, max_length=128)
    app_secret: str | None = Field(default=None, max_length=256)


class UserCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    role: str = Field(default="operator", max_length=16)
    manager_id: str | None = Field(default=None, max_length=64)
    feishu_open_id: str | None = Field(default=None, max_length=128)


class UserUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    role: str | None = Field(default=None, max_length=16)
    manager_id: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, max_length=16)
    feishu_open_id: str | None = Field(default=None, max_length=128)


class TeamCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    live_room: str | None = Field(default=None, max_length=128)
    shift: str | None = Field(default=None, max_length=64)
    owner_operator_id: str = Field(min_length=1, max_length=64)
    aliases: list[str] = Field(default_factory=list)
    guarantee_sound_waves: int | None = None
    active: bool = True


class TeamUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    live_room: str | None = Field(default=None, max_length=128)
    shift: str | None = Field(default=None, max_length=64)
    owner_operator_id: str | None = Field(default=None, min_length=1, max_length=64)
    aliases: list[str] | None = None
    guarantee_sound_waves: int | None = None
    active: bool | None = None


class AnchorCreateRequest(StrictModel):
    stage_name: str = Field(min_length=1, max_length=128)
    real_name: str | None = Field(default=None, max_length=128)
    gender: str = Field(default="unknown", max_length=16)
    photo: str | None = None
    first_live_date: date | None = None
    aliases: list[str] = Field(default_factory=list)
    status: str = Field(default="active", max_length=16)


class AnchorUpdateRequest(StrictModel):
    stage_name: str | None = Field(default=None, min_length=1, max_length=128)
    real_name: str | None = Field(default=None, max_length=128)
    gender: str | None = Field(default=None, max_length=16)
    photo: str | None = None
    photo_remove: bool = False
    first_live_date: date | None = None
    aliases: list[str] | None = None
    status: str | None = Field(default=None, max_length=16)


class TeamAnchorCreateRequest(StrictModel):
    anchor_id: str = Field(min_length=1, max_length=64)
    first_live_date: date | None = None
    joined_at: date | None = None
    is_active: bool = True


class TeamAnchorUpdateRequest(StrictModel):
    first_live_date: date | None = None
    joined_at: date | None = None
    left_at: date | None = None
    is_active: bool | None = None
    status: str | None = Field(default=None, max_length=16)


class TeamAnchorTransferRequest(StrictModel):
    to_team_id: str = Field(min_length=1, max_length=64)


class GrantCreateRequest(StrictModel):
    dataset: str = Field(min_length=1, max_length=32)
    actions: list[str] = Field(default_factory=list)
    team_scope_mode: str = Field(default="owned", max_length=16)
    team_ids: list[str] = Field(default_factory=list)


class GrantUpdateRequest(StrictModel):
    actions: list[str] | None = None
    team_scope_mode: str | None = Field(default=None, max_length=16)
    team_ids: list[str] | None = None
    active: bool | None = None


class AnchorMappingConfirmRequest(StrictModel):
    team_id: str = Field(min_length=1, max_length=64)
    anchor_raw_name: str = Field(min_length=1, max_length=128)
    anchor_id: str = Field(min_length=1, max_length=64)


class AnchorMappingNewRequest(StrictModel):
    team_id: str = Field(min_length=1, max_length=64)
    anchor_raw_name: str = Field(min_length=1, max_length=128)
    stage_name: str = Field(min_length=1, max_length=128)
    real_name: str | None = Field(default=None, max_length=128)


class SensitivePermissionsRequest(StrictModel):
    performance: bool
    fans: bool
    anchor_support: bool


class AnchorImportRequest(StrictModel):
    filename: str = Field(min_length=1, max_length=256)
    content_base64: str = Field(min_length=1)


class AnchorImportFile(StrictModel):
    filename: str = Field(min_length=1, max_length=256)
    content_base64: str | None = None
    data_url: str | None = None


class AnchorBatchImportRequest(StrictModel):
    files: list[AnchorImportFile] = Field(min_length=1, max_length=300)


class NotificationSettingsRequest(StrictModel):
    chat_id: str = Field(min_length=3, max_length=128)
    chat_name: str | None = Field(default=None, max_length=256)
    celebration_threshold: int | None = Field(default=None, ge=0, le=10_000_000_000)
