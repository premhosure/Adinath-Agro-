"""Owner/Admin User Management, Employee Invitations, and Configurable RBAC routes."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.auth import User
from app.schemas.auth import SecurityAuditItem
from app.schemas.users import (
    EmployeeInvitationCreateRequest,
    EmployeeInvitationResponse,
    PermissionCatalogItem,
    RoleDetailResponse,
    RolePermissionsUpdateRequest,
    UserDetailResponse,
    UserListResponse,
    UserSummaryItem,
    UserUpdateRequest,
)
from app.services.users import (
    create_employee_invitation,
    get_user_activity,
    get_user_detail,
    list_invitations,
    list_permission_catalog,
    list_roles_with_permissions,
    list_users,
    resend_employee_invitation,
    revoke_employee_invitation,
    revoke_user_sessions,
    update_role_permissions,
    update_user_and_role,
)

router = APIRouter(prefix="/users", tags=["users"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=UserListResponse, status_code=status.HTTP_200_OK)
def list_users_endpoint(
    _user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
    search: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> UserListResponse:
    return list_users(db, search=search, role_name=role, is_active=is_active, page=page, page_size=page_size)


@router.get("/roles", response_model=list[RoleDetailResponse], status_code=status.HTTP_200_OK)
def list_roles_endpoint(
    current_user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[RoleDetailResponse]:
    return list_roles_with_permissions(db, actor=current_user)


@router.get("/permissions", response_model=list[PermissionCatalogItem], status_code=status.HTTP_200_OK)
def list_permissions_endpoint(
    _user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[PermissionCatalogItem]:
    return list_permission_catalog(db)


@router.put("/roles/{role_id}/permissions", response_model=RoleDetailResponse, status_code=status.HTTP_200_OK)
def update_role_permissions_endpoint(
    role_id: uuid.UUID,
    payload: RolePermissionsUpdateRequest,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("roles", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> RoleDetailResponse:
    return update_role_permissions(
        db,
        actor=current_user,
        role_id=role_id,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.get("/invitations", response_model=list[EmployeeInvitationResponse], status_code=status.HTTP_200_OK)
def list_invitations_endpoint(
    _user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[EmployeeInvitationResponse]:
    return list_invitations(db, status_filter=status_filter)


@router.post("/invitations", response_model=EmployeeInvitationResponse, status_code=status.HTTP_201_CREATED)
def create_invitation_endpoint(
    payload: EmployeeInvitationCreateRequest,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("users", "invite"))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> EmployeeInvitationResponse:
    return create_employee_invitation(
        db,
        actor=current_user,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post("/invitations/{invitation_id}/resend", response_model=EmployeeInvitationResponse, status_code=status.HTTP_200_OK)
def resend_invitation_endpoint(
    invitation_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("users", "invite"))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> EmployeeInvitationResponse:
    return resend_employee_invitation(
        db,
        actor=current_user,
        invitation_id=invitation_id,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post("/invitations/{invitation_id}/revoke", response_model=EmployeeInvitationResponse, status_code=status.HTTP_200_OK)
def revoke_invitation_endpoint(
    invitation_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("users", "invite"))],
    db: Annotated[Session, Depends(get_db)],
) -> EmployeeInvitationResponse:
    return revoke_employee_invitation(
        db,
        actor=current_user,
        invitation_id=invitation_id,
        ip_address=_client_ip(request),
    )


@router.get("/{user_id}", response_model=UserDetailResponse, status_code=status.HTTP_200_OK)
def get_user_detail_endpoint(
    user_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> UserDetailResponse:
    return get_user_detail(db, target_user_id=user_id)


@router.patch("/{user_id}", response_model=UserSummaryItem, status_code=status.HTTP_200_OK)
def update_user_endpoint(
    user_id: uuid.UUID,
    payload: UserUpdateRequest,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("users", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> UserSummaryItem:
    return update_user_and_role(
        db,
        actor=current_user,
        target_user_id=user_id,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post("/{user_id}/revoke-sessions", status_code=status.HTTP_200_OK)
def revoke_user_sessions_endpoint(
    user_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(require_permission("users", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, int]:
    return revoke_user_sessions(
        db,
        actor=current_user,
        target_user_id=user_id,
        ip_address=_client_ip(request),
    )


@router.get("/{user_id}/activity", response_model=list[SecurityAuditItem], status_code=status.HTTP_200_OK)
def get_user_activity_endpoint(
    user_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("users", "view"))],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
) -> list[SecurityAuditItem]:
    return get_user_activity(db, target_user_id=user_id, limit=limit)
