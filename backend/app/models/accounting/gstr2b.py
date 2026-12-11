"""SQLAlchemy models for persisted GSTR-2B imports and invoice-level ITC reconciliation."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Gstr2bImport(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Imported GSTR-2B file header for duplicate protection and auditability."""

    __tablename__ = "gstr2b_imports"
    __table_args__ = (
        UniqueConstraint("tax_period", "file_hash", name="uq_gstr2b_imports_period_hash"),
        CheckConstraint("char_length(btrim(tax_period)) = 7", name="tax_period_format"),
        CheckConstraint("source_format IN ('CSV', 'XLSX', 'JSON')", name="valid_source_format"),
        Index(None, "tax_period", "created_at"),
    )

    tax_period: Mapped[str] = mapped_column(String(7), nullable=False)
    fiscal_year_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fiscal_years.id", ondelete="SET NULL"),
        nullable=True,
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    total_entries: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    mismatched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    missing_in_erp_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    imported_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    entries = relationship(
        "Gstr2bEntry",
        back_populates="gstr2b_import",
        cascade="all, delete-orphan",
        order_by="Gstr2bEntry.row_number",
    )


class Gstr2bEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual GSTR-2B supplier invoice line matched against ERP Supplier Bills / Expenses."""

    __tablename__ = "gstr2b_entries"
    __table_args__ = (
        CheckConstraint(
            "match_status IN ('MATCHED', 'MISMATCHED', 'MISSING_IN_ERP', 'UNMATCHED')",
            name="valid_match_status",
        ),
        CheckConstraint(
            "itc_claim_status IN ('PENDING', 'ELIGIBLE', 'INELIGIBLE')",
            name="valid_itc_claim_status",
        ),
        CheckConstraint(
            "taxable_value >= 0 AND cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0 AND cess_amount >= 0",
            name="non_negative_amounts",
        ),
        Index(None, "import_id", "match_status"),
        Index(None, "supplier_gstin", "invoice_number"),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("gstr2b_imports.id", ondelete="CASCADE"),
        nullable=False,
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_gstin: Mapped[str] = mapped_column(String(15), nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(160), nullable=False)
    invoice_number: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)

    taxable_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    cgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    sgst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    igst_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    cess_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    total_tax: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))
    invoice_value: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00"))

    gstr2b_itc_availability: Mapped[str] = mapped_column(
        String(32), nullable=False, default="AVAILABLE", server_default=text("'AVAILABLE'")
    )
    match_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNMATCHED", server_default=text("'UNMATCHED'")
    )
    itc_claim_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    matched_supplier_bill_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_bills.id", ondelete="SET NULL"),
        nullable=True,
    )
    matched_expense_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("expenses.id", ondelete="SET NULL"),
        nullable=True,
    )
    mismatch_reasons: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    validated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    validation_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)

    gstr2b_import = relationship("Gstr2bImport", back_populates="entries")

    @validates("supplier_gstin", "invoice_number", "match_status", "itc_claim_status")
    def _normalize_upper(self, _key: str, value: str) -> str:
        return value.strip().upper()
