"""Tests for 110-product PDF extraction, safe catalog preview, duplicate detection, and idempotent commit."""

from collections.abc import Generator
from datetime import date
from decimal import Decimal
import uuid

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
from app.models.billing import SalesInvoice
from app.models.governance import AuditLog
from app.models.inventory import InventoryBalance, Product, StockMovement
from app.models.purchasing import GoodsReceiptNote, PurchaseOrder
from app.services.pdf_catalog_110_data import PDF_CATALOG_110_ROWS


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


def _create_owner(db_session: Session, api_client: TestClient) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    username = f"imp_owner_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)
    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name="Catalog Import Owner",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=roles["owner"].id, assigned_by_user_id=user.id))
    db_session.commit()

    login = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_pdf_110_source_extraction_integrity_and_arithmetic() -> None:
    """Verify all 110 serial entries exist in order and source invoice arithmetic checks out."""
    assert len(PDF_CATALOG_110_ROWS) == 110
    serials = [int(r["source_serial_no"]) for r in PDF_CATALOG_110_ROWS]
    assert serials == list(range(1, 111))

    missing_sp_serials = [
        int(r["source_serial_no"]) for r in PDF_CATALOG_110_ROWS if r["handwritten_selling_price"] is None
    ]
    assert missing_sp_serials == [7, 8, 91]

    for row in PDF_CATALOG_110_ROWS:
        qty = Decimal(str(row["historical_qty"]))
        rate_incl = Decimal(str(row["rate_incl_tax"]))
        rate_excl = Decimal(str(row["rate_excl_tax"]))
        amt = Decimal(str(row["source_amount"]))
        gst = Decimal(str(row["gst_rate"]))

        # Source Amount = Qty * Rate (excl. tax)
        assert abs(qty * rate_excl - amt) <= Decimal("0.02"), f"Amount mismatch at Sl. {row['source_serial_no']}"
        # Rate (incl. tax) ~ Rate (excl. tax) * (1 + GST%)
        calc_incl = rate_excl * (Decimal("1") + gst / Decimal("100"))
        assert abs(calc_incl - rate_incl) <= Decimal("0.02"), f"Tax rate mismatch at Sl. {row['source_serial_no']}"


