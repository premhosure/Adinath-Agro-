"""Purchase Order header and line item models."""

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


class PurchaseOrder(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Supplier purchase order supporting approval, partial receipt, and cancellation."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint("po_number"),
        CheckConstraint(
            "po_number = upper(btrim(po_number)) AND char_length(po_number) > 0",
            name="po_number_normalized",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'APPROVED', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED', 'CANCELLED', 'CLOSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "expected_delivery_date IS NULL OR expected_delivery_date >= po_date",
            name="expected_after_po_date",
        ),
        CheckConstraint("subtotal >= 0", name="subtotal_non_negative"),
        CheckConstraint("discount_total >= 0", name="discount_non_negative"),
        CheckConstraint("tax_total >= 0", name="tax_non_negative"),
        CheckConstraint("grand_total >= 0", name="grand_total_non_negative"),
        Index(None, "supplier_id", "po_date"),
        Index(None, "status", "po_date"),
    )

    po_number: Mapped[str] = mapped_column(String(40), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    po_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="DRAFT",
        server_default=text("'DRAFT'"),
    )
    payment_terms: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    discount_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    tax_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    grand_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    cancel_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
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
    items = relationship(
        "PurchaseOrderItem",
        back_populates="purchase_order",
        order_by="PurchaseOrderItem.line_number.asc()",
        lazy="selectin",
    )

    @validates("po_number", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class PurchaseOrderItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Purchase order product line preserving entered UOM and conversion factor."""

    __tablename__ = "purchase_order_items"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("ordered_qty > 0", name="ordered_qty_positive"),
        CheckConstraint("ordered_base_qty > 0", name="ordered_base_qty_positive"),
        CheckConstraint("received_base_qty >= 0", name="received_base_non_negative"),
        CheckConstraint("received_base_qty <= ordered_base_qty", name="received_lte_ordered"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("discount_amount >= 0", name="discount_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("taxable_amount >= 0", name="taxable_non_negative"),
        CheckConstraint("tax_amount >= 0", name="tax_non_negative"),
        CheckConstraint("line_total >= 0", name="line_total_non_negative"),
        CheckConstraint("base_unit_cost >= 0", name="base_unit_cost_non_negative"),
        Index(None, "product_id"),
    )

    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    ordered_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    ordered_base_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    received_base_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    gst_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    is_tax_inclusive: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    base_unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)

    purchase_order = relationship("PurchaseOrder", back_populates="items")
    product = relationship("Product", lazy="joined")
