"""Pydantic schemas for Suppliers, Supplier Products, Purchase Orders, and GRNs."""

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
_STATE_CODE_RE = re.compile(r"^[0-9]{2}$")


def _clean_opt(val: str | None) -> str | None:
    if val is None:
        return None
    cleaned = val.strip()
    return cleaned if cleaned else None


def _normalize_validate_gstin_state(
    gstin: str | None,
    state_code: str | None,
) -> tuple[str | None, str | None]:
    cleaned_gstin = _clean_opt(gstin)
    if cleaned_gstin is not None:
        cleaned_gstin = cleaned_gstin.upper()
        if not _GSTIN_RE.match(cleaned_gstin):
            raise ValueError("Invalid 15-character Indian GSTIN format.")
    cleaned_state = _clean_opt(state_code)
    if cleaned_state is None and cleaned_gstin is not None:
        cleaned_state = cleaned_gstin[:2]
    if cleaned_state is not None and not _STATE_CODE_RE.match(cleaned_state):
        raise ValueError("State code must be a 2-digit GST numeric code (e.g. '29').")
    if cleaned_gstin is not None and cleaned_state is not None and cleaned_gstin[:2] != cleaned_state:
        raise ValueError("State code must match the first two digits of GSTIN.")
    return cleaned_gstin, cleaned_state


class SupplierCreate(BaseModel):
    """Create a supplier record."""

    supplier_code: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    contact_person: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    business_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=1000)
    gstin: str | None = Field(default=None, max_length=15)
    state_code: str | None = Field(default=None, max_length=2)
    credit_limit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    payment_terms: str | None = Field(default=None, max_length=80)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_fields(self) -> "SupplierCreate":
        if not self.name.strip():
            raise ValueError("Supplier name cannot be blank.")
        self.gstin, self.state_code = _normalize_validate_gstin_state(self.gstin, self.state_code)
        return self


class SupplierUpdate(BaseModel):
    """Update supplier details."""

    name: str | None = Field(default=None, min_length=2, max_length=160)
    contact_person: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    business_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=1000)
    gstin: str | None = Field(default=None, max_length=15)
    state_code: str | None = Field(default=None, max_length=2)
    credit_limit: Decimal | None = Field(default=None, ge=Decimal("0"))
    payment_terms: str | None = Field(default=None, max_length=80)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> "SupplierUpdate":
        if self.name is not None and not self.name.strip():
            raise ValueError("Supplier name cannot be blank.")
        if self.gstin is not None or self.state_code is not None:
            self.gstin, self.state_code = _normalize_validate_gstin_state(
                self.gstin, self.state_code
            )
        return self


