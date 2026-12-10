"""Pydantic schemas for Cash Book, UPI Register, Bank Accounts/Transfers, Statement Reconciliation, Daily Closing, and Payment Summaries."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, Field, model_validator

from app.schemas.accounting import BankAccountResponse


# ---------------------------------------------------------------------------
# Cash Book
# ---------------------------------------------------------------------------


class CashBookEntry(BaseModel):
    entry_id: uuid.UUID
    entry_date: date
    source_type: str
    category_label: str
    document_number: str
    party_or_counter: str
    description: str
    reference_number: str | None = None
    journal_entry_number: str | None = None
    receipt_amount: Decimal
    payment_amount: Decimal
    running_balance: Decimal
    status: str = "POSTED"


class CashBookResponse(BaseModel):
    from_date: date
    to_date: date
    opening_cash_balance: Decimal
    total_cash_receipts: Decimal
    total_cash_payments: Decimal
    closing_cash_balance: Decimal
    gl_1010_balance: Decimal
    gl_variance: Decimal
    is_reconciled: bool
    cash_customer_receipts: Decimal
    cash_expenses: Decimal
    cash_supplier_payments: Decimal
    cash_refunds: Decimal
    bank_cash_deposits: Decimal
    bank_cash_withdrawals: Decimal
    other_cash_entries: Decimal
    entries: list[CashBookEntry]


# ---------------------------------------------------------------------------
# UPI Transactions & Settlement Reconciliation
# ---------------------------------------------------------------------------


class UpiTransactionRow(BaseModel):
    source_type: Literal["CUSTOMER_RECEIPT", "EXPENSE_PAYMENT", "SUPPLIER_PAYMENT", "CUSTOMER_REFUND"]
    source_id: uuid.UUID
    transaction_date: date
    direction: Literal["INFLOW", "OUTFLOW"]
    document_number: str
    party_name: str
    upi_reference: str | None = None
    bank_account_id: uuid.UUID | None = None
    bank_account_name: str | None = None
    amount: Decimal
    settlement_status: str
    reconciliation_status: Literal["MATCHED", "PARTIAL", "UNMATCHED", "PENDING_SETTLEMENT"]
    matched_bank_amount: Decimal
    matched_statement_refs: list[str] = Field(default_factory=list)
    journal_entry_number: str | None = None
    notes: str | None = None


class UpiRegisterSummary(BaseModel):
    total_collections_all: Decimal
    confirmed_collections: Decimal
    pending_verification_collections: Decimal
    pending_count: int
    upi_expenses: Decimal
    upi_supplier_payments: Decimal
    upi_refunds: Decimal
    total_outflows: Decimal
    net_upi_flow: Decimal
    matched_to_bank_amount: Decimal
    unmatched_amount: Decimal
    matched_count: int
    unmatched_count: int


class UpiRegisterResponse(BaseModel):
    from_date: date
    to_date: date
    summary: UpiRegisterSummary
    items: list[UpiTransactionRow]


# ---------------------------------------------------------------------------
# Bank Accounts, Transfers & Bank Book
# ---------------------------------------------------------------------------


class BankAccountUpdate(BaseModel):
    account_name: str | None = Field(default=None, min_length=2, max_length=120)
    bank_name: str | None = Field(default=None, min_length=2, max_length=120)
    account_type: Literal["CURRENT", "SAVINGS", "OD_CC", "UPI_MERCHANT"] | None = None
    masked_account_number: str | None = Field(default=None, max_length=32)
    ifsc_code: str | None = Field(default=None, max_length=16)
    branch: str | None = Field(default=None, max_length=120)
    upi_handle: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None


class BankTransferCreate(BaseModel):
    from_bank_account_id: uuid.UUID
    to_bank_account_id: uuid.UUID
    transfer_date: date | None = None
    amount: Decimal = Field(gt=Decimal("0"))
    reference_number: str | None = Field(default=None, max_length=64)
    description: str = Field(min_length=2, max_length=255)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_distinct_accounts(self) -> "BankTransferCreate":
        if self.from_bank_account_id == self.to_bank_account_id:
            raise ValueError("Source and destination bank accounts must be different.")
        return self


class BankTransferResponse(BaseModel):
    from_transaction_id: uuid.UUID
    to_transaction_id: uuid.UUID
    from_bank_account_name: str
    to_bank_account_name: str
    transfer_date: date
    amount: Decimal
    reference_number: str | None
    journal_entry_id: uuid.UUID
    journal_entry_number: str


class CashBankDepositWithdrawCreate(BaseModel):
    bank_account_id: uuid.UUID
    transfer_type: Literal["CASH_DEPOSIT", "CASH_WITHDRAWAL"]
    transaction_date: date | None = None
    amount: Decimal = Field(gt=Decimal("0"))
    reference_number: str | None = Field(default=None, max_length=64)
    description: str = Field(min_length=2, max_length=255)


class BankAccountOverviewItem(BankAccountResponse):
    unreconciled_statement_lines: int = 0
    matched_statement_lines: int = 0
    last_statement_date: date | None = None


class BankBookEntry(BaseModel):
    entry_id: uuid.UUID
    entry_date: date
    bank_account_id: uuid.UUID | None = None
    bank_account_name: str
    transaction_type: str
    transfer_direction: str | None = None
    document_or_ref: str
    counter_account_name: str
    description: str
    journal_entry_number: str | None = None
    deposit_amount: Decimal
    withdrawal_amount: Decimal
    running_balance: Decimal
    reconciliation_status: Literal["MATCHED", "PARTIAL", "UNMATCHED"]
    matched_amount: Decimal


class BankBookResponse(BaseModel):
    bank_account: BankAccountOverviewItem | None = None
    bank_accounts: list[BankAccountOverviewItem]
    from_date: date
    to_date: date
    opening_balance: Decimal
    total_deposits: Decimal
    total_withdrawals: Decimal
    closing_balance: Decimal
    gl_bank_balance: Decimal
    unassigned_1020_balance: Decimal
    gl_variance: Decimal
    is_reconciled: bool
    entries: list[BankBookEntry]


# ---------------------------------------------------------------------------
# Bank Statement Import & Reconciliation
# ---------------------------------------------------------------------------


class ReconciliationCandidateItem(BaseModel):
    erp_source_type: Literal[
        "BANK_TXN",
        "CUSTOMER_RECEIPT",
        "CUSTOMER_REFUND",
        "SUPPLIER_PAYMENT",
        "EXPENSE_PAYMENT",
        "JOURNAL_ENTRY",
    ]
    erp_source_id: uuid.UUID
    transaction_date: date
    direction: Literal["INFLOW", "OUTFLOW"]
    document_number: str
    reference_number: str | None = None
    party_or_description: str
    amount: Decimal
    already_matched_amount: Decimal
    available_amount: Decimal
    is_posted_in_book: bool = True
    score: int = 0


class BankStatementPreviewLine(BaseModel):
    line_number: int
    transaction_date: date | None = None
    value_date: date | None = None
    description: str
    reference_number: str | None = None
    upi_utr: str | None = None
    debit_amount: Decimal
    credit_amount: Decimal
    statement_balance: Decimal | None = None
    is_duplicate_in_db: bool = False
    is_duplicate_in_file: bool = False
    validation_error: str | None = None
    line_fingerprint: str | None = None
    suggested_candidate: ReconciliationCandidateItem | None = None
    raw_data: dict = Field(default_factory=dict)


class BankStatementPreviewResponse(BaseModel):
    bank_account_id: uuid.UUID
    bank_account_name: str
    file_name: str
    file_format: str
    file_hash: str
    is_duplicate_file: bool
    total_rows: int
    valid_new_rows: int
    duplicate_rows: int
    invalid_rows: int
    auto_matchable_rows: int
    statement_from_date: date | None = None
    statement_to_date: date | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    lines: list[BankStatementPreviewLine]


class BankStatementImportCommitRequest(BaseModel):
    bank_account_id: uuid.UUID
    file_name: str = Field(min_length=1, max_length=255)
    file_format: Literal["CSV", "XLSX"]
    file_hash: str = Field(min_length=16, max_length=64)
    auto_match: bool = True
    skip_duplicates: bool = True
    lines: list[BankStatementPreviewLine]


class BankStatementImportSummary(BaseModel):
    id: uuid.UUID
    import_batch_number: str
    bank_account_id: uuid.UUID
    bank_account_name: str
    file_name: str
    file_format: str
    statement_from_date: date | None = None
    statement_to_date: date | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    total_rows: int
    imported_rows: int
    duplicate_rows: int
    imported_by_name: str
    created_at: datetime


class BankReconciliationMatchDetail(BaseModel):
    match_id: uuid.UUID
    erp_source_type: str
    erp_source_id: uuid.UUID
    document_number: str
    erp_date: date
    party_or_desc: str
    erp_amount: Decimal
    matched_amount: Decimal
    match_method: str
    notes: str | None = None
    matched_at: datetime


class BankStatementLineResponse(BaseModel):
    id: uuid.UUID
    import_id: uuid.UUID
    import_batch_number: str
    bank_account_id: uuid.UUID
    bank_account_name: str
    line_number: int
    transaction_date: date
    value_date: date | None = None
    description: str
    reference_number: str | None = None
    upi_utr: str | None = None
    debit_amount: Decimal
    credit_amount: Decimal
    net_amount: Decimal
    direction: Literal["INFLOW", "OUTFLOW"]
    statement_balance: Decimal | None = None
    match_status: str
    matched_amount: Decimal
    remaining_amount: Decimal
    reconciliation_notes: str | None = None
    matches: list[BankReconciliationMatchDetail] = Field(default_factory=list)


class ManualMatchAllocationInput(BaseModel):
    erp_source_type: Literal[
        "BANK_TXN",
        "CUSTOMER_RECEIPT",
        "CUSTOMER_REFUND",
        "SUPPLIER_PAYMENT",
        "EXPENSE_PAYMENT",
        "JOURNAL_ENTRY",
    ]
    erp_source_id: uuid.UUID
    matched_amount: Decimal = Field(gt=Decimal("0"))


class ManualMatchRequest(BaseModel):
    allocations: list[ManualMatchAllocationInput] = Field(min_length=1)
    notes: str | None = Field(default=None, max_length=255)


class UnmatchRequest(BaseModel):
    match_id: uuid.UUID | None = None
    reason: str = Field(min_length=2, max_length=255)


class IgnoreStatementLineRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)


class BankReconciliationStatementResponse(BaseModel):
    bank_account: BankAccountOverviewItem
    as_of_date: date
    book_closing_balance: Decimal
    statement_closing_balance: Decimal | None = None
    unreconciled_book_deposits: Decimal
    unreconciled_book_withdrawals: Decimal
    unmatched_statement_credits: Decimal
    unmatched_statement_debits: Decimal
    derived_reconciled_balance: Decimal
    difference_against_statement: Decimal | None = None
    matched_line_count: int
    partial_line_count: int
    unmatched_line_count: int
    ignored_line_count: int
    imports: list[BankStatementImportSummary]
    lines: list[BankStatementLineResponse]
    unmatched_erp_entries: list[ReconciliationCandidateItem]


# ---------------------------------------------------------------------------
# Daily Closing & Payment Summary
# ---------------------------------------------------------------------------


class DailyClosingResponse(BaseModel):
    id: uuid.UUID
    closing_date: date
    status: str
    opening_cash_balance: Decimal
    cash_receipts_total: Decimal
    cash_payments_total: Decimal
    expected_closing_cash: Decimal
    actual_cash_counted: Decimal
    cash_difference: Decimal
    denomination_breakdown: dict[str, int] | None = None
    upi_collected_total: Decimal
    upi_pending_total: Decimal
    upi_settled_total: Decimal
    bank_deposits_total: Decimal
    bank_withdrawals_total: Decimal
    adjustment_journal_number: str | None = None
    notes: str | None = None
    reopen_reason: str | None = None
    closed_by_name: str
    closed_at: datetime
    reopened_by_name: str | None = None
    reopened_at: datetime | None = None


class DailyClosingPreviewResponse(BaseModel):
    closing_date: date
    is_already_closed: bool
    existing_closing: DailyClosingResponse | None = None
    opening_cash_balance: Decimal
    cash_receipts_total: Decimal
    cash_payments_total: Decimal
    expected_closing_cash: Decimal
    upi_collected_total: Decimal
    upi_pending_total: Decimal
    upi_settled_total: Decimal
    upi_refunds_total: Decimal
    bank_deposits_total: Decimal
    bank_withdrawals_total: Decimal
    cash_entries_count: int
    upi_entries_count: int
    bank_entries_count: int


class DailyClosingCreateRequest(BaseModel):
    closing_date: date | None = None
    actual_cash_counted: Decimal = Field(ge=Decimal("0"))
    denomination_breakdown: dict[str, int] | None = None
    notes: str | None = Field(default=None, max_length=1000)
    post_variance_adjustment: bool = False


class DailyClosingReopenRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)


class PaymentModeSummaryRow(BaseModel):
    payment_mode: str
    receipts: Decimal
    supplier_payments: Decimal
    expenses: Decimal
    refunds: Decimal
    net_flow: Decimal
    tx_count: int


class PaymentCategorySummaryRow(BaseModel):
    category: str
    cash_amount: Decimal
    upi_amount: Decimal
    bank_amount: Decimal
    cheque_other_amount: Decimal
    total_amount: Decimal
    tx_count: int


class DailyPaymentSummaryBucket(BaseModel):
    summary_date: date
    cash_in: Decimal
    cash_out: Decimal
    upi_in: Decimal
    upi_out: Decimal
    bank_in: Decimal
    bank_out: Decimal
    customer_receipts: Decimal
    supplier_payments: Decimal
    expenses: Decimal
    refunds: Decimal
    bank_transfers: Decimal
    net_cash_upi_bank: Decimal


class MonthlyPaymentSummaryBucket(BaseModel):
    month_key: str
    label: str
    cash_net: Decimal
    upi_net: Decimal
    bank_net: Decimal
    customer_receipts: Decimal
    supplier_payments: Decimal
    expenses: Decimal
    refunds: Decimal
    bank_transfers: Decimal


class PaymentSummaryResponse(BaseModel):
    from_date: date
    to_date: date
    total_customer_receipts: Decimal
    total_supplier_payments: Decimal
    total_expenses: Decimal
    total_refunds: Decimal
    total_bank_transfers: Decimal
    total_cash_net: Decimal
    total_upi_net: Decimal
    total_bank_net: Decimal
    by_mode: list[PaymentModeSummaryRow]
    by_category: list[PaymentCategorySummaryRow]
    daily_series: list[DailyPaymentSummaryBucket]
    monthly_series: list[MonthlyPaymentSummaryBucket]
