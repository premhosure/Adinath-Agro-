"""Authentication, first-owner setup, OTP recovery, TOTP verification, and invite acceptance services."""

from datetime import datetime, timedelta, timezone
import re
import secrets
import uuid

from fastapi import HTTPException, status
from jwt import InvalidTokenError
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    create_purpose_token,
    decode_purpose_token,
    decrypt_secret,
    generate_numeric_otp,
    generate_refresh_token,
    hash_otp_code,
    hash_password,
    hash_recovery_code,
    hash_refresh_token,
    hash_token_sha256,
    mask_email,
    mask_phone,
    normalize_indian_phone,
    validate_password_policy,
    verify_otp_code,
    verify_password,
    verify_totp_code,
)
from app.db.seeds import DEFAULT_ROLE_PERMISSIONS, seed_standard_permissions
from app.models.auth import (
    MfaOtpChallenge,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserInvitation,
    UserMfaRecoveryCode,
    UserRole,
)
from app.models.governance import AuditLog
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
    OwnerSetupSendOtpRequest,
    OwnerSetupVerifyOtpRequest,
    TokenResponse,
    TotpLoginVerifyRequest,
    VerificationTokenResponse,
)
from app.services.messaging import (
    ProviderDeliveryError,
    is_email_configured,
    is_sms_configured,
    send_otp_email,
    send_sms_otp_message,
)


def get_user_roles(db: Session, user_id: uuid.UUID) -> list[str]:
    """Return active RBAC role names assigned to a user."""
    stmt = (
        select(Role.name)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id, Role.is_active.is_(True))
        .order_by(Role.name)
    )
    return list(db.scalars(stmt).all())


def get_user_permissions(
    db: Session,
    user_id: uuid.UUID,
    roles: list[str] | None = None,
) -> list[str]:
    """Resolve effective module:action permissions from configurable DB role_permissions."""
    resolved_roles = roles if roles is not None else get_user_roles(db, user_id)
    has_db_permissions = (
        db.scalar(select(Permission.id).where(Permission.is_active.is_(True)).limit(1)) is not None
    )

    if "owner" in resolved_roles:
        effective = set(DEFAULT_ROLE_PERMISSIONS.get("owner", set()))
        if has_db_permissions:
            for mod, act in db.execute(
                select(Permission.module, Permission.action).where(Permission.is_active.is_(True))
            ).all():
                effective.add(f"{mod}:{act}")
        return sorted(effective)

    if not has_db_permissions:
        effective = set()
        for role_name in resolved_roles:
            effective.update(DEFAULT_ROLE_PERMISSIONS.get(role_name, set()))
        return sorted(effective)

    stmt = (
        select(Permission.module, Permission.action)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(Role, Role.id == RolePermission.role_id)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == user_id,
            Role.is_active.is_(True),
            Permission.is_active.is_(True),
        )
    )
    return sorted({f"{module}:{action}" for module, action in db.execute(stmt).all()})


def build_user_response(db: Session, user: User, roles: list[str] | None = None) -> AuthenticatedUserResponse:
    """Serialize a User ORM instance with verification flags, TOTP status, roles, and permissions."""
    resolved_roles = roles if roles is not None else get_user_roles(db, user.id)
    permissions = get_user_permissions(db, user.id, roles=resolved_roles)
    return AuthenticatedUserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        email_verified=bool(user.email_verified),
        phone_verified=bool(user.phone_verified),
        totp_enabled=bool(user.totp_enabled),
        totp_recommended=bool({"owner", "admin"} & set(resolved_roles)),
        is_active=user.is_active,
        roles=resolved_roles,
        permissions=permissions,
        last_login_at=user.last_login_at,
        password_changed_at=user.password_changed_at,
        created_at=user.created_at,
    )


def _derive_unique_username(db: Session, email: str, full_name: str) -> str:
    """Derive a clean lowercase unique username from email local-part or name."""
    raw_base = (email.split("@", 1)[0] if email and "@" in email else full_name).lower()
    base = re.sub(r"[^a-z0-9._-]+", "", raw_base)[:48] or "user"
    if len(base) < 3:
        base = f"{base}_user"
    candidate = base
    idx = 1
    while db.scalar(select(User.id).where(User.username == candidate)) is not None:
        idx += 1
        candidate = f"{base[:42]}_{idx}"
    return candidate


def _issue_token_pair(
    db: Session,
    *,
    user: User,
    roles: list[str],
    settings: Settings,
    device_info: dict[str, str] | None = None,
    ip_address: str | None = None,
    remember_device: bool = False,
    family_id: uuid.UUID | None = None,
) -> tuple[TokenResponse, RefreshToken]:
    now = datetime.now(timezone.utc)
    raw_refresh = generate_refresh_token()
    refresh_days = settings.REMEMBER_DEVICE_REFRESH_DAYS if remember_device else settings.REFRESH_TOKEN_EXPIRE_DAYS
    session_family = family_id or uuid.uuid4()
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        family_id=session_family,
        expires_at=now + timedelta(days=refresh_days),
        device_info=device_info,
        remember_device=remember_device,
        last_used_at=now,
        ip_address=ip_address,
    )
    db.add(refresh_row)
    db.flush()

    access_token = create_access_token(
        user_id=user.id,
        username=user.username,
        roles=roles,
        settings=settings,
        sid=str(session_family),
        remember_device=remember_device,
    )
    token_response = TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=build_user_response(db, user, roles=roles),
        remember_device=remember_device,
    )
    return token_response, refresh_row


