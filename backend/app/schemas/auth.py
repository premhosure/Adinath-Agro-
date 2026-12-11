"""Pydantic schemas for authentication, setup, OTP recovery, TOTP, invitations, and account security."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, EmailStr, Field


class SetupStatusResponse(BaseModel):
    """Indicates whether initial owner bootstrap is required."""

    needs_setup: bool


class ProviderStatusResponse(BaseModel):
    """Non-secret configuration status of Email and Indian SMS OTP gateways."""

    email_configured: bool
    email_provider: str
    sms_configured: bool
    sms_provider: str


class OwnerSetupSendOtpRequest(BaseModel):
    """Request Email or Mobile OTP during initial Owner setup."""

    channel: Literal["EMAIL", "SMS"]
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)


class OwnerSetupVerifyOtpRequest(BaseModel):
    """Verify Email or Mobile OTP during initial Owner setup."""

    channel: Literal["EMAIL", "SMS"]
    identifier: str = Field(min_length=3, max_length=255)
    otp: str = Field(min_length=6, max_length=6)


class VerificationTokenResponse(BaseModel):
    """Short-lived single-use verification token returned after OTP validation."""

    verified: bool
    verification_token: str
    expires_in_seconds: int


class InitialOwnerSetupRequest(BaseModel):
    """Payload to create the very first Owner account when no users exist."""

    username: str | None = Field(default=None, min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str | None = Field(default=None, min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)
    email_verification_token: str | None = Field(default=None, max_length=128)
    sms_verification_token: str | None = Field(default=None, max_length=128)


class LoginRequest(BaseModel):
    """Credentials payload for username, registered email, or mobile login."""

    username_or_email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)
    remember_device: bool = False


class TotpLoginVerifyRequest(BaseModel):
    """Second-factor verification payload using TOTP code or single-use recovery code."""

    mfa_token: str = Field(min_length=20, max_length=2048)
    code: str = Field(min_length=4, max_length=32)
    use_recovery_code: bool = False
    remember_device: bool = False


class RefreshTokenRequest(BaseModel):
    """Payload to rotate a refresh token and obtain a new access token."""

    refresh_token: str = Field(min_length=16, max_length=256)


class LogoutRequest(BaseModel):
    """Payload to revoke the active refresh token session."""

    refresh_token: str | None = Field(default=None, max_length=256)


class AuthenticatedUserResponse(BaseModel):
    """Public profile, verification flags, RBAC roles, and permissions of the user."""

    id: uuid.UUID
    username: str
    email: str
    full_name: str
    phone: str | None
    email_verified: bool = False
    phone_verified: bool = False
    totp_enabled: bool = False
    totp_recommended: bool = False
    is_active: bool
    roles: list[str]
    permissions: list[str] = []
    last_login_at: datetime | None
    password_changed_at: datetime | None = None
    created_at: datetime | None = None


class TokenResponse(BaseModel):
    """JWT access + rotating refresh pair, or an MFA challenge response when TOTP is enabled."""

    access_token: str | None = None
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int = 0
    user: AuthenticatedUserResponse | None = None
    mfa_required: bool = False
    mfa_token: str | None = None
    mfa_methods: list[str] = []
    remember_device: bool = False


# ---------------------------------------------------------------------------
# Forgot Password (Email OTP / Mobile SMS OTP)
# ---------------------------------------------------------------------------


class ForgotPasswordRequestOtp(BaseModel):
    """Request a 6-digit password-recovery OTP over Email or SMS."""

    identifier: str = Field(min_length=3, max_length=255)
    channel: Literal["EMAIL", "SMS"]


class ForgotPasswordOtpResponse(BaseModel):
    """Generic anti-enumeration response returned when OTP dispatch completes."""

    message: str
    channel: Literal["EMAIL", "SMS"]
    cooldown_seconds: int
    expires_in_seconds: int


class ForgotPasswordVerifyOtp(BaseModel):
    """Validate a 6-digit password reset OTP."""

    identifier: str = Field(min_length=3, max_length=255)
    channel: Literal["EMAIL", "SMS"]
    otp: str = Field(min_length=6, max_length=6)


class ForgotPasswordVerifyResponse(BaseModel):
    """Single-use token returned after OTP validation to authorize password change."""

    verified: bool
    reset_token: str
    expires_in_seconds: int


class ForgotPasswordResetRequest(BaseModel):
    """Set a new password after OTP verification."""

    reset_token: str = Field(min_length=16, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)


# ---------------------------------------------------------------------------
# Public Employee Invitation Activation
# ---------------------------------------------------------------------------


class InvitationPreviewResponse(BaseModel):
    """Safe invitation summary displayed on the employee account activation screen."""

    full_name: str
    email_masked: str | None = None
    phone_masked: str | None = None
    role_name: str
    role_display_name: str
    verification_channel: Literal["EMAIL", "SMS"]
    contact_verified: bool
    expires_at: datetime


class InvitationSendOtpRequest(BaseModel):
    """Resend or trigger a 6-digit OTP for invitation contact verification."""

    invite_token: str = Field(min_length=16, max_length=256)
    channel: Literal["EMAIL", "SMS"] | None = None


class InvitationVerifyOtpRequest(BaseModel):
    """Verify the 6-digit OTP sent to the invited employee."""

    invite_token: str = Field(min_length=16, max_length=256)
    otp: str = Field(min_length=6, max_length=6)


class InvitationAcceptRequest(BaseModel):
    """Complete employee activation by confirming contact verification and choosing a password."""

    invite_token: str = Field(min_length=16, max_length=256)
    username: str | None = Field(default=None, min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)
    otp: str | None = Field(default=None, min_length=6, max_length=6)
    verification_token: str | None = Field(default=None, max_length=128)


# ---------------------------------------------------------------------------
# My Account & Security Settings
# ---------------------------------------------------------------------------


class AccountProfileResponse(AuthenticatedUserResponse):
    """Extended self-service profile including remaining recovery codes."""

    remaining_recovery_codes: int = 0


class AccountProfileUpdateRequest(BaseModel):
    """Self-service editable profile fields."""

    full_name: str = Field(min_length=2, max_length=150)


class ChangePasswordRequest(BaseModel):
    """Reauthenticated password change payload."""

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)
    revoke_other_sessions: bool = True


class TotpSetupStartRequest(BaseModel):
    """Require current password before initiating authenticator enrollment."""

    current_password: str = Field(min_length=1, max_length=128)


class TotpSetupStartResponse(BaseModel):
    """Authenticator enrollment material returned prior to activation confirmation."""

    secret: str
    otpauth_uri: str
    qr_svg_data_uri: str
    enrollment_token: str
    is_replacement: bool = False


class TotpEnableConfirmRequest(BaseModel):
    """Verify an initial 6-digit TOTP code to finalize enrollment."""

    enrollment_token: str = Field(min_length=20, max_length=2048)
    totp_code: str = Field(min_length=6, max_length=6)


class TotpEnableResponse(BaseModel):
    """Confirmation of TOTP activation with single-display recovery codes."""

    totp_enabled: bool
    recovery_codes: list[str]


class TotpDisableRequest(BaseModel):
    """Require password plus current TOTP or recovery code before disabling TOTP."""

    current_password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=4, max_length=32)
    use_recovery_code: bool = False


class RecoveryCodesRegenerateRequest(BaseModel):
    """Reauthentication payload for regenerating single-use MFA recovery codes."""

    current_password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, max_length=16)


class RecoveryCodesResponse(BaseModel):
    """Freshly generated single-use recovery codes displayed once."""

    recovery_codes: list[str]


class SessionInfoResponse(BaseModel):
    """Active login session representation."""

    id: uuid.UUID
    family_id: uuid.UUID
    ip_address: str | None = None
    user_agent: str | None = None
    remember_device: bool = False
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime
    is_current: bool = False


class SecurityAuditItem(BaseModel):
    """Sanitized user security audit log entry."""

    id: uuid.UUID
    action: str
    entity_type: str
    ip_address: str | None = None
    before_data: dict | None = None
    after_data: dict | None = None
    created_at: datetime
