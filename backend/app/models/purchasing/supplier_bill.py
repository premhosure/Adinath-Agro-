"""Supplier bill (purchase invoice) header and line models clearing GRNI into Accounts Payable."""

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


class SupplierBill(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Formal supplier invoice transferring GRNI liability into Accounts Payable & Input GST ITC."""

    __tablename__ = "supplier_bills"
    __table_args__ = (
        UniqueConstraint("bill_number"),
        CheckConstraint(
            "bill_number = upper(btrim(bill_number)) AND char_length(bill_number) > 0",
            name="bill_number_normalized",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "payment_status IN ('UNPAID', 'PARTIAL', 'PAID', 'REVERSED')",
            name="valid_payment_status",
        ),
        CheckConstraint(
            "supply_type IN ('INTRA_STATE', 'INTER_STATE')",
            name="valid_supply_type",
        ),
        CheckConstraint("due_date IS NULL OR due_date >= bill_date", name="due_after_bill"),
        CheckConstraint("subtotal_taxable >= 0", name="subtotal_non_negative"),
        CheckConstraint("grni_cleared_amount >= 0", name="grni_non_negative"),
        CheckConstraint("cgst_total >= 0 AND sgst_total >= 0 AND igst_total >= 0", name="gst_non_negative"),
        CheckConstraint("tax_total >= 0", name="tax_non_negative"),
        CheckConstraint("grand_total >= 0", name="grand_total_non_negative"),
        CheckConstraint("amount_paid >= 0 AND debit_note_applied >= 0", name="settlements_non_negative"),
        CheckConstraint("outstanding_amount >= 0", name="outstanding_non_negative"),
        CheckConstraint("outstanding_amount <= grand_total", name="outstanding_lte_total"),
        Index(
            "uq_supplier_bills_vendor_invoice",
            "supplier_id",
            text("upper(btrim(supplier_invoice_number))"),
            unique=True,
            postgresql_where=text("supplier_invoice_number IS NOT NULL AND status <> 'REVERSED'"),
        ),
        Index(
            "uq_supplier_bills_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "supplier_id", "bill_date"),
        Index(None, "status", "payment_status"),
    )

    bill_number: Mapped[str] = mapped_column(String(40), nullable=False)
    supplier_invoice_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    grn_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("goods_receipt_notes.id", ondelete="RESTRICT"),
        nullable=True,
    )
    bill_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    supply_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INTRA_STATE", server_default=text("'INTRA_STATE'")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
    payment_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNPAID", server_default=text("'UNPAID'")
    )
    is_itc_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    subtotal_taxable: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    grni_cleared_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    price_variance_amount: Mapped[Decimal] = mapped_column(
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
    amount_paid: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    debit_note_applied: Mapped[Decimal] = mapped_column(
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
    reversal_of_bill_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversed_by_bill_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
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

    supplier = relationship("Supplier", lazy="joined")
    grn = relationship("GoodsReceiptNote", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")
    items = relationship(
        "SupplierBillItem",
        back_populates="bill",
        order_by="SupplierBillItem.line_number.asc()",
        lazy="selectin",
    )

    @validates("bill_number", "status", "payment_status", "supply_type")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class SupplierBillItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Line item inside a supplier bill optionally tied 1:1 to an active GRN line."""

    __tablename__ = "supplier_bill_items"
    __table_args__ = (
        UniqueConstraint("bill_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity > 0", name="qty_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0 AND tax_amount >= 0 AND line_total >= 0", name="totals_non_negative"),
        CheckConstraint("grni_cleared_value >= 0", name="grni_non_negative"),
        Index(
            "uq_supplier_bill_items_active_grn_item",
            "grn_item_id",
            unique=True,
            postgresql_where=text("grn_item_id IS NOT NULL AND is_reversed = false"),
        ),
        Index(None, "product_id"),
    )

    bill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    grn_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("goods_receipt_note_items.id", ondelete="RESTRICT"),
        nullable=True,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
    )
    description: Mapped[str] = mapped_column(String(220), nullable=False)
    hsn_sac_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False, default="NOS", server_default=text("'NOS'"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    is_itc_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    grni_cleared_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    cgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    sgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    igst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    line_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    is_reversed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    bill = relationship("SupplierBill", back_populates="items")
    grn_item = relationship("GoodsReceiptNoteItem", lazy="joined")
    product = relationship("Product", lazy="joined")

