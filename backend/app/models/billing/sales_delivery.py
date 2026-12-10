"""Progressive sales delivery and FEFO batch depletion models."""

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


class SalesDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Progressive stock dispatch against a posted invoice, posting COGS/Inventory journal."""

    __tablename__ = "sales_deliveries"
    __table_args__ = (
        UniqueConstraint("delivery_number"),
        CheckConstraint(
            "delivery_number = upper(btrim(delivery_number)) AND char_length(delivery_number) > 0",
            name="delivery_number_normalized",
        ),
        CheckConstraint("status IN ('POSTED')", name="valid_status"),
        CheckConstraint("total_cogs_value >= 0", name="total_cogs_non_negative"),
        Index(
            "uq_sales_deliveries_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(None, "invoice_id", "delivery_date"),
        Index(None, "customer_id", "delivery_date"),
    )

    delivery_number: Mapped[str] = mapped_column(String(40), nullable=False)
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
    delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="POSTED", server_default=text("'POSTED'")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    total_cogs_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    invoice = relationship("SalesInvoice", lazy="joined")
    customer = relationship("Customer", lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")
    items = relationship(
        "SalesDeliveryItem",
        back_populates="delivery",
        order_by="SalesDeliveryItem.created_at.asc(), SalesDeliveryItem.expiry_date.asc(), SalesDeliveryItem.id.asc()",
        lazy="selectin",
    )

    @validates("delivery_number", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()


class SalesDeliveryItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Delivered product line with FEFO batch allocation and recognized WAC COGS."""

    __tablename__ = "sales_delivery_items"
    __table_args__ = (
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("delivered_qty > 0", name="delivered_qty_positive"),
        CheckConstraint("delivered_base_qty > 0", name="delivered_base_qty_positive"),
        CheckConstraint("wac_unit_cost >= 0", name="wac_non_negative"),
        CheckConstraint("cogs_value >= 0", name="cogs_non_negative"),
        Index(None, "delivery_id"),
        Index(None, "invoice_item_id"),
        Index(None, "product_id"),
    )

    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sales_deliveries.id", ondelete="RESTRICT"),
        nullable=False,
    )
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
    batch_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    delivered_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    delivered_base_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    wac_unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    cogs_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)

    delivery = relationship("SalesDelivery", back_populates="items")
    invoice_item = relationship("SalesInvoiceItem", lazy="joined")
    product = relationship("Product", lazy="joined")
    batch = relationship("ProductBatch", lazy="joined")
