"""Pydantic schemas for Business Insights analytics, P&L, trends, and exports."""

from datetime import date
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel


class FiscalYearFilterOption(BaseModel):
    """Selectable financial year filter sourced from governance or standard Apr-Mar boundaries."""

    id: str | None = None
    code: str
    label: str
    start_date: date
    end_date: date
    source: Literal["fiscal_year", "calendar_fy"] = "calendar_fy"


class InsightsFilterMeta(BaseModel):
    """Resolved active window and comparison metadata."""

    from_date: date
    to_date: date
    fiscal_year_id: uuid.UUID | None = None
    fiscal_year_code: str
    fiscal_year_label: str
    period_days: int
    available_fiscal_years: list[FiscalYearFilterOption]


class PnLLineItem(BaseModel):
    """Structured row inside the accrual Profit & Loss statement."""

    section: Literal["REVENUE", "RETURNS", "COGS", "OPERATING_EXPENSE", "TAX_MEMO"]
    account_code: str
    label: str
    amount: Decimal


class ProfitLossSummary(BaseModel):
    """Accrual Profit & Loss calculated from posted transactions and GL journals."""

    gross_sales_revenue: Decimal
    sales_returns: Decimal
    net_revenue: Decimal
    cost_of_goods_sold: Decimal
    gross_profit: Decimal
    gross_margin_pct: Decimal
    operating_expenses: Decimal
    net_profit: Decimal
    net_margin_pct: Decimal
    output_gst_collected: Decimal
    input_gst_itc: Decimal
    excluded_draft_count: int
    excluded_reversed_count: int
    ledger_rows: list[PnLLineItem]


class SalesPeriodBucket(BaseModel):
    """Time-bucketed sales metric for Daily, Weekly, and Monthly rollups."""

    bucket_key: str
    label: str
    period_start: date
    invoice_count: int
    gross_revenue: Decimal
    return_value: Decimal
    net_revenue: Decimal


class ProductSalesMetric(BaseModel):
    """Product-level sales and return contribution in the active period."""

    product_id: uuid.UUID
    sku: str
    name: str
    category_name: str
    uom: str
    qty_sold: Decimal
    taxable_revenue: Decimal
    gst_amount: Decimal
    total_amount: Decimal
    return_qty: Decimal
    return_value: Decimal
    net_revenue: Decimal


class CategorySalesMetric(BaseModel):
    """Category-level sales breakdown."""

    category_name: str
    invoice_line_count: int
    qty_sold: Decimal
    taxable_revenue: Decimal
    gst_amount: Decimal
    total_amount: Decimal
    share_pct: Decimal


class CustomerSalesMetric(BaseModel):
    """Customer-level sales, collections, and open receivable summary."""

    customer_id: uuid.UUID
    customer_name: str
    invoice_count: int
    taxable_revenue: Decimal
    gross_total: Decimal
    amount_received: Decimal
    outstanding_amount: Decimal


class PaymentMethodBreakdown(BaseModel):
    """Payment method distribution across receipts or expense payments."""

    payment_mode: str
    transaction_count: int
    total_amount: Decimal
    share_pct: Decimal


class SalesAnalysisResponse(BaseModel):
    """Complete Sales Analysis tab payload."""

    posted_invoice_count: int
    gross_sales_revenue: Decimal
    total_gst_collected: Decimal
    gross_invoice_total: Decimal
    sales_return_count: int
    sales_return_taxable_value: Decimal
    sales_return_gross_value: Decimal
    net_sales_revenue: Decimal
    total_collections: Decimal
    daily_sales: list[SalesPeriodBucket]
    weekly_sales: list[SalesPeriodBucket]
    monthly_sales: list[SalesPeriodBucket]
    sales_by_product: list[ProductSalesMetric]
    top_selling_products: list[ProductSalesMetric]
    sales_by_category: list[CategorySalesMetric]
    sales_by_customer: list[CustomerSalesMetric]
    payment_method_breakdown: list[PaymentMethodBreakdown]


class ExpenseCategoryMetric(BaseModel):
    """Category-wise operating expense accrual and settlement metrics."""

    category_id: uuid.UUID
    category_name: str
    account_code: str
    expense_count: int
    taxable_amount: Decimal
    gst_amount: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_amount: Decimal
    share_pct: Decimal


class MonthlyExpenseMetric(BaseModel):
    """Monthly expense totals and payment status breakdown."""

    month_key: str
    label: str
    expense_count: int
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_amount: Decimal


