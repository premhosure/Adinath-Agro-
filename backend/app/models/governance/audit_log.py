"""Append-only audit log model with strict secret exclusion."""

from typing import Any
import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin

_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "otp",
    "totp",
    "recovery_code",
    "encryption_key",
    "private_key",
    "api_key",
    "credential",
    "authorization",
    "cookie",
    "jwt",
)


def _is_sensitive_key(key: str) -> bool:
    """Return True when a JSON key name represents a secret or credential."""
    lowered = key.strip().lower()
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def sanitize_audit_payload(value: Any) -> Any:
    """Recursively strip sensitive keys from JSON payloads prior to persistence."""
    if value is None:
        return None
    if isinstance(value, dict):
        return {
            k: sanitize_audit_payload(v)
            for k, v in value.items()
            if not _is_sensitive_key(str(k))
        }
    if isinstance(value, list):
        return [sanitize_audit_payload(item) for item in value]
    return value


class AuditLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only audit trail excluding passwords, tokens, OTPs, and keys."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index(None, "entity_type", "entity_id", "created_at"),
        Index(None, "user_id", "created_at"),
        Index(None, "correlation_id"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    @validates("before_data", "after_data")
    def _strip_secrets(
        self,
        _key: str,
        value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Enforce secret exclusion policy on audit snapshots."""
        return sanitize_audit_payload(value)
