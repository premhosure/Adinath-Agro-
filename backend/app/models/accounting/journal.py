"""Immutable double-entry journal header and line models."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class JournalEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Balanced double-entry journal entry; immutable once POSTED."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("entry_number"),
        CheckConstraint(
            "entry_number = upper(btrim(entry_number)) AND char_length(entry_number) > 0",
            name="entry_number_normalized",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "source_type IN ('MANUAL', 'GRN', 'BANK', 'BANK_TRANSFER', 'PETTY_CASH', 'CASH_ADJUSTMENT', 'REVERSAL', 'SALES_INVOICE', 'SALES_DELIVERY', 'CUSTOMER_RECEIPT', 'ADVANCE_ALLOCATION', 'SALES_RETURN', 'SALES_RETURN_COGS', 'CUSTOMER_REFUND', 'EXPENSE', 'EXPENSE_PAYMENT', 'OPENING_STOCK', 'STOCK_ADJUSTMENT', 'SUPPLIER_BILL', 'SUPPLIER_PAYMENT', 'SUPPLIER_ADVANCE_ALLOCATION', 'PURCHASE_RETURN', 'YEAR_END_CLOSE')",
            name="valid_source_type",
        ),
        CheckConstraint("char_length(btrim(description)) > 0", name="description_non_empty"),
        CheckConstraint("total_debit >= 0 AND total_credit >= 0", name="totals_non_negative"),
        CheckConstraint(
            "status = 'DRAFT' OR (total_debit = total_credit AND total_debit > 0)",
            name="posted_balanced_non_zero",
        ),
        Index(None, "entry_date", "status"),
        Index(None, "source_type", "source_id"),
    )

    entry_number: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="DRAFT",
        server_default=text("'DRAFT'"),
    )
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="MANUAL",
        server_default=text("'MANUAL'"),
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    total_debit: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    total_credit: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    reversal_of_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversed_by_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    lines = relationship(
        "JournalEntryLine",
        back_populates="journal_entry",
        order_by="JournalEntryLine.line_number.asc()",
        lazy="selectin",
    )

    @validates("entry_number", "status", "source_type")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class JournalEntryLine(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Individual debit or credit leg belonging to a journal entry."""

    __tablename__ = "journal_entry_lines"
    __table_args__ = (
        UniqueConstraint("journal_entry_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("debit_amount >= 0 AND credit_amount >= 0", name="amounts_non_negative"),
        CheckConstraint(
            "(debit_amount > 0 AND credit_amount = 0) OR (credit_amount > 0 AND debit_amount = 0)",
            name="single_side_positive",
        ),
        Index(None, "account_id"),
    )

    journal_entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    debit_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    credit_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    journal_entry = relationship("JournalEntry", back_populates="lines")
    account = relationship("Account", lazy="joined")
