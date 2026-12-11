"""Authentication, first-owner setup, OTP password recovery, TOTP verification, and invite acceptance routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.auth import User
from app.schemas.auth import (
    AuthenticatedUserResponse,
    ForgotPasswordOtpResponse,
    ForgotPasswordRequestOtp,
    ForgotPasswordResetRequest,
    ForgotPasswordVerifyOtp,
    ForgotPasswordVerifyResponse,
    InitialOwnerSetupRequest,
    InvitationAcceptRequest,
    InvitationPreviewResponse,
    InvitationSendOtpRequest,
    InvitationVerifyOtpRequest,
    LoginRequest,
    LogoutRequest,
    OwnerSetupSendOtpRequest,
    OwnerSetupVerifyOtpRequest,
    ProviderStatusResponse,
    RefreshTokenRequest,
    SetupStatusResponse,
    TokenResponse,
    TotpLoginVerifyRequest,
    VerificationTokenResponse,
)
from app.services.auth import (
    accept_invitation,
    authenticate_user,
    bootstrap_owner_user,
    build_user_response,
    get_setup_status,
    logout_session,
    preview_invitation_by_token,
    refresh_access_token,
    request_invitation_otp,
    request_password_reset_otp,
    reset_password_with_token,
    send_owner_setup_otp,
    verify_invitation_otp,
    verify_owner_setup_otp,
    verify_password_reset_otp,
    verify_totp_login,
)
from app.services.messaging import get_provider_status

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request, settings: Settings | None = None) -> str | None:
    active = settings or get_settings()
    if active.TRUST_PROXY_HEADERS:
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip[:64]
        xri = (request.headers.get("x-real-ip") or "").strip()
        if xri:
            return xri[:64]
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


@router.get(
    "/providers/status",
    response_model=ProviderStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Check whether Email and SMS OTP delivery adapters are configured",
)
def provider_status(settings: Annotated[Settings, Depends(get_settings)]) -> ProviderStatusResponse:
    """Expose safe non-secret channel configuration flags."""
    return ProviderStatusResponse(**get_provider_status(settings))


@router.post(
    "/setup/send-otp",
    response_model=ForgotPasswordOtpResponse,
    status_code=status.HTTP_200_OK,
    summary="Send Email or Mobile verification OTP during first-time Owner registration",
)
def setup_send_otp(
    payload: OwnerSetupSendOtpRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ForgotPasswordOtpResponse:
    return send_owner_setup_otp(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )


@router.post(
    "/setup/verify-otp",
    response_model=VerificationTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify Email or Mobile OTP during first-time Owner registration",
)
def setup_verify_otp(
    payload: OwnerSetupVerifyOtpRequest,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> VerificationTokenResponse:
    return verify_owner_setup_otp(db, payload=payload, settings=settings)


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
        ip_address=_client_ip(request, settings),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user via email/mobile/username and issue JWTs or TOTP challenge",
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Authenticate local PostgreSQL credentials with Argon2id and optional TOTP challenge."""
    return authenticate_user(
        db,
        username_or_email=payload.username_or_email,
        password=payload.password,
        settings=settings,
        ip_address=_client_ip(request, settings),
        user_agent=request.headers.get("user-agent"),
        remember_device=payload.remember_device,
    )


@router.post(
    "/login/verify-totp",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Complete two-factor login with authenticator TOTP or recovery code",
)
def login_verify_totp(
    payload: TotpLoginVerifyRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    return verify_totp_login(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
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
        ip_address=_client_ip(request, settings),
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
    """Return the currently authenticated user and their active roles/permissions."""
    return build_user_response(db, current_user)


# ---------------------------------------------------------------------------
# Forgot Password — Email OTP & Mobile SMS OTP
# ---------------------------------------------------------------------------


@router.post(
    "/forgot-password/request-otp",
    response_model=ForgotPasswordOtpResponse,
    status_code=status.HTTP_200_OK,
    summary="Send a 5-minute 6-digit OTP via Email or Mobile SMS for password reset",
)
def forgot_password_request_otp(
    payload: ForgotPasswordRequestOtp,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ForgotPasswordOtpResponse:
    return request_password_reset_otp(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )


@router.post(
    "/forgot-password/verify-otp",
    response_model=ForgotPasswordVerifyResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify 6-digit password reset OTP and issue single-use reset token",
)
def forgot_password_verify_otp(
    payload: ForgotPasswordVerifyOtp,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ForgotPasswordVerifyResponse:
    return verify_password_reset_otp(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )


@router.post(
    "/forgot-password/reset",
    status_code=status.HTTP_200_OK,
    summary="Reset password with verified token and revoke active sessions",
)
def forgot_password_reset(
    payload: ForgotPasswordResetRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    reset_password_with_token(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )
    return {"message": "Password reset successfully. All prior sessions have been signed out."}


# ---------------------------------------------------------------------------
# Public Employee Invitation Verification & Account Activation
# ---------------------------------------------------------------------------


@router.get(
    "/invitations/verify-token",
    response_model=InvitationPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Validate an employee invitation token before account activation",
)
def invitation_verify_token(
    token: Annotated[str, Query(min_length=16, max_length=256)],
    db: Annotated[Session, Depends(get_db)],
) -> InvitationPreviewResponse:
    return preview_invitation_by_token(db, invite_token=token)


@router.post(
    "/invitations/request-otp",
    response_model=ForgotPasswordOtpResponse,
    status_code=status.HTTP_200_OK,
    summary="Send or resend verification OTP for an invited employee",
)
def invitation_request_otp(
    payload: InvitationSendOtpRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ForgotPasswordOtpResponse:
    return request_invitation_otp(
        db,
        invite_token=payload.invite_token,
        channel=payload.channel,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )


@router.post(
    "/invitations/verify-otp",
    response_model=VerificationTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify OTP for an invited employee contact",
)
def invitation_verify_otp(
    payload: InvitationVerifyOtpRequest,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> VerificationTokenResponse:
    return verify_invitation_otp(
        db,
        invite_token=payload.invite_token,
        otp=payload.otp,
        settings=settings,
    )


@router.post(
    "/invitations/accept",
    response_model=AuthenticatedUserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Accept employee invitation, set password, and activate account",
)
def invitation_accept(
    payload: InvitationAcceptRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthenticatedUserResponse:
    return accept_invitation(
        db,
        payload=payload,
        settings=settings,
        ip_address=_client_ip(request, settings),
    )
