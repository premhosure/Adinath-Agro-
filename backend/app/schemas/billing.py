"""Pydantic schemas for Shop Settings, Customers, Invoices, Deliveries, and Receipts."""

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
_STATE_RE = re.compile(r"^[0-9]{2}$")
_VALID_INDIAN_GST_STATE_CODES = frozenset([f"{idx:02d}" for idx in range(1, 39)] + ["97", "99"])
_INVOICE_PREFIX_RE = re.compile(r"^[A-Z0-9][A-Z0-9/-]{0,15}$")
_ALLOWED_PRINT_SIZES = frozenset({"A4", "A5", "THERMAL"})


def _clean_opt(val: str | None) -> str | None:
    if val is None:
        return None
    cleaned = val.strip()
    return cleaned if cleaned else None


def _validate_gstin_state(
    gstin: str | None,
    state_code: str | None,
) -> tuple[str | None, str | None]:
    g = _clean_opt(gstin)
    if g is not None:
        g = g.upper()
        if not _GSTIN_RE.match(g):
            raise ValueError("Invalid 15-character Indian GSTIN format.")
    s = _clean_opt(state_code)
    if s is None and g is not None:
        s = g[:2]
    if s is not None and not _STATE_RE.match(s):
        raise ValueError("State code must be a 2-digit GST numeric code (e.g. '29').")
    if g is not None and s is not None and g[:2] != s:
        raise ValueError("State code must match the first two digits of GSTIN.")
    return g, s


# ---------------------------------------------------------------------------
# Shop Settings
# ---------------------------------------------------------------------------


class ShopSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shop_name: str
    business_type: str | None
    owner_name: str | None
    phone: str | None
    email: str | None
    gstin: str | None
    state_code: str | None
    address: str | None
    currency_code: str
    financial_year_label: str
    invoice_prefix: str
    next_invoice_number: int
    print_size: str
    print_format: str
    enable_round_off: bool
    authorized_signatory_name: str | None
    invoice_footer_note: str | None
    revenue_recognition_policy: str
    gst_time_of_supply_policy: str


class ShopSettingsUpdate(BaseModel):
    shop_name: str | None = Field(default=None, min_length=2, max_length=200)
    business_type: str | None = Field(default=None, max_length=160)
    owner_name: str | None = Field(default=None, max_length=150)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    gstin: str | None = Field(default=None, max_length=15)
    state_code: str | None = Field(default=None, max_length=2)
    address: str | None = Field(default=None, max_length=1000)
    currency_code: str | None = Field(default=None, max_length=8)
    financial_year_label: str | None = Field(default=None, max_length=64)
    invoice_prefix: str | None = Field(default=None, min_length=1, max_length=16)
    next_invoice_number: int | None = Field(default=None, ge=1)
    print_size: str | None = Field(default=None, max_length=16)
    print_format: str | None = Field(default=None, max_length=32)
    enable_round_off: bool | None = None
    authorized_signatory_name: str | None = Field(default=None, max_length=120)
    invoice_footer_note: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_gst(self) -> "ShopSettingsUpdate":
        if self.shop_name is not None and not self.shop_name.strip():
            raise ValueError("Shop name cannot be blank.")
        if self.currency_code is not None:
            curr = self.currency_code.strip().upper()
            if curr != "INR":
                raise ValueError("Store currency must be INR.")
            self.currency_code = curr
        if self.phone is not None:
            p = self.phone.strip()
            if p:
                digits = re.sub(r"\D+", "", p)
                if not (7 <= len(digits) <= 15):
                    raise ValueError("Phone number must contain 7 to 15 digits.")
                self.phone = p
            else:
                self.phone = None
        if self.invoice_prefix is not None:
            pref = self.invoice_prefix.strip().upper()
            if not _INVOICE_PREFIX_RE.match(pref):
                raise ValueError("Invoice prefix must start with alphanumeric and use only A-Z, 0-9, '/', or '-'.")
            self.invoice_prefix = pref
        if self.print_size is not None:
            psize = self.print_size.strip().upper()
            if psize not in _ALLOWED_PRINT_SIZES:
                raise ValueError("Print size must be A4, A5, or THERMAL.")
            self.print_size = psize
        if "gstin" in self.model_fields_set or "state_code" in self.model_fields_set:
            g, s = _validate_gstin_state(
                self.gstin if "gstin" in self.model_fields_set else None,
                self.state_code if "state_code" in self.model_fields_set else None,
            )
            if s is not None and s not in _VALID_INDIAN_GST_STATE_CODES:
                raise ValueError(
                    f"State code '{s}' is not a valid Indian GST state code (01-38, 97, 99)."
                )
            if "gstin" in self.model_fields_set:
                self.gstin = g
            if "state_code" in self.model_fields_set:
                self.state_code = s
        return self


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------


