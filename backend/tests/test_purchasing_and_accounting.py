"""Comprehensive integration tests for RBAC, Accounting, Suppliers, POs, GRNs, and WAC."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.seeds import seed_standard_permissions, seed_standard_roles
from app.db.session import get_db
from app.main import app
from app.models.accounting import Account
from app.models.auth import User, UserRole
from app.models.inventory import BatchInventoryBalance, InventoryBalance, ProductBatch, StockMovement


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
    username = f"test_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Test {role_name.title()}",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=roles[role_name].id, assigned_by_user_id=user.id))
    db_session.commit()

    resp = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return user, {"Authorization": f"Bearer {token}"}


def test_rbac_permissions_and_expired_jwt_rejection(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify RBAC permission enforcement for staff/accountant/owner and expired JWT 401."""
    staff_user, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")

    # Staff can view inventory & categories but cannot create categories or access accounting
    assert api_client.get("/api/inventory/categories", headers=staff_headers).status_code == 200
    assert (
        api_client.post(
            "/api/inventory/categories",
            headers=staff_headers,
            json={"name": f"ForbiddenCat {uuid.uuid4().hex[:6]}"},
        ).status_code
        == 403
    )
    assert api_client.get("/api/accounting/accounts", headers=staff_headers).status_code == 403

    # Accountant can access accounting, cannot create suppliers/products
    assert api_client.get("/api/accounting/accounts", headers=acct_headers).status_code == 200
    assert (
        api_client.post(
            "/api/purchasing/suppliers",
            headers=acct_headers,
            json={"name": "Unauthorized Supplier"},
        ).status_code
        == 403
    )
    assert api_client.get("/api/inventory/categories", headers=owner_headers).status_code == 200

    # Expired JWT token must be rejected with 401 Unauthorized
    settings = get_settings()
    expired_token = jwt.encode(
        {
            "sub": str(staff_user.id),
            "username": staff_user.username,
            "roles": ["staff"],
            "jti": str(uuid.uuid4()),
            "iss": settings.JWT_ISSUER,
            "aud": settings.JWT_AUDIENCE,
            "iat": 1_000_000,
            "exp": 1_000_060,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    assert (
        api_client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {expired_token}"},
        ).status_code
        == 401
    )


def test_accounting_balanced_immutable_reversal_bank_and_petty_cash(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify balanced journals, unbalanced rejection, immutability, reversal, bank & petty cash."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")

    acc_resp = api_client.get("/api/accounting/accounts", headers=owner_headers)
    assert acc_resp.status_code == 200
    accounts_by_code = {a["code"]: a for a in acc_resp.json()}
    assert "1200" in accounts_by_code
    assert "2150" in accounts_by_code

    cash_id = accounts_by_code["1010"]["id"]
    expense_id = accounts_by_code["5200"]["id"]

    # Unbalanced journal rejected with 422
    unbalanced = api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": date.today().isoformat(),
            "description": "Unbalanced test",
            "lines": [
                {"account_id": expense_id, "debit_amount": "500.00"},
                {"account_id": cash_id, "credit_amount": "450.00"},
            ],
        },
    )
    assert unbalanced.status_code == 422

    # Post balanced journal
    balanced = api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": date.today().isoformat(),
            "description": "Shop electricity payment",
            "auto_post": True,
            "lines": [
                {"account_id": expense_id, "debit_amount": "500.00"},
                {"account_id": cash_id, "credit_amount": "500.00"},
            ],
        },
    )
    assert balanced.status_code == 201
    je = balanced.json()
    assert je["status"] == "POSTED"
    assert je["total_debit"] == "500.00"
    assert je["total_credit"] == "500.00"

    # Immutable posted journal cannot be deleted or re-posted
    assert (
        api_client.delete(f"/api/accounting/journals/{je['id']}", headers=owner_headers).status_code
        == 409
    )

    # Reverse posted journal
    rev_resp = api_client.post(
        f"/api/accounting/journals/{je['id']}/reverse",
        headers=owner_headers,
        json={"reason": "Entered on wrong date"},
    )
    assert rev_resp.status_code == 201
    rev = rev_resp.json()
    assert rev["source_type"] == "REVERSAL"
    assert rev["reversal_of_entry_id"] == je["id"]

    orig_after = api_client.get(f"/api/accounting/journals/{je['id']}", headers=owner_headers).json()
    assert orig_after["status"] == "REVERSED"

    # Bank account & transactions
    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={
            "account_name": f"SBI Current {uuid.uuid4().hex[:5]}",
            "bank_name": "State Bank of India",
            "opening_balance": "1000.00",
        },
    )
    assert bank.status_code == 201
    bank_id = bank.json()["id"]

    dep = api_client.post(
        f"/api/accounting/bank-accounts/{bank_id}/transactions",
        headers=owner_headers,
        json={
            "transaction_date": date.today().isoformat(),
            "transaction_type": "DEPOSIT",
            "amount": "500.00",
            "counter_account_id": cash_id,
            "description": "Cash deposit",
        },
    )
    assert dep.status_code == 201
    assert dep.json()["journal_entry_id"] is not None

    # Petty cash prohibits negative balance
    fund = api_client.post(
        "/api/accounting/petty-cash-funds",
        headers=owner_headers,
        json={"name": f"Counter Petty {uuid.uuid4().hex[:5]}", "float_limit": "2000.00"},
    )
    assert fund.status_code == 201
    fund_id = fund.json()["id"]

    overdraw = api_client.post(
        f"/api/accounting/petty-cash-funds/{fund_id}/transactions",
        headers=owner_headers,
        json={
            "transaction_date": date.today().isoformat(),
            "transaction_type": "DISBURSEMENT",
            "amount": "100.00",
            "counter_account_id": expense_id,
            "description": "Should fail empty fund",
        },
    )
    assert overdraw.status_code == 422

    assert (
        api_client.post(
            f"/api/accounting/petty-cash-funds/{fund_id}/transactions",
            headers=owner_headers,
            json={
                "transaction_date": date.today().isoformat(),
                "transaction_type": "REPLENISHMENT",
                "amount": "500.00",
                "counter_account_id": cash_id,
                "description": "Initial float",
            },
        ).status_code
        == 201
    )


