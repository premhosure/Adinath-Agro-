"""Shared FastAPI route dependencies for authentication, session checks, and RBAC."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Annotated
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.auth import RefreshToken, User
from app.services.auth import get_user_permissions, get_user_roles

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    """Validate Bearer JWT, active session, revocation timestamp, and inactivity timeout."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        token_payload = decode_access_token(credentials.credentials, settings)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = db.scalar(select(User).where(User.id == token_payload.user_id))
    now = datetime.now(timezone.utc)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or unavailable.",
        )

    if user.is_locked and user.locked_until and user.locked_until > now:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="User account is temporarily locked.",
        )

    if user.sessions_revoked_at is not None and token_payload.iat is not None:
        if token_payload.iat < int(user.sessions_revoked_at.timestamp()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has been revoked; please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    if token_payload.sid:
        try:
            family_uuid = uuid.UUID(token_payload.sid)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid session identifier.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

        active_session = db.scalar(
            select(RefreshToken.id).where(
                RefreshToken.user_id == user.id,
                RefreshToken.family_id == family_uuid,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
        )
        if active_session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session revoked or expired; please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    if user.last_activity_at is not None:
        inactivity_limit = timedelta(minutes=settings.INACTIVITY_TIMEOUT_MINUTES)
        if now - user.last_activity_at > inactivity_limit:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired due to inactivity.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    user.last_activity_at = now
    db.commit()
    setattr(user, "_current_sid", token_payload.sid)
    return user


def require_roles(*allowed_roles: str) -> Callable[[User, Session], User]:
    """Build a FastAPI dependency enforcing at least one matching RBAC role."""
    normalized_allowed = {role.strip().lower() for role in allowed_roles}

    def _checker(
        current_user: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> User:
        roles = set(get_user_roles(db, current_user.id))
        if not (roles & normalized_allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return current_user

    return _checker


def require_permission(module: str, action: str) -> Callable[[User, Session], User]:
    """Enforce fine-grained configurable RBAC module:action permission on a route."""
    required = f"{module.strip().lower()}:{action.strip().lower()}"

    def _checker(
        current_user: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> User:
        roles = get_user_roles(db, current_user.id)
        if "owner" in roles:
            return current_user
        perms = set(get_user_permissions(db, current_user.id, roles=roles))
        if required not in perms:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {required}.",
            )
        return current_user

    return _checker
