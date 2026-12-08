"""Pydantic schemas for sales returns, disposition, credit notes, and customer refunds."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

DispositionType = Literal["RESTOCK", "QUARANTINE", "DAMAGED", "DISPOSED"]
RefundSettlementType = Literal[
    "CASH_REFUND",
    "BANK_REFUND",
    "UPI_REFUND",
    "CREDIT_TO_INVOICE",
    "FUTURE_ADVANCE_CREDIT",
]


class EligibleBatchDetail(BaseModel):
    batch_id: uuid.UUID | None
    batch_number: str | None
    expiry_date: date | None
    delivered_base_qty: Decimal
    returned_base_qty: Decimal
    eligible_base_qty: Decimal
    wac_unit_cost: Decimal
    is_expired: bool


class EligibleReturnLineResponse(BaseModel):
    invoice_item_id: uuid.UUID
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    hsn_sac_code: str | None
    base_uom: str
    entered_uom: str
    uom_factor: Decimal
    invoiced_base_qty: Decimal
    delivered_base_qty: Decimal
    already_returned_base_qty: Decimal
    eligible_base_qty: Decimal
    unit_price: Decimal
    discount_amount: Decimal
    invoice_discount_allocated: Decimal
    gst_rate: Decimal
    is_tax_inclusive: bool
    taxable_amount: Decimal
    cgst_rate: Decimal
    cgst_amount: Decimal
    sgst_rate: Decimal
    sgst_amount: Decimal
    igst_rate: Decimal
    igst_amount: Decimal
    line_total: Decimal
    track_batch: bool
    track_expiry: bool
    delivered_batches: list[EligibleBatchDetail]


class InvoiceReturnEligibilityResponse(BaseModel):
    invoice_id: uuid.UUID
    invoice_number: str
    invoice_date: date
    customer_id: uuid.UUID
    customer_name: str
    customer_gstin: str | None
    customer_state_code: str | None
    supply_type: str
    grand_total: Decimal
    amount_received: Decimal
    credit_note_applied: Decimal
    outstanding_amount: Decimal
    lines: list[EligibleReturnLineResponse]


class SalesReturnItemInput(BaseModel):
    invoice_item_id: uuid.UUID
    entered_uom: str | None = Field(default=None, max_length=32)
    return_qty: Decimal = Field(gt=Decimal("0"))
    batch_id: uuid.UUID | None = None
    disposition: DispositionType = "RESTOCK"
    notes: str | None = Field(default=None, max_length=255)


class SalesReturnCreate(BaseModel):
    invoice_id: uuid.UUID
    return_date: date | None = None
    reason: str = Field(min_length=2, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)
    post_immediately: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)
    items: list[SalesReturnItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_reason(self) -> "SalesReturnCreate":
        if not self.reason.strip():
            raise ValueError("Return reason is required.")
        return self


class SalesReturnPostRequest(BaseModel):
    idempotency_key: str | None = Field(default=None, max_length=128)


class SalesReturnReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None


class CustomerRefundCreate(BaseModel):
    sales_return_id: uuid.UUID
    refund_date: date | None = None
    settlement_type: RefundSettlementType
    amount: Decimal = Field(gt=Decimal("0"))
    target_invoice_id: uuid.UUID | None = None
    bank_account_id: uuid.UUID | None = None
    reference_number: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)


class CustomerRefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    refund_number: str
    sales_return_id: uuid.UUID
    return_number: str
    invoice_id: uuid.UUID | None
    invoice_number: str | None
    customer_id: uuid.UUID
    customer_name: str
    refund_date: date
    settlement_type: str
    payment_mode: str
    bank_account_id: uuid.UUID | None
    bank_account_name: str | None
    reference_number: str | None
    amount: Decimal
    status: str
    customer_receipt_id: uuid.UUID | None
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    notes: str | None
    created_at: datetime


class SalesReturnItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_number: int
    invoice_item_id: uuid.UUID
    product_id: uuid.UUID
    batch_id: uuid.UUID | None
    batch_number_snapshot: str | None
    expiry_date_snapshot: date | None
    product_sku_snapshot: str
    product_name_snapshot: str
    hsn_sac_code_snapshot: str | None
    base_uom_snapshot: str
    entered_uom: str
    uom_factor: Decimal
    return_qty: Decimal
    return_base_qty: Decimal
    unit_price_snapshot: Decimal
    discount_reversed_amount: Decimal
    gst_rate_snapshot: Decimal
    is_tax_inclusive: bool
    taxable_amount: Decimal
    cgst_rate: Decimal
    cgst_amount: Decimal
    sgst_rate: Decimal
    sgst_amount: Decimal
    igst_rate: Decimal
    igst_amount: Decimal
    tax_amount: Decimal
    line_total: Decimal
    disposition: str
    restored_wac_unit_cost: Decimal
    inventory_cost_value: Decimal
    notes: str | None


class SalesReturnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    return_number: str
    credit_note_number: str | None
    invoice_id: uuid.UUID
    customer_id: uuid.UUID
    return_date: date
    original_invoice_number: str
    original_invoice_date: date
    customer_name_snapshot: str
    customer_gstin_snapshot: str | None
    customer_state_code_snapshot: str | None
    supply_type: str
    gst_credit_note_treatment: str
    status: str
    refund_status: str
    reason: str
    notes: str | None
    subtotal_taxable: Decimal
    discount_reversed_total: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    tax_total: Decimal
    round_off_amount: Decimal
    total_return_amount: Decimal
    cash_refunded_amount: Decimal
    credited_amount: Decimal
    unsettled_amount: Decimal
    restocked_inventory_value: Decimal
    writeoff_inventory_value: Decimal
    return_journal_entry_id: uuid.UUID | None
    return_journal_entry_number: str | None
    cogs_journal_entry_id: uuid.UUID | None
    cogs_journal_entry_number: str | None
    reversal_reason: str | None
    posted_at: datetime | None
    created_at: datetime
    items: list[SalesReturnItemResponse]
    refunds: list[CustomerRefundResponse] = []


class SalesReturnListResponse(BaseModel):
    items: list[SalesReturnResponse]
    total: int
    page: int
    page_size: int
