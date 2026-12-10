"""PostgreSQL integration tests for Business Insights analytics, P&L, WAC valuation, and exports."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
import io
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
from app.models.accounting import Account
from app.models.auth import User, UserRole
from app.models.governance import FiscalYear
from app.models.inventory import ProductBatch


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def _create_user(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> tuple[User, dict[str, str]]:
    suffix = uuid.uuid4().hex[:8]
    username = f"bi_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"BI {role_name.title()}",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserRole(user_id=user.id, role_id=roles[role_name].id, assigned_by_user_id=user.id)
    )
    db_session.commit()

    resp = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert resp.status_code == 200
    return user, {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _receive_inventory(
    api_client: TestClient,
    headers: dict[str, str],
    *,
    supplier_id: str,
    product_id: str,
    qty: str,
    uom: str,
    unit_price: str,
    receipt_date: date,
    batch_number: str | None = None,
    expiry_date: str | None = None,
) -> dict:
    po = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=headers,
        json={
            "supplier_id": supplier_id,
            "order_date": receipt_date.isoformat(),
            "items": [
                {
                    "product_id": product_id,
                    "entered_uom": uom,
                    "ordered_qty": qty,
                    "unit_price": unit_price,
                }
            ],
        },
    )
    assert po.status_code == 201, po.text
    po_data = po.json()
    assert (
        api_client.post(
            f"/api/purchasing/purchase-orders/{po_data['id']}/approve",
            headers=headers,
        ).status_code
        == 200
    )
    grn = api_client.post(
        "/api/purchasing/grns",
        headers=headers,
        json={
            "purchase_order_id": po_data["id"],
            "receipt_date": receipt_date.isoformat(),
            "items": [
                {
                    "po_item_id": po_data["items"][0]["id"],
                    "entered_uom": uom,
                    "received_qty": qty,
                    "batch_number": batch_number,
                    "expiry_date": expiry_date,
                }
            ],
        },
    )
    assert grn.status_code == 201, grn.text
    return grn.json()


def test_business_insights_auth_empty_state_and_validation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify RBAC (401/403), invalid date range rejection (422), and empty window handling."""
    assert api_client.get("/api/insights/overview").status_code == 401
    assert api_client.get("/api/insights/export/xlsx").status_code == 401
    assert api_client.get("/api/insights/export/pdf").status_code == 401

    _, staff_headers = _create_user(db_session, api_client, "staff")
    _, acct_headers = _create_user(db_session, api_client, "accountant")

    assert api_client.get("/api/insights/overview", headers=staff_headers).status_code == 403
    assert api_client.get("/api/insights/export/xlsx", headers=staff_headers).status_code == 403

    bad_range = api_client.get(
        "/api/insights/overview",
        headers=acct_headers,
        params={"from_date": "2026-12-20", "to_date": "2026-12-01"},
    )
    assert bad_range.status_code == 422

    empty_res = api_client.get(
        "/api/insights/overview",
        headers=acct_headers,
        params={"from_date": "2031-04-01", "to_date": "2031-04-30"},
    )
    assert empty_res.status_code == 200, empty_res.text
    data = empty_res.json()
    assert data["profit_and_loss"]["gross_sales_revenue"] == "0.00"
    assert data["profit_and_loss"]["net_revenue"] == "0.00"
    assert data["profit_and_loss"]["net_profit"] == "0.00"
    assert data["profit_and_loss"]["net_margin_pct"] == "0.00"
    assert data["sales_analysis"]["posted_invoice_count"] == 0
    assert data["sales_analysis"]["top_selling_products"] == []
    assert data["expense_analysis"]["total_expenses"] == "0.00"
    assert data["trends_comparison"]["monthly_series"] == [
        {
            "month_key": "2031-04",
            "label": "Apr 2031",
            "gross_sales": "0.00",
            "sales_returns": "0.00",
            "net_revenue": "0.00",
            "cogs": "0.00",
            "gross_profit": "0.00",
            "operating_expenses": "0.00",
            "net_profit": "0.00",
        }
    ]


