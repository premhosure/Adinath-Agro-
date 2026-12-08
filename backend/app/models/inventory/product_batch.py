"""Product batch model for batch- and expiry-tracked inventory items."""

from datetime import date
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ProductBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Physical batch/lot tracking metadata with optional manufacturing and expiry dates."""

    __tablename__ = "product_batches"
    __table_args__ = (
        CheckConstraint("char_length(btrim(batch_number)) > 0", name="batch_number_non_empty"),
        CheckConstraint(
            "expiry_date IS NULL OR manufacture_date IS NULL OR expiry_date > manufacture_date",
            name="expiry_after_manufacture",
        ),
        Index(
            "uq_product_batches_product_lower_batch",
            "product_id",
            text("lower(btrim(batch_number))"),
            unique=True,
        ),
        Index(None, "product_id", "expiry_date"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    batch_number: Mapped[str] = mapped_column(String(64), nullable=False)
    manufacture_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    product = relationship("Product", back_populates="batches")
    batch_balance = relationship(
        "BatchInventoryBalance",
        back_populates="batch",
        uselist=False,
    )

    @validates("batch_number")
    def _clean_batch(self, _key: str, value: str) -> str:
        return value.strip()
