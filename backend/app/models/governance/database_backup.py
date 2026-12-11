"""Database backup & recovery execution metadata model."""

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin


class DatabaseBackup(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Metadata record tracking automated and manual PostgreSQL database backups and verification."""

    __tablename__ = "database_backups"
    __table_args__ = (
        CheckConstraint(
            "backup_type IN ('MANUAL', 'DAILY', 'WEEKLY', 'MONTHLY', 'PRE_MIGRATION')",
            name="valid_backup_type",
        ),
        CheckConstraint(
            "retention_tier IN ('DAILY', 'WEEKLY', 'MONTHLY', 'PRE_MIGRATION', 'MANUAL')",
            name="valid_retention_tier",
        ),
        CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'VERIFIED', 'FAILED', 'DELETED_BY_RETENTION')",
            name="valid_status",
        ),
        CheckConstraint(
            "backup_format IN ('CUSTOM', 'PLAIN')",
            name="valid_backup_format",
        ),
        CheckConstraint("file_size_bytes >= 0", name="file_size_non_negative"),
        Index(None, "environment", "created_at"),
        Index(None, "status", "retention_tier"),
    )

    environment: Mapped[str] = mapped_column(String(24), nullable=False)
    database_identifier: Mapped[str] = mapped_column(String(120), nullable=False)
    backup_type: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="MANUAL",
        server_default=text("'MANUAL'"),
    )
    retention_tier: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="MANUAL",
        server_default=text("'MANUAL'"),
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="RUNNING",
        server_default=text("'RUNNING'"),
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    backup_format: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="CUSTOM",
        server_default=text("'CUSTOM'"),
    )
    is_encrypted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    encryption_algorithm: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    alembic_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pg_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    integrity_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    retain_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    @validates("backup_type", "retention_tier", "status", "backup_format")
    def _normalize_upper(self, _key: str, value: str) -> str:
        return value.strip().upper()
