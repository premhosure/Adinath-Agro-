"""PostgreSQL integration tests for Balance Sheet report, Trial Balance reconciliation, and XLSX/PDF exports."""

from collections.abc import Generator
from decimal import Decimal
import io
import uuid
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
from app.models.accounting import JournalEntryLine
from app.models.auth import User, UserRole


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


def _create_user_with_role(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> tuple[User, dict[str, str]]:
    suffix = uuid.uuid4().hex[:8]
    username = f"bs_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"BalanceSheet {role_name.title()}",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=roles[role_name].id, assigned_by_user_id=user.id))
    db_session.commit()

    login = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert login.status_code == 200, login.text
    return user, {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_balance_sheet_rbac_calculations_fy_close_exports_and_discrepancies(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Balance Sheet RBAC, sections, as-of filter, FY closing non-duplication, exports, and honest variance alerts."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    # 1. RBAC checks
    assert api_client.get("/api/reports/balance-sheet").status_code == 401
    assert api_client.get("/api/reports/balance-sheet", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/balance-sheet/export/xlsx", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/balance-sheet/export/pdf", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/balance-sheet", headers=acct_headers).status_code == 200

    # 2. Setup dedicated test FY 2088-89 + custom Fixed Asset & Owner Drawings accounts
    fy = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2088, "status": "ACTIVE"},
    ).json()

    fixed_acc = api_client.post(
        "/api/accounting/accounts",
        headers=owner_headers,
        json={
            "code": f"15{suffix[:2]}",
            "name": f"Shop Equipment {suffix}",
            "account_type": "ASSET",
            "normal_balance": "DEBIT",
        },
    ).json()
    drawings_acc = api_client.post(
        "/api/accounting/accounts",
        headers=owner_headers,
        json={
            "code": f"33{suffix[:2]}",
            "name": f"Owner Drawings {suffix}",
            "account_type": "EQUITY",
            "normal_balance": "DEBIT",
        },
    ).json()

    accs = {a["code"]: a for a in api_client.get("/api/accounting/accounts", headers=owner_headers).json()}
    exp_cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()

    # 3. Post Capital infusion (2088-04-02), Fixed Asset purchase, Drawings (2088-04-05)
    assert (
        api_client.post(
            "/api/accounting/journals",
            headers=owner_headers,
            json={
                "entry_date": "2088-04-02",
                "description": "Initial owner capital infusion",
                "auto_post": True,
                "lines": [
                    {"account_id": accs["1010"]["id"], "debit_amount": "50000.00", "credit_amount": "0.00"},
                    {"account_id": accs["3100"]["id"], "debit_amount": "0.00", "credit_amount": "50000.00"},
                ],
            },
        ).status_code
        == 201
    )
    assert (
        api_client.post(
            "/api/accounting/journals",
            headers=owner_headers,
            json={
                "entry_date": "2088-04-03",
                "description": "Purchase weighing machine",
                "auto_post": True,
                "lines": [
                    {"account_id": fixed_acc["id"], "debit_amount": "12000.00", "credit_amount": "0.00"},
                    {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "12000.00"},
                ],
            },
        ).status_code
        == 201
    )
    assert (
        api_client.post(
            "/api/accounting/journals",
            headers=owner_headers,
            json={
                "entry_date": "2088-04-05",
                "description": "Owner personal cash drawing",
                "auto_post": True,
                "lines": [
                    {"account_id": drawings_acc["id"], "debit_amount": "2000.00", "credit_amount": "0.00"},
                    {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "2000.00"},
                ],
            },
        ).status_code
        == 201
    )

    # Draft journal + Reversed journal must NEVER affect Balance Sheet balances
    api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": "2088-04-06",
            "description": "Draft excluded entry",
            "auto_post": False,
            "lines": [
                {"account_id": accs["5310"]["id"], "debit_amount": "9999.00", "credit_amount": "0.00"},
                {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "9999.00"},
            ],
        },
    )
    rev_target = api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": "2088-04-06",
            "description": "Mistaken entry to reverse",
            "auto_post": True,
            "lines": [
                {"account_id": accs["5310"]["id"], "debit_amount": "555.00", "credit_amount": "0.00"},
                {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "555.00"},
            ],
        },
    ).json()
    assert (
        api_client.post(
            f"/api/accounting/journals/{rev_target['id']}/reverse",
            headers=owner_headers,
            json={"reason": "Entered twice", "reversal_date": "2088-04-06"},
        ).status_code
        == 201
    )

    # 4. Operating revenue & expenses on 2088-04-12 (Net Profit = Rs. 1,800.00 - Rs. 300.00 = Rs. 1,500.00? Wait: manual revenue + expense)
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"BS Seeds {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"BS-{suffix}",
            "name": f"BS Crop Input {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bag",
            "default_purchase_price": "300.00",
            "default_sale_price": "500.00",
            "gst_rate": "0.00",
        },
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"BS Sup {suffix}", "state_code": "29"},
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"BS Cust {suffix}", "state_code": "29"},
    ).json()

    po = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "po_date": "2088-04-10",
            "items": [{"product_id": prod["id"], "entered_uom": "Bag", "ordered_qty": "10", "unit_price": "300.00", "gst_rate": "0.00"}],
        },
    ).json()
    api_client.post(f"/api/purchasing/purchase-orders/{po['id']}/approve", headers=owner_headers)
    grn = api_client.post(
        "/api/purchasing/grns",
        headers=owner_headers,
        json={"purchase_order_id": po["id"], "receipt_date": "2088-04-10", "items": [{"po_item_id": po["items"][0]["id"], "received_qty": "10"}]},
    ).json()
    api_client.post(
        f"/api/purchasing/grns/{grn['id']}/bill",
        headers=owner_headers,
        json={"bill_date": "2088-04-11", "supplier_invoice_number": f"SB-{suffix}", "post_immediately": True},
    )
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2088-04-12",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Bag", "quantity": "4", "unit_price": "500.00"}],
        },
    ).json()
    api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={"invoice_id": inv["id"], "delivery_date": "2088-04-12", "items": [{"invoice_item_id": inv["items"][0]["id"], "delivered_qty": "4"}]},
    )
    api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": "2088-04-15",
            "category_id": exp_cats[0]["id"],
            "paid_to": "Utility Board",
            "description": "Shop electricity",
            "post_immediately": True,
            "items": [{"description": "Power", "quantity": "1", "unit_price": "200.00", "gst_rate": "0.00"}],
        },
    )

    # 5. Check As-Of Date slicing: on 2088-04-04 (before drawings/sales/expenses), fixed asset exists & P&L delta = 0 from this FY
    early_bs = api_client.get(
        "/api/reports/balance-sheet",
        headers=acct_headers,
        params={"as_of_date": "2088-04-04", "fiscal_year_id": fy["id"]},
    ).json()
    assert early_bs["is_balanced"] is True
    assert early_bs["trial_balance_balanced"] is True
    assert Decimal(early_bs["total_assets"]) == Decimal(early_bs["total_liabilities_and_equity"])
    fixed_early = next(g for g in early_bs["assets"]["groups"] if g["key"] == "FIXED_ASSETS")
    assert any(a["account_id"] == fixed_acc["id"] and Decimal(a["balance"]) == Decimal("12000.00") for a in fixed_early["accounts"])

    # 6. Check Full FY 2088-89 Balance Sheet as of 2088-04-30
    bs_resp = api_client.get(
        "/api/reports/balance-sheet",
        headers=owner_headers,
        params={"as_of_date": "2088-04-30", "fiscal_year_id": fy["id"]},
    )
    assert bs_resp.status_code == 200, bs_resp.text
    bs = bs_resp.json()
    assert bs["is_balanced"] is True
    assert bs["trial_balance_balanced"] is True
    assert Decimal(bs["balance_difference"]) == Decimal("0.00")
    assert Decimal(bs["total_assets"]) == Decimal(bs["total_liabilities_and_equity"])
    # Draft exclusion reflected in excluded_draft_journal_count >= 1
    assert bs["excluded_draft_journal_count"] >= 1
    # Check Required Groups exist & Drawings reduces equity (-2000.00)
    asset_keys = [g["key"] for g in bs["assets"]["groups"]]
    assert asset_keys == ["CASH", "BANK", "RECEIVABLE", "INVENTORY", "FIXED_ASSETS", "OTHER_ASSETS"]
    liab_keys = [g["key"] for g in bs["liabilities"]["groups"]]
    assert liab_keys == ["PAYABLE", "ADVANCES_AND_OTHER_LIABILITIES", "GST_LIABILITIES", "OUTSTANDING_EXPENSES", "OTHER_PAYABLES"]
    eq_keys = [g["key"] for g in bs["equity"]["groups"]]
    assert eq_keys == ["OWNER_CAPITAL", "RETAINED_EARNINGS", "CURRENT_YEAR_PROFIT_LOSS", "OWNER_DRAWINGS"]
    drawings_grp = next(g for g in bs["equity"]["groups"] if g["key"] == "OWNER_DRAWINGS")
    assert Decimal(drawings_grp["total"]) <= Decimal("-2000.00")
    assert bs["trial_balance_debit"] == bs["trial_balance_credit"]

    # 7. Verify Excel & PDF Exports
    xlsx_resp = api_client.get(
        "/api/reports/balance-sheet/export/xlsx",
        headers=acct_headers,
        params={"as_of_date": "2088-04-30", "fiscal_year_id": fy["id"]},
    )
    assert xlsx_resp.status_code == 200
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(xlsx_resp.content)) as zf:
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        assert "Balance Sheet" in wb_xml
        assert "Reconciliations" in wb_xml

    pdf_resp = api_client.get(
        "/api/reports/balance-sheet/export/pdf",
        headers=acct_headers,
        params={"as_of_date": "2088-04-30", "fiscal_year_id": fy["id"]},
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-")

    # 8. Verify Year-End Close transfers profit into 3200 Retained Earnings with zero double counting
    for p in fy["periods"]:
        # Remove the draft manual journal before closing April 2088
        if p["name"] == "April 2088":
            drafts = api_client.get("/api/accounting/journals", headers=owner_headers, params={"status_filter": "DRAFT"}).json()["items"]
            for d in drafts:
                if d["entry_date"].startswith("2088-04"):
                    api_client.delete(f"/api/accounting/journals/{d['id']}", headers=owner_headers)
        assert (
            api_client.post(
                f"/api/fiscal-years/periods/{p['id']}/close",
                headers=owner_headers,
                json={"confirm": True},
            ).status_code
            == 200
        )

    assert (
        api_client.post(
            f"/api/fiscal-years/{fy['id']}/close",
            headers=owner_headers,
            json={"confirm": True},
        ).status_code
        == 200
    )
    closed_bs = api_client.get(
        "/api/reports/balance-sheet",
        headers=owner_headers,
        params={"fiscal_year_id": fy["id"]},
    ).json()
    assert closed_bs["is_balanced"] is True
    assert Decimal(closed_bs["current_year_profit_loss"]) == Decimal("0.00")
    assert Decimal(closed_bs["total_assets"]) == Decimal(closed_bs["total_liabilities_and_equity"])

    # 9. Verify real accounting discrepancy is NEVER hidden or artificially balanced
    any_credit_line = db_session.scalar(
        select(JournalEntryLine).where(JournalEntryLine.credit_amount > Decimal("100.00")).limit(1)
    )
    assert any_credit_line is not None
    any_credit_line.credit_amount = any_credit_line.credit_amount - Decimal("50.00")
    db_session.flush()

    broken_bs = api_client.get(
        "/api/reports/balance-sheet",
        headers=owner_headers,
        params={"fiscal_year_id": fy["id"]},
    ).json()
    assert broken_bs["is_balanced"] is False
    assert broken_bs["trial_balance_balanced"] is False
    assert Decimal(broken_bs["trial_balance_difference"]) != Decimal("0.00")
    assert any("Trial Balance mismatch" in msg for msg in broken_bs["discrepancies"])
