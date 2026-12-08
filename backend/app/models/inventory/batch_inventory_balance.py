"""Batch-level physical stock balance and WAC valuation model."""

from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class BatchInventoryBalance(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tracks quantity on hand and WAC value per physical batch."""

    __tablename__ = "batch_inventory_balances"
    __table_args__ = (
        UniqueConstraint("batch_id"),
        CheckConstraint("quantity_on_hand >= 0", name="qty_non_negative"),
        CheckConstraint("reserved_quantity >= 0", name="reserved_non_negative"),
        CheckConstraint("reserved_quantity <= quantity_on_hand", name="reserved_lte_on_hand"),
        CheckConstraint("quarantined_quantity >= 0", name="quarantined_non_negative"),
        CheckConstraint("damaged_quantity >= 0", name="damaged_non_negative"),
        CheckConstraint("weighted_avg_cost >= 0", name="wac_non_negative"),
        CheckConstraint("total_inventory_value >= 0", name="value_non_negative"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index(None, "product_id"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_batches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity_on_hand: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    reserved_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    quarantined_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    damaged_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0.000"),
        server_default=text("0.000"),
    )
    weighted_avg_cost: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0.0000"),
    )
    total_inventory_value: Mapped[Decimal] = mapped_column(
        Numeric(16, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    last_movement_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    product = relationship("Product")
    batch = relationship("ProductBatch", back_populates="batch_balance")
