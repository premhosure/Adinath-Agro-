"""PostgreSQL integration tests for centralized Application Settings validation & transaction guards."""

from collections.abc import Generator
import uuid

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
from app.models.billing import ShopSettings


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as tc:
            yield tc
    finally:
        app.dependency_overrides.pop(get_db, None)


def _create_user_headers(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    username = f"cfg_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Config {role_name.title()}",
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
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_settings_validation_checklist_gstin_sequence_and_preservation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    owner_headers = _create_user_headers(db_session, api_client, "owner")
    staff_headers = _create_user_headers(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:5].upper()

    # 1. RBAC: unauthenticated 401, staff 403, owner 200
    assert api_client.get("/api/billing/shop-settings/validation").status_code == 401
    assert api_client.get("/api/billing/shop-settings/validation", headers=staff_headers).status_code == 403

    # 2. Missing GSTIN with valid state code flags Missing without overwriting fields
    upd_no_gstin = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={
            "shop_name": "ADINATH AGRO SERVICE TEST",
            "address": "Ugar Khurd Main Road, Belagavi 591316",
            "phone": "9876543210",
            "email": "shop@adinathagro.com",
            "gstin": None,
            "state_code": "29",
            "invoice_prefix": f"SV{suffix[:3]}",
            "next_invoice_number": 10,
            "print_size": "A4",
            "print_format": "Standard A4",
        },
    )
    assert upd_no_gstin.status_code == 200, upd_no_gstin.text
    val1 = api_client.get("/api/billing/shop-settings/validation", headers=owner_headers).json()
    by_key = {item["key"]: item for item in val1["items"]}
    assert by_key["shop_name"]["status"] == "Valid"
    assert by_key["shop_state"]["status"] == "Valid"
    assert "Karnataka" in by_key["shop_state"]["message"]
    assert by_key["shop_gstin"]["status"] == "Missing"
    assert by_key["shop_currency"]["status"] == "Valid"
    assert by_key["fin_payment_accounts"]["status"] in {"Valid", "Requires verification"}
    assert val1["can_post_transactions"] is True

    # 3. Invalid state/GSTIN combination rejected + non-INR currency rejected + valid preservation check
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"state_code": "59"},
        ).status_code
        == 422
    )
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"gstin": "29AABCA1234F1Z5", "state_code": "27"},
        ).status_code
        == 422
    )
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"currency_code": "USD"},
        ).status_code
        == 422
    )

    # Save valid Karnataka GSTIN, then partial update of state_code='27' alone must also fail against stored GSTIN
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"gstin": "29AABCA1234F1Z5", "state_code": "29"},
        ).status_code
        == 200
    )
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"state_code": "27"},
        ).status_code
        == 422
    )
    # Partial update preserving untouched fields
    partial_ok = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={"owner_name": "Verified Owner"},
    )
    assert partial_ok.status_code == 200
    assert partial_ok.json()["gstin"] == "29AABCA1234F1Z5"
    assert partial_ok.json()["phone"] == "9876543210"
    assert partial_ok.json()["address"] == "Ugar Khurd Main Road, Belagavi 591316"

    # Active FY + Bank Account + valid GSTIN produces Valid across Shop/GST/Invoice items
    api_client.post("/api/fiscal-years", headers=owner_headers, json={"indian_start_year": 2088, "status": "ACTIVE"})
    val2 = api_client.get("/api/billing/shop-settings/validation", headers=owner_headers).json()
    by_key2 = {item["key"]: item for item in val2["items"]}
    assert by_key2["shop_gstin"]["status"] == "Valid"
    assert by_key2["inv_gst_policy"]["status"] == "Valid"
    assert by_key2["fin_gst_accounts"]["status"] == "Valid"
    assert by_key2["fin_core_accounts"]["status"] == "Valid"

    # 4. Invoice numbering prevents duplicate/overlapping sequence reset
    cat = api_client.post("/api/inventory/categories", headers=owner_headers, json={"name": f"CfgCat {suffix}"}).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={"sku": f"CFG-{suffix}", "name": f"CfgProd {suffix}", "category_id": cat["id"], "base_uom": "Unit", "default_purchase_price": "50.00", "default_sale_price": "100.00", "gst_rate": "18.00"},
    ).json()
    cust = api_client.post("/api/billing/customers", headers=owner_headers, json={"name": f"CfgCust {suffix}", "state_code": "29"}).json()
    inv1 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={"customer_id": cust["id"], "invoice_date": "2088-05-10", "post_immediately": True, "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "1", "unit_price": "100.00"}]},
    )
    assert inv1.status_code == 201, inv1.text
    inv_no = inv1.json()["invoice_number"]
    assert inv_no.endswith("-0010")

    # Trying to roll next_invoice_number back to 10 (or 5) must fail with 422
    rollback_seq = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={"next_invoice_number": 10},
    )
    assert rollback_seq.status_code == 422
    assert "duplicate" in rollback_seq.text.lower() or "conflicts" in rollback_seq.text.lower()


