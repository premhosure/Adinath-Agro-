"""Self-service My Account, Reauthenticated Password Change, TOTP 2FA, and Session Management routes."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.auth import User
from app.schemas.auth import (
    AccountProfileResponse,
    AccountProfileUpdateRequest,
    ChangePasswordRequest,
    RecoveryCodesRegenerateRequest,
    RecoveryCodesResponse,
    SecurityAuditItem,
    SessionInfoResponse,
    TotpDisableRequest,
    TotpEnableConfirmRequest,
    TotpEnableResponse,
    TotpSetupStartRequest,
    TotpSetupStartResponse,
)
from app.services.account import (
    change_account_password,
    confirm_totp_enrollment,
    disable_totp,
    get_account_profile,
    list_active_sessions,
    list_my_security_activity,
    logout_other_sessions,
    regenerate_recovery_codes,
    revoke_my_session,
    start_totp_enrollment,
    update_account_profile,
)

router = APIRouter(prefix="/account", tags=["account"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/profile", response_model=AccountProfileResponse, status_code=status.HTTP_200_OK)
def read_account_profile(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AccountProfileResponse:
    return get_account_profile(db, user=current_user)


@router.patch("/profile", response_model=AccountProfileResponse, status_code=status.HTTP_200_OK)
def edit_account_profile(
    payload: AccountProfileUpdateRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AccountProfileResponse:
    return update_account_profile(
        db,
        user=current_user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post("/change-password", status_code=status.HTTP_200_OK)
def change_password_endpoint(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, object]:
    return change_account_password(
        db,
        user=current_user,
        payload=payload,
        current_sid=getattr(current_user, "_current_sid", None),
        ip_address=_client_ip(request),
    )


@router.post("/totp/setup", response_model=TotpSetupStartResponse, status_code=status.HTTP_200_OK)
def totp_setup_start_endpoint(
    payload: TotpSetupStartRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TotpSetupStartResponse:
    return start_totp_enrollment(
        db,
        user=current_user,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post("/totp/enable", response_model=TotpEnableResponse, status_code=status.HTTP_200_OK)
def totp_enable_confirm_endpoint(
    payload: TotpEnableConfirmRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TotpEnableResponse:
    return confirm_totp_enrollment(
        db,
        user=current_user,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post("/totp/disable", status_code=status.HTTP_200_OK)
def totp_disable_endpoint(
    payload: TotpDisableRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, bool]:
    return disable_totp(
        db,
        user=current_user,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post(
    "/totp/recovery-codes/regenerate",
    response_model=RecoveryCodesResponse,
    status_code=status.HTTP_200_OK,
)
def regenerate_recovery_codes_endpoint(
    payload: RecoveryCodesRegenerateRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RecoveryCodesResponse:
    return regenerate_recovery_codes(
        db,
        user=current_user,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.get("/sessions", response_model=list[SessionInfoResponse], status_code=status.HTTP_200_OK)
def list_sessions_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[SessionInfoResponse]:
    return list_active_sessions(
        db,
        user=current_user,
        current_sid=getattr(current_user, "_current_sid", None),
    )


@router.post("/sessions/{session_id}/revoke", status_code=status.HTTP_200_OK)
def revoke_session_endpoint(
    session_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, bool]:
    return revoke_my_session(
        db,
        user=current_user,
        session_id=session_id,
        ip_address=_client_ip(request),
    )


@router.post("/sessions/logout-others", status_code=status.HTTP_200_OK)
def logout_other_sessions_endpoint(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, int]:
    return logout_other_sessions(
        db,
        user=current_user,
        current_sid=getattr(current_user, "_current_sid", None),
        ip_address=_client_ip(request),
    )


@router.get("/security-activity", response_model=list[SecurityAuditItem], status_code=status.HTTP_200_OK)
def list_security_activity_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=40, ge=1, le=100),
) -> list[SecurityAuditItem]:
    return list_my_security_activity(db, user=current_user, limit=limit)
