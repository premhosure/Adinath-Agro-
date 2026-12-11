"""Self-service My Account, Reauthenticated Password Change, TOTP 2FA, and Session Management services."""

from datetime import datetime, timezone
import uuid

from fastapi import HTTPException, status
from jwt import InvalidTokenError
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    build_totp_uri_and_qr_svg,
    create_purpose_token,
    decode_purpose_token,
    decrypt_secret,
    encrypt_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_password,
    hash_recovery_code,
    hash_token_sha256,
    validate_password_policy,
    verify_password,
    verify_totp_code,
)
from app.models.auth import MfaOtpChallenge, RefreshToken, User, UserMfaRecoveryCode
from app.models.governance import AuditLog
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
from app.services.auth import build_user_response


def get_account_profile(db: Session, *, user: User) -> AccountProfileResponse:
    """Return full authenticated profile with MFA status and remaining recovery codes."""
    base = build_user_response(db, user)
    remaining_codes = (
        db.scalar(
            select(func.count(UserMfaRecoveryCode.id)).where(
                UserMfaRecoveryCode.user_id == user.id,
                UserMfaRecoveryCode.used_at.is_(None),
            )
        )
        or 0
    )
    return AccountProfileResponse(
        **base.model_dump(),
        remaining_recovery_codes=remaining_codes,
    )


def update_account_profile(
    db: Session,
    *,
    user: User,
    payload: AccountProfileUpdateRequest,
    ip_address: str | None = None,
) -> AccountProfileResponse:
    """Update editable self-service profile details."""
    before = {"full_name": user.full_name}
    user.full_name = payload.full_name.strip()
    db.add(
        AuditLog(
            user_id=user.id,
            action="ACCOUNT_PROFILE_UPDATED",
            entity_type="users",
            entity_id=user.id,
            before_data=before,
            after_data={"full_name": user.full_name},
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(user)
    return get_account_profile(db, user=user)


def change_account_password(
    db: Session,
    *,
    user: User,
    payload: ChangePasswordRequest,
    current_sid: str | None = None,
    ip_address: str | None = None,
) -> dict[str, object]:
    """Change password after reauthenticating current password and optionally revoke other sessions."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="New password and confirm password do not match.")
    try:
        validate_password_policy(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=422, detail="New password must differ from current password.")

    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = now

    revoked_others = 0
    if payload.revoke_other_sessions:
        stmt = update(RefreshToken).where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        if current_sid:
            try:
                stmt = stmt.where(RefreshToken.family_id != uuid.UUID(current_sid))
            except ValueError:
                pass
        res = db.execute(stmt.values(revoked_at=now))
        revoked_others = int(res.rowcount or 0)

    db.add(
        AuditLog(
            user_id=user.id,
            action="PASSWORD_CHANGED",
            entity_type="users",
            entity_id=user.id,
            after_data={"revoked_other_sessions": revoked_others},
            ip_address=ip_address,
        )
    )
    db.commit()
    return {"updated": True, "revoked_other_sessions": revoked_others}


def start_totp_enrollment(
    db: Session,
    *,
    user: User,
    payload: TotpSetupStartRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> TotpSetupStartResponse:
    """Start TOTP enrollment or replacement after reauthenticating current password."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Password verification failed. Enter your current password to configure 2FA.",
        )

    secret_b32 = generate_totp_secret()
    encrypted_pending = encrypt_secret(secret_b32, settings)
    otpauth_uri, qr_svg_data_uri = build_totp_uri_and_qr_svg(
        secret_b32,
        account_label=user.email or user.username,
    )
    enrollment_token, _jti = create_purpose_token(
        user_id=user.id,
        username=user.username,
        purpose="totp_enroll",
        settings=settings,
        expires_minutes=10,
        extra_claims={"sec": encrypted_pending},
    )

    db.add(
        AuditLog(
            user_id=user.id,
            action="TOTP_ENROLLMENT_STARTED",
            entity_type="users",
            entity_id=user.id,
            after_data={"is_replacement": bool(user.totp_enabled)},
            ip_address=ip_address,
        )
    )
    db.commit()

    return TotpSetupStartResponse(
        secret=secret_b32,
        otpauth_uri=otpauth_uri,
        qr_svg_data_uri=qr_svg_data_uri,
        enrollment_token=enrollment_token,
        is_replacement=bool(user.totp_enabled),
    )


def _issue_fresh_recovery_codes(db: Session, *, user_id: uuid.UUID, settings: Settings) -> list[str]:
    db.execute(delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user_id))
    raw_codes = generate_recovery_codes(10)
    for raw in raw_codes:
        db.add(
            UserMfaRecoveryCode(
                user_id=user_id,
                code_hash=hash_recovery_code(raw, settings),
            )
        )
    return raw_codes