class CustomerCreate(BaseModel):
    customer_code: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    address: str | None = Field(default=None, max_length=1000)
    business_name: str | None = Field(default=None, max_length=200)
    gstin: str | None = Field(default=None, max_length=15)
    state_code: str | None = Field(default=None, max_length=2)
    customer_category: str = Field(default="RETAIL", min_length=2, max_length=40)
    credit_limit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    payment_terms: str | None = Field(default=None, max_length=80)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_fields(self) -> "CustomerCreate":
        if not self.name.strip():
            raise ValueError("Customer name cannot be blank.")
        self.gstin, self.state_code = _validate_gstin_state(self.gstin, self.state_code)
        return self


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    address: str | None = Field(default=None, max_length=1000)
    business_name: str | None = Field(default=None, max_length=200)
    gstin: str | None = Field(default=None, max_length=15)
    state_code: str | None = Field(default=None, max_length=2)
    customer_category: str | None = Field(default=None, min_length=2, max_length=40)
    credit_limit: Decimal | None = Field(default=None, ge=Decimal("0"))
    payment_terms: str | None = Field(default=None, max_length=80)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> "CustomerUpdate":
        if self.name is not None and not self.name.strip():
            raise ValueError("Customer name cannot be blank.")
        if self.gstin is not None or self.state_code is not None:
            self.gstin, self.state_code = _validate_gstin_state(self.gstin, self.state_code)
        return self


class CustomerResponse(BaseModel):
    id: uuid.UUID
    customer_code: str
    name: str
    phone: str | None
    email: str | None
    address: str | None
    business_name: str | None
    gstin: str | None
    state_code: str | None
    customer_category: str
    credit_limit: Decimal
    payment_terms: str | None
    is_active: bool
    outstanding_balance: Decimal = Decimal("0.00")
    unallocated_advance: Decimal = Decimal("0.00")
    created_at: datetime
    updated_at: datetime


class CustomerListResponse(BaseModel):
    items: list[CustomerResponse]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Sales Invoices
# ---------------------------------------------------------------------------


class BillingProductSearchItem(BaseModel):
    id: uuid.UUID
    sku: str
    name: str
    hsn_sac_code: str | None
    base_uom: str
    default_sales_uom: str
    sales_uom: str | None
    sales_uom_factor: Decimal | None
    uom_options: list[dict[str, object]]
    default_sale_price: Decimal
    gst_rate: Decimal
    is_tax_inclusive: bool
    quantity_on_hand: Decimal
    expired_quantity: Decimal = Decimal("0.000")
    sellable_quantity: Decimal | None = None
    track_batch: bool
    track_expiry: bool


class InvoiceItemInput(BaseModel):
    product_id: uuid.UUID
    entered_uom: str | None = Field(default=None, max_length=32)
    quantity: Decimal = Field(gt=Decimal("0"))
    unit_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    gst_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    is_tax_inclusive: bool | None = None


