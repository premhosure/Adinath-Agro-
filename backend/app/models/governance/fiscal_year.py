"""Fiscal year governance model."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class FiscalYear(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Financial year boundary controlling document numbering, period locking, and year-end closing."""

    __tablename__ = "fiscal_years"
    __table_args__ = (
        UniqueConstraint("name"),
        UniqueConstraint("start_date"),
        UniqueConstraint("end_date"),
        CheckConstraint("end_date > start_date", name="valid_date_range"),
        CheckConstraint("status IN ('UPCOMING', 'ACTIVE', 'OPEN', 'CLOSED')", name="valid_status"),
        Index(
            "uq_fiscal_years_single_active",
            "status",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index(
            "uq_fiscal_years_code_nonnull",
            "code",
            unique=True,
            postgresql_where=text("code IS NOT NULL"),
        ),
    )

    code: Mapped[str | None] = mapped_column(String(32), nullable=True)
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
    closing_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT", use_alter=True, name="fk_fiscal_years_closing_journal_entry_id"),
        nullable=True,
    )
    closing_equity_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT", use_alter=True, name="fk_fiscal_years_closing_equity_account_id"),
        nullable=True,
    )
    closing_net_profit_loss: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2),
        nullable=True,
    )
    closing_snapshot: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    opening_snapshot: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    closing_notes: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    reopened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reopened_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reopening_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    periods = relationship(
        "AccountingPeriod",
        back_populates="fiscal_year",
        order_by="AccountingPeriod.start_date",
    )

    @validates("code")
    def _normalize_code(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None

    @validates("name")
    def _normalize_name(self, _key: str, value: str) -> str:
        """Trim whitespace around fiscal year label."""
        return value.strip()

    @validates("status")
    def _normalize_status(self, _key: str, value: str) -> str:
        """Normalize fiscal year status to uppercase."""
        return value.strip().upper()
