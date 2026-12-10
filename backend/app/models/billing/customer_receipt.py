"""Customer receipts, split/partial payments, unallocated advances, and invoice allocations."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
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
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class CustomerReceipt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer payment receipt tracking payment mode, offline UPI confirmation, and advances."""

    __tablename__ = "customer_receipts"
    __table_args__ = (
        UniqueConstraint("receipt_number"),
        CheckConstraint(
            "receipt_number = upper(btrim(receipt_number)) AND char_length(receipt_number) > 0",
            name="receipt_number_normalized",
        ),
        CheckConstraint(
            "payment_mode IN ('CASH', 'UPI', 'BANK', 'CHEQUE', 'OTHER')",
            name="valid_payment_mode",
        ),
        CheckConstraint(
            "settlement_status IN ('CONFIRMED', 'PENDING_VERIFICATION')",
            name="valid_settlement_status",
        ),
        CheckConstraint("total_amount > 0", name="total_amount_positive"),
        CheckConstraint("allocated_amount >= 0 AND unallocated_amount >= 0", name="parts_non_negative"),
        CheckConstraint(
            "allocated_amount + unallocated_amount = total_amount",
            name="parts_sum_equals_total",
        ),
        Index(
            "uq_customer_receipts_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "customer_id", "receipt_date"),
        Index(None, "settlement_status", "receipt_date"),
    )

    receipt_number: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    settlement_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CONFIRMED", server_default=text("'CONFIRMED'")
    )
    is_offline_entry: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    unallocated_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    received_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    customer = relationship("Customer", lazy="joined")
    bank_account = relationship("BankAccount", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")
    allocations = relationship(
        "ReceiptAllocation",
        back_populates="receipt",
        order_by="ReceiptAllocation.created_at.asc()",
        lazy="selectin",
    )

    @validates("receipt_number", "payment_mode", "settlement_status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class ReceiptAllocation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Links a customer receipt (or advance) to one or more posted sales invoices."""

    __tablename__ = "receipt_allocations"
    __table_args__ = (
        UniqueConstraint("receipt_id", "invoice_id"),
        CheckConstraint("allocated_amount > 0", name="allocated_positive"),
        Index(None, "invoice_id"),
    )

    receipt_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customer_receipts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=False,
    )
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    is_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    allocated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    receipt = relationship("CustomerReceipt", back_populates="allocations")
    invoice = relationship("SalesInvoice", lazy="joined")
