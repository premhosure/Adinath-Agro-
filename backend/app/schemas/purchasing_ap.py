"""Pydantic schemas for Supplier Bills (AP), Supplier Payments & Advances, and Purchase Returns."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Supplier Bills (Clearing GRNI into Accounts Payable)
# ---------------------------------------------------------------------------


class SupplierBillItemInput(BaseModel):
    grn_item_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=220)
    hsn_sac_code: str | None = Field(default=None, max_length=16)
    entered_uom: str = Field(default="NOS", min_length=1, max_length=32)
    quantity: Decimal = Field(gt=Decimal("0"))
    unit_price: Decimal = Field(ge=Decimal("0"))
    gst_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    is_itc_eligible: bool = True


class SupplierBillCreate(BaseModel):
    supplier_id: uuid.UUID
    grn_id: uuid.UUID | None = None
    supplier_invoice_number: str | None = Field(default=None, max_length=64)
    bill_date: date | None = None
    due_date: date | None = None
    supply_type: str | None = Field(default=None, max_length=16)
    is_itc_eligible: bool = True
    apply_round_off: bool = True
    post_immediately: bool = True
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    items: list[SupplierBillItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_dates(self) -> "SupplierBillCreate":
        if self.bill_date is not None and self.due_date is not None and self.due_date < self.bill_date:
            raise ValueError("Due date cannot be before bill date.")
        return self


class SupplierBillFromGrnCreate(BaseModel):
    supplier_invoice_number: str | None = Field(default=None, max_length=64)
    bill_date: date | None = None
    due_date: date | None = None
    is_itc_eligible: bool = True
    apply_round_off: bool = True
    post_immediately: bool = True
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_dates(self) -> "SupplierBillFromGrnCreate":
        if self.bill_date is not None and self.due_date is not None and self.due_date < self.bill_date:
            raise ValueError("Due date cannot be before bill date.")
        return self


class SupplierBillReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None


class SupplierBillItemResponse(BaseModel):
    id: uuid.UUID
    line_number: int
    grn_item_id: uuid.UUID | None
    product_id: uuid.UUID | None
    description: str
    hsn_sac_code: str | None
    entered_uom: str
    quantity: Decimal
    unit_price: Decimal
    gst_rate: Decimal
    is_itc_eligible: bool
    taxable_amount: Decimal
    grni_cleared_value: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    tax_amount: Decimal
    line_total: Decimal


class SupplierBillResponse(BaseModel):
    id: uuid.UUID
    bill_number: str
    supplier_invoice_number: str | None
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_code: str
    grn_id: uuid.UUID | None
    grn_number: str | None
    bill_date: date
    due_date: date | None
    supply_type: str
    status: str
    payment_status: str
    is_itc_eligible: bool
    subtotal_taxable: Decimal
    grni_cleared_amount: Decimal
    price_variance_amount: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    tax_total: Decimal
    round_off_amount: Decimal
    grand_total: Decimal
    amount_paid: Decimal
    debit_note_applied: Decimal
    outstanding_amount: Decimal
    notes: str | None
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    reversal_of_bill_id: uuid.UUID | None
    reversed_by_bill_id: uuid.UUID | None
    reversal_reason: str | None
    posted_at: datetime | None
    created_at: datetime
    items: list[SupplierBillItemResponse]


class SupplierBillListResponse(BaseModel):
    items: list[SupplierBillResponse]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Supplier Payments & Advances
# ---------------------------------------------------------------------------


class SupplierPaymentAllocationInput(BaseModel):
    bill_id: uuid.UUID
    amount: Decimal = Field(gt=Decimal("0"))


class SupplierPaymentCreate(BaseModel):
    supplier_id: uuid.UUID
    payment_date: date | None = None
    payment_mode: str = Field(default="CASH", max_length=16)
    reference_number: str | None = Field(default=None, max_length=64)
    bank_account_id: uuid.UUID | None = None
    total_amount: Decimal = Field(gt=Decimal("0"))
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    allocations: list[SupplierPaymentAllocationInput] = Field(default_factory=list)


class SupplierPaymentAllocateRequest(BaseModel):
    allocation_date: date | None = None
    allocations: list[SupplierPaymentAllocationInput] = Field(min_length=1)
    idempotency_key: str | None = Field(default=None, max_length=128)


class SupplierPaymentReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None


class SupplierPaymentAllocationResponse(BaseModel):
    id: uuid.UUID
    bill_id: uuid.UUID
    bill_number: str
    allocated_amount: Decimal
    is_active: bool
    journal_entry_id: uuid.UUID | None
    created_at: datetime


class SupplierPaymentResponse(BaseModel):
    id: uuid.UUID
    payment_number: str
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_code: str
    payment_date: date
    payment_mode: str
    reference_number: str | None
    status: str
    bank_account_id: uuid.UUID | None
    total_amount: Decimal
    allocated_amount: Decimal
    unallocated_amount: Decimal
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    reversal_reason: str | None
    notes: str | None
    created_at: datetime
    allocations: list[SupplierPaymentAllocationResponse]


class SupplierPaymentListResponse(BaseModel):
    items: list[SupplierPaymentResponse]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Purchase Returns & Debit Notes
# ---------------------------------------------------------------------------


class PurchaseReturnItemInput(BaseModel):
    product_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    bill_item_id: uuid.UUID | None = None
    grn_item_id: uuid.UUID | None = None
    entered_uom: str | None = Field(default=None, max_length=32)
    return_qty: Decimal = Field(gt=Decimal("0"))
    unit_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    gst_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))


class PurchaseReturnCreate(BaseModel):
    supplier_id: uuid.UUID
    supplier_bill_id: uuid.UUID | None = None
    grn_id: uuid.UUID | None = None
    return_date: date | None = None
    supply_type: str | None = Field(default=None, max_length=16)
    reason: str = Field(min_length=2, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)
    apply_round_off: bool = True
    post_immediately: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)
    items: list[PurchaseReturnItemInput] = Field(min_length=1)


class PurchaseReturnReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None


class PurchaseReturnItemResponse(BaseModel):
    id: uuid.UUID
    line_number: int
    product_id: uuid.UUID
    batch_id: uuid.UUID | None
    batch_number: str | None
    bill_item_id: uuid.UUID | None
    grn_item_id: uuid.UUID | None
    product_sku_snapshot: str
    product_name_snapshot: str
    entered_uom: str
    uom_factor: Decimal
    return_qty: Decimal
    return_base_qty: Decimal
    unit_price: Decimal
    gst_rate: Decimal
    taxable_amount: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    tax_amount: Decimal
    line_total: Decimal
    wac_unit_cost: Decimal
    inventory_cost_value: Decimal


class PurchaseReturnResponse(BaseModel):
    id: uuid.UUID
    return_number: str
    debit_note_number: str | None
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_code: str
    supplier_bill_id: uuid.UUID | None
    bill_number: str | None
    grn_id: uuid.UUID | None
    grn_number: str | None
    return_date: date
    supply_type: str
    status: str
    reason: str
    notes: str | None
    subtotal_taxable: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    tax_total: Decimal
    round_off_amount: Decimal
    total_return_amount: Decimal
    applied_to_bill_amount: Decimal
    grni_reduced_amount: Decimal
    advance_credit_amount: Decimal
    inventory_reduced_value: Decimal
    cogs_variance_amount: Decimal
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    reversal_reason: str | None
    posted_at: datetime | None
    created_at: datetime
    items: list[PurchaseReturnItemResponse]


class PurchaseReturnListResponse(BaseModel):
    items: list[PurchaseReturnResponse]
    total: int
    page: int
    page_size: int