def test_purchasing_wac_batches_partial_multiple_grns_and_grni_journal(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full E2E Purchasing + Partial/Multiple GRNs + Exact WAC (50 & 60 -> 55) + GRNI."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()
    today = date.today()

    # Ensure seeded agricultural categories exist from migration 0004
    cats = api_client.get("/api/inventory/categories", headers=owner_headers).json()
    cat_names = {c["name"] for c in cats}
    assert "Fertilizers" in cat_names
    fert_cat_id = next(c["id"] for c in cats if c["name"] == "Fertilizers")

    # Create non-batch product for classic WAC 100@50 + 100@60 => 55 test (with UOM conversion)
    wac_prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"WAC-{suffix}",
            "name": f"Potash MOP {suffix}",
            "description": "Agricultural MOP fertilizer",
            "category_id": fert_cat_id,
            "base_uom": "kg",
            "purchase_uom": "bag",
            "purchase_uom_factor": "50",
            "default_purchase_uom": "bag",
            "gst_rate": "0.00",
            "default_purchase_price": "2500.0000",
            "default_sale_price": "2800.0000",
            "min_stock_level": "10",
        },
    ).json()

    # Create batch+expiry tracked product
    batch_prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"BAT-{suffix}",
            "name": f"Bio Fungicide {suffix}",
            "category_id": fert_cat_id,
            "base_uom": "bottle",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "0.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "140.0000",
            "min_stock_level": "5",
        },
    ).json()

    # Selling price edit writes SellingPriceHistory cleanly
    edit_price = api_client.patch(
        f"/api/inventory/products/{wac_prod['id']}",
        headers=owner_headers,
        json={"default_sale_price": "2850.0000", "price_change_reason": "Seasonal rate"},
    )
    assert edit_price.status_code == 200
    hist = api_client.get(
        f"/api/inventory/products/{wac_prod['id']}/price-history", headers=owner_headers
    ).json()
    assert len(hist["selling_history"]) == 1
    assert hist["selling_history"][0]["old_selling_price"] == "2800.0000"
    assert hist["selling_history"][0]["new_selling_price"] == "2850.0000"

    # Negative stock constraint check at PostgreSQL level
    bal_row = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == wac_prod["id"])
    )
    assert bal_row is not None
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            bal_row.quantity_on_hand = Decimal("-1.000")
            db_session.flush()

    # Invalid GSTIN rejected, duplicate GSTIN rejected
    assert (
        api_client.post(
            "/api/purchasing/suppliers",
            headers=owner_headers,
            json={"name": "Bad GSTIN", "gstin": "INVALID123"},
        ).status_code
        == 422
    )

    gstin_digits = f"{uuid.uuid4().int % 10000:04d}"
    gstin_unique = f"29ABCDE{gstin_digits}F1Z5"
    sup1 = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={
            "name": f"Agro Wholesalers {suffix}",
            "business_name": "Agro Wholesale Pvt Ltd",
            "contact_person": "Ramesh",
            "phone": "+919876543210",
            "gstin": gstin_unique,
            "payment_terms": "Net 30",
        },
    ).json()
    assert sup1["state_code"] == "29"

    sup2 = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Secondary Vendor {suffix}"},
    ).json()

    assert (
        api_client.post(
            "/api/purchasing/suppliers",
            headers=owner_headers,
            json={"name": "Dup GSTIN", "gstin": gstin_unique},
        ).status_code
        == 409
    )

    # Associate multiple suppliers with preferred flag switching cleanly
    sp2 = api_client.post(
        f"/api/purchasing/suppliers/{sup2['id']}/products",
        headers=owner_headers,
        json={
            "product_id": wac_prod["id"],
            "purchase_uom": "kg",
            "agreed_price": "52.00",
            "is_preferred": True,
        },
    )
    assert sp2.status_code == 201
    sp1 = api_client.post(
        f"/api/purchasing/suppliers/{sup1['id']}/products",
        headers=owner_headers,
        json={
            "product_id": wac_prod["id"],
            "purchase_uom": "bag",
            "agreed_price": "2500.00",
            "is_preferred": True,
        },
    )
    assert sp1.status_code == 201
    linked = api_client.get(
        f"/api/purchasing/products/{wac_prod['id']}/suppliers", headers=owner_headers
    ).json()
    assert len(linked) == 2
    assert sum(1 for row in linked if row["is_preferred"]) == 1
    assert next(row for row in linked if row["is_preferred"])["supplier_id"] == sup1["id"]

    # Create PO #1: 4 bags (= 200 kg via 50 factor) at Rs 2500/bag (= Rs 50/kg!) + 10 bottles @ Rs 100
    po1 = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup1["id"],
            "po_date": today.isoformat(),
            "expected_delivery_date": (today + timedelta(days=3)).isoformat(),
            "items": [
                {
                    "product_id": wac_prod["id"],
                    "entered_uom": "bag",
                    "ordered_qty": "4",
                    "unit_price": "2500.00",
                },
                {
                    "product_id": batch_prod["id"],
                    "entered_uom": "bottle",
                    "ordered_qty": "10",
                    "unit_price": "100.00",
                },
            ],
        },
    ).json()
    assert po1["status"] == "DRAFT"
    po1_wac_line = next(i for i in po1["items"] if i["product_id"] == wac_prod["id"])
    po1_batch_line = next(i for i in po1["items"] if i["product_id"] == batch_prod["id"])
    assert Decimal(po1_wac_line["uom_factor"]) == Decimal("50")
    assert Decimal(po1_wac_line["ordered_base_qty"]) == Decimal("200")
    assert Decimal(po1_wac_line["base_unit_cost"]) == Decimal("50")

    # Cannot post GRN before PO approval
    assert (
        api_client.post(
            "/api/purchasing/grns",
            headers=owner_headers,
            json={
                "purchase_order_id": po1["id"],
                "items": [{"po_item_id": po1_wac_line["id"], "received_qty": "1"}],
            },
        ).status_code
        == 409
    )

    # Staff cannot approve PO; Owner can approve
    assert (
        api_client.post(f"/api/purchasing/purchase-orders/{po1['id']}/approve", headers=staff_headers).status_code
        == 403
    )
    approved_po1 = api_client.post(
        f"/api/purchasing/purchase-orders/{po1['id']}/approve", headers=owner_headers
    ).json()
    assert approved_po1["status"] == "APPROVED"

    # Partial GRN #1: receive 2 bags (= 100 kg @ Rs 50 = Rs 5000) + 10 bottles (reject missing batch/expired!)
    assert (
        api_client.post(
            "/api/purchasing/grns",
            headers=owner_headers,
            json={
                "purchase_order_id": po1["id"],
                "receipt_date": today.isoformat(),
                "items": [{"po_item_id": po1_batch_line["id"], "received_qty": "5"}],
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/purchasing/grns",
            headers=owner_headers,
            json={
                "purchase_order_id": po1["id"],
                "receipt_date": today.isoformat(),
                "items": [
                    {
                        "po_item_id": po1_batch_line["id"],
                        "received_qty": "5",
                        "batch_number": "EXP-OLD",
                        "expiry_date": (today - timedelta(days=1)).isoformat(),
                    }
                ],
            },
        ).status_code
        == 422
    )

    idem_key = f"grn-idem-{suffix}"
    grn1_payload = {
        "purchase_order_id": po1["id"],
        "receipt_date": today.isoformat(),
        "supplier_invoice_no": f"DC-{suffix}-1",
        "items": [
            {
                "po_item_id": po1_wac_line["id"],
                "entered_uom": "bag",
                "received_qty": "2",
            },
            {
                "po_item_id": po1_batch_line["id"],
                "entered_uom": "bottle",
                "received_qty": "10",
                "batch_number": f"LOT-{suffix}",
                "manufacture_date": (today - timedelta(days=30)).isoformat(),
                "expiry_date": (today + timedelta(days=365)).isoformat(),
            },
        ],
    }
    grn1_resp = api_client.post(
        "/api/purchasing/grns",
        headers={**owner_headers, "Idempotency-Key": idem_key},
        json=grn1_payload,
    )
    assert grn1_resp.status_code == 201
    grn1 = grn1_resp.json()
    assert grn1["total_received_value"] == "6000.00"  # 100*50 + 10*100

    # Idempotency replay returns same GRN without double-posting stock
    grn1_replay = api_client.post(
        "/api/purchasing/grns",
        headers={**owner_headers, "Idempotency-Key": idem_key},
        json=grn1_payload,
    )
    assert grn1_replay.status_code == 201
    assert grn1_replay.json()["id"] == grn1["id"]

    # Check PO status is PARTIALLY_RECEIVED and cancel is blocked
    po1_mid = api_client.get(f"/api/purchasing/purchase-orders/{po1['id']}", headers=owner_headers).json()
    assert po1_mid["status"] == "PARTIALLY_RECEIVED"
    assert (
        api_client.post(
            f"/api/purchasing/purchase-orders/{po1['id']}/cancel",
            headers=owner_headers,
            json={"reason": "Too late"},
        ).status_code
        == 409
    )

    # Excess receipt (> remaining 2 bags) rejected with 422
    assert (
        api_client.post(
            "/api/purchasing/grns",
            headers=owner_headers,
            json={
                "purchase_order_id": po1["id"],
                "items": [{"po_item_id": po1_wac_line["id"], "received_qty": "3"}],
            },
        ).status_code
        == 422
    )

    # Second PO #2 at Rs 60/kg (100 kg @ Rs 60/kg -> Rs 6000) to verify WAC 100@50 + 100@60 = 55!
    po2 = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup2["id"],
            "po_date": today.isoformat(),
            "items": [
                {
                    "product_id": wac_prod["id"],
                    "entered_uom": "kg",
                    "ordered_qty": "100",
                    "unit_price": "60.00",
                }
            ],
        },
    ).json()
    api_client.post(f"/api/purchasing/purchase-orders/{po2['id']}/approve", headers=owner_headers)
    grn2 = api_client.post(
        "/api/purchasing/grns",
        headers=owner_headers,
        json={
            "purchase_order_id": po2["id"],
            "receipt_date": today.isoformat(),
            "items": [{"po_item_id": po2["items"][0]["id"], "received_qty": "100"}],
        },
    ).json()
    assert grn2["total_received_value"] == "6000.00"

    # Verify PO #2 moved to FULLY_RECEIVED
    po2_after = api_client.get(f"/api/purchasing/purchase-orders/{po2['id']}", headers=owner_headers).json()
    assert po2_after["status"] == "FULLY_RECEIVED"

    # Verify exact WAC = 55.0000 and total value = 11000.00 on product
    wac_prod_after = api_client.get(f"/api/inventory/products/{wac_prod['id']}", headers=owner_headers).json()
    assert Decimal(wac_prod_after["quantity_on_hand"]) == Decimal("200.000")
    assert Decimal(wac_prod_after["weighted_avg_cost"]) == Decimal("55.0000")
    assert Decimal(wac_prod_after["total_inventory_value"]) == Decimal("11000.00")

    # Verify batch stock consistency for batch_prod
    batches = api_client.get(
        f"/api/inventory/products/{batch_prod['id']}/batches", headers=owner_headers
    ).json()
    assert len(batches) == 1
    assert Decimal(batches[0]["quantity_on_hand"]) == Decimal("10.000")

    # Verify GRN-to-GRNI balanced double-entry journal
    je = api_client.get(
        f"/api/accounting/journals/{grn1['journal_entry_id']}", headers=owner_headers
    ).json()
    assert je["status"] == "POSTED"
    assert je["source_type"] == "GRN"
    assert je["total_debit"] == "6000.00"
    assert je["total_credit"] == "6000.00"
    codes_amounts = {(line["account_code"], line["debit_amount"], line["credit_amount"]) for line in je["lines"]}
    assert ("1200", "6000.00", "0.00") in codes_amounts
    assert ("2150", "0.00", "6000.00") in codes_amounts

    # Verify Dashboard surfaces live today_purchases and recent_purchases
    dash = api_client.get("/api/dashboard/summary", headers=owner_headers).json()
    assert Decimal(dash["today_purchases"]) >= Decimal("12000.00")
    assert any(p["grn_id"] == grn2["id"] for p in dash["recent_purchases"])

    # Draft PO can still be cancelled cleanly
    po_cancel = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup1["id"],
            "po_date": today.isoformat(),
            "items": [{"product_id": wac_prod["id"], "entered_uom": "kg", "ordered_qty": "5", "unit_price": "50.00"}],
        },
    ).json()
    cancelled = api_client.post(
        f"/api/purchasing/purchase-orders/{po_cancel['id']}/cancel",
        headers=owner_headers,
        json={"reason": "No longer needed"},
    ).json()
    assert cancelled["status"] == "CANCELLED"