def _check_otp_rate_limits(
    db: Session,
    *,
    purpose: str,
    target_identifier: str,
    ip_address: str | None,
    settings: Settings,
) -> None:
    now = datetime.now(timezone.utc)
    cooldown_cutoff = now - timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS)
    recent_target = db.scalar(
        select(MfaOtpChallenge.created_at)
        .where(
            MfaOtpChallenge.purpose == purpose,
            MfaOtpChallenge.target_identifier == target_identifier,
            MfaOtpChallenge.delivery_status == "SENT",
            MfaOtpChallenge.created_at > cooldown_cutoff,
        )
        .order_by(MfaOtpChallenge.created_at.desc())
        .limit(1)
    )
    if recent_target is not None:
        wait_secs = max(1, int((recent_target + timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS) - now).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {wait_secs} seconds before requesting another OTP.",
        )

    window_cutoff = now - timedelta(minutes=settings.OTP_RATE_LIMIT_WINDOW_MINUTES)
    target_count = (
        db.scalar(
            select(func.count(MfaOtpChallenge.id)).where(
                MfaOtpChallenge.purpose == purpose,
                MfaOtpChallenge.target_identifier == target_identifier,
                MfaOtpChallenge.created_at > window_cutoff,
            )
        )
        or 0
    )
    if target_count >= settings.OTP_RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many OTP requests. Please wait before trying again.",
        )

    if ip_address:
        ip_count = (
            db.scalar(
                select(func.count(MfaOtpChallenge.id)).where(
                    MfaOtpChallenge.purpose == purpose,
                    MfaOtpChallenge.ip_address == ip_address,
                    MfaOtpChallenge.created_at > window_cutoff,
                )
            )
            or 0
        )
        if ip_count >= settings.OTP_RATE_LIMIT_MAX_REQUESTS * 3:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many OTP verification requests from this network. Please try again later.",
            )


def _create_and_verify_otp_challenge_code(
    db: Session,
    *,
    purpose: str,
    target_identifier: str,
    otp: str,
    settings: Settings,
) -> MfaOtpChallenge:
    now = datetime.now(timezone.utc)
    challenge = db.scalar(
        select(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.purpose == purpose,
            MfaOtpChallenge.target_identifier == target_identifier,
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
            MfaOtpChallenge.delivery_status == "SENT",
        )
        .order_by(MfaOtpChallenge.created_at.desc())
        .with_for_update()
    )
    if challenge is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP code.")

    if challenge.expires_at <= now:
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OTP has expired. Request a new code.")

    if challenge.failed_attempts >= challenge.max_attempts:
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Maximum OTP verification attempts exceeded. Request a new OTP.",
        )

    if not verify_otp_code(otp, f"{purpose}:{target_identifier}", challenge.otp_hash, settings):
        challenge.failed_attempts += 1
        if challenge.failed_attempts >= challenge.max_attempts:
            challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP code.")

    challenge.verified_at = now
    return challenge


def _consume_verification_token(
    db: Session,
    *,
    raw_token: str,
    purpose: str,
    expected_target: str | None = None,
) -> MfaOtpChallenge:
    now = datetime.now(timezone.utc)
    token_hash = hash_token_sha256(raw_token)
    challenge = db.scalar(
        select(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.purpose == purpose,
            MfaOtpChallenge.verification_token_hash == token_hash,
        )
        .with_for_update()
    )
    if (
        challenge is None
        or challenge.verified_at is None
        or challenge.invalidated_at is not None
        or challenge.verification_token_used_at is not None
        or challenge.verification_token_expires_at is None
        or challenge.verification_token_expires_at <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification session is invalid or expired. Please verify your OTP again.",
        )
    if expected_target and challenge.target_identifier != expected_target:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification token does not match the entered contact details.",
        )
    challenge.verification_token_used_at = now
    return challenge


# ---------------------------------------------------------------------------
# First-Time Owner Registration (Permanently Disabled Once Owner Exists)
# ---------------------------------------------------------------------------


def get_setup_status(db: Session) -> bool:
    """Return True strictly when zero user accounts exist in the database."""
    user_count = db.scalar(select(func.count(User.id))) or 0
    return user_count == 0


