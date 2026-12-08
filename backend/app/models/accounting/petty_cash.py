"""Petty cash fund and transaction models integrated with GL journals."""

from datetime import date
from decimal import Decimal
import uuid

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class PettyCashFund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store petty cash fund enforcing non-negative cash balance."""

    __tablename__ = "petty_cash_funds"
    __table_args__ = (
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint("float_limit >= 0", name="float_limit_non_negative"),
        CheckConstraint("current_balance >= 0", name="balance_non_negative"),
        Index("uq_petty_cash_funds_lower_name", text("lower(btrim(name))"), unique=True),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    custodian_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    float_limit: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    current_balance: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    gl_account = relationship("Account", lazy="joined")

    @validates("name")
    def _clean(self, _key: str, value: str) -> str:
        return value.strip()


class PettyCashTransaction(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Petty cash replenishment or expense disbursement linked to a journal entry."""

    __tablename__ = "petty_cash_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('REPLENISHMENT', 'DISBURSEMENT')",
            name="valid_type",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("char_length(btrim(description)) > 0", name="description_non_empty"),
        Index(None, "fund_id", "transaction_date"),
    )

    fund_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("petty_cash_funds.id", ondelete="RESTRICT"),
        nullable=False,
    )
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    counter_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    receipt_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    fund = relationship("PettyCashFund", lazy="joined")
    counter_account = relationship("Account", lazy="joined")
    journal_entry = relationship("JournalEntry")