def test_transaction_blocking_for_invalid_mandatory_settings_and_payment_mappings(
    api_client: TestClient,
    db_session: Session,
) -> None:
    owner_headers = _create_user_headers(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:5].upper()

    api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={"shop_name": "ADINATH AGRO TEST", "gstin": "29AABCA1234F1Z5", "state_code": "29"},
    )
    api_client.post("/api/fiscal-years", headers=owner_headers, json={"indian_start_year": 2089, "status": "ACTIVE"})
    cat = api_client.post("/api/inventory/categories", headers=owner_headers, json={"name": f"BlkCat {suffix}"}).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={"sku": f"BLK-{suffix}", "name": f"BlkProd {suffix}", "category_id": cat["id"], "base_uom": "Unit", "default_purchase_price": "50.00", "default_sale_price": "100.00", "gst_rate": "18.00"},
    ).json()
    cust = api_client.post("/api/billing/customers", headers=owner_headers, json={"name": f"BlkCust {suffix}", "state_code": "29"}).json()

    # Create a DRAFT invoice first (should succeed), plus a POSTED invoice for payment tests
    draft_inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={"customer_id": cust["id"], "invoice_date": "2089-05-10", "post_immediately": False, "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "2", "unit_price": "100.00"}]},
    ).json()
    posted_inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={"customer_id": cust["id"], "invoice_date": "2089-05-11", "post_immediately": True, "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "2", "unit_price": "100.00"}]},
    ).json()

    # 1. Missing/inactive Cash payment account (1010) -> checklist flags Invalid & Cash receipt blocked (422)
    cash_acc = db_session.scalar(select(Account).where(Account.code == "1010"))
    assert cash_acc is not None
    cash_acc.is_active = False
    db_session.commit()

    val_bad_cash = api_client.get("/api/billing/shop-settings/validation", headers=owner_headers).json()
    assert val_bad_cash["can_post_transactions"] is False
    pay_item = next(i for i in val_bad_cash["items"] if i["key"] == "fin_payment_accounts")
    assert pay_item["status"] == "Invalid"

    bad_cash_rec = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2089-05-11",
            "payment_mode": "CASH",
            "total_amount": "50.00",
            "allocations": [{"invoice_id": posted_inv["id"], "allocated_amount": "50.00"}],
        },
    )
    assert bad_cash_rec.status_code == 422
    assert "1010" in bad_cash_rec.text or "inactive" in bad_cash_rec.text.lower()

    # Unrelated liveness health endpoint still responds 200 cleanly
    assert api_client.get("/api/health").status_code == 200

    # Restore 1010 -> receipt succeeds
    cash_acc.is_active = True
    db_session.commit()
    ok_cash_rec = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2089-05-11",
            "payment_mode": "CASH",
            "total_amount": "50.00",
            "allocations": [{"invoice_id": posted_inv["id"], "allocated_amount": "50.00"}],
        },
    )
    assert ok_cash_rec.status_code == 201, ok_cash_rec.text

    # 2. Corrupt/mismatched ShopSettings GSTIN vs state_code blocks posting draft invoice cleanly
    shop_row = db_session.scalar(select(ShopSettings).limit(1))
    assert shop_row is not None
    shop_row.state_code = "27"  # mismatched against stored gstin "29AABCA1234F1Z5"
    db_session.commit()

    blocked_post = api_client.post(
        f"/api/billing/invoices/{draft_inv['id']}/post",
        headers=owner_headers,
        json={"override_credit_limit": False},
    )
    assert blocked_post.status_code == 422
    assert "mismatch" in blocked_post.text.lower() or "conflicts" in blocked_post.text.lower()

    # Restore state_code='29', deactivate Output CGST (2310) -> invoice posting still blocked cleanly
    shop_row.state_code = "29"
    cgst_acc = db_session.scalar(select(Account).where(Account.code == "2310"))
    assert cgst_acc is not None
    cgst_acc.is_active = False
    db_session.commit()

    blocked_gst_acc = api_client.post(
        f"/api/billing/invoices/{draft_inv['id']}/post",
        headers=owner_headers,
        json={"override_credit_limit": False},
    )
    assert blocked_gst_acc.status_code == 422
    assert "2310" in blocked_gst_acc.text
