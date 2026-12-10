"""Daily Cash Closing, Bank Statement Import, and Bank Reconciliation SQLAlchemy models."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class DailyCashClosing(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Daily cash drawer closing record with physical cash count, variance, and UPI/Bank summary."""

    __tablename__ = "daily_cash_closings"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'CLOSED', 'REOPENED')", name="valid_status"),
        CheckConstraint("actual_cash_counted >= 0", name="actual_cash_non_negative"),
        CheckConstraint("cash_receipts_total >= 0 AND cash_payments_total >= 0", name="cash_flows_non_negative"),
        Index(
            "uq_daily_cash_closings_closed_date",
            "closing_date",
            unique=True,
            postgresql_where=text("status = 'CLOSED'"),
        ),
        Index(None, "closing_date", "status"),
    )

    closing_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="CLOSED", server_default=text("'CLOSED'")
    )
    opening_cash_balance: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cash_receipts_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cash_payments_total: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    expected_closing_cash: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    actual_cash_counted: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cash_difference: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    denomination_breakdown: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    upi_collected_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    upi_pending_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    upi_settled_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    bank_deposits_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    bank_withdrawals_total: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )

    adjustment_journal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("journal_entries.id", ondelete="RESTRICT"),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reopen_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    closed_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reopened_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    adjustment_journal = relationship("JournalEntry", lazy="joined")
    closed_by_user = relationship("User", foreign_keys=[closed_by_user_id], lazy="joined")
    reopened_by_user = relationship("User", foreign_keys=[reopened_by_user_id], lazy="joined")


class BankStatementImport(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Imported CSV/Excel bank statement batch with SHA-256 duplicate protection."""

    __tablename__ = "bank_statement_imports"
    __table_args__ = (
        UniqueConstraint("import_batch_number"),
        CheckConstraint("file_format IN ('CSV', 'XLSX')", name="valid_file_format"),
        CheckConstraint("total_rows >= 0 AND imported_rows >= 0 AND duplicate_rows >= 0", name="counts_non_negative"),
        Index("uq_bank_stmt_import_bank_file_hash", "bank_account_id", "file_hash", unique=True),
    )

    import_batch_number: Mapped[str] = mapped_column(String(40), nullable=False)
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    statement_from_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    statement_to_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    opening_balance: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    closing_balance: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imported_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imported_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    bank_account = relationship("BankAccount", lazy="joined")
    imported_by_user = relationship("User", lazy="joined")
    lines = relationship(
        "BankStatementLine",
        back_populates="statement_import",
        order_by="BankStatementLine.line_number.asc()",
        cascade="all, delete-orphan",
    )


class BankStatementLine(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Individual bank statement line with unique fingerprint and reconciliation status."""

    __tablename__ = "bank_statement_lines"
    __table_args__ = (
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("debit_amount >= 0 AND credit_amount >= 0", name="amounts_non_negative"),
        CheckConstraint(
            "(debit_amount > 0 AND credit_amount = 0) OR (credit_amount > 0 AND debit_amount = 0)",
            name="single_side_amount",
        ),
        CheckConstraint("match_status IN ('UNMATCHED', 'PARTIAL', 'MATCHED', 'IGNORED')", name="valid_match_status"),
        CheckConstraint(
            "matched_amount >= 0 AND matched_amount <= debit_amount + credit_amount",
            name="valid_matched_amount",
        ),
        Index("uq_bank_stmt_lines_bank_fingerprint", "bank_account_id", "line_fingerprint", unique=True),
        Index(None, "bank_account_id", "transaction_date"),
        Index(None, "bank_account_id", "match_status"),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_statement_imports.id", ondelete="CASCADE"),
        nullable=False,
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    reference_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    upi_utr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    debit_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    credit_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    statement_balance: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    raw_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    line_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    match_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNMATCHED", server_default=text("'UNMATCHED'")
    )
    matched_amount: Mapped[Decimal] = mapped_column(
        Numeric(16, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    reconciliation_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    matched_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    statement_import = relationship("BankStatementImport", back_populates="lines")
    bank_account = relationship("BankAccount", lazy="joined")
    matches = relationship(
        "BankReconciliationMatch",
        back_populates="statement_line",
        order_by="BankReconciliationMatch.created_at.asc()",
        lazy="selectin",
    )

    @validates("match_status")
    def _upper_status(self, _key: str, value: str) -> str:
        return value.strip().upper()


class BankReconciliationMatch(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Links an imported bank statement line to one or more existing ERP payment/bank entries."""

    __tablename__ = "bank_reconciliation_matches"
    __table_args__ = (
        CheckConstraint("matched_amount > 0", name="matched_positive"),
        CheckConstraint(
            "erp_source_type IN ('BANK_TXN', 'CUSTOMER_RECEIPT', 'CUSTOMER_REFUND', 'SUPPLIER_PAYMENT', 'EXPENSE_PAYMENT', 'JOURNAL_ENTRY')",
            name="valid_erp_source_type",
        ),
        CheckConstraint(
            "match_method IN ('AUTO_EXACT', 'AUTO_REFERENCE', 'MANUAL')",
            name="valid_match_method",
        ),
        Index(
            "uq_bank_recon_active_pair",
            "statement_line_id",
            "erp_source_type",
            "erp_source_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(None, "erp_source_type", "erp_source_id"),
    )

    statement_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_statement_lines.id", ondelete="CASCADE"),
        nullable=False,
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bank_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    erp_source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    erp_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    matched_amount: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    match_method: Mapped[str] = mapped_column(String(24), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    matched_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    unmatched_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    unmatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    statement_line = relationship("BankStatementLine", back_populates="matches")
