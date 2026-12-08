"""Pydantic schemas for the ERP dashboard summary."""

from datetime import date, datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel


class LowStockItemSummary(BaseModel):
    """Product currently at or below its configured minimum stock level."""

    product_id: uuid.UUID
    sku: str
    name: str
    base_uom: str
    quantity_on_hand: Decimal
    min_stock_level: Decimal
    reorder_qty: Decimal
    default_sale_price: Decimal


class InventorySummaryItem(BaseModel):
    """Summary row for the Dashboard Inventory Summary table."""

    product_id: uuid.UUID
    sku: str
    name: str
    category_name: str | None
    base_uom: str
    quantity_on_hand: Decimal
    default_purchase_price: Decimal
    default_sale_price: Decimal
    total_inventory_value: Decimal


class RecentPurchaseSummary(BaseModel):
    """Posted Goods Receipt Note surfaced on Dashboard Recent Purchases."""

    grn_id: uuid.UUID
    grn_number: str
    po_number: str
    supplier_name: str
    receipt_date: date
    total_qty: Decimal
    total_amount: Decimal


class RecentSaleSummary(BaseModel):
    """Posted sales invoice surfaced on Dashboard Recent Sales."""

    invoice_id: uuid.UUID
    invoice_number: str
    customer_name: str
    invoice_date: date
    total_qty: Decimal
    grand_total: Decimal
    payment_status: str
    delivery_status: str


class RecentActivityItem(BaseModel):
    """Recent audit log entry surfaced on the dashboard."""

    id: uuid.UUID
    action: str
    entity_type: str
    entity_id: uuid.UUID
    summary: str
    created_at: datetime


class DashboardSummaryResponse(BaseModel):
    """Live PostgreSQL KPIs and operational watchlist for the dashboard."""

    total_products: int
    active_products: int
    total_categories: int
    low_stock_count: int
    out_of_stock_count: int
    total_inventory_value: Decimal
    today_sales: Decimal | None = None
    today_purchases: Decimal = Decimal("0.00")
    outstanding_customer_balances: Decimal | None = None
    total_sales: Decimal | None = None
    total_purchases: Decimal = Decimal("0.00")
    total_expenses: Decimal | None = None
    sales_module_available: bool = False
    inventory_summary: list[InventorySummaryItem] = []
    low_stock_items: list[LowStockItemSummary]
    recent_purchases: list[RecentPurchaseSummary] = []
    recent_sales: list[RecentSaleSummary] = []
    recent_activity: list[RecentActivityItem]
