"""Owner/Admin User Management, Employee Invitations, Role Assignment, and Configurable RBAC services."""

from datetime import datetime, timedelta, timezone
import secrets
import uuid

from fastapi import HTTPException, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    generate_numeric_otp,
    hash_otp_code,
    hash_token_sha256,
    normalize_indian_phone,
)
from app.db.seeds import seed_standard_permissions
from app.models.auth import (
    MfaOtpChallenge,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserInvitation,
    UserRole,
)
from app.models.governance import AuditLog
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
from app.services.auth import get_user_roles
from app.services.messaging import (
    ProviderDeliveryError,
    is_email_configured,
    is_sms_configured,
    send_invitation_email,
    send_sms_otp_message,
)


def _count_active_owners(db: Session) -> int:
    return (
        db.scalar(
            select(func.count(func.distinct(User.id)))
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.name == "owner", User.is_active.is_(True), Role.is_active.is_(True))
        )
        or 0
    )


def _serialize_user_summary(db: Session, user: User) -> UserSummaryItem:
    now = datetime.now(timezone.utc)
    role_rows = db.execute(
        select(Role.name, Role.display_name)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id, Role.is_active.is_(True))
        .order_by(Role.name)
    ).all()
    roles = [r[0] for r in role_rows]
    role_display = [r[1] for r in role_rows]

    active_sessions = (
        db.scalar(
            select(func.count(func.distinct(RefreshToken.family_id))).where(
                RefreshToken.user_id == user.id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
        )
        or 0
    )
    inv_status = db.scalar(
        select(UserInvitation.status)
        .where(UserInvitation.accepted_user_id == user.id)
        .order_by(UserInvitation.created_at.desc())
        .limit(1)
    )
    return UserSummaryItem(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        email=user.email,
        phone=user.phone,
        email_verified=bool(user.email_verified),
        phone_verified=bool(user.phone_verified),
        totp_enabled=bool(user.totp_enabled),
        is_active=bool(user.is_active),
        is_locked=bool(user.is_locked and (not user.locked_until or user.locked_until > now)),
        locked_until=user.locked_until,
        roles=roles,
        role_display_names=role_display,
        invitation_status=inv_status or ("DIRECT_SETUP" if "owner" in roles else "ACTIVE"),
        active_sessions_count=int(active_sessions),
        last_login_at=user.last_login_at,
        last_activity_at=user.last_activity_at,
        created_at=user.created_at,
    )


def list_users(
    db: Session,
    *,
    search: str | None = None,
    role_name: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 25,
) -> UserListResponse:
    """List users with optional search, role filter, active status filter, and pagination."""
    stmt = select(User)
    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                User.full_name.ilike(pat),
                User.username.ilike(pat),
                User.email.ilike(pat),
                User.phone.ilike(pat),
            )
        )
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if role_name and role_name.strip():
        sub = (
            select(UserRole.user_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.name == role_name.strip().lower())
        )
        stmt = stmt.where(User.id.in_(sub))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    users = list(
        db.scalars(
            stmt.order_by(User.created_at.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    items = [_serialize_user_summary(db, u) for u in users]
    return UserListResponse(items=items, total=int(total), page=page, page_size=page_size)


def get_user_detail(db: Session, *, target_user_id: uuid.UUID) -> UserDetailResponse:
    """Return user summary along with recent security/audit activity."""
    user = db.scalar(select(User).where(User.id == target_user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")
    summary = _serialize_user_summary(db, user)
    activity = get_user_activity(db, target_user_id=target_user_id, limit=30)
    return UserDetailResponse(**summary.model_dump(), recent_activity=activity)


def get_user_activity(
    db: Session,
    *,
    target_user_id: uuid.UUID,
    limit: int = 50,
) -> list[SecurityAuditItem]:
    """Return audit activity performed by or targeting a user."""
    user = db.scalar(select(User.id).where(User.id == target_user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(
                or_(
                    AuditLog.user_id == target_user_id,
                    AuditLog.entity_id == target_user_id,
                )
            )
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


def update_user_and_role(
    db: Session,
    *,
    actor: User,
    target_user_id: uuid.UUID,
    payload: UserUpdateRequest,
    ip_address: str | None = None,
) -> UserSummaryItem:
    """Update user profile, status, lockout, or role while strictly protecting Owner accounts."""
    actor_roles = set(get_user_roles(db, actor.id))
    target = db.scalar(select(User).where(User.id == target_user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    target_roles = get_user_roles(db, target.id)
    target_is_owner = "owner" in target_roles

    if target_is_owner and "owner" not in actor_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Owner account can modify an Owner user.",
        )

    before_data = {
        "full_name": target.full_name,
        "phone": target.phone,
        "is_active": target.is_active,
        "is_locked": target.is_locked,
        "roles": target_roles,
    }
    now = datetime.now(timezone.utc)

    if payload.full_name is not None:
        target.full_name = payload.full_name.strip()

    if payload.phone is not None:
        raw_phone = payload.phone.strip()
        if raw_phone:
            try:
                norm_phone = normalize_indian_phone(raw_phone, strict_mobile=not target_is_owner)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            dup = db.scalar(
                select(User.id).where(User.phone_normalized == norm_phone, User.id != target.id)
            )
            if dup is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Mobile number is already registered.")
            if target.phone_normalized != norm_phone:
                target.phone_verified = False
            target.phone = norm_phone
        else:
            target.phone = None
            target.phone_verified = False

    if payload.unlock_account:
        target.is_locked = False
        target.failed_login_attempts = 0
        target.locked_until = None

    if payload.is_active is not None and payload.is_active != target.is_active:
        if target_is_owner and payload.is_active is False:
            if _count_active_owners(db) <= 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot deactivate the last active Owner account.",
                )
        target.is_active = payload.is_active
        if not payload.is_active:
            target.sessions_revoked_at = now
            db.execute(
                update(RefreshToken)
                .where(RefreshToken.user_id == target.id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )

    if payload.role_name is not None:
        desired_role_name = payload.role_name.strip().lower()
        if target_roles != [desired_role_name]:
            if desired_role_name == "owner":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Owner role cannot be assigned through user management.",
                )
            if target_is_owner and _count_active_owners(db) <= 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot remove or demote the last active Owner account.",
                )
            if desired_role_name == "admin" and "owner" not in actor_roles:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only the Owner can assign the Administrator role.",
                )
            role_obj = db.scalar(select(Role).where(Role.name == desired_role_name, Role.is_active.is_(True)))
            if role_obj is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Role '{desired_role_name}' not found.")

            db.execute(delete(UserRole).where(UserRole.user_id == target.id))
            db.add(UserRole(user_id=target.id, role_id=role_obj.id, assigned_by_user_id=actor.id))
            db.flush()

    updated_roles = get_user_roles(db, target.id)
    db.add(
        AuditLog(
            user_id=actor.id,
            action="USER_UPDATED",
            entity_type="users",
            entity_id=target.id,
            before_data=before_data,
            after_data={
                "full_name": target.full_name,
                "phone": target.phone,
                "is_active": target.is_active,
                "is_locked": target.is_locked,
                "roles": updated_roles,
            },
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(target)
    return _serialize_user_summary(db, target)


def revoke_user_sessions(
    db: Session,
    *,
    actor: User,
    target_user_id: uuid.UUID,
    ip_address: str | None = None,
) -> dict[str, int]:
    """Revoke all active sessions for a user immediately."""
    actor_roles = set(get_user_roles(db, actor.id))
    target = db.scalar(select(User).where(User.id == target_user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    target_roles = get_user_roles(db, target.id)
    if "owner" in target_roles and "owner" not in actor_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Owner can revoke sessions for an Owner account.",
        )

    now = datetime.now(timezone.utc)
    target.sessions_revoked_at = now
    res = db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == target.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    revoked_count = int(res.rowcount or 0)
    db.add(
        AuditLog(
            user_id=actor.id,
            action="USER_SESSIONS_REVOKED",
            entity_type="users",
            entity_id=target.id,
            after_data={"target_username": target.username, "revoked_tokens": revoked_count},
            ip_address=ip_address,
        )
    )
    db.commit()
    return {"revoked_tokens": revoked_count}


# ---------------------------------------------------------------------------
# Configurable RBAC Roles & Permissions
# ---------------------------------------------------------------------------


def list_permission_catalog(db: Session) -> list[PermissionCatalogItem]:
    """Return all active module:action permissions sorted cleanly."""
    if db.scalar(select(Permission.id).limit(1)) is None:
        seed_standard_permissions(db)
    rows = list(
        db.scalars(
            select(Permission)
            .where(Permission.is_active.is_(True))
            .order_by(Permission.module, Permission.action)
        ).all()
    )
    return [
        PermissionCatalogItem(
            id=p.id,
            module=p.module,
            action=p.action,
            permission_key=f"{p.module}:{p.action}",
            description=p.description,
        )
        for p in rows
    ]


def list_roles_with_permissions(db: Session, *, actor: User) -> list[RoleDetailResponse]:
    """List built-in roles with user counts and currently configured permissions."""
    if db.scalar(select(Permission.id).limit(1)) is None:
        seed_standard_permissions(db)
    actor_roles = set(get_user_roles(db, actor.id))
    roles = list(db.scalars(select(Role).where(Role.is_active.is_(True)).order_by(Role.name)).all())

    all_active_keys = sorted(
        f"{m}:{a}"
        for m, a in db.execute(
            select(Permission.module, Permission.action).where(Permission.is_active.is_(True))
        ).all()
    )

    result: list[RoleDetailResponse] = []
    for role in roles:
        user_count = (
            db.scalar(
                select(func.count(func.distinct(UserRole.user_id)))
                .join(User, User.id == UserRole.user_id)
                .where(UserRole.role_id == role.id, User.is_active.is_(True))
            )
            or 0
        )
        if role.name == "owner":
            perm_keys = list(all_active_keys)
            editable = False
        else:
            perm_keys = sorted(
                f"{m}:{a}"
                for m, a in db.execute(
                    select(Permission.module, Permission.action)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role.id, Permission.is_active.is_(True))
                ).all()
            )
            editable = "owner" in actor_roles if role.name == "admin" else True

        result.append(
            RoleDetailResponse(
                id=role.id,
                name=role.name,
                display_name=role.display_name,
                description=role.description,
                is_active=role.is_active,
                is_editable=editable,
                user_count=int(user_count),
                permission_keys=perm_keys,
            )
        )
    return result


def update_role_permissions(
    db: Session,
    *,
    actor: User,
    role_id: uuid.UUID,
    payload: RolePermissionsUpdateRequest,
    ip_address: str | None = None,
) -> RoleDetailResponse:
    """Update assigned permissions for a configurable non-Owner role with audit snapshot."""
    actor_roles = set(get_user_roles(db, actor.id))
    role = db.scalar(select(Role).where(Role.id == role_id, Role.is_active.is_(True)).with_for_update())
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found.")
    if role.name == "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner permissions cannot be restricted or modified.",
        )
    if role.name == "admin" and "owner" not in actor_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the Owner can modify Administrator role permissions.",
        )

    catalog = {
        f"{p.module}:{p.action}": p
        for p in db.scalars(select(Permission).where(Permission.is_active.is_(True))).all()
    }
    requested_keys = sorted({k.strip().lower() for k in payload.permission_keys if k.strip()})
    unknown = [k for k in requested_keys if k not in catalog]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown permission key(s): {', '.join(unknown)}")

    before_keys = sorted(
        f"{m}:{a}"
        for m, a in db.execute(
            select(Permission.module, Permission.action)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == role.id)
        ).all()
    )

    db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    for key in requested_keys:
        db.add(RolePermission(role_id=role.id, permission_id=catalog[key].id))

    db.add(
        AuditLog(
            user_id=actor.id,
            action="ROLE_PERMISSIONS_UPDATED",
            entity_type="roles",
            entity_id=role.id,
            before_data={"role": role.name, "permissions": before_keys},
            after_data={"role": role.name, "permissions": requested_keys},
            ip_address=ip_address,
        )
    )
    db.commit()

    all_roles = list_roles_with_permissions(db, actor=actor)
    return next(r for r in all_roles if r.id == role.id)


# ---------------------------------------------------------------------------
# Owner-Controlled Employee Invitations
# ---------------------------------------------------------------------------


def _serialize_invitation(db: Session, inv: UserInvitation) -> EmployeeInvitationResponse:
    role = db.scalar(select(Role).where(Role.id == inv.role_id))
    inviter_name = (
        db.scalar(select(User.full_name).where(User.id == inv.invited_by_user_id))
        if inv.invited_by_user_id
        else None
    )
    return EmployeeInvitationResponse(
        id=inv.id,
        full_name=inv.full_name,
        email=inv.email,
        phone=inv.phone,
        role_id=inv.role_id,
        role_name=role.name if role else "staff",
        role_display_name=role.display_name if role else "Staff",
        verification_channel=inv.verification_channel,
        status=inv.status,
        delivery_status=inv.delivery_status,
        contact_verified_at=inv.contact_verified_at,
        expires_at=inv.expires_at,
        resent_count=inv.resent_count,
        last_sent_at=inv.last_sent_at,
        invited_by_name=inviter_name,
        created_at=inv.created_at,
    )


def list_invitations(db: Session, *, status_filter: str | None = None) -> list[EmployeeInvitationResponse]:
    """List employee invitations after marking expired pending rows cleanly."""
    now = datetime.now(timezone.utc)
    db.execute(
        update(UserInvitation)
        .where(UserInvitation.status == "PENDING", UserInvitation.expires_at <= now)
        .values(status="EXPIRED")
    )
    db.commit()

    stmt = select(UserInvitation)
    if status_filter and status_filter.strip():
        stmt = stmt.where(UserInvitation.status == status_filter.strip().upper())
    rows = list(db.scalars(stmt.order_by(UserInvitation.created_at.desc()).limit(100)).all())
    return [_serialize_invitation(db, row) for row in rows]


def _dispatch_invitation_credentials(
    db: Session,
    *,
    inv: UserInvitation,
    role: Role,
    raw_invite_token: str,
    settings: Settings,
    ip_address: str | None,
) -> None:
    now = datetime.now(timezone.utc)
    channel = inv.verification_channel
    target = inv.email if channel == "EMAIL" else (inv.phone_normalized or "")
    purpose = f"INVITE_{channel}"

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
        channel=channel,
        target_identifier=target,
        ip_address=ip_address,
        expires_at=now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES),
        max_attempts=settings.OTP_MAX_ATTEMPTS,
    )
    db.add(challenge)
    db.flush()

    base_url = settings.FRONTEND_BASE_URL.rstrip("/")
    invite_link = f"{base_url}/accept-invite?token={raw_invite_token}"

    if channel == "EMAIL":
        receipt = send_invitation_email(
            settings,
            to_email=target,
            full_name=inv.full_name,
            role_display=role.display_name,
            invite_link=invite_link,
            otp_code=otp_code,
            expire_hours=settings.INVITATION_EXPIRE_HOURS,
        )
    else:
        receipt = send_sms_otp_message(
            settings,
            phone_e164=target,
            otp_code=otp_code,
            text_message=(
                f"Adinath Agro Service: Invite for {role.display_name}. "
                f"OTP: {otp_code}. Activate at: {invite_link}"
            ),
            purpose_label="INVITE_SMS",
        )
    challenge.provider_name = receipt.provider
    challenge.provider_message_id = receipt.message_id
    challenge.delivery_status = "SENT"
    inv.delivery_status = "SENT"
    inv.last_sent_at = now


def create_employee_invitation(
    db: Session,
    *,
    actor: User,
    payload: EmployeeInvitationCreateRequest,
    settings: Settings,
    ip_address: str | None = None,
) -> EmployeeInvitationResponse:
    """Create and dispatch an Owner/Admin-controlled employee invitation."""
    actor_roles = set(get_user_roles(db, actor.id))
    role_name = payload.role_name.strip().lower()
    if role_name == "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot invite a user with the Owner role.",
        )
    if role_name == "admin" and "owner" not in actor_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the Owner can invite an Administrator.",
        )

    role = db.scalar(select(Role).where(Role.name == role_name, Role.is_active.is_(True)))
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Role '{role_name}' not found.")

    channel = payload.verification_channel
    email = str(payload.email).strip().lower() if payload.email else None
    phone_norm: str | None = None
    if payload.phone and payload.phone.strip():
        try:
            phone_norm = normalize_indian_phone(payload.phone, strict_mobile=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if channel == "EMAIL":
        if not email:
            raise HTTPException(status_code=422, detail="Email address is required when Email invitation is selected.")
        if not is_email_configured(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Email provider is not configured. Configure SMTP or Email API credentials before sending Email invitations.",
            )
    else:
        if not phone_norm:
            raise HTTPException(status_code=422, detail="Indian mobile number is required when SMS invitation is selected.")
        if not is_sms_configured(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="SMS provider is not configured. Configure Indian SMS gateway credentials before sending SMS invitations.",
            )

    # Reject duplicates against existing Users
    user_dup_filters = []
    if email:
        user_dup_filters.append(User.email == email)
    if phone_norm:
        user_dup_filters.append(User.phone_normalized == phone_norm)
    if user_dup_filters and db.scalar(select(User.id).where(or_(*user_dup_filters))) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user account with this email or mobile number already exists.",
        )

    now = datetime.now(timezone.utc)
    # Expire overdue pending invites cleanly before duplicate check
    db.execute(
        update(UserInvitation)
        .where(UserInvitation.status == "PENDING", UserInvitation.expires_at <= now)
        .values(status="EXPIRED")
    )
    db.flush()

    inv_dup_filters = []
    if email:
        inv_dup_filters.append(UserInvitation.email == email)
    if phone_norm:
        inv_dup_filters.append(UserInvitation.phone_normalized == phone_norm)
    if inv_dup_filters:
        existing_pending = db.scalar(
            select(UserInvitation.id).where(UserInvitation.status == "PENDING", or_(*inv_dup_filters))
        )
        if existing_pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A pending invitation already exists for this email or mobile number.",
            )

    raw_invite_token = secrets.token_urlsafe(32)
    inv = UserInvitation(
        full_name=payload.full_name.strip(),
        email=email,
        phone=phone_norm,
        role_id=role.id,
        token_hash=hash_token_sha256(raw_invite_token),
        verification_channel=channel,
        status="PENDING",
        expires_at=now + timedelta(hours=settings.INVITATION_EXPIRE_HOURS),
        invited_by_user_id=actor.id,
    )
    db.add(inv)
    db.flush()

    try:
        _dispatch_invitation_credentials(
            db,
            inv=inv,
            role=role,
            raw_invite_token=raw_invite_token,
            settings=settings,
            ip_address=ip_address,
        )
    except ProviderDeliveryError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    db.add(
        AuditLog(
            user_id=actor.id,
            action="EMPLOYEE_INVITED",
            entity_type="user_invitations",
            entity_id=inv.id,
            after_data={
                "full_name": inv.full_name,
                "email": inv.email,
                "phone": inv.phone_normalized,
                "role": role.name,
                "channel": channel,
            },
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(inv)
    return _serialize_invitation(db, inv)


def resend_employee_invitation(
    db: Session,
    *,
    actor: User,
    invitation_id: uuid.UUID,
    settings: Settings,
    ip_address: str | None = None,
) -> EmployeeInvitationResponse:
    """Rotate token/OTP and resend a pending or recently expired employee invitation."""
    inv = db.scalar(
        select(UserInvitation)
        .where(UserInvitation.id == invitation_id)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found.")
    if inv.status in {"ACCEPTED", "REVOKED"}:
        raise HTTPException(status_code=400, detail=f"Cannot resend an invitation with status {inv.status}.")

    now = datetime.now(timezone.utc)
    if inv.last_sent_at and (now - inv.last_sent_at).total_seconds() < settings.OTP_RESEND_COOLDOWN_SECONDS:
        wait_secs = max(1, int(settings.OTP_RESEND_COOLDOWN_SECONDS - (now - inv.last_sent_at).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {wait_secs} seconds before resending this invitation.",
        )

    role = db.scalar(select(Role).where(Role.id == inv.role_id))
    if role is None:
        raise HTTPException(status_code=404, detail="Assigned role no longer exists.")

    raw_invite_token = secrets.token_urlsafe(32)
    inv.token_hash = hash_token_sha256(raw_invite_token)
    inv.status = "PENDING"
    inv.expires_at = now + timedelta(hours=settings.INVITATION_EXPIRE_HOURS)
    inv.contact_verified_at = None
    inv.resent_count += 1

    try:
        _dispatch_invitation_credentials(
            db,
            inv=inv,
            role=role,
            raw_invite_token=raw_invite_token,
            settings=settings,
            ip_address=ip_address,
        )
    except ProviderDeliveryError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    db.add(
        AuditLog(
            user_id=actor.id,
            action="INVITATION_RESENT",
            entity_type="user_invitations",
            entity_id=inv.id,
            after_data={"resent_count": inv.resent_count, "channel": inv.verification_channel},
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(inv)
    return _serialize_invitation(db, inv)


def revoke_employee_invitation(
    db: Session,
    *,
    actor: User,
    invitation_id: uuid.UUID,
    ip_address: str | None = None,
) -> EmployeeInvitationResponse:
    """Revoke an outstanding employee invitation so its token and OTP can no longer be used."""
    inv = db.scalar(
        select(UserInvitation)
        .where(UserInvitation.id == invitation_id)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found.")
    if inv.status == "ACCEPTED":
        raise HTTPException(status_code=400, detail="Cannot revoke an invitation that was already accepted.")
    if inv.status == "REVOKED":
        return _serialize_invitation(db, inv)

    now = datetime.now(timezone.utc)
    inv.status = "REVOKED"
    inv.revoked_at = now
    db.execute(
        update(MfaOtpChallenge)
        .where(
            MfaOtpChallenge.invitation_id == inv.id,
            MfaOtpChallenge.verified_at.is_(None),
            MfaOtpChallenge.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    db.add(
        AuditLog(
            user_id=actor.id,
            action="INVITATION_REVOKED",
            entity_type="user_invitations",
            entity_id=inv.id,
            ip_address=ip_address,
        )
    )
    db.commit()
    db.refresh(inv)
    return _serialize_invitation(db, inv)
