"""Purchase return and supplier debit note models with inventory and GST ITC reversal."""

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


class PurchaseReturn(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Purchase return / supplier debit note reducing stock, Input GST ITC, and AP or GRNI."""

    __tablename__ = "purchase_returns"
    __table_args__ = (
        UniqueConstraint("return_number"),
        CheckConstraint(
            "return_number = upper(btrim(return_number)) AND char_length(return_number) > 0",
            name="return_number_normalized",
        ),
        CheckConstraint(
            "debit_note_number IS NULL OR (debit_note_number = upper(btrim(debit_note_number)) AND char_length(debit_note_number) > 0)",
            name="debit_note_normalized",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'POSTED', 'REVERSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "supply_type IN ('INTRA_STATE', 'INTER_STATE')",
            name="valid_supply_type",
        ),
        CheckConstraint("char_length(btrim(reason)) > 0", name="reason_non_empty"),
        CheckConstraint("subtotal_taxable >= 0", name="subtotal_non_negative"),
        CheckConstraint("cgst_total >= 0 AND sgst_total >= 0 AND igst_total >= 0", name="gst_non_negative"),
        CheckConstraint("tax_total >= 0", name="tax_non_negative"),
        CheckConstraint("total_return_amount >= 0", name="total_return_non_negative"),
        CheckConstraint(
            "applied_to_bill_amount >= 0 AND grni_reduced_amount >= 0 AND advance_credit_amount >= 0",
            name="credits_non_negative",
        ),
        CheckConstraint("inventory_reduced_value >= 0", name="inv_val_non_negative"),
        Index(
            "uq_purchase_returns_debit_note_number",
            "debit_note_number",
            unique=True,
            postgresql_where=text("debit_note_number IS NOT NULL"),
        ),
        Index(
            "uq_purchase_returns_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "supplier_id", "return_date"),
        Index(None, "supplier_bill_id"),
        Index(None, "grn_id"),
    )

    return_number: Mapped[str] = mapped_column(String(40), nullable=False)
    debit_note_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    supplier_bill_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="RESTRICT"),
        nullable=True,
    )
    grn_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("goods_receipt_notes.id", ondelete="RESTRICT"),
        nullable=True,
    )
    return_date: Mapped[date] = mapped_column(Date, nullable=False)
    supply_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INTRA_STATE", server_default=text("'INTRA_STATE'")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    subtotal_taxable: Mapped[Decimal] = mapped_column(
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
    applied_to_bill_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    grni_reduced_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    advance_credit_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    inventory_reduced_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    cogs_variance_amount: Mapped[Decimal] = mapped_column(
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
    supplier_bill = relationship("SupplierBill", lazy="joined")
    grn = relationship("GoodsReceiptNote", lazy="joined")
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id], lazy="joined")
    reversal_journal_entry = relationship("JournalEntry", foreign_keys=[reversal_journal_entry_id], lazy="joined")
    items = relationship(
        "PurchaseReturnItem",
        back_populates="purchase_return",
        order_by="PurchaseReturnItem.line_number.asc()",
        lazy="selectin",
    )

    @validates("return_number", "debit_note_number", "status", "supply_type")
    def _upper_clean(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None


class PurchaseReturnItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Line item returned to supplier with batch traceability and WAC cost snapshot."""

    __tablename__ = "purchase_return_items"
    __table_args__ = (
        UniqueConstraint("purchase_return_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("return_qty > 0 AND return_base_qty > 0", name="qty_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0 AND tax_amount >= 0 AND line_total >= 0", name="totals_non_negative"),
        CheckConstraint("wac_unit_cost >= 0 AND inventory_cost_value >= 0", name="cost_non_negative"),
        Index(None, "product_id"),
        Index(None, "grn_item_id"),
    )

    purchase_return_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_returns.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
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
    bill_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bill_items.id", ondelete="RESTRICT"),
        nullable=True,
    )
    grn_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("goods_receipt_note_items.id", ondelete="RESTRICT"),
        nullable=True,
    )
    product_sku_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    return_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    return_base_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    sgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    igst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    line_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    wac_unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000"))
    inventory_cost_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))

    purchase_return = relationship("PurchaseReturn", back_populates="items")
    product = relationship("Product", lazy="joined")
    batch = relationship("ProductBatch", lazy="joined")