def test_catalog_import_preview_confirm_zero_stock_and_idempotency(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify preview-before-commit, duplicate dedup, review flags, zero stock, and repeat idempotency."""
    # Unauthenticated must fail 401
    assert api_client.post("/api/inventory/products/import/preview", json={}).status_code == 401

    headers = _create_owner(db_session, api_client)

    # Snapshot operational tables before import
    before_counts = {
        "moves": db_session.scalar(select(func.count(StockMovement.id))),
        "pos": db_session.scalar(select(func.count(PurchaseOrder.id))),
        "grns": db_session.scalar(select(func.count(GoodsReceiptNote.id))),
        "journals": db_session.scalar(select(func.count(JournalEntry.id))),
        "invoices": db_session.scalar(select(func.count(SalesInvoice.id))),
    }

    # Commit without confirmation MUST be rejected (422)
    unconfirmed = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={"source": "pdf_catalog_110", "confirmed": False},
    )
    assert unconfirmed.status_code == 422

    # Step 1: Preview all 110 rows
    prev_resp = api_client.post(
        "/api/inventory/products/import/preview",
        headers=headers,
        json={"source": "pdf_catalog_110"},
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()
    summary = prev["summary"]
    rows = prev["rows"]

    assert summary["total_rows"] == 110
    assert summary["duplicate_count"] >= 1
    assert summary["missing_selling_price_count"] == 3
    assert summary["opening_stock_policy"] == "ZERO_OPENING_STOCK"

    rows_by_sl = {r["source_serial_no"]: r for r in rows}
    # Strike (IIL) 500 Gm duplicate detection (#7 vs #13) and idempotent detection
    assert rows_by_sl[7]["action"] == "DUPLICATE"
    assert rows_by_sl[7]["duplicate_of_serial_no"] == 13
    assert rows_by_sl[13]["action"] in {"CREATE", "SKIP_EXISTING"}
    assert rows_by_sl[13]["handwritten_selling_price"] == "230.00"
    assert rows_by_sl[13]["all_source_serial_nos"] == [7, 13]

    # Missing selling prices left blank and flagged for review
    assert rows_by_sl[8]["selling_price_blank"] is True
    assert rows_by_sl[8]["target_selling_price"] is None
    assert rows_by_sl[8]["review_required"] is True
    assert rows_by_sl[91]["selling_price_blank"] is True
    assert rows_by_sl[91]["target_selling_price"] is None
    assert rows_by_sl[91]["review_required"] is True

    # Incl vs excl rates distinctly preserved
    assert rows_by_sl[1]["rate_incl_tax"] == "335.00"
    assert rows_by_sl[1]["rate_excl_tax"] == "283.90"
    assert rows_by_sl[1]["handwritten_selling_price"] == "450.00"
    assert rows_by_sl[1]["opening_stock_qty"] == "0.000"

    # Step 2: Explicit confirmed commit of PDF catalog (creates remaining or skips already-committed idempotently)
    pdf_commit = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={"source": "pdf_catalog_110", "confirmed": True, "include_review_rows": True},
    )
    assert pdf_commit.status_code == 200, pdf_commit.text
    pdf_res = pdf_commit.json()
    assert pdf_res["total_rows"] == 110
    assert pdf_res["created_count"] == summary["to_create_count"]
    assert pdf_res["skipped_duplicate_count"] == summary["duplicate_count"]
    assert pdf_res["failed_count"] == 0

    # Re-committing PDF catalog is strictly idempotent (creates 0 duplicates)
    pdf_recommit = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={"source": "pdf_catalog_110", "confirmed": True, "include_review_rows": True},
    )
    assert pdf_recommit.status_code == 200
    assert pdf_recommit.json()["created_count"] == 0

    # Step 3: Isolated fresh custom import run (guaranteed un-imported regardless of DB state)
    suffix = uuid.uuid4().hex[:6].upper()
    custom_rows = [
        {
            "source_serial_no": 1,
            "original_description": f"Isolated Herbicide A {suffix} (250 Gm)",
            "hsn_sac": "38089390",
            "gst_rate": "18.00",
            "historical_qty": "20.00",
            "original_unit": "NOS",
            "rate_incl_tax": "335.00",
            "rate_excl_tax": "283.90",
            "source_amount": "5678.00",
            "handwritten_selling_price": "450.00",
        },
        {
            "source_serial_no": 7,
            "original_description": f"Isolated Dup Variant {suffix} 500 Gm",
            "hsn_sac": "38089390",
            "gst_rate": "18.00",
            "historical_qty": "5.00",
            "original_unit": "NOS",
            "rate_incl_tax": "218.01",
            "rate_excl_tax": "184.75",
            "source_amount": "923.75",
            "handwritten_selling_price": None,
        },
        {
            "source_serial_no": 8,
            "original_description": f"Isolated Missing SP {suffix} 15 Ml",
            "hsn_sac": "38089390",
            "gst_rate": "18.00",
            "historical_qty": "3.00",
            "original_unit": "NOS",
            "rate_incl_tax": "293.01",
            "rate_excl_tax": "248.31",
            "source_amount": "744.93",
            "handwritten_selling_price": None,
        },
        {
            "source_serial_no": 13,
            "original_description": f"Isolated Dup Variant {suffix} 500 Gm",
            "hsn_sac": "38089390",
            "gst_rate": "18.00",
            "historical_qty": "10.00",
            "original_unit": "NOS",
            "rate_incl_tax": "218.01",
            "rate_excl_tax": "184.75",
            "source_amount": "1847.50",
            "handwritten_selling_price": "230.00",
        },
    ]

    cust_prev = api_client.post(
        "/api/inventory/products/import/preview",
        headers=headers,
        json={"source": "custom", "rows": custom_rows},
    )
    assert cust_prev.status_code == 200, cust_prev.text
    cp_data = cust_prev.json()
    assert cp_data["summary"]["to_create_count"] == 3
    assert cp_data["summary"]["duplicate_count"] == 1
    assert cp_data["summary"]["missing_selling_price_count"] == 2

    commit_resp = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={"source": "custom", "rows": custom_rows, "confirmed": True, "include_review_rows": True},
    )
    assert commit_resp.status_code == 200, commit_resp.text
    committed = commit_resp.json()
    assert committed["total_rows"] == 4
    assert committed["created_count"] == 3
    assert committed["skipped_duplicate_count"] == 1
    assert committed["failed_count"] == 0

    # Verify zero opening stock & zero unintended operational documents created
    after_counts = {
        "moves": db_session.scalar(select(func.count(StockMovement.id))),
        "pos": db_session.scalar(select(func.count(PurchaseOrder.id))),
        "grns": db_session.scalar(select(func.count(GoodsReceiptNote.id))),
        "journals": db_session.scalar(select(func.count(JournalEntry.id))),
        "invoices": db_session.scalar(select(func.count(SalesInvoice.id))),
    }
    assert after_counts == before_counts

    created_ids = [uuid.UUID(r["product_id"]) for r in committed["results"] if r["status"] == "CREATED"]
    assert len(created_ids) == 3
    balances = list(
        db_session.scalars(select(InventoryBalance).where(InventoryBalance.product_id.in_(created_ids))).all()
    )
    assert len(balances) == 3
    assert all(b.quantity_on_hand == Decimal("0.000") for b in balances)
    assert all(b.total_inventory_value == Decimal("0.00") for b in balances)

    # Check missing handwritten selling price product is NOT defaulted to purchase cost
    p8 = db_session.scalar(select(Product).where(Product.name == f"Isolated Missing SP {suffix} 15 Ml"))
    assert p8 is not None
    assert p8.default_sale_price == Decimal("0.0000")
    assert "Missing handwritten selling price" in (p8.description or "")

    # Only one canonical variant created for Sl #7 + #13
    dup_prods = list(db_session.scalars(select(Product).where(Product.name == f"Isolated Dup Variant {suffix} 500 Gm")).all())
    assert len(dup_prods) == 1
    assert dup_prods[0].default_sale_price == Decimal("230.0000")
    assert "#7,13" in (dup_prods[0].description or "")

    # Edit manual selling price and verify repeat import is strictly idempotent & non-overwriting
    p1 = db_session.scalar(select(Product).where(Product.name == f"Isolated Herbicide A {suffix} (250 Gm)"))
    assert p1 is not None
    patch_res = api_client.patch(
        f"/api/inventory/products/{p1.id}",
        headers=headers,
        json={"default_sale_price": "499.0000"},
    )
    assert patch_res.status_code == 200, patch_res.text

    re_commit = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={"source": "custom", "rows": custom_rows, "confirmed": True, "include_review_rows": True},
    )
    assert re_commit.status_code == 200
    re_data = re_commit.json()
    assert re_data["created_count"] == 0
    assert re_data["skipped_existing_count"] == 3
    assert re_data["failed_count"] == 0

    db_session.expire_all()
    p1_after = db_session.scalar(select(Product).where(Product.id == p1.id))
    assert p1_after is not None and p1_after.default_sale_price == Decimal("499.0000")

    # Verify normalized name matching prevents creating duplicates regardless of whitespace/casing
    custom_dup = api_client.post(
        "/api/inventory/products/import/preview",
        headers=headers,
        json={
            "source": "custom",
            "rows": [
                {
                    "source_serial_no": 1,
                    "original_description": f"  isolated herbicide a   {suffix.lower()} 250 gm ",
                    "hsn_sac": "38089390",
                    "gst_rate": "18.00",
                    "historical_qty": "2.00",
                    "original_unit": "NOS",
                    "rate_incl_tax": "335.00",
                    "rate_excl_tax": "283.90",
                    "source_amount": "567.80",
                    "handwritten_selling_price": "450.00",
                }
            ],
        },
    )
    assert custom_dup.status_code == 200
    assert custom_dup.json()["rows"][0]["action"] == "SKIP_EXISTING"

    audit_entry = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "PRODUCT_CATALOG_IMPORT_COMMITTED")
    )
    assert audit_entry is not None


def test_draft_po_and_draft_invoice_deletion_guards(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Draft POs and Draft Invoices can be deleted cleanly, while Approved/Posted ones return 409."""
    headers = _create_owner(db_session, api_client)
    cat = api_client.post(
        "/api/inventory/categories",
        headers=headers,
        json={"name": f"DelTestCat-{uuid.uuid4().hex[:6]}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": f"DEL-{uuid.uuid4().hex[:6].upper()}",
            "name": "Deletable Flow Product",
            "category_id": cat["id"],
            "base_uom": "NOS",
            "gst_rate": "5.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "120.0000",
        },
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=headers,
        json={"name": f"DelTestSup-{uuid.uuid4().hex[:6]}"},
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=headers,
        json={"name": f"DelTestCust-{uuid.uuid4().hex[:6]}", "phone": "9900099000"},
    ).json()
    today_str = date.today().isoformat()

    # Draft PO -> deleted 204; Approved PO -> blocked 409
    po_draft = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=headers,
        json={
            "supplier_id": sup["id"],
            "order_date": today_str,
            "items": [{"product_id": prod["id"], "entered_uom": "NOS", "ordered_qty": "2", "unit_price": "100.00"}],
        },
    ).json()
    assert api_client.delete(f"/api/purchasing/purchase-orders/{po_draft['id']}", headers=headers).status_code == 204

    po_app = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=headers,
        json={
            "supplier_id": sup["id"],
            "order_date": today_str,
            "items": [{"product_id": prod["id"], "entered_uom": "NOS", "ordered_qty": "2", "unit_price": "100.00"}],
        },
    ).json()
    assert api_client.post(f"/api/purchasing/purchase-orders/{po_app['id']}/approve", headers=headers, json={}).status_code == 200
    assert api_client.delete(f"/api/purchasing/purchase-orders/{po_app['id']}", headers=headers).status_code == 409

    # Draft Invoice -> deleted 204; Posted Invoice -> blocked 409
    inv_draft = api_client.post(
        "/api/billing/invoices",
        headers=headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": today_str,
            "due_date": today_str,
            "post_immediately": False,
            "items": [{"product_id": prod["id"], "entered_uom": "NOS", "quantity": "1"}],
        },
    ).json()
    assert api_client.delete(f"/api/billing/invoices/{inv_draft['id']}", headers=headers).status_code == 204

    inv_post = api_client.post(
        "/api/billing/invoices",
        headers=headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": today_str,
            "due_date": today_str,
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "NOS", "quantity": "1"}],
        },
    ).json()
    assert api_client.delete(f"/api/billing/invoices/{inv_post['id']}", headers=headers).status_code == 409


