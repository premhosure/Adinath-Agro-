"""Password hashing (Argon2id), JWT tokens, OTP/TOTP helpers, and encryption utilities."""

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import os
from pathlib import Path
import re
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote
import uuid

import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
import qrcode
import qrcode.image.svg

from app.core.config import Settings

ALLOWED_JWT_ALGORITHMS = ("HS256", "HS384", "HS512")

_password_hasher = PasswordHash((Argon2Hasher(),))
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Validated claims extracted from a JWT access or purpose token."""

    user_id: uuid.UUID
    username: str
    roles: list[str]
    jti: str
    sid: str | None = None
    token_use: str = "access"
    iat: int | None = None
    remember_device: bool = False


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(plain_password, password_hash)
    except Exception:
        return False


def validate_password_policy(password: str) -> None:
    """Enforce minimum password complexity without exposing password contents."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not any(ch.isupper() for ch in password):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not any(ch.islower() for ch in password):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not any(ch.isdigit() for ch in password):
        raise ValueError("Password must contain at least one digit.")


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Compute a deterministic SHA-256 hex digest for token/invite storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_token_sha256(raw_token: str) -> str:
    """Hash an opaque token using SHA-256."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def normalize_indian_phone(raw_phone: str | None, *, strict_mobile: bool = True) -> str | None:
    """Normalize an Indian mobile number to canonical '+91XXXXXXXXXX' format.

    When strict_mobile=True (default for new registrations, invitations, and SMS OTP),
    enforces 10-digit Indian mobile numbers starting with 6-9 (with optional +91/91/0 prefix).
    When strict_mobile=False (used for login identifier lookups and preserving legacy records),
    normalizes any 10-digit Indian sequence cleanly without rejecting historical entries.
    """
    if raw_phone is None:
        return None
    cleaned = re.sub(r"[\s\-().]+", "", raw_phone.strip())
    if not cleaned:
        return None

    digits = cleaned[1:] if cleaned.startswith("+") else cleaned
    if not digits.isdigit():
        if strict_mobile:
            raise ValueError("Enter a valid 10-digit Indian mobile number (e.g. +919876543210).")
        return None

    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]

    if len(digits) != 10:
        if strict_mobile:
            raise ValueError("Mobile number must contain 10 digits (e.g. 9876543210 or +919876543210).")
        return None

    if strict_mobile and digits[0] not in "6789":
        raise ValueError("Enter a valid Indian mobile number starting with 6, 7, 8, or 9.")

    return f"+91{digits}"


def mask_email(email: str | None) -> str:
    """Mask an email address safely for UI hints and non-secret logs."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "*" * max(1, len(local) - 1)
    else:
        masked_local = local[:2] + "*" * min(5, len(local) - 2)
    return f"{masked_local}@{domain}"


def mask_phone(phone: str | None) -> str:
    """Mask a mobile number safely while preserving the last 4 digits."""
    if not phone:
        return "***"
    digits = re.sub(r"\D+", "", phone)
    if len(digits) <= 4:
        return "******"
    prefix = "+91" if len(digits) >= 10 else ""
    return f"{prefix}XXXXXX{digits[-4:]}"


def _derive_hmac_key(settings: Settings, purpose_tag: str, override_secret: str | None = None) -> bytes:
    base = (override_secret or settings.JWT_SECRET_KEY).encode("utf-8")
    return hmac.new(base, purpose_tag.encode("utf-8"), hashlib.sha256).digest()


def generate_numeric_otp(digits: int = 6) -> str:
    """Generate a cryptographically random N-digit numeric OTP."""
    return f"{secrets.randbelow(10 ** digits):0{digits}d}"


def hash_otp_code(otp: str, salt: str, settings: Settings) -> str:
    """Compute a salted HMAC-SHA256 digest for time-limited single-use OTP storage."""
    key = _derive_hmac_key(settings, "otp-hmac-v1", settings.OTP_HMAC_SECRET)
    msg = f"{salt}:{otp.strip()}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_otp_code(otp: str, salt: str, stored_hash: str, settings: Settings) -> bool:
    """Constant-time verification of a user-entered OTP against its stored HMAC digest."""
    expected = hash_otp_code(otp, salt, settings)
    return hmac.compare_digest(expected, stored_hash)


