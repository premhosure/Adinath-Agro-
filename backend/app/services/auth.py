"""Authentication, initial owner setup, and JWT session rotation services."""

from datetime import datetime, timedelta, timezone
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.seeds import DEFAULT_ROLE_PERMISSIONS, seed_standard_permissions, seed_standard_roles
from app.models.auth import Permission, RefreshToken, Role, RolePermission, User, UserRole
from app.models.governance import AuditLog
from app.schemas.auth import (
    AuthenticatedUserResponse,
    InitialOwnerSetupRequest,
    TokenResponse,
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
    """Resolve effective module:action permissions from DB grants and role defaults."""
    resolved_roles = roles if roles is not None else get_user_roles(db, user_id)
    effective: set[str] = set()
    for role_name in resolved_roles:
        effective.update(DEFAULT_ROLE_PERMISSIONS.get(role_name, set()))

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
    for module, action in db.execute(stmt).all():
        effective.add(f"{module}:{action}")
    return sorted(effective)


def build_user_response(db: Session, user: User, roles: list[str] | None = None) -> AuthenticatedUserResponse:
    """Serialize a User ORM instance with resolved roles and permissions."""
    resolved_roles = roles if roles is not None else get_user_roles(db, user.id)
    permissions = get_user_permissions(db, user.id, roles=resolved_roles)
    return AuthenticatedUserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        is_active=user.is_active,
        roles=resolved_roles,
        permissions=permissions,
        last_login_at=user.last_login_at,
    )


def _issue_token_pair(
    db: Session,
    *,
    user: User,
    roles: list[str],
    settings: Settings,
    device_info: dict[str, str] | None = None,
    family_id: uuid.UUID | None = None,
) -> tuple[TokenResponse, RefreshToken]:
    now = datetime.now(timezone.utc)
    raw_refresh = generate_refresh_token()
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        family_id=family_id or uuid.uuid4(),
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        device_info=device_info,
    )
    db.add(refresh_row)
    db.flush()

    access_token = create_access_token(
        user_id=user.id,
        username=user.username,
        roles=roles,
        settings=settings,
    )
    token_response = TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=build_user_response(db, user, roles=roles),
    )
    return token_response, refresh_row


def get_setup_status(db: Session) -> bool:
    """Return True when zero users exist and initial Owner bootstrap is required."""
    user_count = db.scalar(select(func.count(User.id))) or 0
    return user_count == 0


def bootstrap_owner_user(
    db: Session,
    *,
    payload: InitialOwnerSetupRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> TokenResponse:
    """Create the initial Owner user if and only if no user accounts exist yet."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('bootstrap_owner_user'))"))
    if (db.scalar(select(func.count(User.id))) or 0) > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial owner setup has already been completed.",
        )

    roles_by_name = {role.name: role for role in seed_standard_roles(db)}
    seed_standard_permissions(db)
    owner_role = roles_by_name["owner"]

    now = datetime.now(timezone.utc)
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=payload.phone.strip() if payload.phone else None,
        is_active=True,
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
                "full_name": user.full_name,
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
    )
    db.commit()
    return token_response


def authenticate_user(
    db: Session,
    *,
    username_or_email: str,
    password: str,
    settings: Settings,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenResponse:
    """Authenticate user credentials with Argon2id, lockout tracking, and audit logging."""
    identifier = username_or_email.strip().lower()
    user = db.scalar(
        select(User)
        .where(or_(User.username == identifier, User.email == identifier))
        .with_for_update()
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive.",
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
            detail="Invalid username or password.",
        )

    user.failed_login_attempts = 0
    user.is_locked = False
    user.locked_until = None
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
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="LOGIN_SUCCESS",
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
        # Refresh token reuse detected -> revoke entire token family.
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
    """Revoke the provided refresh token (if any) and record logout audit event."""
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
            token_row.revoked_at = now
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
