"""Sales return, disposition, credit note, and customer refund models."""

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


class SalesReturn(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer sales return & credit note linked immutably to a posted invoice."""

    __tablename__ = "sales_returns"
    __table_args__ = (
        UniqueConstraint("return_number"),
        CheckConstraint(
            "return_number = upper(btrim(return_number)) AND char_length(return_number) > 0",
            name="return_number_normalized",
        ),
        CheckConstraint(
            "credit_note_number IS NULL OR (credit_note_number = upper(btrim(credit_note_number)) AND char_length(credit_note_number) > 0)",
            name="credit_note_normalized",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "refund_status IN ('UNSETTLED', 'PARTIAL', 'SETTLED', 'REVERSED')",
            name="valid_refund_status",
        ),
        CheckConstraint(
            "supply_type IN ('INTRA_STATE', 'INTER_STATE')",
            name="valid_supply_type",
        ),
        CheckConstraint("char_length(btrim(reason)) > 0", name="reason_non_empty"),
        CheckConstraint("subtotal_taxable >= 0", name="subtotal_non_negative"),
        CheckConstraint("discount_reversed_total >= 0", name="discount_non_negative"),
        CheckConstraint("cgst_total >= 0 AND sgst_total >= 0 AND igst_total >= 0", name="gst_non_negative"),
        CheckConstraint("tax_total >= 0", name="tax_non_negative"),
        CheckConstraint("total_return_amount >= 0", name="total_return_non_negative"),
        CheckConstraint("cash_refunded_amount >= 0 AND credited_amount >= 0", name="settlements_non_negative"),
        CheckConstraint("unsettled_amount >= 0", name="unsettled_non_negative"),
        CheckConstraint("unsettled_amount <= total_return_amount", name="unsettled_lte_total"),
        CheckConstraint("restocked_inventory_value >= 0 AND writeoff_inventory_value >= 0", name="inv_values_non_negative"),
        Index(
            "uq_sales_returns_credit_note_number",
            "credit_note_number",
            unique=True,
            postgresql_where=text("credit_note_number IS NOT NULL"),
        ),
        Index(
            "uq_sales_returns_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "invoice_id", "return_date"),
        Index(None, "customer_id", "return_date"),
        Index(None, "status", "refund_status"),
    )

    return_number: Mapped[str] = mapped_column(String(40), nullable=False)
    credit_note_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    return_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Immutable invoice and customer snapshots at return time
    original_invoice_number: Mapped[str] = mapped_column(String(40), nullable=False)
    original_invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    customer_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    customer_gstin_snapshot: Mapped[str | None] = mapped_column(String(15), nullable=True)
    customer_state_code_snapshot: Mapped[str | None] = mapped_column(String(2), nullable=True)
    supply_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INTRA_STATE", server_default=text("'INTRA_STATE'")
    )
    gst_credit_note_treatment: Mapped[str] = mapped_column(
        String(48), nullable=False, default="APPLICABLE", server_default=text("'APPLICABLE'")
    )

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
    refund_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNSETTLED", server_default=text("'UNSETTLED'")
    )
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    subtotal_taxable: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    discount_reversed_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    cgst_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    sgst_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    igst_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    tax_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    round_off_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    total_return_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    cash_refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    credited_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    unsettled_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    restocked_inventory_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    writeoff_inventory_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )

    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    return_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    cogs_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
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

    invoice = relationship("SalesInvoice", lazy="joined")
    customer = relationship("Customer", lazy="joined")
    return_journal_entry = relationship(
        "JournalEntry",
        foreign_keys=[return_journal_entry_id],
        lazy="joined",
    )
    cogs_journal_entry = relationship(
        "JournalEntry",
        foreign_keys=[cogs_journal_entry_id],
        lazy="joined",
    )
    items = relationship(
        "SalesReturnItem",
        back_populates="sales_return",
        order_by="SalesReturnItem.line_number.asc()",
        lazy="selectin",
    )
    refunds = relationship(
        "CustomerRefund",
        back_populates="sales_return",
        order_by="CustomerRefund.refund_date.desc(), CustomerRefund.created_at.desc()",
        lazy="selectin",
    )

    @validates("return_number", "credit_note_number", "status", "refund_status", "supply_type")
    def _upper_clean(self, _key: str, value: str | None) -> str | None:
        return value.strip().upper() if isinstance(value, str) else value


class SalesReturnItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Returned product line with original invoice snapshot, batch, disposition, and COGS restoration cost."""

    __tablename__ = "sales_return_items"
    __table_args__ = (
        UniqueConstraint("sales_return_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("return_qty > 0 AND return_base_qty > 0", name="return_qty_positive"),
        CheckConstraint(
            "disposition IN ('RESTOCK', 'QUARANTINE', 'DAMAGED', 'DISPOSED')",
            name="valid_disposition",
        ),
        CheckConstraint("unit_price_snapshot >= 0", name="unit_price_non_negative"),
        CheckConstraint("discount_reversed_amount >= 0", name="discount_non_negative"),
        CheckConstraint("gst_rate_snapshot >= 0 AND gst_rate_snapshot <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0 AND tax_amount >= 0 AND line_total >= 0", name="totals_non_negative"),
        CheckConstraint("cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0", name="gst_breakup_non_negative"),
        CheckConstraint("restored_wac_unit_cost >= 0 AND inventory_cost_value >= 0", name="cost_non_negative"),
        Index(None, "invoice_item_id"),
        Index(None, "product_id"),
    )

    sales_return_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_returns.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoice_items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_batches.id", ondelete="RESTRICT"),
        nullable=True,
    )
    batch_number_snapshot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expiry_date_snapshot: Mapped[date | None] = mapped_column(Date, nullable=True)

    product_sku_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    hsn_sac_code_snapshot: Mapped[str | None] = mapped_column(String(16), nullable=True)
    base_uom_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)

    return_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    return_base_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)

    unit_price_snapshot: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    discount_reversed_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    gst_rate_snapshot: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    is_tax_inclusive: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cgst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    cgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    sgst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    sgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    igst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    igst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    disposition: Mapped[str] = mapped_column(String(16), nullable=False)
    restored_wac_unit_cost: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    inventory_cost_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)

    sales_return = relationship("SalesReturn", back_populates="items")
    invoice_item = relationship("SalesInvoiceItem", lazy="joined")
    product = relationship("Product", lazy="joined")
    batch = relationship("ProductBatch", lazy="joined")

    @validates("disposition")
    def _upper_disposition(self, _key: str, value: str) -> str:
        return value.strip().upper()


