"""Pydantic schemas for Customer Ledger, Supplier Ledger, Statements, Ageing, and GL Reconciliation."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel


class AgeingBreakdown(BaseModel):
    current_not_due: Decimal
    days_1_30: Decimal
    days_31_60: Decimal
    days_61_90: Decimal
    days_90_plus: Decimal
    overdue_total: Decimal


class ControlAccountReconciliation(BaseModel):
    account_code: str
    account_name: str
    gl_total_debit: Decimal
    gl_total_credit: Decimal
    gl_net_balance: Decimal
    subledger_balance: Decimal
    variance: Decimal
    is_reconciled: bool
    note: str | None = None


class LedgerStatementLine(BaseModel):
    entry_id: uuid.UUID
    entry_date: date
    transaction_type: str  # INVOICE, RECEIPT, ADVANCE_ALLOCATION, SALES_RETURN, REFUND, SUPPLIER_BILL, SUPPLIER_PAYMENT, SUPPLIER_ADVANCE_ALLOCATION, PURCHASE_RETURN, GRN
    document_number: str
    reference_number: str | None = None
    description: str
    status: str
    journal_entry_number: str | None = None
    debit_amount: Decimal
    credit_amount: Decimal
    running_balance: Decimal
    balance_type: str  # DR | CR | NIL
    affects_balance: bool = True


# ---------------------------------------------------------------------------
# Customer Ledger Schemas
# ---------------------------------------------------------------------------


class CustomerLedgerRow(BaseModel):
    customer_id: uuid.UUID
    customer_code: str
    name: str
    phone: str | None
    business_name: str | None
    gstin: str | None
    state_code: str | None
    customer_category: str
    credit_limit: Decimal
    payment_terms: str | None
    is_active: bool
    total_invoiced: Decimal
    total_receipts: Decimal
    total_returns_credited: Decimal
    total_refunded: Decimal
    outstanding_receivable: Decimal
    unallocated_advance: Decimal
    unsettled_return_credit: Decimal
    pending_offline_receipts: Decimal
    net_balance: Decimal
    net_balance_type: str
    credit_utilized_pct: Decimal
    is_over_credit_limit: bool
    open_invoice_count: int
    last_transaction_date: date | None
    ageing: AgeingBreakdown


class CustomerLedgerSummary(BaseModel):
    total_customers: int
    active_customers_with_balance: int
    total_invoiced: Decimal
    total_receipts: Decimal
    total_receivable: Decimal
    total_unallocated_advances: Decimal
    total_unsettled_return_credits: Decimal
    pending_offline_receipts: Decimal
    overdue_receivable: Decimal
    net_customer_position: Decimal


class CustomerLedgerOverviewResponse(BaseModel):
    as_of_date: date
    from_date: date | None = None
    to_date: date | None = None
    summary: CustomerLedgerSummary
    reconciliation: list[ControlAccountReconciliation]
    items: list[CustomerLedgerRow]
    total: int
    page: int
    page_size: int


class CustomerOpenInvoiceItem(BaseModel):
    invoice_id: uuid.UUID
    invoice_number: str
    invoice_date: date
    due_date: date | None
    payment_status: str
    delivery_status: str
    grand_total: Decimal
    amount_received: Decimal
    credit_note_applied: Decimal
    outstanding_amount: Decimal
    days_overdue: int
    ageing_bucket: str


class CustomerAdvanceItem(BaseModel):
    receipt_id: uuid.UUID
    receipt_number: str
    receipt_date: date
    payment_mode: str
    reference_number: str | None
    settlement_status: str
    total_amount: Decimal
    allocated_amount: Decimal
    unallocated_amount: Decimal


class CustomerStatementResponse(BaseModel):
    customer: CustomerLedgerRow
    from_date: date
    to_date: date
    opening_balance: Decimal
    opening_balance_type: str
    total_debit: Decimal
    total_credit: Decimal
    closing_balance: Decimal
    closing_balance_type: str
    entries: list[LedgerStatementLine]
    open_invoices: list[CustomerOpenInvoiceItem]
    available_advances: list[CustomerAdvanceItem]
    ageing: AgeingBreakdown


# ---------------------------------------------------------------------------
# Supplier Ledger Schemas
# ---------------------------------------------------------------------------


class SupplierLedgerRow(BaseModel):
    supplier_id: uuid.UUID
    supplier_code: str
    name: str
    contact_person: str | None
    phone: str | None
    business_name: str | None
    gstin: str | None
    state_code: str | None
    credit_limit: Decimal
    payment_terms: str | None
    is_active: bool
    total_grn_value: Decimal
    total_billed: Decimal
    total_paid: Decimal
    total_debit_notes: Decimal
    outstanding_payable: Decimal
    unbilled_grni: Decimal
    unallocated_advance: Decimal
    net_balance: Decimal
    net_balance_type: str
    open_bill_count: int
    last_transaction_date: date | None
    ageing: AgeingBreakdown


class SupplierLedgerSummary(BaseModel):
    total_suppliers: int
    active_suppliers_with_balance: int
    total_grn_value: Decimal
    total_billed: Decimal
    total_paid: Decimal
    total_payable: Decimal
    total_unbilled_grni: Decimal
    total_supplier_advances: Decimal
    overdue_payable: Decimal
    net_supplier_position: Decimal


class SupplierLedgerOverviewResponse(BaseModel):
    as_of_date: date
    from_date: date | None = None
    to_date: date | None = None
    summary: SupplierLedgerSummary
    reconciliation: list[ControlAccountReconciliation]
    items: list[SupplierLedgerRow]
    total: int
    page: int
    page_size: int


class SupplierOpenBillItem(BaseModel):
    bill_id: uuid.UUID
    bill_number: str
    supplier_invoice_number: str | None
    bill_date: date
    due_date: date | None
    payment_status: str
    grand_total: Decimal
    amount_paid: Decimal
    debit_note_applied: Decimal
    outstanding_amount: Decimal
    days_overdue: int
    ageing_bucket: str


class SupplierAdvanceItem(BaseModel):
    payment_id: uuid.UUID
    payment_number: str
    payment_date: date
    payment_mode: str
    reference_number: str | None
    total_amount: Decimal
    allocated_amount: Decimal
    unallocated_amount: Decimal


class SupplierUnbilledGrnItem(BaseModel):
    grn_id: uuid.UUID
    grn_number: str
    po_number: str
    receipt_date: date
    supplier_invoice_no: str | None
    total_received_value: Decimal
    unbilled_grni_value: Decimal


class SupplierStatementResponse(BaseModel):
    supplier: SupplierLedgerRow
    from_date: date
    to_date: date
    opening_balance: Decimal
    opening_balance_type: str
    total_debit: Decimal
    total_credit: Decimal
    closing_balance: Decimal
    closing_balance_type: str
    entries: list[LedgerStatementLine]
    open_bills: list[SupplierOpenBillItem]
    available_advances: list[SupplierAdvanceItem]
    unbilled_grns: list[SupplierUnbilledGrnItem]
    ageing: AgeingBreakdown

