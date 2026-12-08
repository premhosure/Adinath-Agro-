"""Product-specific purchase and sales unit conversions to base inventory UOM."""

from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ProductUomConversion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Maps an alternate purchase or sales unit back to a product's single base unit."""

    __tablename__ = "product_uom_conversions"
    __table_args__ = (
        CheckConstraint("char_length(btrim(uom_name)) > 0", name="uom_name_non_empty"),
        CheckConstraint("factor_to_base > 0", name="factor_positive"),
        CheckConstraint("is_purchase_unit OR is_sales_unit", name="usage_required"),
        Index(
            "uq_product_uom_conversions_product_lower_uom",
            "product_id",
            text("lower(btrim(uom_name))"),
            unique=True,
        ),
        Index(None, "product_id"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uom_name: Mapped[str] = mapped_column(String(32), nullable=False)
    factor_to_base: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    is_purchase_unit: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    is_sales_unit: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    product = relationship("Product", back_populates="uom_conversions")

    @validates("uom_name")
    def _clean_uom_name(self, _key: str, value: str) -> str:
        """Trim whitespace around alternate UOM names."""
        return value.strip()
