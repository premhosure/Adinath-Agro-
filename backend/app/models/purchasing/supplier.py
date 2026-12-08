"""Supplier master, supplier-product links, and supplier purchase price history models."""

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
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Supplier(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Agricultural input supplier with validated GSTIN, state code, and credit limits."""

    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("supplier_code"),
        CheckConstraint(
            "supplier_code = upper(btrim(supplier_code)) AND char_length(supplier_code) > 0",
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
            "uq_suppliers_gstin",
            "gstin",
            unique=True,
            postgresql_where=text("gstin IS NOT NULL"),
        ),
        Index(None, "is_active", "name"),
    )

    supplier_code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    contact_person: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    business_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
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

    supplier_products = relationship(
        "SupplierProduct",
        back_populates="supplier",
        order_by="SupplierProduct.created_at.desc()",
    )

    @validates("supplier_code")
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

    @validates("state_code", "contact_person", "phone", "email", "business_name", "address", "payment_terms")
    def _clean_optional(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class SupplierProduct(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Associates suppliers with products, agreed rates, and preferred flag."""

    __tablename__ = "supplier_products"
    __table_args__ = (
        UniqueConstraint("supplier_id", "product_id"),
        CheckConstraint("agreed_price >= 0", name="agreed_price_non_negative"),
        CheckConstraint(
            "last_purchase_price IS NULL OR last_purchase_price >= 0",
            name="last_price_non_negative",
        ),
        CheckConstraint("lead_time_days >= 0", name="lead_time_non_negative"),
        Index(
            "uq_supplier_products_preferred_per_product",
            "product_id",
            unique=True,
            postgresql_where=text("is_preferred = true AND is_active = true"),
        ),
        Index(None, "product_id"),
    )

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    supplier_sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    purchase_uom: Mapped[str | None] = mapped_column(String(32), nullable=True)
    agreed_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0.0000"),
    )
    last_purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    is_preferred: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    lead_time_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    supplier = relationship("Supplier", back_populates="supplier_products", lazy="joined")
    product = relationship("Product", lazy="joined")


class SupplierPriceHistory(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Historical supplier purchase prices per product from associations, POs, and GRNs."""

    __tablename__ = "supplier_price_history"
    __table_args__ = (
        CheckConstraint("purchase_price >= 0", name="purchase_price_non_negative"),
        CheckConstraint(
            "source_type IN ('ASSOCIATION', 'PO', 'GRN')",
            name="valid_source_type",
        ),
        Index(None, "supplier_id", "product_id", "created_at"),
        Index(None, "product_id", "created_at"),
    )

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uom_name: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    recorded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    supplier = relationship("Supplier", lazy="joined")
    product = relationship("Product", lazy="joined")
