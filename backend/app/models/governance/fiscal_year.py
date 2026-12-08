"""Fiscal year governance model."""

from datetime import date, datetime
import uuid

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class FiscalYear(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Financial year boundary controlling document numbering and period locking."""

    __tablename__ = "fiscal_years"
    __table_args__ = (
        UniqueConstraint("name"),
        UniqueConstraint("start_date"),
        UniqueConstraint("end_date"),
        CheckConstraint("end_date > start_date", name="valid_date_range"),
        CheckConstraint("status IN ('OPEN', 'CLOSED')", name="valid_status"),
    )

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="OPEN",
        server_default=text("'OPEN'"),
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    closed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    @validates("name")
    def _normalize_name(self, _key: str, value: str) -> str:
        """Trim whitespace around fiscal year label."""
        return value.strip()

    @validates("status")
    def _normalize_status(self, _key: str, value: str) -> str:
        """Normalize fiscal year status to uppercase."""
        return value.strip().upper()
