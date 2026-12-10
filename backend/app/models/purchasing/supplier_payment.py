"""Supplier payments, advance prepayments, and payable allocations."""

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


class SupplierPayment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Payment made to a supplier covering bill settlements and/or unallocated supplier advances."""

    __tablename__ = "supplier_payments"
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
        CheckConstraint(
            "status IN ('POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint("total_amount > 0", name="total_amount_positive"),
        CheckConstraint("allocated_amount >= 0 AND unallocated_amount >= 0", name="parts_non_negative"),
        CheckConstraint(
            "allocated_amount + unallocated_amount = total_amount",
            name="parts_sum_equals_total",
        ),
        Index(
            "uq_supplier_payments_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "supplier_id", "payment_date"),
        Index(None, "status", "payment_date"),
    )

    payment_number: Mapped[str] = mapped_column(String(40), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="POSTED", server_default=text("'POSTED'")
    )
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=True,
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
    reversal_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    supplier = relationship("Supplier", lazy="joined")
    bank_account = relationship("BankAccount", lazy="joined")
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id], lazy="joined")
    reversal_journal_entry = relationship("JournalEntry", foreign_keys=[reversal_journal_entry_id], lazy="joined")
    allocations = relationship(
        "SupplierPaymentAllocation",
        back_populates="payment",
        order_by="SupplierPaymentAllocation.created_at.asc()",
        lazy="selectin",
    )

    @validates("payment_number", "payment_mode", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class SupplierPaymentAllocation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Links a supplier payment or advance to one or more posted supplier bills."""

    __tablename__ = "supplier_payment_allocations"
    __table_args__ = (
        UniqueConstraint("payment_id", "bill_id"),
        CheckConstraint("allocated_amount > 0", name="allocated_positive"),
        Index(None, "bill_id"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_payments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    bill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="RESTRICT"),
        nullable=False,
    )
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    allocated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    payment = relationship("SupplierPayment", back_populates="allocations")
    bill = relationship("SupplierBill", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")

