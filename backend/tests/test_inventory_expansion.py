"""Comprehensive integration tests for Inventory Dashboard, Product Wizard, Bulk CSV/XLSX Import, Two-Person Stock Adjustments, Low Stock, Stock History, and Expiry Management."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
import io
import uuid
import zipfile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
from app.models.accounting import JournalEntry
from app.models.auth import User, UserRole
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    StockAdjustment,
    StockMovement,
)
from app.services.exports import build_xlsx_workbook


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
    username = f"invx_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"InvExp {role_name.title()} {suffix}",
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


def test_wizard_opening_stock_dashboard_low_stock_and_master_edit_guard(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Add Product Wizard with/without opening stock, GL balance, edit immutability, dashboard KPIs & low stock."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Wizard Cat {suffix}"},
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Preferred Sup {suffix}"},
    ).json()

    # 1. Create product WITHOUT opening stock -> strictly 0.000 stock & 0 movements
    prod_zero = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"WIZ-ZERO-{suffix}",
            "name": f"Zero Stock Product {suffix}",
            "category_id": cat["id"],
            "base_uom": "Packet",
            "purchase_uom": "Box",
            "purchase_uom_factor": "10",
            "gst_rate": "5.00",
            "default_purchase_price": "80.0000",
            "default_sale_price": "100.0000",
            "min_stock_level": "10.000",
            "reorder_qty": "25.000",
        },
    )
    assert prod_zero.status_code == 201, prod_zero.text
    pz = prod_zero.json()
    assert pz["quantity_on_hand"] == "0.000"
    assert db_session.scalar(select(func.count(StockMovement.id)).where(StockMovement.product_id == uuid.UUID(pz["id"]))) == 0

    # 2. Create batch-and-expiry tracked product WITH opening stock -> movement + batch + Dr 1200 / Cr 3100 journal
    future_exp = (date.today() + timedelta(days=20)).isoformat()
    today_str = date.today().isoformat()
    prod_open = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"WIZ-OPEN-{suffix}",
            "name": f"Opening Stock Herbicide {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bottle",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "18.00",
            "default_purchase_price": "120.0000",
            "default_sale_price": "160.0000",
            "min_stock_level": "30.000",
            "reorder_qty": "15.000",
            "opening_stock": {
                "quantity": "25.000",
                "effective_date": today_str,
                "unit_cost": "120.0000",
                "reference": f"OPEN-WIZ-{suffix}",
                "batch_number": f"B-OPEN-{suffix}",
                "expiry_date": future_exp,
            },
        },
    )
    assert prod_open.status_code == 201, prod_open.text
    po_data = prod_open.json()
    assert po_data["quantity_on_hand"] == "25.000"
    assert po_data["weighted_avg_cost"] == "120.0000"
    assert po_data["total_inventory_value"] == "3000.00"

    # Editing product master MUST NOT allow mutating stock quantity
    bad_edit = api_client.patch(
        f"/api/inventory/products/{po_data['id']}",
        headers=owner_headers,
        json={"quantity_on_hand": "999.000"},
    )
    assert bad_edit.status_code == 422

    # Check Opening Stock movement and balanced GL journal (1200 Dr 3000 / 3100 Cr 3000)
    mov = db_session.scalar(select(StockMovement).where(StockMovement.product_id == uuid.UUID(po_data["id"])))
    assert mov is not None and mov.movement_type == "OPENING_STOCK" and mov.balance_qty_after == Decimal("25.000")
    je = db_session.scalar(
        select(JournalEntry).where(
            JournalEntry.source_type == "OPENING_STOCK",
            JournalEntry.source_id == mov.id,
        )
    )
    assert je is not None and je.status == "POSTED" and je.total_debit == Decimal("3000.00")

    # Associate preferred supplier on opening-stock low-stock item
    assert (
        api_client.post(
            f"/api/purchasing/suppliers/{sup['id']}/products",
            headers=owner_headers,
            json={"product_id": po_data["id"], "is_preferred": True, "last_purchase_price": "120.0000"},
        ).status_code
        == 201
    )

    # Check Inventory Dashboard KPIs include both new items
    dash = api_client.get("/api/inventory/dashboard", headers=owner_headers, params={"expiry_days": 30})
    assert dash.status_code == 200
    dj = dash.json()
    assert dj["total_active_products"] >= 2
    assert dj["low_stock_count"] >= 1
    assert dj["out_of_stock_count"] >= 1
    assert dj["near_expiry_count"] >= 1

    # Check Low Stock endpoint returns shortcut data & preferred supplier
    low = api_client.get(
        "/api/inventory/low-stock",
        headers=owner_headers,
        params={"category_id": cat["id"]},
    ).json()
    by_sku = {r["sku"]: r for r in low["items"]}
    assert by_sku[f"WIZ-OPEN-{suffix}"]["shortage_qty"] == "5.000"
    assert by_sku[f"WIZ-OPEN-{suffix}"]["preferred_supplier_id"] == sup["id"]
    assert by_sku[f"WIZ-ZERO-{suffix}"]["stock_status"] == "out_of_stock"


def test_bulk_csv_and_excel_upload_preview_commit_and_history(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify CSV & XLSX templates, upload parsing, duplicate/missing detection, non-overwrite, and import history."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    # Download CSV and XLSX templates
    csv_tpl = api_client.get("/api/inventory/products/import/template.csv", headers=owner_headers)
    assert csv_tpl.status_code == 200 and b"Product Name" in csv_tpl.content
    xlsx_tpl = api_client.get("/api/inventory/products/import/template.xlsx", headers=owner_headers)
    assert xlsx_tpl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(xlsx_tpl.content), "r") as zf:
        assert "xl/worksheets/sheet1.xml" in zf.namelist()

    # Pre-create an existing product that spreadsheet also tries to import (must NOT overwrite)
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Bulk Cat {suffix}"},
    ).json()
    existing_prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"KEEP-{suffix}",
            "name": f"Protected Existing Spray {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bottle",
            "gst_rate": "18.00",
            "default_purchase_price": "200.0000",
            "default_sale_price": "350.0000",
        },
    ).json()

    # Upload Excel (.xlsx) workbook with valid item, duplicate item, missing-SP item, and existing-SKU item
    xlsx_rows = [
        ["SKU", "Product Name", "Category", "HSN/SAC", "GST Rate %", "Unit", "Purchase Price", "Selling Price", "Tax Inclusive"],
        [f"BULK1-{suffix}", f"Excel Valid Item {suffix}", f"New Bulk Cat {suffix}", "38089390", 18, "Bottle", 240, 310, True],
        [f"BULK1-{suffix}", f"Excel Valid Item {suffix}", f"New Bulk Cat {suffix}", "38089390", 18, "Bottle", 240, "", True],
        [f"BULK2-{suffix}", f"Excel Blank SP {suffix}", "Pesticides", "38089199", 18, "Packets", 150, "", True],
        [f"KEEP-{suffix}", f"Protected Existing Spray {suffix}", f"Bulk Cat {suffix}", "38089199", 18, "Bottle", 999, 999, True],
    ]
    xlsx_bytes = build_xlsx_workbook([("Products", xlsx_rows, {1})])
    prev = api_client.post(
        "/api/inventory/products/import/upload-preview",
        headers=owner_headers,
        files={"file": (f"sheet_{suffix}.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200, prev.text
    p_data = prev.json()
    assert p_data["summary"]["source_document"] == f"sheet_{suffix}.xlsx"
    assert p_data["summary"]["total_rows"] == 4
    assert p_data["summary"]["duplicate_count"] == 1
    assert p_data["summary"]["matched_existing_count"] == 1
    assert p_data["summary"]["to_create_count"] == 2

    # Commit those uploaded rows cleanly
    commit_rows = [
        {
            "source_serial_no": r["source_serial_no"],
            "requested_sku": r["target_sku"],
            "original_description": r["original_description"],
            "hsn_sac": r["hsn_sac"],
            "gst_rate": r["gst_rate"],
            "original_unit": r["original_unit"],
            "rate_incl_tax": r["rate_incl_tax"],
            "rate_excl_tax": r["rate_excl_tax"],
            "handwritten_selling_price": r["handwritten_selling_price"],
            "suggested_category": r["target_category_name"],
            "is_tax_inclusive": r["is_tax_inclusive"],
        }
        for r in p_data["rows"]
    ]
    com = api_client.post(
        "/api/inventory/products/import/commit",
        headers=owner_headers,
        json={
            "source": "custom",
            "source_document": f"sheet_{suffix}.xlsx",
            "rows": commit_rows,
            "confirmed": True,
            "include_review_rows": True,
        },
    )
    assert com.status_code == 200, com.text
    cj = com.json()
    assert cj["created_count"] == 2
    assert cj["skipped_duplicate_count"] == 1
    assert cj["skipped_existing_count"] == 1

    # Protected existing product MUST NOT be overwritten
    kept = api_client.get(f"/api/inventory/products/{existing_prod['id']}", headers=owner_headers).json()
    assert kept["default_sale_price"] == "350.0000"

    # CSV upload preview test too
    csv_body = (
        "SKU,Product Name,Category,HSN/SAC,GST Rate %,Unit,Purchase Price,Selling Price,Tax Inclusive\n"
        f"CSV1-{suffix},CSV Herbicide {suffix},Herbicides,38089390,18,NOS,120,160,TRUE\n"
    ).encode("utf-8")
    csv_prev = api_client.post(
        "/api/inventory/products/import/upload-preview",
        headers=owner_headers,
        files={"file": (f"items_{suffix}.csv", csv_body, "text/csv")},
    )
    assert csv_prev.status_code == 200
    assert csv_prev.json()["summary"]["to_create_count"] == 1

    # Import history preserves audit log
    hist = api_client.get("/api/inventory/products/import/history", headers=owner_headers)
    assert hist.status_code == 200
    docs = [h["source_document"] for h in hist.json()["items"]]
    assert f"sheet_{suffix}.xlsx" in docs


def test_stock_adjustments_two_person_control_history_and_expiry_protection(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify two-person approval lock, negative stock block, WAC & GL posting, stock history balances, and expiry blocking."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, manager_headers = _create_user_with_role(db_session, api_client, "manager")
    suffix = uuid.uuid4().hex[:6].upper()

    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Adj Cat {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"ADJ-ITEM-{suffix}",
            "name": f"Batch Regulated Spray {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bottle",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "18.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "140.0000",
            "opening_stock": {
                "quantity": "10.000",
                "effective_date": date.today().isoformat(),
                "unit_cost": "100.0000",
                "batch_number": f"B-GOOD-{suffix}",
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
            },
        },
    ).json()
    batches = api_client.get(f"/api/inventory/products/{prod['id']}/batches", headers=owner_headers).json()
    good_batch_id = batches[0]["id"]

    # 1. Owner creates pending ADJUSTMENT_IN (+10 @ 200 -> should remain pending and NOT alter stock yet)
    req_in = api_client.post(
        "/api/inventory/adjustments",
        headers=owner_headers,
        json={
            "product_id": prod["id"],
            "adjustment_type": "ADJUSTMENT_IN",
            "entered_qty": "10.000",
            "unit_cost": "200.0000",
            "new_batch_number": f"B-ADJ-{suffix}",
            "new_expiry_date": (date.today() + timedelta(days=25)).isoformat(),
            "reason": "Found unrecorded opening carton during stocktake",
        },
    )
    assert req_in.status_code == 201, req_in.text
    adj_in = req_in.json()
    assert adj_in["status"] == "PENDING_APPROVAL"
    assert api_client.get(f"/api/inventory/products/{prod['id']}", headers=owner_headers).json()["quantity_on_hand"] == "10.000"

    # 2. Strict two-person rule: creator CANNOT self-approve or self-reject (403 even for owner!)
    assert api_client.post(f"/api/inventory/adjustments/{adj_in['id']}/approve", headers=owner_headers, json={}).status_code == 403
    assert api_client.post(f"/api/inventory/adjustments/{adj_in['id']}/reject", headers=owner_headers, json={}).status_code == 403

    # 3. Distinct manager approves -> qty becomes 20.000, WAC becomes (1000 + 2000) / 20 = 150.0000, balanced GL posted
    app_res = api_client.post(
        f"/api/inventory/adjustments/{adj_in['id']}/approve",
        headers=manager_headers,
        json={"note": "Physical count verified"},
    )
    assert app_res.status_code == 200, app_res.text
    app_data = app_res.json()
    assert app_data["status"] == "APPROVED"
    assert app_data["journal_entry_id"] is not None

    prod_mid = api_client.get(f"/api/inventory/products/{prod['id']}", headers=owner_headers).json()
    assert prod_mid["quantity_on_hand"] == "20.000"
    assert prod_mid["weighted_avg_cost"] == "150.0000"
    assert prod_mid["total_inventory_value"] == "3000.00"

    je_adj = db_session.scalar(select(JournalEntry).where(JournalEntry.id == uuid.UUID(app_data["journal_entry_id"])))
    assert je_adj is not None and je_adj.total_debit == Decimal("2000.00") and je_adj.total_credit == Decimal("2000.00")

    # 4. Request ADJUSTMENT_OUT (-4 on good batch) -> manager requests, owner approves -> qty 16.000 @ 150 = 2400.00
    req_out = api_client.post(
        "/api/inventory/adjustments",
        headers=manager_headers,
        json={
            "product_id": prod["id"],
            "adjustment_type": "ADJUSTMENT_OUT",
            "entered_qty": "4.000",
            "batch_id": good_batch_id,
            "reason": "Damaged bottles leakage shrinkage",
        },
    )
    assert req_out.status_code == 201, req_out.text
    adj_out = req_out.json()
    assert api_client.post(f"/api/inventory/adjustments/{adj_out['id']}/approve", headers=owner_headers, json={}).status_code == 200

    prod_after_out = api_client.get(f"/api/inventory/products/{prod['id']}", headers=owner_headers).json()
    assert prod_after_out["quantity_on_hand"] == "16.000"
    assert prod_after_out["total_inventory_value"] == "2400.00"

    # Negative stock reduction rejected (422)
    neg_req = api_client.post(
        "/api/inventory/adjustments",
        headers=owner_headers,
        json={
            "product_id": prod["id"],
            "adjustment_type": "ADJUSTMENT_OUT",
            "entered_qty": "50.000",
            "batch_id": good_batch_id,
            "reason": "Excessive reduction attempt",
        },
    )
    assert neg_req.status_code == 422

    # 5. Global Stock History shows Opening Stock (+10), Adjustment In (+10), Adjustment Out (-4) with prev/result balances
    hist = api_client.get(
        "/api/inventory/movements",
        headers=owner_headers,
        params={"product_id": prod["id"]},
    ).json()
    assert hist["total"] == 3
    by_type = {h["movement_type"]: h for h in hist["items"]}
    assert by_type["OPENING_STOCK"]["previous_balance"] == "0.000"
    assert by_type["OPENING_STOCK"]["resulting_balance"] == "10.000"
    assert by_type["ADJUSTMENT_IN"]["previous_balance"] == "10.000"
    assert by_type["ADJUSTMENT_IN"]["resulting_balance"] == "20.000"
    assert by_type["ADJUSTMENT_OUT"]["previous_balance"] == "20.000"
    assert by_type["ADJUSTMENT_OUT"]["resulting_balance"] == "16.000"

    # 6. Expiry Management + Billing expired-stock protection
    exp_batch = ProductBatch(
        product_id=uuid.UUID(prod["id"]),
        batch_number=f"B-EXPIRED-{suffix}",
        expiry_date=date.today() - timedelta(days=5),
        is_active=True,
    )
    db_session.add(exp_batch)
    db_session.flush()
    db_session.add(
        BatchInventoryBalance(
            product_id=uuid.UUID(prod["id"]),
            batch_id=exp_batch.id,
            quantity_on_hand=Decimal("5.000"),
            weighted_avg_cost=Decimal("100.0000"),
            total_inventory_value=Decimal("500.00"),
        )
    )
    inv_bal = db_session.scalar(select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod["id"])))
    inv_bal.quantity_on_hand += Decimal("5.000")
    inv_bal.total_inventory_value += Decimal("500.00")
    db_session.commit()

    exp_res = api_client.get(
        "/api/inventory/expiry",
        headers=owner_headers,
        params={"product_id": prod["id"], "within_days": 30},
    )
    assert exp_res.status_code == 200
    exp_json = exp_res.json()
    assert exp_json["expired_batches_count"] == 1
    assert exp_json["near_expiry_batches_count"] == 1

    # Billing product search reports sellable vs expired quantities cleanly
    b_search = api_client.get("/api/billing/products", headers=owner_headers, params={"q": prod["sku"]}).json()
    assert len(b_search) == 1
    assert b_search[0]["expired_quantity"] == "5.000"
    assert b_search[0]["sellable_quantity"] == "16.000"

    # Attempting to deliver expired batch in Billing is blocked (422)
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Expiry Farmer {suffix}", "phone": "9812345678"},
    ).json()
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": date.today().isoformat(),
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Bottle", "quantity": "2"}],
        },
    ).json()
    del_block = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [{"invoice_item_id": inv["items"][0]["id"], "delivered_qty": "2", "batch_id": str(exp_batch.id)}],
        },
    )
    assert del_block.status_code == 422