class SupplierResponse(BaseModel):
    """Serialized supplier master record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    supplier_code: str
    name: str
    contact_person: str | None
    phone: str | None
    email: str | None
    business_name: str | None
    address: str | None
    gstin: str | None
    state_code: str | None
    credit_limit: Decimal
    payment_terms: str | None
    is_active: bool
    product_count: int = 0
    created_at: datetime
    updated_at: datetime


class SupplierListResponse(BaseModel):
    """Paginated list of suppliers."""

    items: list[SupplierResponse]
    total: int
    page: int
    page_size: int


class SupplierProductAssociateRequest(BaseModel):
    """Associate a supplier with a product and optionally mark preferred."""

    product_id: uuid.UUID
    supplier_sku: str | None = Field(default=None, max_length=64)
    purchase_uom: str | None = Field(default=None, max_length=32)
    agreed_price: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    is_preferred: bool = False
    lead_time_days: int = Field(default=0, ge=0, le=365)
    is_active: bool = True


class SupplierProductResponse(BaseModel):
    """Serialized supplier-product association."""

    id: uuid.UUID
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_code: str
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    supplier_sku: str | None
    purchase_uom: str | None
    agreed_price: Decimal
    last_purchase_price: Decimal | None
    is_preferred: bool
    lead_time_days: int
    is_active: bool
    created_at: datetime


class PurchaseOrderItemInput(BaseModel):
    """Purchase order line item payload preserving unit of measure."""

    product_id: uuid.UUID
    entered_uom: str | None = Field(default=None, max_length=32)
    ordered_qty: Decimal = Field(gt=Decimal("0"))
    unit_price: Decimal = Field(ge=Decimal("0"))
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    gst_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    is_tax_inclusive: bool | None = None


class PurchaseOrderCreate(BaseModel):
    """Create a supplier purchase order."""

    supplier_id: uuid.UUID
    po_date: date | None = None
    expected_delivery_date: date | None = None
    payment_terms: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1000)
    items: list[PurchaseOrderItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_dates(self) -> "PurchaseOrderCreate":
        if (
            self.po_date is not None
            and self.expected_delivery_date is not None
            and self.expected_delivery_date < self.po_date
        ):
            raise ValueError("Expected delivery date cannot be before PO date.")
        return self


class PurchaseOrderUpdate(BaseModel):
    """Update a DRAFT purchase order."""

    expected_delivery_date: date | None = None
    payment_terms: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1000)
    items: list[PurchaseOrderItemInput] | None = Field(default=None, min_length=1)


class PurchaseOrderCancelRequest(BaseModel):
    """Reason for cancelling an eligible purchase order."""

    reason: str = Field(min_length=2, max_length=255)


class PurchaseOrderItemResponse(BaseModel):
    """Serialized purchase order line with remaining receipt quantities."""

    id: uuid.UUID
    line_number: int
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    track_batch: bool
    track_expiry: bool
    entered_uom: str
    uom_factor: Decimal
    ordered_qty: Decimal
    ordered_base_qty: Decimal
    received_base_qty: Decimal
    pending_base_qty: Decimal
    unit_price: Decimal
    discount_amount: Decimal
    gst_rate: Decimal
    is_tax_inclusive: bool
    taxable_amount: Decimal
    tax_amount: Decimal
    line_total: Decimal
    base_unit_cost: Decimal


class PurchaseOrderResponse(BaseModel):
    """Serialized purchase order header and items."""

    id: uuid.UUID
    po_number: str
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_code: str
    po_date: date
    expected_delivery_date: date | None
    status: Literal[
        "DRAFT",
        "APPROVED",
        "PARTIALLY_RECEIVED",
        "FULLY_RECEIVED",
        "CANCELLED",
        "CLOSED",
    ]
    payment_terms: str | None
    notes: str | None
    subtotal: Decimal
    discount_total: Decimal
    tax_total: Decimal
    grand_total: Decimal
    approved_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    items: list[PurchaseOrderItemResponse]


class PurchaseOrderListResponse(BaseModel):
    """Paginated list of purchase orders."""

    items: list[PurchaseOrderResponse]
    total: int
    page: int
    page_size: int


class GrnLineInput(BaseModel):
    """Line payload when receiving goods against an approved purchase order."""

    po_item_id: uuid.UUID
    entered_uom: str | None = Field(default=None, max_length=32)
    received_qty: Decimal = Field(gt=Decimal("0"))
    batch_number: str | None = Field(default=None, max_length=64)
    manufacture_date: date | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "GrnLineInput":
        if (
            self.manufacture_date is not None
            and self.expiry_date is not None
            and self.expiry_date <= self.manufacture_date
        ):
            raise ValueError("Expiry date must be after manufacturing date.")
        return self


class GrnCreate(BaseModel):
    """Post a Goods Receipt Note against an APPROVED / PARTIALLY_RECEIVED PO."""

    purchase_order_id: uuid.UUID
    receipt_date: date | None = None
    supplier_invoice_no: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    items: list[GrnLineInput] = Field(min_length=1)


class GrnItemResponse(BaseModel):
    """Serialized GRN receipt line."""

    id: uuid.UUID
    po_item_id: uuid.UUID
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    batch_id: uuid.UUID | None
    batch_number: str | None
    expiry_date: date | None
    entered_uom: str
    uom_factor: Decimal
    received_qty: Decimal
    received_base_qty: Decimal
    unit_cost_per_base: Decimal
    line_value: Decimal


class GrnResponse(BaseModel):
    """Serialized Goods Receipt Note with GRNI journal linkage."""

    id: uuid.UUID
    grn_number: str
    purchase_order_id: uuid.UUID
    po_number: str
    supplier_id: uuid.UUID
    supplier_name: str
    receipt_date: date
    supplier_invoice_no: str | None
    notes: str | None
    status: str
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None = None
    billed_bill_id: uuid.UUID | None = None
    billed_bill_number: str | None = None
    total_received_value: Decimal
    posted_at: datetime
    items: list[GrnItemResponse]


class GrnListResponse(BaseModel):
    """Paginated list of posted Goods Receipt Notes."""

    items: list[GrnResponse]
    total: int
    page: int
    page_size: int
