"""Sales invoice header and line snapshot models."""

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


class SalesInvoice(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer sales invoice keeping financial, payment, and delivery status separated."""

    __tablename__ = "sales_invoices"
    __table_args__ = (
        UniqueConstraint("invoice_number"),
        CheckConstraint(
            "invoice_number = upper(btrim(invoice_number)) AND char_length(invoice_number) > 0",
            name="invoice_number_normalized",
        ),
        CheckConstraint(
            "financial_status IN ('DRAFT', 'POSTED', 'REVERSED', 'CANCELLED')",
            name="valid_financial_status",
        ),
        CheckConstraint(
            "payment_status IN ('UNPAID', 'PARTIAL', 'PAID', 'REVERSED')",
            name="valid_payment_status",
        ),
        CheckConstraint(
            "delivery_status IN ('NOT_DELIVERED', 'PARTIALLY_DELIVERED', 'DELIVERED')",
            name="valid_delivery_status",
        ),
        CheckConstraint(
            "supply_type IN ('INTRA_STATE', 'INTER_STATE')",
            name="valid_supply_type",
        ),
        CheckConstraint("due_date IS NULL OR due_date >= invoice_date", name="due_after_invoice"),
        CheckConstraint("subtotal_taxable >= 0", name="subtotal_non_negative"),
        CheckConstraint("item_discount_total >= 0", name="item_disc_non_negative"),
        CheckConstraint("invoice_discount_amount >= 0", name="inv_disc_non_negative"),
        CheckConstraint("taxable_after_discount >= 0", name="taxable_non_negative"),
        CheckConstraint("cgst_total >= 0 AND sgst_total >= 0 AND igst_total >= 0", name="gst_non_negative"),
        CheckConstraint("tax_total >= 0", name="tax_non_negative"),
        CheckConstraint("grand_total >= 0", name="grand_total_non_negative"),
        CheckConstraint("amount_received >= 0", name="amount_received_non_negative"),
        CheckConstraint("credit_note_applied >= 0", name="credit_note_applied_non_negative"),
        CheckConstraint("outstanding_amount >= 0", name="outstanding_non_negative"),
        CheckConstraint("outstanding_amount <= grand_total", name="outstanding_lte_total"),
        Index(
            "uq_sales_invoices_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "customer_id", "invoice_date"),
        Index(None, "financial_status", "invoice_date"),
        Index(None, "payment_status", "delivery_status"),
    )

    invoice_number: Mapped[str] = mapped_column(String(40), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Immutable customer snapshots at invoice time
    customer_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    customer_phone_snapshot: Mapped[str | None] = mapped_column(String(32), nullable=True)
    customer_gstin_snapshot: Mapped[str | None] = mapped_column(String(15), nullable=True)
    customer_state_code_snapshot: Mapped[str | None] = mapped_column(String(2), nullable=True)
    customer_address_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    store_state_code_snapshot: Mapped[str | None] = mapped_column(String(2), nullable=True)
    place_of_supply_state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    supply_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="INTRA_STATE",
        server_default=text("'INTRA_STATE'"),
    )

    financial_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="DRAFT",
        server_default=text("'DRAFT'"),
    )
    payment_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="UNPAID",
        server_default=text("'UNPAID'"),
    )
    delivery_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="NOT_DELIVERED",
        server_default=text("'NOT_DELIVERED'"),
    )

    subtotal_taxable: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    item_discount_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    invoice_discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    taxable_after_discount: Mapped[Decimal] = mapped_column(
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
    grand_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    amount_received: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    credit_note_applied: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    outstanding_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    amount_in_words: Mapped[str] = mapped_column(
        String(500), nullable=False, default="Rupees Zero Only.", server_default=text("'Rupees Zero Only.'")
    )

    override_credit_limit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reversal_of_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversed_by_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    customer = relationship("Customer", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")
    items = relationship(
        "SalesInvoiceItem",
        back_populates="invoice",
        order_by="SalesInvoiceItem.line_number.asc()",
        lazy="selectin",
    )

    @validates("invoice_number", "financial_status", "payment_status", "delivery_status", "supply_type")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class SalesInvoiceItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable snapshot of product details, unit conversion, rate, discount, and GST breakup."""

    __tablename__ = "sales_invoice_items"
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("quantity > 0", name="qty_positive"),
        CheckConstraint("base_quantity > 0", name="base_qty_positive"),
        CheckConstraint("delivered_base_quantity >= 0", name="delivered_non_negative"),
        CheckConstraint("delivered_base_quantity <= base_quantity", name="delivered_lte_ordered"),
        CheckConstraint("catalog_unit_price >= 0 AND unit_price >= 0", name="price_non_negative"),
        CheckConstraint("discount_amount >= 0 AND invoice_discount_allocated >= 0", name="discount_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0 AND tax_amount >= 0 AND line_total >= 0", name="totals_non_negative"),
        CheckConstraint("cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0", name="gst_breakup_non_negative"),
        Index(None, "product_id"),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_invoices.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )

    product_sku_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    product_description_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    hsn_sac_code_snapshot: Mapped[str | None] = mapped_column(String(16), nullable=True)
    base_uom_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)

    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    base_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    delivered_base_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 3), nullable=False, default=Decimal("0.000"), server_default=text("0.000")
    )

    catalog_unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    invoice_discount_allocated: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )

    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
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

    invoice = relationship("SalesInvoice", back_populates="items")
    product = relationship("Product", lazy="joined")
