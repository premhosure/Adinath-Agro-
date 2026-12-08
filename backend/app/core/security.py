"""Password hashing (Argon2id) and JWT token helpers (PyJWT)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import uuid

import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import Settings

ALLOWED_JWT_ALGORITHMS = ("HS256", "HS384", "HS512")

_password_hasher = PasswordHash((Argon2Hasher(),))


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Validated claims extracted from a JWT access token."""

    user_id: uuid.UUID
    username: str
    roles: list[str]
    jti: str


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(plain_password, password_hash)
    except Exception:
        return False


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Compute a deterministic SHA-256 hex digest for refresh token storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _assert_safe_jwt_key(settings: Settings) -> None:
    if settings.APP_ENV in {"staging", "production"} and (
        "change-me" in settings.JWT_SECRET_KEY or len(settings.JWT_SECRET_KEY) < 32
    ):
        raise RuntimeError(
            "JWT_SECRET_KEY must be overridden with a >= 32-character secret in staging/production."
        )


def create_access_token(
    *,
    user_id: uuid.UUID,
    username: str,
    roles: list[str],
    settings: Settings,
) -> str:
    """Issue a signed JWT access token with strict issuer, audience, and expiry."""
    _assert_safe_jwt_key(settings)
    if settings.JWT_ALGORITHM not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError(f"Unsupported JWT algorithm: {settings.JWT_ALGORITHM}")

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    claims = {
        "sub": str(user_id),
        "username": username,
        "roles": roles,
        "jti": str(uuid.uuid4()),
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    return jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and validate a JWT access token against allowed algorithms and claims."""
    _assert_safe_jwt_key(settings)
    if settings.JWT_ALGORITHM not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError(f"Unsupported JWT algorithm: {settings.JWT_ALGORITHM}")

    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        issuer=settings.JWT_ISSUER,
        audience=settings.JWT_AUDIENCE,
        options={"require": ["sub", "exp", "iat", "iss", "aud", "jti"]},
    )
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise InvalidTokenError("Invalid subject claim") from exc

    return TokenPayload(
        user_id=user_id,
        username=str(payload.get("username", "")),
        roles=[str(r) for r in payload.get("roles", [])],
        jti=str(payload["jti"]),
    )
