"""Pydantic schemas for the Balance Sheet financial statement and exports."""

from datetime import date
from decimal import Decimal
import uuid

from pydantic import BaseModel, Field

from app.schemas.insights import FiscalYearFilterOption


class BalanceSheetAccountLine(BaseModel):
    account_id: uuid.UUID | None = None
    account_code: str
    account_name: str
    account_type: str
    normal_balance: str
    debit_total: Decimal
    credit_total: Decimal
    balance: Decimal
    note: str | None = None


class BalanceSheetGroup(BaseModel):
    key: str
    label: str
    total: Decimal
    accounts: list[BalanceSheetAccountLine] = Field(default_factory=list)


class BalanceSheetSection(BaseModel):
    section_key: str
    title: str
    total: Decimal
    groups: list[BalanceSheetGroup] = Field(default_factory=list)


class BalanceSheetReconciliationItem(BaseModel):
    key: str
    label: str
    gl_balance: Decimal
    subledger_balance: Decimal | None = None
    variance: Decimal
    status: str  # MATCHED | DISCREPANCY | HISTORICAL_INFO
    note: str


class BalanceSheetResponse(BaseModel):
    as_of_date: date
    fiscal_year_id: uuid.UUID | None = None
    fiscal_year_label: str
    fiscal_year_start: date
    fiscal_year_end: date
    selectable_fiscal_years: list[FiscalYearFilterOption] = Field(default_factory=list)

    assets: BalanceSheetSection
    liabilities: BalanceSheetSection
    equity: BalanceSheetSection

    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    total_liabilities_and_equity: Decimal
    balance_difference: Decimal
    is_balanced: bool

    trial_balance_debit: Decimal
    trial_balance_credit: Decimal
    trial_balance_difference: Decimal
    trial_balance_balanced: bool

    current_year_profit_loss: Decimal
    excluded_draft_journal_count: int = 0
    discrepancies: list[str] = Field(default_factory=list)
    reconciliations: list[BalanceSheetReconciliationItem] = Field(default_factory=list)
