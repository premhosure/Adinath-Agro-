"""Goods Receipt Note (GRN) header and line models."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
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


class GoodsReceiptNote(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Posted goods receipt updating stock, WAC, batch balances, and GRNI journal."""

    __tablename__ = "goods_receipt_notes"
    __table_args__ = (
        UniqueConstraint("grn_number"),
        CheckConstraint(
            "grn_number = upper(btrim(grn_number)) AND char_length(grn_number) > 0",
            name="grn_number_normalized",
        ),
        CheckConstraint("status IN ('POSTED', 'CANCELLED')", name="valid_status"),
        CheckConstraint("total_received_value >= 0", name="total_value_non_negative"),
        Index(
            "uq_goods_receipt_notes_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "purchase_order_id", "receipt_date"),
        Index(None, "supplier_id", "receipt_date"),
    )

    grn_number: Mapped[str] = mapped_column(String(40), nullable=False)
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    supplier_invoice_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="POSTED",
        server_default=text("'POSTED'"),
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    total_received_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    posted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    purchase_order = relationship("PurchaseOrder", lazy="joined")
    supplier = relationship("Supplier", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")
    items = relationship(
        "GoodsReceiptNoteItem",
        back_populates="grn",
        order_by="GoodsReceiptNoteItem.created_at.asc()",
        lazy="selectin",
    )

    @validates("grn_number", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class GoodsReceiptNoteItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Goods receipt line linked back to PO line, physical batch, UOM, and WAC cost."""

    __tablename__ = "goods_receipt_note_items"
    __table_args__ = (
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("received_qty > 0", name="received_qty_positive"),
        CheckConstraint("received_base_qty > 0", name="received_base_qty_positive"),
        CheckConstraint("unit_cost_per_base >= 0", name="unit_cost_non_negative"),
        CheckConstraint("line_value >= 0", name="line_value_non_negative"),
        Index(None, "grn_id"),
        Index(None, "po_item_id"),
        Index(None, "product_id"),
    )

    grn_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("goods_receipt_notes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    po_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_order_items.id", ondelete="RESTRICT"),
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
    batch_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    received_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    received_base_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_cost_per_base: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    line_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    grn = relationship("GoodsReceiptNote", back_populates="items")
    po_item = relationship("PurchaseOrderItem", lazy="joined")
    product = relationship("Product", lazy="joined")
    batch = relationship("ProductBatch", lazy="joined")