def send_owner_setup_otp(
    db: Session,
    *,
    payload: OwnerSetupSendOtpRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> ForgotPasswordOtpResponse:
    """Send a 6-digit verification OTP to the Owner email or Indian mobile during initial setup."""
    if not get_setup_status(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial owner setup has already been completed.",
        )

    channel = payload.channel
    purpose = f"OWNER_SETUP_{channel}"
    if channel == "EMAIL":
        if not payload.email:
            raise HTTPException(status_code=422, detail="Email address is required for Email verification.")
        target = str(payload.email).strip().lower()
    else:
        if not payload.phone:
            raise HTTPException(status_code=422, detail="Mobile number is required for SMS verification.")
        try:
            target = normalize_indian_phone(payload.phone, strict_mobile=True) or ""
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    _check_otp_rate_limits(db, purpose=purpose, target_identifier=target, ip_address=ip_address, settings=settings)

    now = datetime.now(timezone.utc)
    db.execute(
        update(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.purpose == purpose,
            MfaOtpChallenge.target_identifier == target,
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )

    otp_code = generate_numeric_otp(6)
    challenge = MfaOtpChallenge(
        user_id=None,
        otp_hash=hash_otp_code(otp_code, f"{purpose}:{target}", settings),
        purpose=purpose,
        channel=channel,
        target_identifier=target,
        ip_address=ip_address,
        expires_at=now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
        max_attempts=settings.OTP_MAX_ATTEMPTS,
    )
    db.add(challenge)
    db.flush()

    try:
        if channel == "EMAIL":
            receipt = send_otp_email(settings, to_email=target, otp_code=otp_code, purpose_title="Owner Email Verification")
        else:
            receipt = send_sms_otp_message(
                settings,
                phone_e164=target,
                otp_code=otp_code,
                text_message=f"Adinath Agro Service: Your Owner setup verification code is {otp_code}. Valid for {settings.OTP_EXPIRE_MINUTES} mins.",
                purpose_label="OWNER_SETUP_SMS",
            )
        challenge.provider_name = receipt.provider
        challenge.provider_message_id = receipt.message_id
        challenge.delivery_status = "SENT"
        db.commit()
    except ProviderDeliveryError as exc:
        challenge.delivery_status = "FAILED"
        challenge.provider_name = exc.provider_name
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return ForgotPasswordOtpResponse(
        message=f"Verification code sent via {channel.lower()}.",
        channel=channel,
        cooldown_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
        expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
    )


def verify_owner_setup_otp(
    db: Session,
    *,
    payload: OwnerSetupVerifyOtpRequest,
    settings: Settings,
) -> VerificationTokenResponse:
    """Validate an Owner setup Email or SMS OTP and return a short-lived verification token."""
    if not get_setup_status(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial owner setup has already been completed.",
        )

    purpose = f"OWNER_SETUP_{payload.channel}"
    if payload.channel == "EMAIL":
        target = payload.identifier.strip().lower()
    else:
        try:
            target = normalize_indian_phone(payload.identifier, strict_mobile=True) or ""
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    challenge = _create_and_verify_otp_challenge_code(
        db,
        purpose=purpose,
        target_identifier=target,
        otp=payload.otp,
        settings=settings,
    )
    raw_ver_token = secrets.token_urlsafe(32)
    challenge.verification_token_hash = hash_token_sha256(raw_ver_token)
    challenge.verification_token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    db.commit()

    return VerificationTokenResponse(
        verified=True,
        verification_token=raw_ver_token,
        expires_in_seconds=900,
    )


def bootstrap_owner_user(
    db: Session,
    *,
    payload: InitialOwnerSetupRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> TokenResponse:
    """Atomically create the initial Owner account iff zero users exist yet."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('bootstrap_owner_user'))"))
    if (db.scalar(select(func.count(User.id))) or 0) > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial owner setup has already been completed.",
        )

    if payload.confirm_password is not None and payload.password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Password and confirm password do not match.")
    try:
        validate_password_policy(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    normalized_email = str(payload.email).strip().lower()
    normalized_phone: str | None = None
    if payload.phone and payload.phone.strip():
        try:
            normalized_phone = normalize_indian_phone(payload.phone, strict_mobile=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    email_verified = False
    phone_verified = False
    if payload.email_verification_token:
        _consume_verification_token(
            db,
            raw_token=payload.email_verification_token,
            purpose="OWNER_SETUP_EMAIL",
            expected_target=normalized_email,
        )
        email_verified = True
    elif is_email_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please verify your email address via OTP before completing Owner setup.",
        )

    if payload.sms_verification_token:
        _consume_verification_token(
            db,
            raw_token=payload.sms_verification_token,
            purpose="OWNER_SETUP_SMS",
            expected_target=normalized_phone,
        )
        phone_verified = True
    elif normalized_phone and is_sms_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please verify your mobile number via SMS OTP before completing Owner setup.",
        )

    seed_standard_permissions(db)
    owner_role = db.scalar(select(Role).where(Role.name == "owner"))
    if owner_role is None:
        raise HTTPException(status_code=500, detail="Owner role could not be initialized.")

    username = (
        payload.username.strip().lower()
        if payload.username and payload.username.strip()
        else _derive_unique_username(db, normalized_email, payload.full_name)
    )

    now = datetime.now(timezone.utc)
    user = User(
        username=username,
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=normalized_phone,
        email_verified=email_verified,
        phone_verified=phone_verified,
        is_active=True,
        password_changed_at=now,
        last_login_at=now,
        last_activity_at=now,
    )
    db.add(user)
    db.flush()

    db.add(UserRole(user_id=user.id, role_id=owner_role.id, assigned_by_user_id=user.id))
    db.add(
        AuditLog(
            user_id=user.id,
            action="USER_BOOTSTRAPPED",
            entity_type="users",
            entity_id=user.id,
            after_data={
                "username": user.username,
                "email": user.email,
                "phone": user.phone,
                "email_verified": email_verified,
                "phone_verified": phone_verified,
                "role": "owner",
            },
            ip_address=ip_address,
        )
    )

    token_response, _ = _issue_token_pair(
        db,
        user=user,
        roles=["owner"],
        settings=settings,
        device_info={"ip_address": ip_address} if ip_address else None,
        ip_address=ip_address,
    )
    db.commit()
    return token_response


# ---------------------------------------------------------------------------
# Normal Login, Optional TOTP Second Factor & Refresh Rotation
# ---------------------------------------------------------------------------


def _find_user_by_login_identifier(db: Session, raw_identifier: str) -> User | None:
    ident = raw_identifier.strip()
    lowered = ident.lower()
    norm_phone = normalize_indian_phone(ident, strict_mobile=False)
    conditions = [
        User.username == lowered,
        User.email == lowered,
        User.phone == ident,
    ]
    if norm_phone:
        conditions.append(User.phone_normalized == norm_phone)
    return db.scalar(select(User).where(or_(*conditions)).with_for_update())


def authenticate_user(
    db: Session,
    *,
    username_or_email: str,
    password: str,
    settings: Settings,
    ip_address: str | None = None,
    user_agent: str | None = None,
    remember_device: bool = False,
) -> TokenResponse:
    """Authenticate username, registered email, or mobile number with Argon2id and optional TOTP."""
    user = _find_user_by_login_identifier(db, username_or_email)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/mobile or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive. Contact the store Owner or Administrator.",
        )

    now = datetime.now(timezone.utc)
    if user.is_locked:
        if user.locked_until and user.locked_until > now:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail="Account temporarily locked due to repeated failed login attempts.",
            )
        user.is_locked = False
        user.failed_login_attempts = 0
        user.locked_until = None

    if not verify_password(password, user.password_hash):
        user.failed_login_attempts += 1
        locked_now = user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS
        if locked_now:
            user.is_locked = True
            user.locked_until = now + timedelta(minutes=settings.ACCOUNT_LOCKOUT_MINUTES)

        db.add(
            AuditLog(
                user_id=user.id,
                action="LOGIN_FAILED",
                entity_type="users",
                entity_id=user.id,
                after_data={
                    "failed_login_attempts": user.failed_login_attempts,
                    "is_locked": user.is_locked,
                },
                ip_address=ip_address,
            )
        )
        db.commit()
        if locked_now:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail="Account locked after maximum failed login attempts.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/mobile or password.",
        )

    user.failed_login_attempts = 0
    user.is_locked = False
    user.locked_until = None

    # Require TOTP second factor when enabled on account
    if user.totp_enabled and user.totp_secret_encrypted:
        mfa_token, challenge_jti = create_purpose_token(
            user_id=user.id,
            username=user.username,
            purpose="mfa_challenge",
            settings=settings,
            expires_minutes=5,
            extra_claims={"remember_device": bool(remember_device)},
        )
        db.add(
            MfaOtpChallenge(
                user_id=user.id,
                otp_hash=hash_token_sha256(challenge_jti),
                purpose="LOGIN_TOTP",
                channel="TOTP",
                target_identifier=user.username,
                ip_address=ip_address,
                expires_at=now + timedelta(minutes=5),
                max_attempts=5,
            )
        )
        db.add(
            AuditLog(
                user_id=user.id,
                action="LOGIN_MFA_CHALLENGED",
                entity_type="users",
                entity_id=user.id,
                ip_address=ip_address,
            )
        )
        db.commit()
        return TokenResponse(
            access_token=None,
            refresh_token=None,
            expires_in=300,
            user=None,
            mfa_required=True,
            mfa_token=mfa_token,
            mfa_methods=["totp", "recovery_code"],
            remember_device=remember_device,
        )

    user.last_login_at = now
    user.last_activity_at = now

    roles = get_user_roles(db, user.id)
    device_info = {
        k: v
        for k, v in {"ip_address": ip_address, "user_agent": user_agent}.items()
        if v
    } or None

    token_response, _ = _issue_token_pair(
        db,
        user=user,
        roles=roles,
        settings=settings,
        device_info=device_info,
        ip_address=ip_address,
        remember_device=remember_device,
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="LOGIN_SUCCESS",
            entity_type="users",
            entity_id=user.id,
            after_data={"username": user.username, "roles": roles, "remember_device": remember_device},
            ip_address=ip_address,
        )
    )
    db.commit()
    return token_response


def verify_totp_login(
    db: Session,
    *,
    payload: TotpLoginVerifyRequest,
    settings: Settings,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenResponse:
    """Complete a two-factor login using a 6-digit TOTP code or a single-use recovery code."""
    try:
        claims = decode_purpose_token(payload.mfa_token, settings, expected_purpose="mfa_challenge")
        user_id = uuid.UUID(str(claims["sub"]))
        jti = str(claims["jti"])
    except (InvalidTokenError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired two-factor authentication session.",
        ) from exc

    now = datetime.now(timezone.utc)
    challenge = db.scalar(
        select(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.user_id == user_id,
            MfaOtpChallenge.purpose == "LOGIN_TOTP",
            MfaOtpChallenge.otp_hash == hash_token_sha256(jti),
        )
        .with_for_update()
    )
    if (
        challenge is None
        or challenge.verified_at is not None
        or challenge.invalidated_at is not None
        or challenge.expires_at <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Two-factor challenge expired or already used.",
        )

    if challenge.failed_attempts >= challenge.max_attempts:
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed verification attempts. Sign in again.",
        )

    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or not user.is_active or not user.totp_enabled or not user.totp_secret_encrypted:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Two-factor authentication is unavailable for this user.",
        )

    verified = False
    event_action = "LOGIN_TOTP_SUCCESS"
    if payload.use_recovery_code:
        code_hash = hash_recovery_code(payload.code, settings)
        rc = db.scalar(
            select(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user.id,
                UserMfaRecoveryCode.code_hash == code_hash,
                UserMfaRecoveryCode.used_at.is_(None),
            )
            .with_for_update()
        )
        if rc is not None:
            rc.used_at = now
            verified = True
            event_action = "LOGIN_RECOVERY_CODE_USED"
    else:
        secret_b32 = decrypt_secret(user.totp_secret_encrypted, settings)
        verified = verify_totp_code(secret_b32, payload.code)

    if not verified:
        challenge.failed_attempts += 1
        if challenge.failed_attempts >= challenge.max_attempts:
            challenge.invalidated_at = now
        db.add(
            AuditLog(
                user_id=user.id,
                action="LOGIN_TOTP_FAILED",
                entity_type="users",
                entity_id=user.id,
                after_data={"use_recovery_code": payload.use_recovery_code, "attempts": challenge.failed_attempts},
                ip_address=ip_address,
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticator or recovery code.",
        )

    challenge.verified_at = now
    user.last_login_at = now
    user.last_activity_at = now

    remember = bool(payload.remember_device or claims.get("remember_device"))
    roles = get_user_roles(db, user.id)
    device_info = {
        k: v
        for k, v in {"ip_address": ip_address, "user_agent": user_agent}.items()
        if v
    } or None

    token_response, _ = _issue_token_pair(
        db,
        user=user,
        roles=roles,
        settings=settings,
        device_info=device_info,
        ip_address=ip_address,
        remember_device=remember,
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action=event_action,
            entity_type="users",
            entity_id=user.id,
            after_data={"username": user.username, "roles": roles},
            ip_address=ip_address,
        )
    )
    db.commit()
    return token_response


def refresh_access_token(
    db: Session,
    *,
    raw_refresh_token: str,
    settings: Settings,
    ip_address: str | None = None,
) -> TokenResponse:
    """Rotate a valid refresh token and issue a fresh JWT pair."""
    token_hash = hash_refresh_token(raw_refresh_token)
    existing = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    now = datetime.now(timezone.utc)
    if existing.revoked_at is not None:
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == existing.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        db.add(
            AuditLog(
                user_id=existing.user_id,
                action="REFRESH_TOKEN_REUSE_DETECTED",
                entity_type="refresh_tokens",
                entity_id=existing.id,
                after_data={"family_id": str(existing.family_id)},
                ip_address=ip_address,
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token revoked; please log in again.",
        )

    if existing.expires_at <= now:
        existing.revoked_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token expired.",
        )

    user = db.scalar(select(User).where(User.id == existing.user_id).with_for_update())
    if user is None or not user.is_active or (user.is_locked and user.locked_until and user.locked_until > now):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account unavailable.",
        )

    if user.last_activity_at is not None:
        inactivity_limit = timedelta(minutes=settings.INACTIVITY_TIMEOUT_MINUTES)
        if now - user.last_activity_at > inactivity_limit:
            existing.revoked_at = now
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired due to inactivity.",
            )

    user.last_activity_at = now
    roles = get_user_roles(db, user.id)
    token_response, rotated = _issue_token_pair(
        db,
        user=user,
        roles=roles,
        settings=settings,
        device_info={"ip_address": ip_address} if ip_address else existing.device_info,
        ip_address=ip_address or existing.ip_address,
        remember_device=bool(existing.remember_device),
        family_id=existing.family_id,
    )
    existing.revoked_at = now
    existing.replaced_by_token_id = rotated.id
    db.commit()
    return token_response


def logout_session(
    db: Session,
    *,
    user: User,
    raw_refresh_token: str | None,
    ip_address: str | None = None,
) -> None:
    """Revoke the active refresh token session (entire family) and log logout event."""
    now = datetime.now(timezone.utc)
    if raw_refresh_token:
        token_hash = hash_refresh_token(raw_refresh_token)
        token_row = db.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.user_id == user.id,
                RefreshToken.revoked_at.is_(None),
            )
        )
        if token_row is not None:
            db.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.family_id == token_row.family_id,
                    RefreshToken.user_id == user.id,
                    RefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
    else:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    db.add(
        AuditLog(
            user_id=user.id,
            action="LOGOUT",
            entity_type="users",
            entity_id=user.id,
            ip_address=ip_address,
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# Forgot Password — Email OTP & Indian Mobile SMS OTP Recovery
# ---------------------------------------------------------------------------


def _normalize_reset_target(identifier: str, channel: str) -> str:
    if channel == "EMAIL":
        cleaned = identifier.strip().lower()
        if "@" not in cleaned:
            raise HTTPException(status_code=422, detail="Enter a valid registered email address.")
        return cleaned
    try:
        norm = normalize_indian_phone(identifier, strict_mobile=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not norm:
        raise HTTPException(status_code=422, detail="Enter a valid 10-digit Indian mobile number.")
    return norm


def request_password_reset_otp(
    db: Session,
    *,
    payload: ForgotPasswordRequestOtp,
    settings: Settings,
    ip_address: str | None = None,
) -> ForgotPasswordOtpResponse:
    """Dispatch a 5-minute single-use Email or SMS OTP without exposing account existence."""
    channel = payload.channel
    # Enforce provider configuration check up-front before touching user records
    if channel == "EMAIL" and not is_email_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email OTP delivery is not configured on this server. Try Mobile SMS or contact the Store Owner.",
        )
    if channel == "SMS" and not is_sms_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mobile SMS OTP delivery is not configured on this server. Try Email OTP or contact the Store Owner.",
        )

    target = _normalize_reset_target(payload.identifier, channel)
    purpose = f"PASSWORD_RESET_{channel}"
    _check_otp_rate_limits(db, purpose=purpose, target_identifier=target, ip_address=ip_address, settings=settings)

    now = datetime.now(timezone.utc)
    if channel == "EMAIL":
        user = db.scalar(select(User).where(User.email == target, User.is_active.is_(True)))
    else:
        user = db.scalar(select(User).where(User.phone_normalized == target, User.is_active.is_(True)))

    generic_msg = "If an active account matching those details exists, a 6-digit verification code has been sent."

    # Anti-enumeration: record rate-limit tracker even for unknown targets without dispatching
    if user is None:
        db.add(
            MfaOtpChallenge(
                user_id=None,
                otp_hash="non-existent-account-rate-limit-guard",
                purpose=purpose,
                channel=channel,
                target_identifier=target,
                ip_address=ip_address,
                delivery_status="SENT",
                expires_at=now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
                invalidated_at=now,
            )
        )
        db.commit()
        return ForgotPasswordOtpResponse(
            message=generic_msg,
            channel=channel,
            cooldown_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
            expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
        )

    db.execute(
        update(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.user_id == user.id,
            MfaOtpChallenge.purpose.in_(["PASSWORD_RESET_EMAIL", "PASSWORD_RESET_SMS"]),
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )

    otp_code = generate_numeric_otp(6)
    challenge = MfaOtpChallenge(
        user_id=user.id,
        otp_hash=hash_otp_code(otp_code, f"{purpose}:{target}", settings),
        purpose=purpose,
        channel=channel,
        target_identifier=target,
        ip_address=ip_address,
        expires_at=now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
        max_attempts=settings.OTP_MAX_ATTEMPTS,
    )
    db.add(challenge)
    db.flush()

    try:
        if channel == "EMAIL":
            receipt = send_otp_email(settings, to_email=user.email, otp_code=otp_code, purpose_title="Password Reset")
        else:
            receipt = send_sms_otp_message(
                settings,
                phone_e164=target,
                otp_code=otp_code,
                text_message=f"Adinath Agro Service: Your password reset OTP is {otp_code}. Valid for {settings.OTP_EXPIRE_MINUTES} mins.",
                purpose_label="PASSWORD_RESET_SMS",
            )
        challenge.provider_name = receipt.provider
        challenge.provider_message_id = receipt.message_id
        challenge.delivery_status = "SENT"
        db.add(
            AuditLog(
                user_id=user.id,
                action="PASSWORD_RESET_OTP_SENT",
                entity_type="users",
                entity_id=user.id,
                after_data={"channel": channel, "provider": receipt.provider},
                ip_address=ip_address,
            )
        )
        db.commit()
    except ProviderDeliveryError as exc:
        challenge.delivery_status = "FAILED"
        challenge.provider_name = exc.provider_name
        challenge.invalidated_at = now
        db.add(
            AuditLog(
                user_id=user.id,
                action="PASSWORD_RESET_OTP_DELIVERY_FAILED",
                entity_type="users",
                entity_id=user.id,
                after_data={"channel": channel, "provider": exc.provider_name},
                ip_address=ip_address,
            )
        )
        db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return ForgotPasswordOtpResponse(
        message=generic_msg,
        channel=channel,
        cooldown_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
        expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
    )


def verify_password_reset_otp(
    db: Session,
    *,
    payload: ForgotPasswordVerifyOtp,
    settings: Settings,
    ip_address: str | None = None,
) -> ForgotPasswordVerifyResponse:
    """Validate a password-reset OTP and issue a short-lived single-use reset token."""
    target = _normalize_reset_target(payload.identifier, payload.channel)
    purpose = f"PASSWORD_RESET_{payload.channel}"

    challenge = _create_and_verify_otp_challenge_code(
        db,
        purpose=purpose,
        target_identifier=target,
        otp=payload.otp,
        settings=settings,
    )
    raw_reset_token = secrets.token_urlsafe(32)
    challenge.verification_token_hash = hash_token_sha256(raw_reset_token)
    challenge.verification_token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    if challenge.user_id:
        db.add(
            AuditLog(
                user_id=challenge.user_id,
                action="PASSWORD_RESET_OTP_VERIFIED",
                entity_type="users",
                entity_id=challenge.user_id,
                after_data={"channel": payload.channel},
                ip_address=ip_address,
            )
        )
    db.commit()

    return ForgotPasswordVerifyResponse(
        verified=True,
        reset_token=raw_reset_token,
        expires_in_seconds=600,
    )


def reset_password_with_token(
    db: Session,
    *,
    payload: ForgotPasswordResetRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> None:
    """Update password using a single-use reset token and revoke all existing sessions."""
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="New password and confirm password do not match.")
    try:
        validate_password_policy(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    now = datetime.now(timezone.utc)
    token_hash = hash_token_sha256(payload.reset_token)
    challenge = db.scalar(
        select(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.purpose.in_(["PASSWORD_RESET_EMAIL", "PASSWORD_RESET_SMS"]),
            MfaOtpChallenge.verification_token_hash == token_hash,
        )
        .with_for_update()
    )
    if (
        challenge is None
        or challenge.user_id is None
        or challenge.verified_at is None
        or challenge.invalidated_at is not None
        or challenge.verification_token_used_at is not None
        or challenge.verification_token_expires_at is None
        or challenge.verification_token_expires_at <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset session is invalid or expired.",
        )

    user = db.scalar(select(User).where(User.id == challenge.user_id, User.is_active.is_(True)).with_for_update())
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Account is inactive or unavailable.")

    challenge.verification_token_used_at = now
    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = now
    user.sessions_revoked_at = now
    user.failed_login_attempts = 0
    user.is_locked = False
    user.locked_until = None
    if challenge.channel == "EMAIL":
        user.email_verified = True
    elif challenge.channel == "SMS":
        user.phone_verified = True

    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="PASSWORD_RESET_COMPLETED",
            entity_type="users",
            entity_id=user.id,
            after_data={"channel": challenge.channel, "sessions_revoked": True},
            ip_address=ip_address,
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# Public Employee Invitation Verification & Account Activation
# ---------------------------------------------------------------------------


def _load_active_invitation(db: Session, raw_token: str, *, for_update: bool = False) -> UserInvitation:
    now = datetime.now(timezone.utc)
    stmt = select(UserInvitation).where(UserInvitation.token_hash == hash_token_sha256(raw_token.strip()))
    if for_update:
        stmt = stmt.with_for_update()
    inv = db.scalar(stmt)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation link is invalid.")
    if inv.status == "ACCEPTED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation has already been accepted.")
    if inv.status == "REVOKED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation has been revoked.")
    if inv.expires_at <= now or inv.status == "EXPIRED":
        if inv.status == "PENDING":
            inv.status = "EXPIRED"
            db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation has expired.")
    return inv


def preview_invitation_by_token(db: Session, *, invite_token: str) -> InvitationPreviewResponse:
    """Validate an employee invitation token and return safe masked details."""
    inv = _load_active_invitation(db, invite_token)
    role = db.scalar(select(Role).where(Role.id == inv.role_id))
    return InvitationPreviewResponse(
        full_name=inv.full_name,
        email_masked=mask_email(inv.email) if inv.email else None,
        phone_masked=mask_phone(inv.phone_normalized) if inv.phone_normalized else None,
        role_name=role.name if role else "staff",
        role_display_name=role.display_name if role else "Staff",
        verification_channel="SMS" if inv.verification_channel == "SMS" else "EMAIL",
        contact_verified=inv.contact_verified_at is not None,
        expires_at=inv.expires_at,
    )


def request_invitation_otp(
    db: Session,
    *,
    invite_token: str,
    channel: str | None,
    settings: Settings,
    ip_address: str | None = None,
) -> ForgotPasswordOtpResponse:
    """Send or resend a 6-digit OTP to verify an invited employee's contact details."""
    inv = _load_active_invitation(db, invite_token, for_update=True)
    chosen_channel = (channel or inv.verification_channel).upper()
    if chosen_channel == "EMAIL" and not inv.email:
        raise HTTPException(status_code=422, detail="No email address is attached to this invitation.")
    if chosen_channel == "SMS" and not inv.phone_normalized:
        raise HTTPException(status_code=422, detail="No mobile number is attached to this invitation.")

    target = inv.email if chosen_channel == "EMAIL" else (inv.phone_normalized or "")
    purpose = f"INVITE_{chosen_channel}"
    _check_otp_rate_limits(db, purpose=purpose, target_identifier=target, ip_address=ip_address, settings=settings)

    now = datetime.now(timezone.utc)
    db.execute(
        update(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.invitation_id == inv.id,
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )

    otp_code = generate_numeric_otp(6)
    challenge = MfaOtpChallenge(
        user_id=None,
        invitation_id=inv.id,
        otp_hash=hash_otp_code(otp_code, f"{purpose}:{target}", settings),
        purpose=purpose,
        channel=chosen_channel,
        target_identifier=target,
        ip_address=ip_address,
        expires_at=now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
        max_attempts=settings.OTP_MAX_ATTEMPTS,
    )
    db.add(challenge)
    db.flush()

    try:
        if chosen_channel == "EMAIL":
            receipt = send_otp_email(settings, to_email=target, otp_code=otp_code, purpose_title="Employee Activation")
        else:
            receipt = send_sms_otp_message(
                settings,
                phone_e164=target,
                otp_code=otp_code,
                text_message=f"Adinath Agro Service: Your account activation OTP is {otp_code}. Valid for {settings.OTP_EXPIRE_MINUTES} mins.",
                purpose_label="INVITE_SMS",
            )
        challenge.provider_name = receipt.provider
        challenge.provider_message_id = receipt.message_id
        challenge.delivery_status = "SENT"
        db.commit()
    except ProviderDeliveryError as exc:
        challenge.delivery_status = "FAILED"
        challenge.provider_name = exc.provider_name
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return ForgotPasswordOtpResponse(
        message=f"Verification OTP sent via {chosen_channel.lower()}.",
        channel="SMS" if chosen_channel == "SMS" else "EMAIL",
        cooldown_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
        expires_in_seconds=settings.OTP_EXPIRE_MINUTES * 60,
    )


def verify_invitation_otp(
    db: Session,
    *,
    invite_token: str,
    otp: str,
    settings: Settings,
) -> VerificationTokenResponse:
    """Validate an invitation verification OTP and mark contact verified."""
    inv = _load_active_invitation(db, invite_token, for_update=True)
    now = datetime.now(timezone.utc)
    challenge = db.scalar(
        select(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.invitation_id == inv.id,
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
            MfaOtpChallenge.delivery_status == "SENT",
        )
        .order_by(MfaOtpChallenge.created_at.desc())
        .with_for_update()
    )
    if challenge is None or challenge.expires_at <= now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP.")
    if challenge.failed_attempts >= challenge.max_attempts:
        challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Maximum OTP attempts exceeded.")

    salt = f"{challenge.purpose}:{challenge.target_identifier}"
    if not verify_otp_code(otp, salt, challenge.otp_hash, settings):
        challenge.failed_attempts += 1
        if challenge.failed_attempts >= challenge.max_attempts:
            challenge.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid verification OTP.")

    challenge.verified_at = now
    inv.contact_verified_at = now
    raw_ver_token = secrets.token_urlsafe(32)
    challenge.verification_token_hash = hash_token_sha256(raw_ver_token)
    challenge.verification_token_expires_at = now + timedelta(minutes=20)
    db.commit()

    return VerificationTokenResponse(verified=True, verification_token=raw_ver_token, expires_in_seconds=1200)


def accept_invitation(
    db: Session,
    *,
    payload: InvitationAcceptRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> AuthenticatedUserResponse:
    """Activate an Owner-invited employee after contact OTP verification and password setup."""
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Password and confirm password do not match.")
    try:
        validate_password_policy(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    inv = _load_active_invitation(db, payload.invite_token, for_update=True)
    role = db.scalar(select(Role).where(Role.id == inv.role_id, Role.is_active.is_(True)))
    if role is None or role.name == "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Assigned invitation role is invalid.")

    # Verify contact ownership before activation
    if inv.contact_verified_at is None:
        if payload.verification_token:
            _consume_verification_token(
                db,
                raw_token=payload.verification_token,
                purpose=f"INVITE_{inv.verification_channel}",
            )
            inv.contact_verified_at = datetime.now(timezone.utc)
        elif payload.otp:
            now = datetime.now(timezone.utc)
            challenge = db.scalar(
                select(MfaOtpChallenge)
                .where(
                    MfaOtpChallenge.invitation_id == inv.id,
                    MfaOtpChallenge.verified_at.is_(None),
                    MfaOtpChallenge.invalidated_at.is_(None),
                    MfaOtpChallenge.delivery_status == "SENT",
                )
                .order_by(MfaOtpChallenge.created_at.desc())
                .with_for_update()
            )
            if challenge is None or challenge.expires_at <= now:
                raise HTTPException(status_code=400, detail="Verification OTP expired or missing.")
            if challenge.failed_attempts >= challenge.max_attempts:
                challenge.invalidated_at = now
                db.commit()
                raise HTTPException(status_code=429, detail="Maximum OTP attempts exceeded.")
            if not verify_otp_code(payload.otp, f"{challenge.purpose}:{challenge.target_identifier}", challenge.otp_hash, settings):
                challenge.failed_attempts += 1
                db.commit()
                raise HTTPException(status_code=400, detail="Invalid verification OTP.")
            challenge.verified_at = now
            inv.contact_verified_at = now
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Verify your invitation OTP before activating your account.",
            )

    # Race-safe duplicate check across existing users
    email_val = inv.email or f"emp_{inv.id.hex[:12]}@mobile.adinathagro.local"
    dup_conditions = [User.email == email_val]
    if inv.phone_normalized:
        dup_conditions.append(User.phone_normalized == inv.phone_normalized)
    if db.scalar(select(User.id).where(or_(*dup_conditions))) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user account with this email or mobile number already exists.",
        )

    username = (
        payload.username.strip().lower()
        if payload.username and payload.username.strip()
        else _derive_unique_username(db, email_val, inv.full_name)
    )
    if db.scalar(select(User.id).where(User.username == username)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username is already taken.")

    now = datetime.now(timezone.utc)
    user = User(
        username=username,
        email=email_val,
        password_hash=hash_password(payload.password),
        full_name=inv.full_name,
        phone=inv.phone_normalized or inv.phone,
        email_verified=bool(inv.email and inv.verification_channel == "EMAIL"),
        phone_verified=bool(inv.phone_normalized and inv.verification_channel == "SMS"),
        is_active=True,
        password_changed_at=now,
        invited_by_user_id=inv.invited_by_user_id,
        invitation_accepted_at=now,
    )
    db.add(user)
    db.flush()

    db.add(UserRole(user_id=user.id, role_id=role.id, assigned_by_user_id=inv.invited_by_user_id))
    inv.status = "ACCEPTED"
    inv.accepted_user_id = user.id
    inv.accepted_at = now

    db.add(
        AuditLog(
            user_id=user.id,
            action="INVITATION_ACCEPTED",
            entity_type="user_invitations",
            entity_id=inv.id,
            after_data={
                "user_id": str(user.id),
                "username": user.username,
                "role": role.name,
            },
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(user)
    return build_user_response(db, user, roles=[role.name])
