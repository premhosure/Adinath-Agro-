"""Bank account and bank transaction models integrated with GL journals."""

from datetime import date
from decimal import Decimal
import uuid

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class BankAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Business bank account linked to a Chart of Accounts ledger account."""

    __tablename__ = "bank_accounts"
    __table_args__ = (
        CheckConstraint("char_length(btrim(account_name)) > 0", name="account_name_non_empty"),
        CheckConstraint("char_length(btrim(bank_name)) > 0", name="bank_name_non_empty"),
        CheckConstraint("opening_balance >= 0", name="opening_balance_non_negative"),
        CheckConstraint(
            "account_type IN ('CURRENT', 'SAVINGS', 'OD_CC', 'UPI_MERCHANT')",
            name="valid_account_type",
        ),
        Index("uq_bank_accounts_lower_name", text("lower(btrim(account_name))"), unique=True),
    )

    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CURRENT", server_default=text("'CURRENT'")
    )
    masked_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ifsc_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(120), nullable=True)
    upi_handle: Mapped[str | None] = mapped_column(String(120), nullable=True)
    opening_balance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    opening_balance: Mapped[Decimal] = mapped_column(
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

    @validates("account_name", "bank_name")
    def _clean(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("ifsc_code")
    def _upper_ifsc(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @validates("masked_account_number")
    def _mask_acct(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().replace(" ", "")
        if not cleaned:
            return None
        if len(cleaned) <= 4:
            return f"XXXX{cleaned}"
        return ("X" * (len(cleaned) - 4)) + cleaned[-4:]

    @validates("account_type")
    def _upper_type(self, _key: str, value: str) -> str:
        return value.strip().upper()


class BankTransaction(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Bank deposit, withdrawal, transfer, or bank charge linked to GL journal entry."""

    __tablename__ = "bank_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('DEPOSIT', 'WITHDRAWAL', 'FEE', 'TRANSFER')",
            name="valid_type",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("char_length(btrim(description)) > 0", name="description_non_empty"),
        Index(None, "bank_account_id", "transaction_date"),
    )

    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    counter_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    transfer_direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    paired_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_transactions.id", ondelete="SET NULL"),
        nullable=True,
    )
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

    bank_account = relationship("BankAccount", lazy="joined")
    counter_account = relationship("Account", lazy="joined")
    journal_entry = relationship("JournalEntry")
