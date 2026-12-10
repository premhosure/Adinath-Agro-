"""Two-person approved stock adjustment request and immutable adjustment record."""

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
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class StockAdjustment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Governed stock increase/reduction voucher enforcing two-person approval and WAC accounting."""

    __tablename__ = "stock_adjustments"
    __table_args__ = (
        UniqueConstraint("adjustment_number"),
        CheckConstraint(
            "adjustment_number = upper(btrim(adjustment_number)) AND char_length(adjustment_number) > 0",
            name="adjustment_number_normalized",
        ),
        CheckConstraint(
            "adjustment_type IN ('ADJUSTMENT_IN', 'ADJUSTMENT_OUT')",
            name="valid_adjustment_type",
        ),
        CheckConstraint(
            "status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="valid_status",
        ),
        CheckConstraint("entered_qty > 0", name="entered_qty_positive"),
        CheckConstraint("uom_factor > 0", name="uom_factor_positive"),
        CheckConstraint("base_quantity > 0", name="base_quantity_positive"),
        CheckConstraint("unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint("char_length(btrim(reason)) > 0", name="reason_non_empty"),
        CheckConstraint(
            "reviewed_by_user_id IS NULL OR reviewed_by_user_id <> requested_by_user_id",
            name="two_person_control",
        ),
        Index(None, "status", "effective_date"),
        Index(None, "product_id", "created_at"),
        Index(
            "uq_stock_adjustments_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    adjustment_number: Mapped[str] = mapped_column(String(40), nullable=False)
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
    new_batch_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    adjustment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    entered_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    entered_uom: Mapped[str] = mapped_column(String(32), nullable=False)
    uom_factor: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    base_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0.0000"),
    )
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="PENDING_APPROVAL",
        server_default=text("'PENDING_APPROVAL'"),
    )
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("approval_requests.id", ondelete="RESTRICT"),
        nullable=True,
    )
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    product = relationship("Product", lazy="joined")
    batch = relationship("ProductBatch", lazy="joined")
    approval_request = relationship("ApprovalRequest", lazy="joined")
    requester = relationship("User", foreign_keys=[requested_by_user_id], lazy="joined")
    reviewer = relationship("User", foreign_keys=[reviewed_by_user_id], lazy="joined")
    journal_entry = relationship("JournalEntry", lazy="joined")

    @validates("adjustment_number", "adjustment_type", "status")
    def _upper_clean(self, _key: str, value: str) -> str:
        return value.strip().upper()

