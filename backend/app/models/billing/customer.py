"""Customer master model for billing, credit limits, and GST supply determination."""

from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Agricultural retail or wholesale customer."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("customer_code"),
        CheckConstraint(
            "customer_code = upper(btrim(customer_code)) AND char_length(customer_code) > 0",
            name="code_normalized",
        ),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint("credit_limit >= 0", name="credit_limit_non_negative"),
        CheckConstraint(
            "gstin IS NULL OR (gstin = upper(btrim(gstin)) AND gstin ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$')",
            name="valid_gstin",
        ),
        CheckConstraint(
            "state_code IS NULL OR state_code ~ '^[0-9]{2}$'",
            name="valid_state_code",
        ),
        Index(
            "uq_customers_gstin",
            "gstin",
            unique=True,
            postgresql_where=text("gstin IS NOT NULL"),
        ),
        Index(None, "is_active", "name"),
    )

    customer_code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    customer_category: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="RETAIL",
        server_default=text("'RETAIL'"),
    )
    credit_limit: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    payment_terms: Mapped[str | None] = mapped_column(String(80), nullable=True)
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

    @validates("customer_code", "customer_category")
    def _upper_code(self, _key: str, value: str) -> str:
        return value.strip().upper()

    @validates("name")
    def _clean_name(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("gstin")
    def _clean_gstin(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @validates("phone", "email", "address", "business_name", "state_code", "payment_terms")
    def _clean_opt(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None
