"""Pydantic schemas for Expense Categories, Operating Expenses, Payments, and Printable Vouchers."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.billing import ShopSettingsResponse

DiscountType = Literal["FIXED", "PERCENT"]
ExpensePaymentMode = Literal["CASH", "UPI", "BANK", "CHEQUE", "OTHER"]
ExpenseSupplyType = Literal["INTRA_STATE", "INTER_STATE"]


class ExpenseCategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str | None = Field(default=None, max_length=40)
    description: str | None = Field(default=None, max_length=500)
    account_id: uuid.UUID
    default_gst_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    default_itc_eligible: bool = False


class ExpenseCategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    account_id: uuid.UUID | None = None
    default_gst_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    default_itc_eligible: bool | None = None
    is_active: bool | None = None


class ExpenseCategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str | None
    account_id: uuid.UUID
    account_code: str
    account_name: str
    default_gst_rate: Decimal
    default_itc_eligible: bool
    is_system: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ExpenseItemInput(BaseModel):
    category_id: uuid.UUID | None = None
    description: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(gt=Decimal("0"))
    unit_price: Decimal = Field(ge=Decimal("0"))
    discount_type: DiscountType = "FIXED"
    discount_value: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    gst_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    is_itc_eligible: bool | None = None

    @model_validator(mode="after")
    def validate_discount(self) -> "ExpenseItemInput":
        if not self.description.strip():
            raise ValueError("Line description cannot be blank.")
        if self.discount_type == "PERCENT" and self.discount_value > Decimal("100"):
            raise ValueError("Percentage discount cannot exceed 100%.")
        return self


class InitialExpensePaymentInput(BaseModel):
    payment_date: date | None = None
    payment_mode: ExpensePaymentMode = "CASH"
    amount: Decimal = Field(gt=Decimal("0"))
    bank_account_id: uuid.UUID | None = None
    reference_number: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=500)


class ExpenseCreate(BaseModel):
    expense_date: date | None = None
    category_id: uuid.UUID
    paid_to: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=2, max_length=2000)
    reference_number: str | None = Field(default=None, max_length=64)
    attachment_name: str | None = Field(default=None, max_length=255)
    attachment_mime: str | None = Field(default=None, max_length=120)
    attachment_data: str | None = Field(default=None, max_length=3_500_000)
    supply_type: ExpenseSupplyType = "INTRA_STATE"
    is_itc_eligible: bool = False
    notes: str | None = Field(default=None, max_length=1000)
    post_immediately: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)
    initial_payment: InitialExpensePaymentInput | None = None
    items: list[ExpenseItemInput] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_header(self) -> "ExpenseCreate":
        if not self.paid_to.strip():
            raise ValueError("Payee (Paid To) is required.")
        if not self.description.strip():
            raise ValueError("Expense description is required.")
        if self.initial_payment is not None and not self.post_immediately:
            raise ValueError("Initial payment can only be recorded when posting immediately.")
        return self


class ExpenseUpdate(BaseModel):
    expense_date: date | None = None
    category_id: uuid.UUID | None = None
    paid_to: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, min_length=2, max_length=2000)
    reference_number: str | None = Field(default=None, max_length=64)
    attachment_name: str | None = Field(default=None, max_length=255)
    attachment_mime: str | None = Field(default=None, max_length=120)
    attachment_data: str | None = Field(default=None, max_length=3_500_000)
    supply_type: ExpenseSupplyType | None = None
    is_itc_eligible: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)
    items: list[ExpenseItemInput] | None = Field(default=None, min_length=1)


class ExpensePostRequest(BaseModel):
    idempotency_key: str | None = Field(default=None, max_length=128)
    initial_payment: InitialExpensePaymentInput | None = None


class ExpenseReverseRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    reversal_date: date | None = None
    create_replacement_draft: bool = False


class ExpensePaymentCreate(BaseModel):
    expense_id: uuid.UUID
    payment_date: date | None = None
    payment_mode: ExpensePaymentMode = "CASH"
    amount: Decimal = Field(gt=Decimal("0"))
    bank_account_id: uuid.UUID | None = None
    reference_number: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=500)


class ExpensePaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_number: str
    expense_id: uuid.UUID
    expense_number: str
    paid_to: str
    payment_date: date
    payment_mode: str
    bank_account_id: uuid.UUID | None
    bank_account_name: str | None
    reference_number: str | None
    amount: Decimal
    status: str
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    notes: str | None
    created_at: datetime


class ExpenseItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_number: int
    category_id: uuid.UUID
    category_name: str
    account_code: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount_type: str
    discount_value: Decimal
    discount_amount: Decimal
    taxable_amount: Decimal
    gst_rate: Decimal
    is_itc_eligible: bool
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    gst_amount: Decimal
    total_amount: Decimal


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    expense_number: str
    expense_date: date
    category_id: uuid.UUID
    category_name: str
    account_code: str
    account_name: str
    paid_to: str
    description: str
    reference_number: str | None
    attachment_name: str | None
    attachment_mime: str | None
    has_attachment: bool
    status: str
    approval_status: str
    payment_status: str
    supply_type: str
    is_itc_eligible: bool
    subtotal_amount: Decimal
    discount_total: Decimal
    taxable_amount: Decimal
    gst_amount: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    itc_eligible_gst_amount: Decimal
    non_itc_gst_amount: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_amount: Decimal
    notes: str | None
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    reversal_of_expense_id: uuid.UUID | None
    reversed_by_expense_id: uuid.UUID | None
    reversal_reason: str | None
    approved_at: datetime | None
    posted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    items: list[ExpenseItemResponse]
    payments: list[ExpensePaymentResponse] = []


class ExpenseDetailResponse(ExpenseResponse):
    attachment_data: str | None = None


class ExpenseListResponse(BaseModel):
    items: list[ExpenseResponse]
    total: int
    page: int
    page_size: int
    summary_total_amount: Decimal = Decimal("0.00")
    summary_paid_amount: Decimal = Decimal("0.00")
    summary_outstanding_amount: Decimal = Decimal("0.00")


class ExpensePrintResponse(BaseModel):
    shop: ShopSettingsResponse
    expense: ExpenseResponse
    amount_in_words: str