class ExpenseAnalysisResponse(BaseModel):
    """Complete Expense Analysis tab payload."""

    posted_expense_count: int
    gl_operating_expenses: Decimal
    total_expenses: Decimal
    paid_amount: Decimal
    outstanding_amount: Decimal
    itc_eligible_gst: Decimal
    non_itc_gst: Decimal
    excluded_draft_reversed_count: int
    category_wise_expenses: list[ExpenseCategoryMetric]
    top_expense_categories: list[ExpenseCategoryMetric]
    monthly_expense_trends: list[MonthlyExpenseMetric]
    payment_method_breakdown: list[PaymentMethodBreakdown]


class ProductValuationMetric(BaseModel):
    """Current product inventory valuation computed strictly using WAC."""

    product_id: uuid.UUID
    sku: str
    name: str
    category_name: str
    base_uom: str
    quantity_on_hand: Decimal
    quarantined_quantity: Decimal
    damaged_quantity: Decimal
    weighted_avg_cost: Decimal
    stock_value: Decimal
    min_stock_level: Decimal
    is_low_stock: bool


class CategoryValuationMetric(BaseModel):
    """Category-wise WAC inventory valuation summary."""

    category_name: str
    product_count: int
    total_qty: Decimal
    total_value: Decimal
    share_pct: Decimal


class BatchExpiryMetric(BaseModel):
    """Expired and near-expiry inventory batch alert record."""

    batch_id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    product_name: str
    batch_number: str
    base_uom: str
    expiry_date: date
    days_to_expiry: int
    expiry_status: Literal["EXPIRED", "NEAR_EXPIRY"]
    quantity_on_hand: Decimal
    quarantined_quantity: Decimal
    damaged_quantity: Decimal
    weighted_avg_cost: Decimal
    stock_value: Decimal


class InventoryValuationResponse(BaseModel):
    """Complete Inventory Valuation tab payload strictly priced at WAC."""

    valuation_method: Literal["WEIGHTED_AVERAGE_COST"] = "WEIGHTED_AVERAGE_COST"
    total_active_goods: int
    total_stock_qty: Decimal
    total_stock_value: Decimal
    total_quarantined_qty: Decimal
    total_damaged_qty: Decimal
    low_stock_count: int
    near_expiry_batch_count: int
    expired_batch_count: int
    product_valuation: list[ProductValuationMetric]
    category_valuation: list[CategoryValuationMetric]
    low_stock_products: list[ProductValuationMetric]
    expiry_batches: list[BatchExpiryMetric]


class MonthlyTrendMetric(BaseModel):
    """Unified monthly P&L trend point for MoM comparisons."""

    month_key: str
    label: str
    gross_sales: Decimal
    sales_returns: Decimal
    net_revenue: Decimal
    cogs: Decimal
    gross_profit: Decimal
    operating_expenses: Decimal
    net_profit: Decimal


class PeriodSummarySnapshot(BaseModel):
    """Compact financial snapshot for Current vs Previous period comparison."""

    label: str
    from_date: date
    to_date: date
    gross_sales_revenue: Decimal
    sales_returns: Decimal
    net_revenue: Decimal
    cost_of_goods_sold: Decimal
    gross_profit: Decimal
    operating_expenses: Decimal
    net_profit: Decimal


class PeriodComparisonMetric(BaseModel):
    """Current period vs immediately preceding comparable period (or prior FY)."""

    current: PeriodSummarySnapshot
    previous: PeriodSummarySnapshot
    revenue_change_pct: Decimal | None = None
    expense_change_pct: Decimal | None = None
    gross_profit_change_pct: Decimal | None = None
    net_profit_change_pct: Decimal | None = None


class TrendsComparisonResponse(BaseModel):
    """Complete Trends & Comparison tab payload."""

    monthly_series: list[MonthlyTrendMetric]
    period_comparison: PeriodComparisonMetric


class BusinessInsightsOverviewResponse(BaseModel):
    """Unified Business Insights payload powering all 5 UI tabs cleanly."""

    filters: InsightsFilterMeta
    profit_and_loss: ProfitLossSummary
    sales_analysis: SalesAnalysisResponse
    expense_analysis: ExpenseAnalysisResponse
    inventory_valuation: InventoryValuationResponse
    trends_comparison: TrendsComparisonResponse
