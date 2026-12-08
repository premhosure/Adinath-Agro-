"""Comprehensive PostgreSQL integration tests for the complete Billing module."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import seed_standard_permissions, seed_standard_roles
from app.db.session import get_db
from app.main import app
from app.models.accounting import Account, JournalEntry
from app.models.auth import User, UserRole
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    ProductBatch,
    StockMovement,
)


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
    username = f"bill_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Billing {role_name.title()}",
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


def _receive_stock_via_grn(
    api_client: TestClient,
    headers: dict[str, str],
    *,
    supplier_id: str,
    product_id: str,
    qty: str,
    uom: str,
    unit_cost: str,
    batch_number: str | None = None,
    expiry_date: str | None = None,
) -> dict:
    po = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=headers,
        json={
            "supplier_id": supplier_id,
            "order_date": date.today().isoformat(),
            "items": [
                {
                    "product_id": product_id,
                    "entered_uom": uom,
                    "ordered_qty": qty,
                    "unit_price": unit_cost,
                }
            ],
        },
    )
    assert po.status_code == 201, po.text
    po_data = po.json()
    po_item_id = po_data["items"][0]["id"]

    app_resp = api_client.post(
        f"/api/purchasing/purchase-orders/{po_data['id']}/approve",
        headers=headers,
    )
    assert app_resp.status_code == 200, app_resp.text

    grn = api_client.post(
        "/api/purchasing/grns",
        headers=headers,
        json={
            "purchase_order_id": po_data["id"],
            "receipt_date": date.today().isoformat(),
            "items": [
                {
                    "po_item_id": po_item_id,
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


def test_customers_invoice_snapshots_permissions_gst_credit_and_print(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify shop settings, customer CRUD, GST intra/inter-state, snapshots, RBAC overrides, reversal, and print."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    # Configure store state_code = 29 & GSTIN cleanly
    shop_upd = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={
            "shop_name": "ADINATH AGRO SERVICE",
            "gstin": "29AABCA1234F1Z5",
            "state_code": "29",
            "phone": "+91 90000 11111",
            "address": "Ugar Khurd, Belagavi, Karnataka",
            "invoice_prefix": f"BILL{suffix[:3]}",
            "next_invoice_number": 10,
            "enable_round_off": True,
        },
    )
    assert shop_upd.status_code == 200, shop_upd.text
    assert shop_upd.json()["state_code"] == "29"

    # Category & UOM product: base_uom='kg', sales_uom='bag' (50 kg), default_sale_price=10.00/kg -> 500.00/bag, GST 18%
    cat_id = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Agro Inputs {suffix}"},
    ).json()["id"]

    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"UREA-{suffix}",
            "name": f"Urea Gold {suffix}",
            "category_id": cat_id,
            "hsn_sac_code": "31021000",
            "base_uom": "kg",
            "sales_uom": "bag",
            "sales_uom_factor": "50",
            "gst_rate": "18.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "8.0000",
            "default_sale_price": "10.0000",
        },
    ).json()

    # Create intra-state customer (State 29) & inter-state customer (State 27)
    cust_ka = api_client.post(
        "/api/billing/customers",
        headers=staff_headers,
        json={
            "name": f"Ramesh KA {suffix}",
            "phone": "9888811111",
            "state_code": "29",
            "customer_category": "RETAIL",
            "credit_limit": "500.00",
            "payment_terms": "Net 15 Days",
        },
    )
    assert cust_ka.status_code == 201, cust_ka.text
    ka_id = cust_ka.json()["id"]

    cust_mh = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={
            "name": f"Suresh MH {suffix}",
            "gstin": f"27AAACB{suffix[:4]}F1Z2" if len(suffix) >= 4 else None,
            "state_code": "27",
            "customer_category": "WHOLESALE",
            "credit_limit": "0.00",
        },
    )
    # Note random hex suffix in PAN needs letters/digits specifically; pass clean valid GSTIN or state_code=27
    if cust_mh.status_code != 201:
        cust_mh = api_client.post(
            "/api/billing/customers",
            headers=owner_headers,
            json={
                "name": f"Suresh MH {suffix}",
                "state_code": "27",
                "customer_category": "WHOLESALE",
                "credit_limit": "0.00",
            },
        )
    assert cust_mh.status_code == 201, cust_mh.text
    mh_id = cust_mh.json()["id"]

    # Staff cannot override price or apply discount -> 403
    assert (
        api_client.post(
            "/api/billing/invoices",
            headers=staff_headers,
            json={
                "customer_id": ka_id,
                "items": [
                    {
                        "product_id": prod["id"],
                        "entered_uom": "bag",
                        "quantity": "1",
                        "unit_price": "450.00",
                    }
                ],
            },
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            "/api/billing/invoices",
            headers=staff_headers,
            json={
                "customer_id": ka_id,
                "invoice_discount_amount": "10.00",
                "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "1"}],
            },
        ).status_code
        == 403
    )

    # Owner creates draft intra-state invoice using 2 bags (= 100 kg), price 500/bag, discount 50, invoice discount 50
    # Base = 1000 - 50 - 50 = 900 taxable; CGST 9% = 81, SGST 9% = 81 -> Grand Total = 1062.00
    draft = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": ka_id,
            "invoice_discount_amount": "50.00",
            "post_immediately": False,
            "items": [
                {
                    "product_id": prod["id"],
                    "entered_uom": "bag",
                    "quantity": "2",
                    "discount_amount": "50.00",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    d = draft.json()
    assert d["financial_status"] == "DRAFT"
    assert d["supply_type"] == "INTRA_STATE"
    assert d["subtotal_taxable"] == "950.00"
    assert d["cgst_total"] == "81.00"
    assert d["sgst_total"] == "81.00"
    assert d["igst_total"] == "0.00"
    assert d["grand_total"] == "1062.00"
    assert "One Thousand Sixty Two Only" in d["amount_in_words"]
    assert d["items"][0]["base_quantity"] == "100.000"
    assert Decimal(d["items"][0]["catalog_unit_price"]) == Decimal("500.0000")

    # Posting without override exceeds credit limit 500 -> 422
    fail_post = api_client.post(
        f"/api/billing/invoices/{d['id']}/post",
        headers=staff_headers,
        json={"override_credit_limit": False},
    )
    assert fail_post.status_code == 422

    # Staff trying to override credit limit -> 403
    assert (
        api_client.post(
            f"/api/billing/invoices/{d['id']}/post",
            headers=staff_headers,
            json={"override_credit_limit": True},
        ).status_code
        == 403
    )

    # Owner posts with credit override -> 200 POSTED, stock STILL 0.000 (not delivered yet!)
    posted = api_client.post(
        f"/api/billing/invoices/{d['id']}/post",
        headers=owner_headers,
        json={"override_credit_limit": True},
    )
    assert posted.status_code == 200, posted.text
    p = posted.json()
    assert p["financial_status"] == "POSTED"
    assert p["payment_status"] == "UNPAID"
    assert p["delivery_status"] == "NOT_DELIVERED"
    assert p["outstanding_amount"] == "1062.00"
    assert p["override_credit_limit"] is True

    # Verify historical price & product name snapshots remain immutable when product master is edited
    upd_prod = api_client.patch(
        f"/api/inventory/products/{prod['id']}",
        headers=owner_headers,
        json={"name": f"Renamed Urea {suffix}", "default_sale_price": "25.0000"},
    )
    assert upd_prod.status_code == 200

    reloaded_inv = api_client.get(f"/api/billing/invoices/{d['id']}", headers=owner_headers).json()
    assert reloaded_inv["items"][0]["product_name_snapshot"] == f"Urea Gold {suffix}"
    assert Decimal(reloaded_inv["items"][0]["unit_price"]) == Decimal("500.0000")

    # Referenced product cannot be deleted -> 409
    assert (
        api_client.delete(f"/api/inventory/products/{prod['id']}", headers=owner_headers).status_code
        == 409
    )

    # Inter-state invoice uses IGST = 18%, CGST/SGST = 0
    mh_inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": mh_id,
            "post_immediately": True,
            "items": [
                {
                    "product_id": prod["id"],
                    "entered_uom": "kg",
                    "quantity": "10",
                    "unit_price": "10.00",
                }
            ],
        },
    )
    assert mh_inv.status_code == 201, mh_inv.text
    mi = mh_inv.json()
    assert mi["supply_type"] == "INTER_STATE"
    assert mi["cgst_total"] == "0.00"
    assert mi["sgst_total"] == "0.00"
    assert mi["igst_total"] == "18.00"
    assert mi["grand_total"] == "118.00"

    # Reversing MH invoice works cleanly for owner, blocked for staff
    assert (
        api_client.post(
            f"/api/billing/invoices/{mi['id']}/reverse",
            headers=staff_headers,
            json={"reason": "Customer cancelled order"},
        ).status_code
        == 403
    )
    rev_resp = api_client.post(
        f"/api/billing/invoices/{mi['id']}/reverse",
        headers=owner_headers,
        json={"reason": "Order cancelled prior to dispatch"},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["financial_status"] == "REVERSED"
    assert rev_resp.json()["outstanding_amount"] == "0.00"

    # Print data includes live shop settings + invoice snapshots
    print_resp = api_client.get(f"/api/billing/invoices/{d['id']}/print", headers=owner_headers)
    assert print_resp.status_code == 200
    pr = print_resp.json()
    assert pr["shop"]["gstin"] == "29AABCA1234F1Z5"
    assert pr["invoice"]["invoice_number"] == p["invoice_number"]

    # Dashboard summary shows active sales data
    dash = api_client.get("/api/dashboard/summary", headers=owner_headers).json()
    assert dash["sales_module_available"] is True
    assert Decimal(dash["today_sales"]) >= Decimal("1062.00")
    assert Decimal(dash["outstanding_customer_balances"]) >= Decimal("1062.00")


def test_progressive_fefo_delivery_expiry_negative_stock_and_cogs_journal(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify invoice posting doesn't deduct stock, progressive deliveries deduct FEFO batches, reject expired/negative stock, and post COGS journal."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Coromandel {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"PEST-{suffix}",
            "name": f"Bio Neem {suffix}",
            "base_uom": "bottle",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "12.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "150.0000",
        },
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Farmer FEFO {suffix}"},
    ).json()

    # Receive Batch EARLY (+20 days expiry, 3 bottles @ 100) and Batch LATE (+180 days expiry, 5 bottles @ 120)
    # Combined qty = 8 bottles, total value = 300 + 600 = 900 -> WAC = 112.5000
    early_exp = (date.today() + timedelta(days=20)).isoformat()
    late_exp = (date.today() + timedelta(days=180)).isoformat()
    _receive_stock_via_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="3",
        uom="bottle",
        unit_cost="100.00",
        batch_number=f"B-EARLY-{suffix}",
        expiry_date=early_exp,
    )
    _receive_stock_via_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="5",
        uom="bottle",
        unit_cost="120.00",
        batch_number=f"B-LATE-{suffix}",
        expiry_date=late_exp,
    )

    # Also add an expired batch directly in DB for expired-batch rejection check
    exp_batch = ProductBatch(
        product_id=uuid.UUID(prod["id"]),
        batch_number=f"B-EXP-{suffix}",
        expiry_date=date.today() - timedelta(days=2),
        is_active=True,
    )
    db_session.add(exp_batch)
    db_session.flush()
    db_session.add(
        BatchInventoryBalance(
            product_id=uuid.UUID(prod["id"]),
            batch_id=exp_batch.id,
            quantity_on_hand=Decimal("4.000"),
            reserved_quantity=Decimal("0.000"),
            weighted_avg_cost=Decimal("90.0000"),
            total_inventory_value=Decimal("360.00"),
            version=1,
        )
    )
    inv_bal = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod["id"]))
    )
    inv_bal.quantity_on_hand = Decimal("12.000")
    inv_bal.total_inventory_value = Decimal("1260.00")
    inv_bal.weighted_avg_cost = Decimal("105.0000")
    db_session.commit()

    # Post invoice for 8 bottles — must NOT deduct stock yet!
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bottle", "quantity": "8"}],
        },
    ).json()
    inv_item_id = inv["items"][0]["id"]
    bal_after_post = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod["id"]))
    )
    assert bal_after_post.quantity_on_hand == Decimal("12.000")

    # Explicit expired batch delivery must be rejected cleanly (422)
    exp_reject = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [
                {
                    "invoice_item_id": inv_item_id,
                    "delivered_qty": "1",
                    "batch_id": str(exp_batch.id),
                }
            ],
        },
    )
    assert exp_reject.status_code == 422

    # Excess delivery (> 8 invoiced) must be rejected (422)
    excess_reject = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [{"invoice_item_id": inv_item_id, "delivered_qty": "9"}],
        },
    )
    assert excess_reject.status_code == 422

    # Progressive Delivery #1: deliver 5 bottles -> FEFO skips B-EXP, consumes all 3 of B-EARLY then 2 of B-LATE!
    del1 = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [{"invoice_item_id": inv_item_id, "delivered_qty": "5"}],
        },
    )
    assert del1.status_code == 201, del1.text
    d1 = del1.json()
    assert len(d1["items"]) == 2
    assert d1["items"][0]["batch_number"] == f"B-EARLY-{suffix}"
    assert Decimal(d1["items"][0]["delivered_base_qty"]) == Decimal("3.000")
    assert d1["items"][1]["batch_number"] == f"B-LATE-{suffix}"
    assert Decimal(d1["items"][1]["delivered_base_qty"]) == Decimal("2.000")
    assert Decimal(d1["total_cogs_value"]) == Decimal("525.00")

    # Invoice shows PARTIALLY_DELIVERED while payment remains UNPAID
    inv_mid = api_client.get(f"/api/billing/invoices/{inv['id']}", headers=owner_headers).json()
    assert inv_mid["delivery_status"] == "PARTIALLY_DELIVERED"
    assert inv_mid["payment_status"] == "UNPAID"
    assert inv_mid["items"][0]["delivered_base_quantity"] == "5.000"
    assert inv_mid["items"][0]["pending_base_quantity"] == "3.000"

    # COGS Journal posted for Delivery #1 (Debit 5100 COGS, Credit 1200 Inventory)
    je = db_session.scalar(
        select(JournalEntry).where(JournalEntry.id == uuid.UUID(d1["journal_entry_id"]))
    )
    assert je is not None
    assert je.source_type == "SALES_DELIVERY"
    assert je.total_debit == Decimal("525.00")
    assert je.total_credit == Decimal("525.00")

    # Progressive Delivery #2: complete remaining 3 bottles -> DELIVERED!
    del2 = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [{"invoice_item_id": inv_item_id, "delivered_qty": "3"}],
        },
    )
    assert del2.status_code == 201, del2.text
    inv_done = api_client.get(f"/api/billing/invoices/{inv['id']}", headers=owner_headers).json()
    assert inv_done["delivery_status"] == "DELIVERED"
    assert inv_done["payment_status"] == "UNPAID"

    # Attempting to deliver non-expired goods when only B-EXP remains -> rejected (negative / expired stock check)
    inv2 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bottle", "quantity": "2"}],
        },
    ).json()
    expired_only_reject = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv2["id"],
            "items": [{"invoice_item_id": inv2["items"][0]["id"], "delivered_qty": "2"}],
        },
    )
    assert expired_only_reject.status_code == 422


def test_split_payment_offline_upi_confirmation_and_customer_advances(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify split payments, offline UPI non-settlement rule, confirmation journal, and unallocated advance allocation."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"SEED-{suffix}",
            "name": f"Cotton Hybrid {suffix}",
            "base_uom": "pkt",
            "gst_rate": "0.00",
            "default_sale_price": "500.0000",
        },
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Pay Tester {suffix}"},
    ).json()

    # Invoice for 2 pkts @ 500 = 1000.00
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "pkt", "quantity": "2"}],
        },
    ).json()

    # Record split payment by staff: Leg 1 CASH 400.00 + Leg 2 offline UPI 600.00
    split_resp = api_client.post(
        "/api/billing/receipts/split",
        headers=staff_headers,
        json={
            "customer_id": cust["id"],
            "invoice_id": inv["id"],
            "legs": [
                {"payment_mode": "CASH", "amount": "400.00"},
                {"payment_mode": "UPI", "amount": "600.00", "reference_number": "UTR-OFFLINE-1"},
            ],
        },
    )
    assert split_resp.status_code == 201, split_resp.text
    cash_rec, upi_rec = split_resp.json()

    # Cash settles immediately; offline UPI MUST stay PENDING_VERIFICATION and NOT settle receivable!
    assert cash_rec["settlement_status"] == "CONFIRMED"
    assert upi_rec["settlement_status"] == "PENDING_VERIFICATION"
    assert upi_rec["is_offline_entry"] is True

    inv_mid = api_client.get(f"/api/billing/invoices/{inv['id']}", headers=owner_headers).json()
    assert inv_mid["amount_received"] == "400.00"
    assert inv_mid["outstanding_amount"] == "600.00"
    assert inv_mid["payment_status"] == "PARTIAL"

    # Staff cannot confirm offline UPI settlement -> 403
    assert (
        api_client.post(
            f"/api/billing/receipts/{upi_rec['id']}/confirm",
            headers=staff_headers,
        ).status_code
        == 403
    )

    # Owner confirms offline UPI -> invoice settles fully to PAID and posts Bank/AR journal
    conf = api_client.post(
        f"/api/billing/receipts/{upi_rec['id']}/confirm",
        headers=owner_headers,
    )
    assert conf.status_code == 200, conf.text
    assert conf.json()["settlement_status"] == "CONFIRMED"

    inv_paid = api_client.get(f"/api/billing/invoices/{inv['id']}", headers=owner_headers).json()
    assert inv_paid["amount_received"] == "1000.00"
    assert inv_paid["outstanding_amount"] == "0.00"
    assert inv_paid["payment_status"] == "PAID"

    # Second invoice 750.00 + unallocated Cash Advance 1000.00 -> allocate 750.00 leaving 250.00 advance
    inv2 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "items": [
                {
                    "product_id": prod["id"],
                    "entered_uom": "pkt",
                    "quantity": "1.5",
                }
            ],
        },
    ).json()
    assert inv2["grand_total"] == "750.00"

    adv = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "payment_mode": "CASH",
            "total_amount": "1000.00",
            "notes": "Crop advance deposit",
            "allocations": [],
        },
    )
    assert adv.status_code == 201
    adv_data = adv.json()
    assert adv_data["unallocated_amount"] == "1000.00"

    alloc = api_client.post(
        f"/api/billing/receipts/{adv_data['id']}/allocate",
        headers=owner_headers,
        json={"allocations": [{"invoice_id": inv2["id"], "allocated_amount": "750.00"}]},
    )
    assert alloc.status_code == 200, alloc.text
    assert alloc.json()["allocated_amount"] == "750.00"
    assert alloc.json()["unallocated_amount"] == "250.00"

    hist = api_client.get(f"/api/billing/customers/{cust['id']}/history", headers=owner_headers).json()
    assert hist["customer"]["outstanding_balance"] == "0.00"
    assert hist["customer"]["unallocated_advance"] == "250.00"


def test_billing_idempotency_replay_for_invoice_delivery_and_receipts(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Idempotency-Key header + body replay returns existing records and rejects payload mismatch."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Idem Sup {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"IDEM-{suffix}",
            "name": f"Idem Crop {suffix}",
            "base_uom": "bag",
            "gst_rate": "5.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "200.0000",
        },
    ).json()
    _receive_stock_via_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="10",
        uom="bag",
        unit_cost="100.00",
    )
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Idem Buyer {suffix}"},
    ).json()

    inv_key = f"inv-{uuid.uuid4().hex}"
    inv_payload = {
        "customer_id": cust["id"],
        "post_immediately": True,
        "idempotency_key": inv_key,
        "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "2"}],
    }
    r1 = api_client.post(
        "/api/billing/invoices",
        headers={**owner_headers, "Idempotency-Key": inv_key},
        json=inv_payload,
    )
    assert r1.status_code == 201, r1.text
    r2 = api_client.post(
        "/api/billing/invoices",
        headers={**owner_headers, "Idempotency-Key": inv_key},
        json=inv_payload,
    )
    assert r2.status_code == 201, r2.text
    assert r1.json()["id"] == r2.json()["id"]
    assert r1.json()["invoice_number"] == r2.json()["invoice_number"]

    # Different payload reusing the same Idempotency-Key must be rejected cleanly with 409
    mismatch = api_client.post(
        "/api/billing/invoices",
        headers={**owner_headers, "Idempotency-Key": inv_key},
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "idempotency_key": inv_key,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "3"}],
        },
    )
    assert mismatch.status_code == 409

    inv_data = r1.json()
    del_key = f"del-{uuid.uuid4().hex}"
    del_payload = {
        "invoice_id": inv_data["id"],
        "idempotency_key": del_key,
        "items": [{"invoice_item_id": inv_data["items"][0]["id"], "delivered_qty": "2"}],
    }
    d1 = api_client.post(
        "/api/billing/deliveries",
        headers={**owner_headers, "Idempotency-Key": del_key},
        json=del_payload,
    )
    assert d1.status_code == 201, d1.text
    d2 = api_client.post(
        "/api/billing/deliveries",
        headers={**owner_headers, "Idempotency-Key": del_key},
        json=del_payload,
    )
    assert d2.status_code == 201, d2.text
    assert d1.json()["id"] == d2.json()["id"]

    rec_key = f"rec-{uuid.uuid4().hex}"
    rec_payload = {
        "customer_id": cust["id"],
        "payment_mode": "CASH",
        "total_amount": inv_data["grand_total"],
        "idempotency_key": rec_key,
        "allocations": [{"invoice_id": inv_data["id"], "allocated_amount": inv_data["grand_total"]}],
    }
    p1 = api_client.post(
        "/api/billing/receipts",
        headers={**owner_headers, "Idempotency-Key": rec_key},
        json=rec_payload,
    )
    assert p1.status_code == 201, p1.text
    p2 = api_client.post(
        "/api/billing/receipts",
        headers={**owner_headers, "Idempotency-Key": rec_key},
        json=rec_payload,
    )
    assert p2.status_code == 201, p2.text
    assert p1.json()["id"] == p2.json()["id"]
    assert p1.json()["receipt_number"] == p2.json()["receipt_number"]
