"""Pydantic schemas for Fiscal Year & Accounting Period Management."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

FiscalYearStatus = Literal["UPCOMING", "ACTIVE", "OPEN", "CLOSED"]
AccountingPeriodStatus = Literal["OPEN", "CLOSED"]


class FiscalYearCreate(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=32)
    indian_start_year: int | None = Field(default=None, ge=2000, le=2100)
    start_date: date | None = None
    end_date: date | None = None
    status: Literal["UPCOMING", "ACTIVE"] | None = None
    generate_monthly_periods: bool = True

    @model_validator(mode="after")
    def validate_dates(self) -> "FiscalYearCreate":
        if self.start_date is not None and self.end_date is not None:
            if self.end_date <= self.start_date:
                raise ValueError("Financial year end date must be after start date.")
        elif self.start_date is not None and self.end_date is None:
            raise ValueError("End date is required when a custom start date is provided.")
        elif self.end_date is not None and self.start_date is None:
            raise ValueError("Start date is required when a custom end date is provided.")
        elif self.indian_start_year is None:
            raise ValueError("Provide either indian_start_year or both start_date and end_date.")
        return self


class AccountingPeriodResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fiscal_year_id: uuid.UUID
    period_number: int | None
    name: str
    start_date: date
    end_date: date
    status: str
    closed_at: datetime | None
    closed_by_user_id: uuid.UUID | None
    closed_by_name: str | None = None
    closing_notes: str | None = None
    closing_warnings: list[dict] | None = None
    reopened_at: datetime | None = None
    reopened_by_user_id: uuid.UUID | None = None
    reopened_by_name: str | None = None
    reopening_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class PeriodValidationItem(BaseModel):
    code: str
    category: str
    severity: Literal["CRITICAL", "WARNING", "INFO"]
    passed: bool
    is_blocking: bool
    title: str
    detail: str
    count: int = 0
    amount: Decimal | None = None


class PeriodCloseValidationResponse(BaseModel):
    period: AccountingPeriodResponse
    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    can_close: bool
    blocking_count: int
    warning_count: int
    checks: list[PeriodValidationItem]


class PeriodCloseRequest(BaseModel):
    confirm: bool = True
    notes: str | None = Field(default=None, max_length=500)


class PeriodReopenRequest(BaseModel):
    confirm: bool = True
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def validate_reason(self) -> "PeriodReopenRequest":
        if not self.reason.strip() or len(self.reason.strip()) < 5:
            raise ValueError("A detailed reopening reason (minimum 5 characters) is required.")
        return self


class FiscalAccountCloseLine(BaseModel):
    account_id: uuid.UUID
    account_code: str
    account_name: str
    account_type: str
    normal_balance: str
    debit_total: Decimal
    credit_total: Decimal
    closing_balance: Decimal


class FiscalYearClosePreviewResponse(BaseModel):
    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    start_date: date
    end_date: date
    status: str
    can_close: bool
    already_closed: bool
    blockers: list[str]
    warnings: list[str]
    open_periods_count: int
    total_periods_count: int
    trial_balance_debit: Decimal
    trial_balance_credit: Decimal
    trial_balance_balanced: bool
    total_revenue: Decimal
    total_expenses: Decimal
    net_profit_loss: Decimal
    recommended_equity_account_id: uuid.UUID | None = None
    recommended_equity_account_label: str | None = None
    equity_accounts: list[dict]
    income_expense_accounts: list[FiscalAccountCloseLine]
    balance_sheet_preview: list[FiscalAccountCloseLine]
    assets_total: Decimal
    liabilities_total: Decimal
    equity_total_after_close: Decimal
    ar_subledger_total: Decimal
    ap_subledger_total: Decimal
    inventory_qty_total: Decimal
    inventory_valuation_total: Decimal
    next_fiscal_year_id: uuid.UUID | None = None
    next_fiscal_year_name: str | None = None


class FiscalYearCloseRequest(BaseModel):
    confirm: bool = True
    equity_account_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=500)
    activate_next_fiscal_year_id: uuid.UUID | None = None


class FiscalYearResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str | None
    name: str
    start_date: date
    end_date: date
    status: str
    closed_at: datetime | None
    closed_by_user_id: uuid.UUID | None
    closed_by_name: str | None = None
    closing_journal_entry_id: uuid.UUID | None = None
    closing_journal_number: str | None = None
    closing_equity_account_id: uuid.UUID | None = None
    closing_equity_account_name: str | None = None
    closing_net_profit_loss: Decimal | None = None
    closing_notes: str | None = None
    closing_snapshot: dict | None = None
    opening_snapshot: dict | None = None
    reopened_at: datetime | None = None
    reopened_by_user_id: uuid.UUID | None = None
    reopened_by_name: str | None = None
    reopening_reason: str | None = None
    open_periods_count: int = 0
    closed_periods_count: int = 0
    total_periods_count: int = 0
    periods: list[AccountingPeriodResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FiscalAuditLogResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    actor_name: str | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    before_data: dict | None = None
    after_data: dict | None = None
    created_at: datetime
