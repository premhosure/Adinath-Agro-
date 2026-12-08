"""Selling price change history preserving catalog audit without touching past invoices."""

from decimal import Decimal
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin


class SellingPriceHistory(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Tracks every modification to a product's default selling price or MRP."""

    __tablename__ = "selling_price_history"
    __table_args__ = (
        CheckConstraint("old_selling_price >= 0", name="old_price_non_negative"),
        CheckConstraint("new_selling_price >= 0", name="new_price_non_negative"),
        CheckConstraint("old_mrp IS NULL OR old_mrp >= 0", name="old_mrp_non_negative"),
        CheckConstraint("new_mrp IS NULL OR new_mrp >= 0", name="new_mrp_non_negative"),
        Index(None, "product_id", "created_at"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    old_selling_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    new_selling_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    old_mrp: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    new_mrp: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    changed_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    product = relationship("Product", back_populates="selling_price_history")