def test_business_insights_pnl_sales_expenses_wac_exclusions_trends_and_exports(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full accrual P&L (no delivery double-counting), returns, reversal/draft exclusion, WAC, FY comparison, and exports."""
    _, owner_headers = _create_user(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    # Configure isolated open FYs so transaction dates in FY 2024-25 & FY 2025-26 are isolated and FY-filterable
    fy_prev = FiscalYear(
        name=f"FY-24-25-{suffix}",
        start_date=date(2024, 4, 1),
        end_date=date(2025, 3, 31),
        status="OPEN",
    )
    fy_cur = FiscalYear(
        name=f"FY-25-26-{suffix}",
        start_date=date(2025, 4, 1),
        end_date=date(2026, 3, 31),
        status="OPEN",
    )
    fy_active = FiscalYear(
        name=f"FY-26-27-{suffix}",
        start_date=date(2026, 4, 1),
        end_date=date(2027, 3, 31),
        status="OPEN",
    )
    db_session.add_all([fy_prev, fy_cur, fy_active])
    db_session.commit()

    # Categories, Supplier, Bank, Products
    cat_fert = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"BI Fertilizers {suffix}"},
    ).json()
    cat_seed = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"BI Seeds {suffix}"},
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"BI Supplier {suffix}"},
    ).json()
    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={"account_name": f"BI Bank {suffix}", "bank_name": "SBI", "opening_balance": "10000.00"},
    ).json()

    prod_urea = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"BI-UREA-{suffix}",
            "name": f"BI Urea {suffix}",
            "category_id": cat_fert["id"],
            "base_uom": "bag",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "12.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "200.0000",
            "default_sale_price": "300.0000",
            "min_stock_level": "15.000",
        },
    ).json()
    prod_seed = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"BI-SEED-{suffix}",
            "name": f"BI Cotton Seed {suffix}",
            "category_id": cat_seed["id"],
            "base_uom": "pkt",
            "gst_rate": "0.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "400.0000",
            "default_sale_price": "500.0000",
            "min_stock_level": "2.000",
        },
    ).json()

    # Receive inventory: 2024-06-01 (batch near expiry) and 2025-05-01 (good batch + expired batch)
    near_exp = (date.today() + timedelta(days=10)).isoformat()
    grn1 = _receive_inventory(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod_urea["id"],
        qty="10",
        uom="bag",
        unit_price="200.00",
        receipt_date=date(2024, 6, 1),
        batch_number=f"B-NEAR-{suffix}",
        expiry_date=near_exp,
    )
    expired_batch_grn = _receive_inventory(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod_urea["id"],
        qty="2",
        uom="bag",
        unit_price="200.00",
        receipt_date=date(2025, 5, 1),
        batch_number=f"B-EXP-{suffix}",
        expiry_date=(date.today() + timedelta(days=180)).isoformat(),
    )

    _receive_inventory(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod_seed["id"],
        qty="5",
        uom="pkt",
        unit_price="400.00",
        receipt_date=date(2025, 5, 1),
    )

    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"BI Farmer {suffix}", "phone": "9811122233"},
    ).json()

    # --- Previous FY (2024-25): Invoice 300.00 + Delivery (COGS 200.00) + Expense 50.00 ---
    inv_prev = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2024-07-10",
            "due_date": "2024-07-20",
            "post_immediately": True,
            "items": [{"product_id": prod_urea["id"], "entered_uom": "bag", "quantity": "1", "gst_rate": "0.00"}],
        },
    ).json()
    assert (
        api_client.post(
            "/api/billing/deliveries",
            headers=owner_headers,
            json={
                "invoice_id": inv_prev["id"],
                "delivery_date": "2024-07-10",
                "items": [{"invoice_item_id": inv_prev["items"][0]["id"], "delivered_qty": "1"}],
            },
        ).status_code
        == 201
    )
    exp_cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()
    rent_cat = next(c for c in exp_cats if c["name"] == "Rent")
    trans_cat = next(c for c in exp_cats if c["name"] == "Transportation")

    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2024-07-15",
                "category_id": rent_cat["id"],
                "paid_to": "Godown Owner",
                "description": "Prior FY rent",
                "post_immediately": True,
                "items": [{"description": "Rent", "quantity": "1", "unit_price": "50.00"}],
            },
        ).status_code
        == 201
    )

    # --- Current Test FY (2025-26): verify no revenue double-count before/after delivery ---
    inv_may = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2025-05-10",
            "due_date": "2025-05-20",
            "post_immediately": True,
            "items": [{"product_id": prod_urea["id"], "entered_uom": "bag", "quantity": "4"}],
        },
    ).json()
    # Taxable = 1200.00, GST 12% = 144.00, Grand Total = 1344.00
    pre_del_pnl = api_client.get(
        "/api/insights/profit-loss",
        headers=owner_headers,
        params={"fiscal_year_id": str(fy_cur.id)},
    ).json()
    assert pre_del_pnl["gross_sales_revenue"] == "1200.00"
    assert pre_del_pnl["cost_of_goods_sold"] == "0.00"

    assert (
        api_client.post(
            "/api/billing/deliveries",
            headers=owner_headers,
            json={
                "invoice_id": inv_may["id"],
                "delivery_date": "2025-05-10",
                "items": [{"invoice_item_id": inv_may["items"][0]["id"], "delivered_qty": "4"}],
            },
        ).status_code
        == 201
    )
    post_del_pnl = api_client.get(
        "/api/insights/profit-loss",
        headers=owner_headers,
        params={"fiscal_year_id": str(fy_cur.id)},
    ).json()
    # Revenue MUST still be 1200.00 (no delivery double-counting!), while COGS rises to 800.00!
    assert post_del_pnl["gross_sales_revenue"] == "1200.00"
    assert post_del_pnl["cost_of_goods_sold"] == "800.00"

    upi_rec = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2025-05-11",
            "payment_mode": "UPI",
            "reference_number": f"UPI-BI-{suffix}",
            "total_amount": "1344.00",
            "allocations": [{"invoice_id": inv_may["id"], "allocated_amount": "1344.00"}],
        },
    )
    assert upi_rec.status_code == 201
    assert (
        api_client.post(
            f"/api/billing/receipts/{upi_rec.json()['id']}/confirm",
            headers=owner_headers,
        ).status_code
        == 200
    )

    # June 2025 sale of Seeds: 2 * 500 = 1000.00 (COGS = 800.00), Cash receipt 1000.00
    inv_jun = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2025-06-15",
            "due_date": "2025-06-25",
            "post_immediately": True,
            "items": [{"product_id": prod_seed["id"], "entered_uom": "pkt", "quantity": "2"}],
        },
    ).json()
    assert (
        api_client.post(
            "/api/billing/deliveries",
            headers=owner_headers,
            json={
                "invoice_id": inv_jun["id"],
                "delivery_date": "2025-06-15",
                "items": [{"invoice_item_id": inv_jun["items"][0]["id"], "delivered_qty": "2"}],
            },
        ).status_code
        == 201
    )
    assert (
        api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": "2025-06-16",
                "payment_mode": "CASH",
                "total_amount": "1000.00",
                "allocations": [{"invoice_id": inv_jun["id"], "allocated_amount": "1000.00"}],
            },
        ).status_code
        == 201
    )

    # Sales Return on 2025-06-20: 1 bag RESTOCK from near-expiry batch delivered on inv_may
    # Return taxable = 300.00, Output GST reversal = 36.00, COGS reversed = 200.00
    near_batch_id = grn1["items"][0]["batch_id"]
    sr_resp = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv_may["id"],
            "return_date": "2025-06-20",
            "post_immediately": True,
            "reason": "1 bag returned unopened",
            "items": [
                {
                    "invoice_item_id": inv_may["items"][0]["id"],
                    "return_qty": "1",
                    "batch_id": near_batch_id,
                    "disposition": "RESTOCK",
                }
            ],
        },
    )
    assert sr_resp.status_code == 201, sr_resp.text

    # Simulate B-EXP expiring by report evaluation date (kept untouched during earlier FEFO deliveries)
    exp_batch_id = uuid.UUID(expired_batch_grn["items"][0]["batch_id"])
    db_session.scalar(select(ProductBatch).where(ProductBatch.id == exp_batch_id)).expiry_date = (
        date.today() - timedelta(days=3)
    )
    db_session.commit()

    # Operating Expenses in FY 2025-26:
    # 1) May: Rent 500.00 (no GST), paid in full via CASH
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2025-05-18",
                "category_id": rent_cat["id"],
                "paid_to": "Shop Landlord",
                "description": "May shop rent",
                "post_immediately": True,
                "initial_payment": {"payment_date": "2025-05-18", "payment_mode": "CASH", "amount": "500.00"},
                "items": [{"description": "Rent", "quantity": "1", "unit_price": "500.00"}],
            },
        ).status_code
        == 201
    )
    # 2) June: Transport 400.00 taxable + 72.00 ITC GST = 472.00 total, 200.00 paid via BANK, 272.00 open!
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2025-06-22",
                "category_id": trans_cat["id"],
                "paid_to": "Ghataprabha Carriers",
                "description": "Fertilizer freight",
                "is_itc_eligible": True,
                "post_immediately": True,
                "initial_payment": {
                    "payment_date": "2025-06-22",
                    "payment_mode": "BANK",
                    "bank_account_id": bank["id"],
                    "amount": "200.00",
                    "reference_number": f"NEFT-EXP-{suffix}",
                },
                "items": [
                    {
                        "description": "Freight",
                        "quantity": "1",
                        "unit_price": "400.00",
                        "gst_rate": "18.00",
                        "is_itc_eligible": True,
                    }
                ],
            },
        ).status_code
        == 201
    )

    # --- Draft & Reversed transactions MUST be excluded from Business Insights! ---
    # 1) Draft Invoice
    api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2025-06-25",
            "post_immediately": False,
            "items": [{"product_id": prod_seed["id"], "entered_uom": "pkt", "quantity": "3"}],
        },
    )
    # 2) Posted then Reversed Invoice
    inv_rev = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2025-06-25",
            "post_immediately": True,
            "items": [{"product_id": prod_seed["id"], "entered_uom": "pkt", "quantity": "2"}],
        },
    ).json()
    assert (
        api_client.post(
            f"/api/billing/invoices/{inv_rev['id']}/reverse",
            headers=owner_headers,
            json={"reason": "Test exclusion", "reversal_date": "2025-06-25"},
        ).status_code
        == 200
    )
    # 3) Draft Expense & Posted+Reversed Expense
    api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": "2025-06-25",
            "category_id": rent_cat["id"],
            "paid_to": "Draft Excluded Vendor",
            "description": "Unposted expense",
            "post_immediately": False,
            "items": [{"description": "Draft item", "quantity": "1", "unit_price": "7777.00"}],
        },
    )
    exp_rev = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": "2025-06-26",
            "category_id": trans_cat["id"],
            "paid_to": "Reversed Expense Vendor",
            "description": "Mistake posted",
            "post_immediately": True,
            "items": [{"description": "Reversible cost", "quantity": "1", "unit_price": "600.00"}],
        },
    ).json()
    assert (
        api_client.post(
            f"/api/expenses/{exp_rev['id']}/reverse",
            headers=owner_headers,
            json={"reason": "Wrong bill", "reversal_date": "2025-06-26"},
        ).status_code
        == 200
    )
    # 4) Draft manual journal
    sales_rev_acc = db_session.scalar(select(Account).where(Account.code == "4100"))
    cash_acc = db_session.scalar(select(Account).where(Account.code == "1010"))
    api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": "2025-06-27",
            "description": "Draft manual journal excluded",
            "auto_post": False,
            "lines": [
                {"account_id": str(cash_acc.id), "debit_amount": "900.00"},
                {"account_id": str(sales_rev_acc.id), "credit_amount": "900.00"},
            ],
        },
    )

    # === Verify Unified FY 2025-26 Business Insights Overview ===
    ov_resp = api_client.get(
        "/api/insights/overview",
        headers=owner_headers,
        params={"fiscal_year_id": str(fy_cur.id), "expiry_days": 30},
    )
    assert ov_resp.status_code == 200, ov_resp.text
    ov = ov_resp.json()

    # 1. Profit & Loss checks
    pnl = ov["profit_and_loss"]
    assert pnl["gross_sales_revenue"] == "2200.00"
    assert pnl["sales_returns"] == "300.00"
    assert pnl["net_revenue"] == "1900.00"
    assert pnl["cost_of_goods_sold"] == "1400.00"
    assert pnl["gross_profit"] == "500.00"
    assert pnl["operating_expenses"] == "900.00"  # 500 Rent + 400 taxable Transport; ITC 72 excluded from expense
    assert pnl["net_profit"] == "-400.00"
    assert pnl["output_gst_collected"] == "108.00"  # 144 - 36
    assert pnl["input_gst_itc"] == "72.00"
    assert pnl["excluded_draft_count"] >= 3
    assert pnl["excluded_reversed_count"] >= 2

    # 2. Sales Analysis checks
    sa = ov["sales_analysis"]
    assert sa["posted_invoice_count"] == 2
    assert sa["gross_sales_revenue"] == "2200.00"
    assert sa["sales_return_count"] == 1
    assert sa["sales_return_taxable_value"] == "300.00"
    assert sa["sales_return_gross_value"] == "336.00"
    assert sa["net_sales_revenue"] == "1900.00"
    assert sa["total_collections"] == "2344.00"
    assert len(sa["daily_sales"]) >= 2
    assert len(sa["weekly_sales"]) >= 2
    assert len(sa["monthly_sales"]) == 2
    assert len(sa["top_selling_products"]) == 2
    assert len(sa["sales_by_category"]) == 2
    assert sa["sales_by_customer"][0]["taxable_revenue"] == "2200.00"
    pm_sales = {m["payment_mode"]: m["total_amount"] for m in sa["payment_method_breakdown"]}
    assert pm_sales == {"UPI": "1344.00", "CASH": "1000.00"}

    # 3. Expense Analysis checks
    ea = ov["expense_analysis"]
    assert ea["posted_expense_count"] == 2
    assert ea["total_expenses"] == "972.00"  # 500 + 472 (gross bills incl. 72 ITC)
    assert ea["gl_operating_expenses"] == "900.00"
    assert ea["paid_amount"] == "700.00"
    assert ea["outstanding_amount"] == "272.00"
    assert ea["itc_eligible_gst"] == "72.00"
    assert len(ea["monthly_expense_trends"]) == 2
    assert len(ea["category_wise_expenses"]) == 2
    pm_exp = {m["payment_mode"]: m["total_amount"] for m in ea["payment_method_breakdown"]}
    assert pm_exp == {"CASH": "500.00", "BANK": "200.00"}

    # 4. Date Filter check (May 2025 only)
    may_pnl = api_client.get(
        "/api/insights/profit-loss",
        headers=owner_headers,
        params={"from_date": "2025-05-01", "to_date": "2025-05-31"},
    ).json()
    assert may_pnl["gross_sales_revenue"] == "1200.00"
    assert may_pnl["sales_returns"] == "0.00"
    assert may_pnl["cost_of_goods_sold"] == "800.00"
    assert may_pnl["operating_expenses"] == "500.00"

    # 5. Trends & Period Comparison check (FY 2025-26 vs Previous FY 2024-25)
    comp = ov["trends_comparison"]["period_comparison"]
    assert comp["current"]["net_revenue"] == "1900.00"
    assert comp["previous"]["net_revenue"] == "300.00"
    assert comp["previous"]["cost_of_goods_sold"] == "200.00"
    assert comp["previous"]["operating_expenses"] == "50.00"
    assert comp["previous"]["net_profit"] == "50.00"

    # 6. Inventory Valuation strictly WAC (NEVER selling price!) + Low-stock + Expiry batches
    iv_before = api_client.get(
        "/api/insights/inventory-valuation",
        headers=owner_headers,
        params={"expiry_days": 30},
    ).json()
    urea_row = next(p for p in iv_before["product_valuation"] if p["product_id"] == prod_urea["id"])
    # 10 + 2 bought - 1 (prev FY) - 4 (may) + 1 (restocked) = 8 bags left @ 200 WAC = 1600.00!
    assert urea_row["quantity_on_hand"] == "8.000"
    assert urea_row["weighted_avg_cost"] == "200.0000"
    assert urea_row["stock_value"] == "1600.00"
    assert urea_row["is_low_stock"] is True  # 8 <= min 15

    # Updating default_sale_price MUST NOT affect inventory WAC valuation!
    assert (
        api_client.patch(
            f"/api/inventory/products/{prod_urea['id']}",
            headers=owner_headers,
            json={"default_sale_price": "9999.0000"},
        ).status_code
        == 200
    )
    iv_after = api_client.get(
        "/api/insights/inventory-valuation",
        headers=owner_headers,
        params={"expiry_days": 30},
    ).json()
    assert iv_after["total_stock_value"] == iv_before["total_stock_value"]
    batch_statuses = {b["batch_number"]: b["expiry_status"] for b in iv_after["expiry_batches"]}
    assert batch_statuses.get(f"B-EXP-{suffix}") == "EXPIRED"
    assert batch_statuses.get(f"B-NEAR-{suffix}") == "NEAR_EXPIRY"

    # 7. Excel (.xlsx) and PDF (.pdf) Export generation respecting active FY filter
    xlsx_res = api_client.get(
        "/api/insights/export/xlsx",
        headers=owner_headers,
        params={"fiscal_year_id": str(fy_cur.id)},
    )
    assert xlsx_res.status_code == 200
    assert (
        xlsx_res.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    with zipfile.ZipFile(io.BytesIO(xlsx_res.content), "r") as zf:
        names = set(zf.namelist())
        assert "xl/workbook.xml" in names
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/worksheets/sheet5.xml" in names
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [el.attrib.get("name") for el in wb_xml.iter() if el.tag.endswith("sheet")]
        assert sheet_names == [
            "Profit & Loss",
            "Sales Analysis",
            "Expense Analysis",
            "Inventory Valuation",
            "Trends & Comparison",
        ]
        sheet1_text = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "2200.00" in sheet1_text
        assert "-400.00" in sheet1_text

    pdf_res = api_client.get(
        "/api/insights/export/pdf",
        headers=owner_headers,
        params={"fiscal_year_id": str(fy_cur.id)},
    )
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_res.content[-32:]
    assert b"Business Insights" in pdf_res.content
    assert b"2,200.00" in pdf_res.content
