"""Dashboard aggregation service backed by live PostgreSQL queries."""

from datetime import date
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.billing import SalesInvoice
from app.models.expense import Expense
from app.models.governance import AuditLog
from app.models.inventory import InventoryBalance, Product, ProductCategory
from app.models.purchasing import GoodsReceiptNote
from app.schemas.dashboard import (
    DashboardSummaryResponse,
    InventorySummaryItem,
    LowStockItemSummary,
    RecentActivityItem,
    RecentPurchaseSummary,
    RecentSaleSummary,
)

_ZERO_VALUE = Decimal("0.00")


def _format_activity_summary(log: AuditLog) -> str:
    data = log.after_data or log.before_data or {}
    label = (
        data.get("invoice_number")
        or data.get("return_number")
        or data.get("refund_number")
        or data.get("expense_number")
        or data.get("payment_number")
        or data.get("delivery_number")
        or data.get("receipt_number")
        or data.get("grn_number")
        or data.get("po_number")
        or data.get("entry_number")
        or data.get("sku")
        or data.get("name")
        or data.get("username")
        or ""
    )
    if label:
        return f"{log.action.replace('_', ' ').title()} ({label})"
    return f"{log.action.replace('_', ' ').title()} on {log.entity_type}"


def get_dashboard_summary(db: Session) -> DashboardSummaryResponse:
    """Aggregate live inventory, low-stock, posted purchase receipts, and activity KPIs."""
    total_products = db.scalar(select(func.count(Product.id))) or 0
    active_products = (
        db.scalar(select(func.count(Product.id)).where(Product.is_active.is_(True))) or 0
    )
    total_categories = (
        db.scalar(
            select(func.count(ProductCategory.id)).where(ProductCategory.is_active.is_(True))
        )
        or 0
    )

    qty_col = func.coalesce(InventoryBalance.quantity_on_hand, Decimal("0.000"))
    val_col = func.coalesce(InventoryBalance.total_inventory_value, _ZERO_VALUE)

    stats_stmt = (
        select(
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Product.item_type == "goods")
                            & (Product.is_active.is_(True))
                            & (qty_col <= Product.min_stock_level),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Product.item_type == "goods")
                            & (Product.is_active.is_(True))
                            & (qty_col <= 0),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(func.sum(val_col), _ZERO_VALUE),
        )
        .select_from(Product)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
    )
    low_stock_count, out_of_stock_count, total_inventory_value = db.execute(stats_stmt).one()

    low_stock_rows = db.execute(
        select(Product, qty_col.label("qty"))
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .where(
            Product.item_type == "goods",
            Product.is_active.is_(True),
            qty_col <= Product.min_stock_level,
        )
        .order_by((qty_col - Product.min_stock_level).asc(), Product.name.asc())
        .limit(8)
    ).all()

    low_stock_items = [
        LowStockItemSummary(
            product_id=product.id,
            sku=product.sku,
            name=product.name,
            base_uom=product.base_uom,
            quantity_on_hand=qty,
            min_stock_level=product.min_stock_level,
            reorder_qty=product.reorder_qty,
            default_sale_price=product.default_sale_price,
        )
        for product, qty in low_stock_rows
    ]

    recent_logs = db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc()).limit(8)
    ).all()
    recent_activity = [
        RecentActivityItem(
            id=log.id,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            summary=_format_activity_summary(log),
            created_at=log.created_at,
        )
        for log in recent_logs
    ]

    summary_products = db.scalars(
        select(Product)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .where(Product.is_active.is_(True))
        .order_by(val_col.desc(), Product.updated_at.desc(), Product.name.asc())
        .limit(8)
    ).all()

    inventory_summary = [
        InventorySummaryItem(
            product_id=product.id,
            sku=product.sku,
            name=product.name,
            category_name=product.category.name if product.category else None,
            base_uom=product.base_uom,
            quantity_on_hand=(
                product.inventory_balance.quantity_on_hand
                if product.inventory_balance
                else Decimal("0.000")
            ),
            default_purchase_price=product.default_purchase_price,
            default_sale_price=product.default_sale_price,
            total_inventory_value=(
                product.inventory_balance.total_inventory_value
                if product.inventory_balance
                else _ZERO_VALUE
            ),
        )
        for product in summary_products
    ]

    today = date.today()
    today_purchases = (
        db.scalar(
            select(func.coalesce(func.sum(GoodsReceiptNote.total_received_value), _ZERO_VALUE)).where(
                GoodsReceiptNote.status == "POSTED",
                GoodsReceiptNote.receipt_date == today,
            )
        )
        or _ZERO_VALUE
    )
    total_purchases = (
        db.scalar(
            select(func.coalesce(func.sum(GoodsReceiptNote.total_received_value), _ZERO_VALUE)).where(
                GoodsReceiptNote.status == "POSTED"
            )
        )
        or _ZERO_VALUE
    )

    recent_grns = db.scalars(
        select(GoodsReceiptNote)
        .where(GoodsReceiptNote.status == "POSTED")
        .order_by(GoodsReceiptNote.receipt_date.desc(), GoodsReceiptNote.posted_at.desc())
        .limit(8)
    ).all()
    recent_purchases = [
        RecentPurchaseSummary(
            grn_id=grn.id,
            grn_number=grn.grn_number,
            po_number=grn.purchase_order.po_number if grn.purchase_order else "",
            supplier_name=grn.supplier.name if grn.supplier else "",
            receipt_date=grn.receipt_date,
            total_qty=sum((item.received_base_qty for item in grn.items), Decimal("0.000")),
            total_amount=grn.total_received_value,
        )
        for grn in recent_grns
    ]

    today_sales = (
        db.scalar(
            select(func.coalesce(func.sum(SalesInvoice.grand_total), _ZERO_VALUE)).where(
                SalesInvoice.financial_status == "POSTED",
                SalesInvoice.invoice_date == today,
            )
        )
        or _ZERO_VALUE
    )
    total_sales = (
        db.scalar(
            select(func.coalesce(func.sum(SalesInvoice.grand_total), _ZERO_VALUE)).where(
                SalesInvoice.financial_status == "POSTED"
            )
        )
        or _ZERO_VALUE
    )
    outstanding_customer_balances = (
        db.scalar(
            select(func.coalesce(func.sum(SalesInvoice.outstanding_amount), _ZERO_VALUE)).where(
                SalesInvoice.financial_status == "POSTED"
            )
        )
        or _ZERO_VALUE
    )
    recent_invoice_rows = db.scalars(
        select(SalesInvoice)
        .where(SalesInvoice.financial_status == "POSTED")
        .order_by(SalesInvoice.invoice_date.desc(), SalesInvoice.posted_at.desc())
        .limit(8)
    ).all()
    recent_sales = [
        RecentSaleSummary(
            invoice_id=inv.id,
            invoice_number=inv.invoice_number,
            customer_name=inv.customer_name_snapshot,
            invoice_date=inv.invoice_date,
            total_qty=sum((item.quantity for item in inv.items), Decimal("0.000")),
            grand_total=inv.grand_total,
            payment_status=inv.payment_status,
            delivery_status=inv.delivery_status,
        )
        for inv in recent_invoice_rows
    ]

    total_expenses = (
        db.scalar(
            select(func.coalesce(func.sum(Expense.total_amount), _ZERO_VALUE)).where(
                Expense.status == "POSTED"
            )
        )
        or _ZERO_VALUE
    )

    return DashboardSummaryResponse(
        total_products=int(total_products),
        active_products=int(active_products),
        total_categories=int(total_categories),
        low_stock_count=int(low_stock_count or 0),
        out_of_stock_count=int(out_of_stock_count or 0),
        total_inventory_value=Decimal(total_inventory_value).quantize(_ZERO_VALUE),
        today_sales=Decimal(today_sales).quantize(_ZERO_VALUE),
        today_purchases=Decimal(today_purchases).quantize(_ZERO_VALUE),
        outstanding_customer_balances=Decimal(outstanding_customer_balances).quantize(_ZERO_VALUE),
        total_sales=Decimal(total_sales).quantize(_ZERO_VALUE),
        total_purchases=Decimal(total_purchases).quantize(_ZERO_VALUE),
        total_expenses=Decimal(total_expenses).quantize(_ZERO_VALUE),
        sales_module_available=True,
        inventory_summary=inventory_summary,
        low_stock_items=low_stock_items,
        recent_purchases=recent_purchases,
        recent_sales=recent_sales,
        recent_activity=recent_activity,
    )