def confirm_totp_enrollment(
    db: Session,
    *,
    user: User,
    payload: TotpEnableConfirmRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> TotpEnableResponse:
    """Confirm initial 6-digit TOTP code, activate 2FA, and mint 10 single-use recovery codes."""
    try:
        claims = decode_purpose_token(payload.enrollment_token, settings, expected_purpose="totp_enroll")
        if uuid.UUID(str(claims["sub"])) != user.id:
            raise InvalidTokenError("Subject mismatch")
        jti = str(claims["jti"])
        encrypted_sec = str(claims["sec"])
        secret_b32 = decrypt_secret(encrypted_sec, settings)
    except (InvalidTokenError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired TOTP setup session. Start authenticator setup again.",
        ) from exc

    # Ensure single-use enrollment token replay prevention
    already_used = db.scalar(
        select(MfaOtpChallenge.id).where(
            MfaOtpChallenge.user_id == user.id,
            MfaOtpChallenge.purpose == "TOTP_ENROLL_CONFIRMED",
            MfaOtpChallenge.otp_hash == hash_token_sha256(jti),
        )
    )
    if already_used is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This TOTP setup session was already confirmed.",
        )

    if not verify_totp_code(secret_b32, payload.totp_code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid 6-digit authenticator code. Check your device clock and try again.",
        )

    now = datetime.now(timezone.utc)
    was_enabled = bool(user.totp_enabled)
    user.totp_secret_encrypted = encrypted_sec
    user.totp_enabled = True
    user.totp_enrolled_at = now

    db.add(
        MfaOtpChallenge(
            user_id=user.id,
            otp_hash=hash_token_sha256(jti),
            purpose="TOTP_ENROLL_CONFIRMED",
            channel="TOTP",
            target_identifier=user.username,
            expires_at=now,
            verified_at=now,
        )
    )
    raw_codes = _issue_fresh_recovery_codes(db, user_id=user.id, settings=settings)

    db.add(
        AuditLog(
            user_id=user.id,
            action="TOTP_REPLACED" if was_enabled else "TOTP_ENABLED",
            entity_type="users",
            entity_id=user.id,
            after_data={"totp_enabled": True, "recovery_codes_issued": len(raw_codes)},
            ip_address=ip_address,
        )
    )
    db.commit()
    return TotpEnableResponse(totp_enabled=True, recovery_codes=raw_codes)


def disable_totp(
    db: Session,
    *,
    user: User,
    payload: TotpDisableRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> dict[str, bool]:
    """Disable TOTP after verifying current password and current TOTP or recovery code."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    if not user.totp_enabled or not user.totp_secret_encrypted:
        raise HTTPException(status_code=400, detail="Two-factor authentication is not enabled.")

    now = datetime.now(timezone.utc)
    valid = False
    if payload.use_recovery_code:
        rc_hash = hash_recovery_code(payload.code, settings)
        rc = db.scalar(
            select(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user.id,
                UserMfaRecoveryCode.code_hash == rc_hash,
                UserMfaRecoveryCode.used_at.is_(None),
            )
            .with_for_update()
        )
        if rc is not None:
            rc.used_at = now
            valid = True
    else:
        secret_b32 = decrypt_secret(user.totp_secret_encrypted, settings)
        valid = verify_totp_code(secret_b32, payload.code)

    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticator or recovery code.",
        )

    user.totp_enabled = False
    user.totp_secret_encrypted = None
    user.totp_enrolled_at = None
    db.execute(delete(UserMfaRecoveryCode).where(UserMfaRecoveryCode.user_id == user.id))

    db.add(
        AuditLog(
            user_id=user.id,
            action="TOTP_DISABLED",
            entity_type="users",
            entity_id=user.id,
            after_data={"totp_enabled": False},
            ip_address=ip_address,
        )
    )
    db.commit()
    return {"totp_enabled": False}


def regenerate_recovery_codes(
    db: Session,
    *,
    user: User,
    payload: RecoveryCodesRegenerateRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> RecoveryCodesResponse:
    """Regenerate single-use MFA recovery codes after password + active TOTP reauthentication."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect.")
    if not user.totp_enabled or not user.totp_secret_encrypted:
        raise HTTPException(status_code=400, detail="Enable TOTP two-factor authentication first.")

    secret_b32 = decrypt_secret(user.totp_secret_encrypted, settings)
    if not payload.totp_code or not verify_totp_code(secret_b32, payload.totp_code):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Valid current TOTP code required.")

    raw_codes = _issue_fresh_recovery_codes(db, user_id=user.id, settings=settings)
    db.add(
        AuditLog(
            user_id=user.id,
            action="MFA_RECOVERY_CODES_REGENERATED",
            entity_type="users",
            entity_id=user.id,
            after_data={"recovery_codes_issued": len(raw_codes)},
            ip_address=ip_address,
        )
    )
    db.commit()
    return RecoveryCodesResponse(recovery_codes=raw_codes)


