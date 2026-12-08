"""Expense payment records settling posted expense payables."""

from datetime import date
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ExpensePayment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual cash, UPI, bank, or cheque payment against a posted expense."""

    __tablename__ = "expense_payments"
    __table_args__ = (
        UniqueConstraint("payment_number"),
        CheckConstraint(
            "payment_number = upper(btrim(payment_number)) AND char_length(payment_number) > 0",
            name="payment_number_normalized",
        ),
        CheckConstraint(
            "payment_mode IN ('CASH', 'UPI', 'BANK', 'CHEQUE', 'OTHER')",
            name="valid_payment_mode",
        ),
        CheckConstraint("status IN ('POSTED', 'REVERSED')", name="valid_status"),
        CheckConstraint("amount > 0", name="amount_positive"),
        Index(
            "uq_expense_payments_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "expense_id", "payment_date"),
        Index(None, "payment_mode", "payment_date"),
    )

    payment_number: Mapped[str] = mapped_column(String(40), nullable=False)
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expenses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="POSTED", server_default=text("'POSTED'")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    expense = relationship("Expense", back_populates="payments")
    bank_account = relationship("BankAccount", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")

    @validates("payment_number", "payment_mode", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()