class CustomerRefund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer return settlement: cash/bank/UPI refund, AR invoice credit, or future advance credit."""

    __tablename__ = "customer_refunds"
    __table_args__ = (
        UniqueConstraint("refund_number"),
        CheckConstraint(
            "refund_number = upper(btrim(refund_number)) AND char_length(refund_number) > 0",
            name="refund_number_normalized",
        ),
        CheckConstraint(
            "settlement_type IN ('CASH_REFUND', 'BANK_REFUND', 'UPI_REFUND', 'CREDIT_TO_INVOICE', 'FUTURE_ADVANCE_CREDIT')",
            name="valid_settlement_type",
        ),
        CheckConstraint(
            "payment_mode IN ('CASH', 'BANK', 'UPI', 'CUSTOMER_CREDIT', 'ADVANCE_CREDIT')",
            name="valid_payment_mode",
        ),
        CheckConstraint(
            "status IN ('POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        Index(
            "uq_customer_refunds_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "sales_return_id", "refund_date"),
        Index(None, "customer_id", "refund_date"),
    )

    refund_number: Mapped[str] = mapped_column(String(40), nullable=False)
    sales_return_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_returns.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=True,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    refund_date: Mapped[date] = mapped_column(Date, nullable=False)
    settlement_type: Mapped[str] = mapped_column(String(24), nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(24), nullable=False)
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
    customer_receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customer_receipts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    sales_return = relationship("SalesReturn", back_populates="refunds")
    customer = relationship("Customer", lazy="joined")
    invoice = relationship("SalesInvoice", lazy="joined")
    bank_account = relationship("BankAccount", lazy="joined")
    customer_receipt = relationship("CustomerReceipt", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")

    @validates("refund_number", "settlement_type", "payment_mode", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()
