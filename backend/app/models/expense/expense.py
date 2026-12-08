"""Operating expense header and multi-line item models."""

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


class Expense(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Operating expense voucher with draft editing, approval, GST/ITC treatment, and reversal."""

    __tablename__ = "expenses"
    __table_args__ = (
        UniqueConstraint("expense_number"),
        CheckConstraint(
            "expense_number = upper(btrim(expense_number)) AND char_length(expense_number) > 0",
            name="expense_number_normalized",
        ),
        CheckConstraint("char_length(btrim(paid_to)) > 0", name="paid_to_non_empty"),
        CheckConstraint("char_length(btrim(description)) > 0", name="description_non_empty"),
        CheckConstraint(
            "status IN ('DRAFT', 'POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "approval_status IN ('NOT_REQUIRED', 'PENDING', 'APPROVED', 'REJECTED')",
            name="valid_approval_status",
        ),
        CheckConstraint(
            "payment_status IN ('UNPAID', 'PARTIAL', 'PAID', 'REVERSED')",
            name="valid_payment_status",
        ),
        CheckConstraint(
            "supply_type IN ('INTRA_STATE', 'INTER_STATE')",
            name="valid_supply_type",
        ),
        CheckConstraint("subtotal_amount >= 0 AND discount_total >= 0", name="subtotal_non_negative"),
        CheckConstraint("taxable_amount >= 0 AND gst_amount >= 0", name="taxable_gst_non_negative"),
        CheckConstraint("cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0", name="gst_breakup_non_negative"),
        CheckConstraint(
            "itc_eligible_gst_amount >= 0 AND non_itc_gst_amount >= 0",
            name="itc_split_non_negative",
        ),
        CheckConstraint("total_amount >= 0", name="total_amount_non_negative"),
        CheckConstraint("paid_amount >= 0 AND outstanding_amount >= 0", name="payment_parts_non_negative"),
        CheckConstraint("outstanding_amount <= total_amount", name="outstanding_lte_total"),
        Index(
            "uq_expenses_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "expense_date", "status"),
        Index(None, "category_id", "expense_date"),
        Index(None, "payment_status", "expense_date"),
    )

    expense_number: Mapped[str] = mapped_column(String(40), nullable=False)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expense_categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    paid_to: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reference_number: Mapped[str | None] = mapped_column(String(64), nullable=True)

    attachment_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attachment_mime: Mapped[str | None] = mapped_column(String(120), nullable=True)
    attachment_data: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
    approval_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="NOT_REQUIRED", server_default=text("'NOT_REQUIRED'")
    )
    payment_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNPAID", server_default=text("'UNPAID'")
    )
    supply_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INTRA_STATE", server_default=text("'INTRA_STATE'")
    )
    is_itc_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    subtotal_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    discount_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    taxable_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    gst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    cgst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    sgst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    igst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    itc_eligible_gst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    non_itc_gst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    outstanding_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_of_expense_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expenses.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversed_by_expense_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expenses.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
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
    updated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    category = relationship("ExpenseCategory", lazy="joined")
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id], lazy="joined")
    items = relationship(
        "ExpenseItem",
        back_populates="expense",
        order_by="ExpenseItem.line_number.asc()",
        lazy="selectin",
    )
    payments = relationship(
        "ExpensePayment",
        back_populates="expense",
        order_by="ExpensePayment.payment_date.desc(), ExpensePayment.created_at.desc()",
        lazy="selectin",
    )

    @validates("expense_number", "status", "approval_status", "payment_status", "supply_type")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class ExpenseItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Individual line item inside an expense voucher."""

    __tablename__ = "expense_items"
    __table_args__ = (
        UniqueConstraint("expense_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("char_length(btrim(description)) > 0", name="description_non_empty"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("discount_type IN ('FIXED', 'PERCENT')", name="valid_discount_type"),
        CheckConstraint("discount_value >= 0 AND discount_amount >= 0", name="discount_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0 AND gst_amount >= 0 AND total_amount >= 0", name="totals_non_negative"),
        CheckConstraint("cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0", name="gst_breakup_non_negative"),
        Index(None, "category_id"),
    )

    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expenses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expense_categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    discount_type: Mapped[str] = mapped_column(
        String(12), nullable=False, default="FIXED", server_default=text("'FIXED'")
    )
    discount_value: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    is_itc_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    cgst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    sgst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    igst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    gst_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    expense = relationship("Expense", back_populates="items")
    category = relationship("ExpenseCategory", lazy="joined")

    @validates("discount_type")
    def _upper_disc_type(self, _key: str, value: str) -> str:
        return value.strip().upper()
