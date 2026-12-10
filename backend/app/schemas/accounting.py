"""Pydantic schemas for Chart of Accounts, Journal Entries, Bank, and Petty Cash."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccountCreate(BaseModel):
    """Create a general ledger account."""

    code: str = Field(min_length=2, max_length=24)
    name: str = Field(min_length=2, max_length=150)
    account_type: Literal["ASSET", "LIABILITY", "EQUITY", "REVENUE", "EXPENSE"]
    normal_balance: Literal["DEBIT", "CREDIT"] | None = None
    parent_account_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=1000)


class AccountUpdate(BaseModel):
    """Update a non-system ledger account."""

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None


class AccountResponse(BaseModel):
    """Chart of Accounts entry with live posted balance."""

    id: uuid.UUID
    code: str
    name: str
    account_type: str
    normal_balance: str
    parent_account_id: uuid.UUID | None
    is_system: bool
    is_active: bool
    description: str | None
    total_debit: Decimal = Decimal("0.00")
    total_credit: Decimal = Decimal("0.00")
    net_balance: Decimal = Decimal("0.00")
    created_at: datetime


class JournalLineInput(BaseModel):
    """Single debit or credit leg of a journal entry."""

    account_id: uuid.UUID
    description: str | None = Field(default=None, max_length=255)
    debit_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    credit_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))

    @model_validator(mode="after")
    def validate_single_side(self) -> "JournalLineInput":
        has_debit = self.debit_amount > Decimal("0")
        has_credit = self.credit_amount > Decimal("0")
        if has_debit == has_credit:
            raise ValueError("Each journal line must have either a positive debit or positive credit, not both.")
        return self


class JournalEntryCreate(BaseModel):
    """Create a manual double-entry journal entry."""

    entry_date: date
    reference_number: str | None = Field(default=None, max_length=64)
    description: str = Field(min_length=2, max_length=1000)
    auto_post: bool = True
    lines: list[JournalLineInput] = Field(min_length=2)

    @model_validator(mode="after")
    def validate_balanced(self) -> "JournalEntryCreate":
        if not self.description.strip():
            raise ValueError("Description cannot be blank.")
        total_debit = sum((line.debit_amount for line in self.lines), Decimal("0.00"))
        total_credit = sum((line.credit_amount for line in self.lines), Decimal("0.00"))
        if total_debit <= Decimal("0.00") or total_debit != total_credit:
            raise ValueError(
                f"Journal entry must be balanced and non-zero (debits={total_debit}, credits={total_credit})."
            )
        return self


class JournalReverseRequest(BaseModel):
    """Request to reverse an immutable posted journal entry."""

    reversal_date: date | None = None
    reason: str = Field(min_length=2, max_length=500)


class JournalLineResponse(BaseModel):
    """Serialized journal entry line with account code and name."""

    id: uuid.UUID
    line_number: int
    account_id: uuid.UUID
    account_code: str
    account_name: str
    description: str | None
    debit_amount: Decimal
    credit_amount: Decimal


class JournalEntryResponse(BaseModel):
    """Double-entry journal header and legs."""

    id: uuid.UUID
    entry_number: str
    entry_date: date
    status: str
    source_type: str
    source_id: uuid.UUID | None
    reference_number: str | None
    description: str
    total_debit: Decimal
    total_credit: Decimal
    reversal_of_entry_id: uuid.UUID | None
    reversed_by_entry_id: uuid.UUID | None
    posted_at: datetime | None
    created_at: datetime
    lines: list[JournalLineResponse]


class JournalListResponse(BaseModel):
    """Paginated list of journal entries."""

    items: list[JournalEntryResponse]
    total: int
    page: int
    page_size: int


class BankAccountCreate(BaseModel):
    """Create a bank account linked to a GL account."""

    account_name: str = Field(min_length=2, max_length=120)
    bank_name: str = Field(min_length=2, max_length=120)
    account_type: Literal["CURRENT", "SAVINGS", "OD_CC", "UPI_MERCHANT"] = "CURRENT"
    masked_account_number: str | None = Field(default=None, max_length=32)
    ifsc_code: str | None = Field(default=None, max_length=16)
    branch: str | None = Field(default=None, max_length=120)
    upi_handle: str | None = Field(default=None, max_length=120)
    gl_account_id: uuid.UUID | None = None
    opening_balance: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    opening_balance_date: date | None = None


class BankAccountResponse(BaseModel):
    """Serialized bank account with masked account details."""

    id: uuid.UUID
    account_name: str
    bank_name: str
    account_type: str = "CURRENT"
    masked_account_number: str | None
    ifsc_code: str | None
    branch: str | None
    upi_handle: str | None = None
    gl_account_id: uuid.UUID
    gl_account_code: str | None = None
    gl_account_name: str | None = None
    opening_balance: Decimal
    opening_balance_date: date | None = None
    current_balance: Decimal
    is_active: bool
    created_at: datetime


class BankTransactionCreate(BaseModel):
    """Record a bank deposit, withdrawal, fee, or transfer with GL posting."""

    transaction_date: date
    transaction_type: Literal["DEPOSIT", "WITHDRAWAL", "FEE", "TRANSFER"]
    transfer_direction: Literal["IN", "OUT"] | None = None
    amount: Decimal = Field(gt=Decimal("0"))
    counter_account_id: uuid.UUID
    reference_number: str | None = Field(default=None, max_length=64)
    description: str = Field(min_length=2, max_length=255)


class BankTransactionResponse(BaseModel):
    """Serialized bank transaction."""

    id: uuid.UUID
    bank_account_id: uuid.UUID
    bank_account_name: str
    transaction_date: date
    transaction_type: str
    transfer_direction: str | None = None
    paired_transaction_id: uuid.UUID | None = None
    amount: Decimal
    counter_account_id: uuid.UUID
    counter_account_name: str
    reference_number: str | None
    description: str
    journal_entry_id: uuid.UUID | None
    created_at: datetime


class PettyCashFundCreate(BaseModel):
    """Create a petty cash fund."""

    name: str = Field(min_length=2, max_length=120)
    gl_account_id: uuid.UUID | None = None
    custodian_user_id: uuid.UUID | None = None
    float_limit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))


class PettyCashFundResponse(BaseModel):
    """Serialized petty cash fund."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    gl_account_id: uuid.UUID
    custodian_user_id: uuid.UUID | None
    float_limit: Decimal
    current_balance: Decimal
    is_active: bool
    created_at: datetime


class PettyCashTransactionCreate(BaseModel):
    """Record petty cash replenishment or expense disbursement with GL posting."""

    transaction_date: date
    transaction_type: Literal["REPLENISHMENT", "DISBURSEMENT"]
    amount: Decimal = Field(gt=Decimal("0"))
    counter_account_id: uuid.UUID
    receipt_reference: str | None = Field(default=None, max_length=64)
    description: str = Field(min_length=2, max_length=255)


class PettyCashTransactionResponse(BaseModel):
    """Serialized petty cash transaction."""

    id: uuid.UUID
    fund_id: uuid.UUID
    fund_name: str
    transaction_date: date
    transaction_type: str
    amount: Decimal
    counter_account_id: uuid.UUID
    counter_account_name: str
    receipt_reference: str | None
    description: str
    journal_entry_id: uuid.UUID | None
    created_at: datetime