def test_csv_upload_invalid_rows_review_flag_filtering_and_zero_stock(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify CSV upload surfaces INVALID rows cleanly, separates clean/review eligibility, and keeps 0 stock."""
    headers = _create_owner(db_session, api_client)
    suffix = uuid.uuid4().hex[:6].upper()

    # Seed one existing product to verify existing preservation + skip
    api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": f"EXIST-{suffix}",
            "name": f"Existing Seed {suffix}",
            "base_uom": "Kg",
            "gst_rate": "5.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "150.0000",
        },
    )

    csv_body = "\n".join(
        [
            "Sl No,SKU,Product Name,Category,HSN/SAC,GST Rate %,Unit,Purchase Price,Selling Price,Tax Inclusive",
            f"1,CLN-{suffix},Clean Nutrient {suffix},Fertilizers,31059090,5,Bag,300,380,TRUE",
            f"2,REV-{suffix},Review Blank SP {suffix},Fertilizers,31059090,5,Bag,200,,TRUE",
            f"3,BAD-{suffix},Invalid GST And Cost {suffix},Fertilizers,31059090,150,Bag,-50,120,TRUE",
            f"4,NONAME-{suffix},,Fertilizers,31059090,5,Bag,100,120,TRUE",
            f"5,EXIST-{suffix},Existing Seed {suffix},Fertilizers,31059090,5,Kg,999,999,TRUE",
        ]
    ).encode("utf-8")

    prev_resp = api_client.post(
        "/api/inventory/products/import/upload-preview",
        headers=headers,
        files={"file": (f"catalog_{suffix}.csv", csv_body, "text/csv")},
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()
    summary = prev["summary"]
    rows_by_sl = {r["source_serial_no"]: r for r in prev["rows"]}

    assert summary["total_rows"] == 5
    assert summary["invalid_count"] == 2
    assert summary["new_clean_count"] == 1
    assert summary["new_review_required_count"] == 1
    assert summary["matched_existing_count"] == 1

    assert rows_by_sl[1]["action"] == "CREATE"
    assert rows_by_sl[1]["review_required"] is False
    assert rows_by_sl[2]["action"] == "CREATE"
    assert rows_by_sl[2]["review_required"] is True
    assert rows_by_sl[3]["action"] == "INVALID"
    assert any("GST Rate" in e for e in rows_by_sl[3]["invalid_reasons"])
    assert any("cannot be negative" in e for e in rows_by_sl[3]["invalid_reasons"])
    assert rows_by_sl[4]["action"] == "INVALID"
    assert any("Product Name" in e for e in rows_by_sl[4]["invalid_reasons"])
    assert rows_by_sl[5]["action"] == "SKIP_EXISTING"

    custom_rows = [
        {
            "source_serial_no": r["source_serial_no"],
            "requested_sku": r["target_sku"],
            "original_description": r["original_description"],
            "hsn_sac": r["hsn_sac"],
            "gst_rate": r["gst_rate"],
            "historical_qty": r["historical_qty"],
            "original_unit": r["original_unit"],
            "rate_incl_tax": r["rate_incl_tax"],
            "rate_excl_tax": r["rate_excl_tax"],
            "source_amount": r["source_amount"],
            "handwritten_selling_price": r["handwritten_selling_price"],
            "suggested_category": r["target_category_name"],
            "is_tax_inclusive": r["is_tax_inclusive"],
            "validation_errors": r["invalid_reasons"],
        }
        for r in prev["rows"]
    ]

    # Commit excluding review-flagged rows -> creates ONLY Sl. 1; skips review, invalid, existing
    c1 = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={
            "source": "custom",
            "source_document": f"catalog_{suffix}.csv",
            "rows": custom_rows,
            "confirmed": True,
            "include_review_rows": False,
        },
    )
    assert c1.status_code == 200, c1.text
    r1 = c1.json()
    assert r1["created_count"] == 1
    assert r1["skipped_review_count"] == 1
    assert r1["skipped_invalid_count"] == 2
    assert r1["skipped_existing_count"] == 1

    # Commit WITH review-flagged rows enabled -> creates ONLY Sl. 2; preserves Sl. 1 & 5, keeps 0 opening stock
    c2 = api_client.post(
        "/api/inventory/products/import/commit",
        headers=headers,
        json={
            "source": "custom",
            "source_document": f"catalog_{suffix}.csv",
            "rows": custom_rows,
            "confirmed": True,
            "include_review_rows": True,
        },
    )
    assert c2.status_code == 200, c2.text
    r2 = c2.json()
    assert r2["created_count"] == 1
    assert r2["skipped_existing_count"] == 2
    assert r2["skipped_invalid_count"] == 2

    # Verify zero opening stock & existing product not overwritten
    existing_prod = db_session.scalar(select(Product).where(Product.sku == f"EXIST-{suffix}"))
    assert existing_prod is not None
    assert existing_prod.default_purchase_price == Decimal("100.0000")
    assert existing_prod.default_sale_price == Decimal("150.0000")
    for sku in (f"CLN-{suffix}", f"REV-{suffix}"):
        p = db_session.scalar(select(Product).where(Product.sku == sku))
        assert p is not None
        bal = db_session.scalar(select(InventoryBalance).where(InventoryBalance.product_id == p.id))
        assert bal is not None and bal.quantity_on_hand == Decimal("0.000")