class SalesInvoiceCreate(BaseModel):
    customer_id: uuid.UUID
    invoice_date: date | None = None
    due_date: date | None = None
    place_of_supply_state_code: str | None = Field(default=None, max_length=2)
    invoice_discount_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    apply_round_off: bool | None = None
    override_credit_limit: bool = False
    post_immediately: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)
    items: list[InvoiceItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_dates(self) -> "SalesInvoiceCreate":
        if self.place_of_supply_state_code:
            cleaned = self.place_of_supply_state_code.strip()
            if not _STATE_RE.match(cleaned):
                raise ValueError("place_of_supply_state_code must be a 2-digit GST numeric code.")
            self.place_of_supply_state_code = cleaned
        if self.invoice_date and self.due_date and self.due_date < self.invoice_date:
            raise ValueError("Due date cannot be before invoice date.")
        return self


class SalesInvoiceUpdate(BaseModel):
    due_date: date | None = None
    place_of_supply_state_code: str | None = Field(default=None, max_length=2)
    invoice_discount_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    apply_round_off: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)
    items: list[InvoiceItemInput] | None = Field(default=None, min_length=1)


class SalesInvoicePostRequest(BaseModel):
    override_credit_limit: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)


class SalesInvoiceReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None


class SalesInvoiceItemResponse(BaseModel):
    id: uuid.UUID
    line_number: int
    product_id: uuid.UUID
    product_sku_snapshot: str
    product_name_snapshot: str
    product_description_snapshot: str | None
    hsn_sac_code_snapshot: str | None
    base_uom_snapshot: str
    entered_uom: str
    uom_factor: Decimal
    quantity: Decimal
    base_quantity: Decimal
    delivered_base_quantity: Decimal
    pending_base_quantity: Decimal
    catalog_unit_price: Decimal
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
    tax_amount: Decimal
    line_total: Decimal


class SalesInvoiceResponse(BaseModel):
    id: uuid.UUID
    invoice_number: str
    invoice_date: date
    due_date: date | None
    customer_id: uuid.UUID
    customer_name_snapshot: str
    customer_phone_snapshot: str | None
    customer_gstin_snapshot: str | None
    customer_state_code_snapshot: str | None
    customer_address_snapshot: str | None
    store_state_code_snapshot: str | None
    place_of_supply_state_code: str | None
    supply_type: str
    financial_status: str
    payment_status: str
    delivery_status: str
    subtotal_taxable: Decimal
    item_discount_total: Decimal
    invoice_discount_amount: Decimal
    taxable_after_discount: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    tax_total: Decimal
    round_off_amount: Decimal
    grand_total: Decimal
    amount_received: Decimal
    credit_note_applied: Decimal = Decimal("0.00")
    outstanding_amount: Decimal
    amount_in_words: str
    override_credit_limit: bool
    journal_entry_id: uuid.UUID | None = None
    reversal_of_invoice_id: uuid.UUID | None
    reversed_by_invoice_id: uuid.UUID | None
    reversal_reason: str | None
    notes: str | None
    posted_at: datetime | None
    created_at: datetime
    items: list[SalesInvoiceItemResponse]


class SalesInvoiceListResponse(BaseModel):
    items: list[SalesInvoiceResponse]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Progressive Deliveries
# ---------------------------------------------------------------------------


class DeliveryLineInput(BaseModel):
    invoice_item_id: uuid.UUID
    entered_uom: str | None = Field(default=None, max_length=32)
    delivered_qty: Decimal = Field(gt=Decimal("0"))
    batch_id: uuid.UUID | None = None


class SalesDeliveryCreate(BaseModel):
    invoice_id: uuid.UUID
    delivery_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    items: list[DeliveryLineInput] = Field(min_length=1)


class SalesDeliveryItemResponse(BaseModel):
    id: uuid.UUID
    invoice_item_id: uuid.UUID
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    batch_id: uuid.UUID | None
    batch_number: str | None
    expiry_date: date | None
    entered_uom: str
    uom_factor: Decimal
    delivered_qty: Decimal
    delivered_base_qty: Decimal
    wac_unit_cost: Decimal
    cogs_value: Decimal