def generate_recovery_codes(count: int = 10) -> list[str]:
    """Generate distinct human-readable single-use recovery codes (XXXX-XXXX-XXXX)."""
    codes: list[str] = []
    seen: set[str] = set()
    while len(codes) < count:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
        formatted = f"{raw[:4]}-{raw[4:8]}-{raw[8:12]}"
        if formatted not in seen:
            seen.add(formatted)
            codes.append(formatted)
    return codes


def hash_recovery_code(raw_code: str, settings: Settings) -> str:
    """Normalize and HMAC-SHA256 hash an MFA recovery code for DB storage."""
    normalized = re.sub(r"[^A-Z0-9]+", "", raw_code.strip().upper())
    key = _derive_hmac_key(settings, "recovery-code-v1", settings.OTP_HMAC_SECRET)
    return hmac.new(key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_totp_secret() -> str:
    """Generate a 160-bit Base32 TOTP secret compatible with Google Authenticator / Authy."""
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def encrypt_secret(plaintext: str, settings: Settings) -> str:
    """Encrypt and authenticate a sensitive secret string before DB persistence."""
    enc_key = _derive_hmac_key(settings, "totp-aes-ctr-hmac-enc-v1", settings.TOTP_ENCRYPTION_KEY)
    mac_key = _derive_hmac_key(settings, "totp-aes-ctr-hmac-mac-v1", settings.TOTP_ENCRYPTION_KEY)
    nonce = os.urandom(16)
    pt_bytes = plaintext.encode("utf-8")

    keystream = bytearray()
    counter = 0
    while len(keystream) < len(pt_bytes):
        block = hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest()
        keystream.extend(block)
        counter += 1

    ct_bytes = bytes(a ^ b for a, b in zip(pt_bytes, keystream[: len(pt_bytes)]))
    tag = hmac.new(mac_key, b"v1:" + nonce + ct_bytes, hashlib.sha256).digest()
    return (
        f"v1:{base64.urlsafe_b64encode(nonce).decode('ascii')}:"
        f"{base64.urlsafe_b64encode(ct_bytes).decode('ascii')}:"
        f"{base64.urlsafe_b64encode(tag).decode('ascii')}"
    )


def decrypt_secret(encrypted_blob: str, settings: Settings) -> str:
    """Verify integrity and decrypt a secret encrypted by encrypt_secret()."""
    parts = encrypted_blob.split(":")
    if len(parts) != 4 or parts[0] != "v1":
        raise ValueError("Unsupported encrypted secret format.")

    enc_key = _derive_hmac_key(settings, "totp-aes-ctr-hmac-enc-v1", settings.TOTP_ENCRYPTION_KEY)
    mac_key = _derive_hmac_key(settings, "totp-aes-ctr-hmac-mac-v1", settings.TOTP_ENCRYPTION_KEY)
    nonce = base64.urlsafe_b64decode(parts[1].encode("ascii"))
    ct_bytes = base64.urlsafe_b64decode(parts[2].encode("ascii"))
    tag = base64.urlsafe_b64decode(parts[3].encode("ascii"))

    expected_tag = hmac.new(mac_key, b"v1:" + nonce + ct_bytes, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Encrypted secret integrity check failed.")

    keystream = bytearray()
    counter = 0
    while len(keystream) < len(ct_bytes):
        block = hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest()
        keystream.extend(block)
        counter += 1

    pt_bytes = bytes(a ^ b for a, b in zip(ct_bytes, keystream[: len(ct_bytes)]))
    return pt_bytes.decode("utf-8")


def compute_totp_code(
    secret_b32: str,
    *,
    for_time: int | None = None,
    step_seconds: int = 30,
    digits: int = 6,
) -> str:
    """Compute an RFC 6238 SHA-1 TOTP code for the given Base32 secret."""
    normalized = secret_b32.strip().replace(" ", "").upper()
    pad_len = (-len(normalized)) % 8
    secret_bytes = base64.b32decode(normalized + ("=" * pad_len), casefold=True)

    timestamp = int(time.time() if for_time is None else for_time)
    counter = timestamp // step_seconds
    counter_bytes = struct.pack(">Q", counter)

    digest = hmac.new(secret_bytes, counter_bytes, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary_code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    otp = binary_code % (10 ** digits)
    return f"{otp:0{digits}d}"


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    for_time: int | None = None,
    window: int = 1,
    step_seconds: int = 30,
) -> bool:
    """Verify a 6-digit TOTP code allowing +-window 30-second drift."""
    cleaned = re.sub(r"\s+", "", str(code or ""))
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False
    base_ts = int(time.time() if for_time is None else for_time)
    for offset in range(-window, window + 1):
        candidate = compute_totp_code(
            secret_b32,
            for_time=base_ts + (offset * step_seconds),
            step_seconds=step_seconds,
        )
        if hmac.compare_digest(candidate, cleaned):
            return True
    return False


def build_totp_uri_and_qr_svg(
    secret_b32: str,
    account_label: str,
    issuer: str = "Adinath Agro Service",
) -> tuple[str, str]:
    """Build standard otpauth:// URI and an ISO-18004 SVG data URI for authenticator QR scan."""
    label = f"{quote(issuer)}:{quote(account_label)}"
    otpauth_uri = (
        f"otpauth://totp/{label}"
        f"?secret={secret_b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )
    qr = qrcode.QRCode(border=2, box_size=8)
    qr.add_data(otpauth_uri)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    svg_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return otpauth_uri, f"data:image/svg+xml;base64,{svg_b64}"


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
    sid: str | None = None,
    token_use: str = "access",
    expires_minutes: int | None = None,
    remember_device: bool = False,
) -> str:
    """Issue a signed JWT access token with strict issuer, audience, and expiry."""
    _assert_safe_jwt_key(settings)
    if settings.JWT_ALGORITHM not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError(f"Unsupported JWT algorithm: {settings.JWT_ALGORITHM}")

    now = datetime.now(timezone.utc)
    ttl_mins = expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    expires_at = now + timedelta(minutes=ttl_mins)
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "roles": roles,
        "jti": str(uuid.uuid4()),
        "token_use": token_use,
        "remember_device": bool(remember_device),
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    if sid:
        claims["sid"] = sid
    return jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_purpose_token(
    *,
    user_id: uuid.UUID,
    username: str,
    purpose: str,
    settings: Settings,
    expires_minutes: int = 5,
    extra_claims: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Create a short-lived single-purpose JWT (e.g., mfa_challenge or totp_enroll) and return (token, jti)."""
    _assert_safe_jwt_key(settings)
    jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "roles": [],
        "jti": jti,
        "token_use": purpose,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
    }
    if extra_claims:
        claims.update(extra_claims)
    token = jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, jti


def decode_purpose_token(token: str, settings: Settings, *, expected_purpose: str) -> dict[str, Any]:
    """Decode and strictly verify a single-purpose token such as MFA challenge or TOTP enrollment."""
    _assert_safe_jwt_key(settings)
    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        issuer=settings.JWT_ISSUER,
        audience=settings.JWT_AUDIENCE,
        options={"require": ["sub", "exp", "iat", "iss", "aud", "jti", "token_use"]},
    )
    if str(payload.get("token_use")) != expected_purpose:
        raise InvalidTokenError("Unexpected token purpose.")
    return payload


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and validate a JWT access token against allowed algorithms, purpose, and claims."""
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
    token_use = str(payload.get("token_use") or "access")
    if token_use != "access":
        raise InvalidTokenError("Token cannot be used as an API access token.")

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise InvalidTokenError("Invalid subject claim") from exc

    return TokenPayload(
        user_id=user_id,
        username=str(payload.get("username", "")),
        roles=[str(r) for r in payload.get("roles", [])],
        jti=str(payload["jti"]),
        sid=str(payload["sid"]) if payload.get("sid") else None,
        token_use=token_use,
        iat=int(payload["iat"]) if payload.get("iat") is not None else None,
        remember_device=bool(payload.get("remember_device", False)),
    )


_BACKUP_MAGIC = b"ADINATH-BKP-V1\x00\x00"


def _derive_backup_keys(encryption_key: str) -> tuple[bytes, bytes]:
    raw_key = encryption_key.strip().encode("utf-8")
    if len(raw_key) < 16:
        raise ValueError("BACKUP_ENCRYPTION_KEY must be at least 16 characters.")
    enc_key = hmac.new(raw_key, b"adinath-backup-aes-ctr-v1", hashlib.sha256).digest()
    mac_key = hmac.new(raw_key, b"adinath-backup-hmac-sha256-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _ctr_xor_chunk(enc_key: bytes, nonce: bytes, counter: int, data: bytes) -> tuple[bytes, int]:
    out = bytearray(len(data))
    pos = 0
    total = len(data)
    while pos < total:
        block = hashlib.sha256(enc_key + nonce + struct.pack(">Q", counter)).digest()
        counter += 1
        take = min(32, total - pos)
        for i in range(take):
            out[pos + i] = data[pos + i] ^ block[i]
        pos += take
    return bytes(out), counter


def encrypt_backup_file(source_path: Path, target_path: Path, encryption_key: str) -> None:
    """Encrypt a PostgreSQL dump file at rest using streaming CTR + HMAC-SHA256 authentication."""
    enc_key, mac_key = _derive_backup_keys(encryption_key)
    nonce = os.urandom(16)
    mac = hmac.new(mac_key, _BACKUP_MAGIC + nonce, hashlib.sha256)
    counter = 0

    with open(source_path, "rb") as src, open(target_path, "wb") as dst:
        dst.write(_BACKUP_MAGIC)
        dst.write(nonce)
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            cipher, counter = _ctr_xor_chunk(enc_key, nonce, counter, chunk)
            mac.update(cipher)
            dst.write(cipher)
        dst.write(mac.digest())


def decrypt_backup_file(source_path: Path, target_path: Path, encryption_key: str) -> None:
    """Authenticate HMAC-SHA256 over the full backup file, then decrypt to target_path."""
    enc_key, mac_key = _derive_backup_keys(encryption_key)
    file_size = source_path.stat().st_size
    header_len = len(_BACKUP_MAGIC) + 16
    if file_size < header_len + 32:
        raise ValueError("Encrypted backup file is truncated or malformed.")

    cipher_len = file_size - header_len - 32
    with open(source_path, "rb") as src:
        magic = src.read(len(_BACKUP_MAGIC))
        if magic != _BACKUP_MAGIC:
            raise ValueError("Unsupported encrypted backup header.")
        nonce = src.read(16)
        mac = hmac.new(mac_key, _BACKUP_MAGIC + nonce, hashlib.sha256)
        remaining = cipher_len
        while remaining > 0:
            chunk = src.read(min(65536, remaining))
            if not chunk:
                raise ValueError("Unexpected EOF reading encrypted backup.")
            mac.update(chunk)
            remaining -= len(chunk)
        stored_tag = src.read(32)
        if len(stored_tag) != 32 or not hmac.compare_digest(mac.digest(), stored_tag):
            raise ValueError("Encrypted backup HMAC verification failed (wrong key or corrupted file).")

        src.seek(header_len)
        counter = 0
        remaining = cipher_len
        with open(target_path, "wb") as dst:
            while remaining > 0:
                chunk = src.read(min(65536, remaining))
                plain, counter = _ctr_xor_chunk(enc_key, nonce, counter, chunk)
                dst.write(plain)
                remaining -= len(chunk)
