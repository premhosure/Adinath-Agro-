"""Immutable stock movement ledger recording every inventory quantity/value change."""

from decimal import Decimal
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin


class StockMovement(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only stock ledger record backing auditability and WAC traceability."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint(
            "movement_type IN ('OPENING_STOCK', 'GRN_RECEIPT', 'SALE_ISSUE', 'ADJUSTMENT_IN', 'ADJUSTMENT_OUT', 'RETURN_IN', 'RETURN_OUT', 'RETURN_QUARANTINE', 'RETURN_DAMAGED', 'RETURN_DISPOSED')",
            name="valid_movement_type",
        ),
        CheckConstraint("entered_qty > 0", name="entered_qty_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("quantity_delta <> 0", name="qty_delta_non_zero"),
        CheckConstraint("unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint("total_cost >= 0", name="total_cost_non_negative"),
        CheckConstraint("balance_qty_after >= 0", name="balance_qty_non_negative"),
        CheckConstraint("wac_after >= 0", name="wac_after_non_negative"),
        CheckConstraint("balance_value_after >= 0", name="balance_value_non_negative"),
        Index(None, "product_id", "created_at"),
        Index(None, "reference_type", "reference_id"),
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
    movement_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entered_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    quantity_delta: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    balance_qty_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    wac_after: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    balance_value_after: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    product = relationship("Product")
    batch = relationship("ProductBatch")