class SalesDeliveryResponse(BaseModel):
    id: uuid.UUID
    delivery_number: str
    invoice_id: uuid.UUID
    invoice_number: str
    customer_id: uuid.UUID
    customer_name: str
    delivery_date: date
    status: str
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    total_cogs_value: Decimal
    notes: str | None
    delivered_at: datetime
    items: list[SalesDeliveryItemResponse]


# ---------------------------------------------------------------------------
# Customer Receipts & Split Payments
# ---------------------------------------------------------------------------


class ReceiptAllocationInput(BaseModel):
    invoice_id: uuid.UUID
    allocated_amount: Decimal = Field(gt=Decimal("0"))


class CustomerReceiptCreate(BaseModel):
    customer_id: uuid.UUID
    receipt_date: date | None = None
    payment_mode: Literal["CASH", "UPI", "BANK", "CHEQUE", "OTHER"]
    bank_account_id: uuid.UUID | None = None
    reference_number: str | None = Field(default=None, max_length=64)
    is_offline_entry: bool | None = None
    total_amount: Decimal = Field(gt=Decimal("0"))
    idempotency_key: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=1000)
    allocations: list[ReceiptAllocationInput] = []

    @model_validator(mode="after")
    def validate_alloc_sum(self) -> "CustomerReceiptCreate":
        alloc_sum = sum((a.allocated_amount for a in self.allocations), Decimal("0.00"))
        if alloc_sum > self.total_amount:
            raise ValueError("Sum of invoice allocations cannot exceed total receipt amount.")
        return self


class SplitPaymentLegInput(BaseModel):
    payment_mode: Literal["CASH", "UPI", "BANK", "CHEQUE", "OTHER"]
    bank_account_id: uuid.UUID | None = None
    amount: Decimal = Field(gt=Decimal("0"))
    reference_number: str | None = Field(default=None, max_length=64)
    is_offline_entry: bool | None = None
    notes: str | None = Field(default=None, max_length=500)


class SplitPaymentCreate(BaseModel):
    customer_id: uuid.UUID
    invoice_id: uuid.UUID
    receipt_date: date | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    legs: list[SplitPaymentLegInput] = Field(min_length=1)


class ConfirmReceiptSettlementRequest(BaseModel):
    bank_account_id: uuid.UUID | None = None
    reference_number: str | None = Field(default=None, max_length=64)
    settlement_date: date | None = None


class CustomerReceiptAllocateRequest(BaseModel):
    allocation_date: date | None = None
    allocations: list[ReceiptAllocationInput] = Field(min_length=1)


class ReceiptAllocationResponse(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str
    allocated_amount: Decimal
    is_confirmed: bool


class CustomerReceiptResponse(BaseModel):
    id: uuid.UUID
    receipt_number: str
    customer_id: uuid.UUID
    customer_name: str
    receipt_date: date
    payment_mode: str
    bank_account_id: uuid.UUID | None = None
    bank_account_name: str | None = None
    reference_number: str | None
    settlement_status: str
    is_offline_entry: bool
    total_amount: Decimal
    allocated_amount: Decimal
    unallocated_amount: Decimal
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    notes: str | None
    confirmed_at: datetime | None
    created_at: datetime
    allocations: list[ReceiptAllocationResponse]


class CustomerReceiptListResponse(BaseModel):
    items: list[CustomerReceiptResponse]
    total: int
    page: int
    page_size: int


class CustomerHistoryResponse(BaseModel):
    customer: CustomerResponse
    invoices: list[SalesInvoiceResponse]
    receipts: list[CustomerReceiptResponse]


class InvoicePrintResponse(BaseModel):
    shop: ShopSettingsResponse
    invoice: SalesInvoiceResponse
    deliveries: list[SalesDeliveryResponse]
    allocations: list[dict[str, object]]
