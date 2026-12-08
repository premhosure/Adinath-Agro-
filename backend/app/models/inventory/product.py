"""Product master model for single-store inventory and billing."""

from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Master catalog item with base UOM, pricing, GST, and min/max stock rules."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("sku"),
        Index(
            "uq_products_barcode",
            "barcode",
            unique=True,
            postgresql_where=text("barcode IS NOT NULL"),
        ),
        Index(None, "is_active", "name"),
        Index(None, "category_id"),
        CheckConstraint(
            "sku = upper(btrim(sku)) AND char_length(sku) > 0",
            name="sku_normalized",
        ),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint("item_type IN ('goods', 'service')", name="valid_item_type"),
        CheckConstraint("char_length(btrim(base_uom)) > 0", name="base_uom_non_empty"),
        CheckConstraint("near_expiry_alert_days >= 0", name="near_expiry_non_negative"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="valid_gst_rate"),
        CheckConstraint("cess_rate >= 0 AND cess_rate <= 100", name="valid_cess_rate"),
        CheckConstraint("default_purchase_price >= 0", name="purchase_price_non_negative"),
        CheckConstraint("default_sale_price >= 0", name="sale_price_non_negative"),
        CheckConstraint("mrp IS NULL OR mrp >= 0", name="mrp_non_negative"),
        CheckConstraint("min_stock_level >= 0", name="min_stock_non_negative"),
        CheckConstraint(
            "max_stock_level IS NULL OR max_stock_level >= min_stock_level",
            name="max_stock_gte_min",
        ),
        CheckConstraint("reorder_qty >= 0", name="reorder_qty_non_negative"),
        CheckConstraint("NOT track_expiry OR track_batch", name="expiry_requires_batch"),
    )

    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    barcode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_categories.id", ondelete="RESTRICT"),
        nullable=True,
    )
    item_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="goods",
        server_default=text("'goods'"),
    )
    base_uom: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pcs",
        server_default=text("'pcs'"),
    )
    default_purchase_uom: Mapped[str | None] = mapped_column(String(32), nullable=True)
    default_sales_uom: Mapped[str | None] = mapped_column(String(32), nullable=True)
    track_batch: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    track_expiry: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    near_expiry_alert_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=30,
        server_default=text("30"),
    )
    hsn_sac_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    gst_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    cess_rate: Mapped[Decimal] = mapped_column(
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
    default_purchase_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0.0000"),
    )
    default_sale_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0.0000"),
    )
    mrp: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    min_stock_level: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    max_stock_level: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    reorder_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    category = relationship("ProductCategory", lazy="joined")
    inventory_balance = relationship(
        "InventoryBalance",
        back_populates="product",
        uselist=False,
        lazy="joined",
    )
    uom_conversions = relationship(
        "ProductUomConversion",
        back_populates="product",
        lazy="selectin",
        order_by="ProductUomConversion.uom_name.asc()",
    )
    batches = relationship(
        "ProductBatch",
        back_populates="product",
        order_by="ProductBatch.created_at.desc()",
    )
    selling_price_history = relationship(
        "SellingPriceHistory",
        back_populates="product",
        order_by="SellingPriceHistory.created_at.desc()",
    )

    @validates("sku")
    def _normalize_sku(self, _key: str, value: str) -> str:
        return value.strip().upper()

    @validates("name", "base_uom")
    def _strip_text(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("barcode", "hsn_sac_code", "description", "default_purchase_uom", "default_sales_uom")
    def _strip_optional(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @validates("item_type")
    def _normalize_item_type(self, _key: str, value: str) -> str:
        return value.strip().lower()
