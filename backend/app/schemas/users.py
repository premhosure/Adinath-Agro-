"""Pydantic schemas for User Management, Invitations, and Configurable RBAC."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, EmailStr, Field

from app.schemas.auth import SecurityAuditItem


class PermissionCatalogItem(BaseModel):
    """Single module:action permission entry for role configuration."""

    id: uuid.UUID
    module: str
    action: str
    permission_key: str
    description: str | None = None


class RoleDetailResponse(BaseModel):
    """Configurable RBAC role summary with current permissions."""

    id: uuid.UUID
    name: str
    display_name: str
    description: str | None = None
    is_active: bool
    is_editable: bool = True
    user_count: int = 0
    permission_keys: list[str] = []


class RolePermissionsUpdateRequest(BaseModel):
    """Replace assigned permissions for a configurable non-Owner role."""

    permission_keys: list[str]


class UserSummaryItem(BaseModel):
    """Directory row for the User Management screen."""

    id: uuid.UUID
    username: str
    full_name: str
    email: str
    phone: str | None = None
    email_verified: bool
    phone_verified: bool
    totp_enabled: bool
    is_active: bool
    is_locked: bool
    locked_until: datetime | None = None
    roles: list[str]
    role_display_names: list[str]
    invitation_status: str | None = None
    active_sessions_count: int = 0
    last_login_at: datetime | None = None
    last_activity_at: datetime | None = None
    created_at: datetime


class UserListResponse(BaseModel):
    """Paginated directory of ERP users."""

    items: list[UserSummaryItem]
    total: int
    page: int
    page_size: int


class UserDetailResponse(UserSummaryItem):
    """Expanded user record including recent activity history."""

    recent_activity: list[SecurityAuditItem] = []


class UserUpdateRequest(BaseModel):
    """Permitted admin/owner updates to an employee user account."""

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)
    is_active: bool | None = None
    unlock_account: bool = False
    role_name: str | None = Field(default=None, min_length=2, max_length=64)


class EmployeeInvitationCreateRequest(BaseModel):
    """Owner/Admin request to invite an employee via Email or Indian mobile OTP."""

    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)
    role_name: str = Field(min_length=2, max_length=64)
    verification_channel: Literal["EMAIL", "SMS"]


class EmployeeInvitationResponse(BaseModel):
    """Audit-safe employee invitation record."""

    id: uuid.UUID
    full_name: str
    email: str | None = None
    phone: str | None = None
    role_id: uuid.UUID
    role_name: str
    role_display_name: str
    verification_channel: str
    status: str
    delivery_status: str
    contact_verified_at: datetime | None = None
    expires_at: datetime
    resent_count: int
    last_sent_at: datetime | None = None
    invited_by_name: str | None = None
    created_at: datetime
