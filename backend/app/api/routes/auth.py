"""Authentication, initial setup, and session management API endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.auth import User
from app.schemas.auth import (
    AuthenticatedUserResponse,
    InitialOwnerSetupRequest,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    SetupStatusResponse,
    TokenResponse,
)
from app.services.auth import (
    authenticate_user,
    bootstrap_owner_user,
    build_user_response,
    get_setup_status,
    logout_session,
    refresh_access_token,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get(
    "/setup-status",
    response_model=SetupStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Check whether initial Owner account setup is needed",
)
def setup_status(db: Annotated[Session, Depends(get_db)]) -> SetupStatusResponse:
    """Return whether zero user accounts exist in the database."""
    return SetupStatusResponse(needs_setup=get_setup_status(db))


@router.post(
    "/setup",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create initial Owner account when no users exist",
)
def initial_owner_setup(
    payload: InitialOwnerSetupRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Bootstrap the first Owner account on a fresh installation."""
    return bootstrap_owner_user(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user and issue JWT tokens",
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Authenticate local PostgreSQL credentials with Argon2id and issue JWTs."""
    return authenticate_user(
        db,
        username_or_email=payload.username_or_email,
        password=payload.password,
        settings=settings,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token and issue a fresh JWT pair",
)
def refresh_token(
    payload: RefreshTokenRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Exchange a valid rotating refresh token for a new access/refresh pair."""
    return refresh_access_token(
        db,
        raw_refresh_token=payload.refresh_token,
        settings=settings,
        ip_address=_client_ip(request),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke refresh session and log logout",
)
def logout(
    payload: LogoutRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    """Revoke the active refresh token and record logout audit event."""
    logout_session(
        db,
        user=current_user,
        raw_refresh_token=payload.refresh_token,
        ip_address=_client_ip(request),
    )


@router.get(
    "/me",
    response_model=AuthenticatedUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile",
)
def read_current_user(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedUserResponse:
    """Return the currently authenticated user and their active roles."""
    return build_user_response(db, current_user)