def list_active_sessions(
    db: Session,
    *,
    user: User,
    current_sid: str | None = None,
) -> list[SessionInfoResponse]:
    """List non-revoked, unexpired login session families for the authenticated user."""
    now = datetime.now(timezone.utc)
    rows = list(
        db.scalars(
            select(RefreshToken)
            .where(
                RefreshToken.user_id == user.id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .order_by(RefreshToken.created_at.desc())
        ).all()
    )
    by_family: dict[uuid.UUID, RefreshToken] = {}
    for row in rows:
        # Keep the latest token representing each active family session
        by_family.setdefault(row.family_id, row)

    items: list[SessionInfoResponse] = []
    for rt in by_family.values():
        dev = rt.device_info if isinstance(rt.device_info, dict) else {}
        items.append(
            SessionInfoResponse(
                id=rt.id,
                family_id=rt.family_id,
                ip_address=rt.ip_address or dev.get("ip_address"),
                user_agent=dev.get("user_agent"),
                remember_device=bool(rt.remember_device),
                created_at=rt.created_at,
                last_used_at=rt.last_used_at or rt.created_at,
                expires_at=rt.expires_at,
                is_current=bool(current_sid and str(rt.family_id) == current_sid),
            )
        )
    return items


def revoke_my_session(
    db: Session,
    *,
    user: User,
    session_id: uuid.UUID,
    ip_address: str | None = None,
) -> dict[str, bool]:
    """Revoke a specific active login session belonging to the current user."""
    row = db.scalar(
        select(RefreshToken).where(
            RefreshToken.id == session_id,
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active session not found.")

    now = datetime.now(timezone.utc)
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.family_id == row.family_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="SESSION_REVOKED",
            entity_type="refresh_tokens",
            entity_id=row.id,
            after_data={"family_id": str(row.family_id)},
            ip_address=ip_address,
        )
    )
    db.commit()
    return {"revoked": True}


def logout_other_sessions(
    db: Session,
    *,
    user: User,
    current_sid: str | None = None,
    ip_address: str | None = None,
) -> dict[str, int]:
    """Revoke all other active sessions while keeping the caller's current session active."""
    now = datetime.now(timezone.utc)
    stmt = update(RefreshToken).where(
        RefreshToken.user_id == user.id,
        RefreshToken.revoked_at.is_(None),
    )
    if current_sid:
        try:
            stmt = stmt.where(RefreshToken.family_id != uuid.UUID(current_sid))
        except ValueError:
            pass
    res = db.execute(stmt.values(revoked_at=now))
    revoked_count = int(res.rowcount or 0)
    db.add(
        AuditLog(
            user_id=user.id,
            action="LOGOUT_OTHER_SESSIONS",
            entity_type="users",
            entity_id=user.id,
            after_data={"revoked_sessions": revoked_count},
            ip_address=ip_address,
        )
    )
    db.commit()
    return {"revoked_sessions": revoked_count}


def list_my_security_activity(
    db: Session,
    *,
    user: User,
    limit: int = 40,
) -> list[SecurityAuditItem]:
    """Return recent authentication and security audit trail entries for the user."""
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.user_id == user.id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        ).all()
    )
    return [
        SecurityAuditItem(
            id=row.id,
            action=row.action,
            entity_type=row.entity_type,
            ip_address=row.ip_address,
            before_data=row.before_data,
            after_data=row.after_data,
            created_at=row.created_at,
        )
        for row in rows
    ]
