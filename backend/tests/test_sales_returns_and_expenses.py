"""PostgreSQL integration tests for Sales Returns, Credit Notes, Refunds, and Operating Expenses."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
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
from app.models.accounting import BankAccount, JournalEntry
from app.models.auth import User, UserRole
from app.models.governance import AccountingPeriod, DocumentSequence, FiscalYear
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
    username = f"sr_exp_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"QA {role_name.title()}",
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


def _receive_stock(
    api_client: TestClient,
    headers: dict[str, str],
    *,
    supplier_id: str,
    product_id: str,
    qty: str,
    uom: str,
    unit_price: str,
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
            "receipt_date": date.today().isoformat(),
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


def test_sales_returns_validation_dispositions_snapshots_wac_and_refunds(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Cover partial/full returns, excess/undelivered guards, batch/expiry checks, restock/quarantine/damaged, refunds/credits, and balanced GL journals."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    # Configure store state 29 cleanly
    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={
                "shop_name": "ADINATH AGRO SERVICE",
                "state_code": "29",
                "enable_round_off": True,
            },
        ).status_code
        == 200
    )

    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"SR Supplier {suffix}"},
    ).json()

    prod_fert = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"SR-FERT-{suffix}",
            "name": f"NPK Return Test {suffix}",
            "base_uom": "bag",
            "track_batch": True,
            "track_expiry": True,
            "gst_rate": "12.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "400.0000",
            "default_sale_price": "500.0000",
        },
    ).json()

    # Receive 10 bags @ cost 400 (batch B-GOOD) and 4 bags in batch B-EXP (initially future expiry)
    good_exp = (date.today() + timedelta(days=120)).isoformat()
    temp_exp = (date.today() + timedelta(days=30)).isoformat()
    _receive_stock(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod_fert["id"],
        qty="10",
        uom="bag",
        unit_price="400.00",
        batch_number=f"B-GOOD-{suffix}",
        expiry_date=good_exp,
    )
    _receive_stock(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod_fert["id"],
        qty="4",
        uom="bag",
        unit_price="360.00",
        batch_number=f"B-SOON-{suffix}",
        expiry_date=temp_exp,
    )

    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"SR Buyer {suffix}", "state_code": "29"},
    ).json()

    # Create a DRAFT invoice first and verify return creation against DRAFT is rejected (422)
    draft_inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": False,
            "items": [{"product_id": prod_fert["id"], "entered_uom": "bag", "quantity": "8"}],
        },
    ).json()
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": draft_inv["id"],
                "reason": "Draft check",
                "items": [{"invoice_item_id": draft_inv["items"][0]["id"], "return_qty": "1"}],
            },
        ).status_code
        == 422
    )

    # Post invoice for 8 bags @ 500 = 4000 taxable + 12% GST (240 CGST + 240 SGST) = 4480.00
    inv = api_client.post(
        f"/api/billing/invoices/{draft_inv['id']}/post",
        headers=owner_headers,
        json={"override_credit_limit": True},
    ).json()
    inv_item_id = inv["items"][0]["id"]
    assert inv["grand_total"] == "4480.00"

    # Attempt return before ANY delivery (0 delivered) -> rejected 422!
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv["id"],
                "reason": "Undelivered reject",
                "items": [{"invoice_item_id": inv_item_id, "return_qty": "1"}],
            },
        ).status_code
        == 422
    )

    # Deliver only 6 out of 8 bags (FEFO picks all 4 B-SOON + 2 B-GOOD!)
    deliv = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "items": [{"invoice_item_id": inv_item_id, "delivered_qty": "6"}],
        },
    )
    assert deliv.status_code == 201, deliv.text
    deliv_items = deliv.json()["items"]
    batch_soon_id = next(d["batch_id"] for d in deliv_items if f"B-SOON-{suffix}" in (d["batch_number"] or ""))
    batch_good_id = next(d["batch_id"] for d in deliv_items if f"B-GOOD-{suffix}" in (d["batch_number"] or ""))

    # Mark B-SOON as expired AFTER delivery to simulate returning an expired batch!
    soon_batch_obj = db_session.scalar(select(ProductBatch).where(ProductBatch.id == uuid.UUID(batch_soon_id)))
    soon_batch_obj.expiry_date = date.today() - timedelta(days=1)
    db_session.commit()

    # Edit product master sale price & name to prove historical invoice/return GST & price snapshots never change!
    assert (
        api_client.patch(
            f"/api/inventory/products/{prod_fert['id']}",
            headers=owner_headers,
            json={"default_sale_price": "999.0000", "gst_rate": "18.00"},
        ).status_code
        == 200
    )

    # Excess return against delivered qty (7 > 6 delivered) -> rejected 422
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv["id"],
                "reason": "Too many",
                "items": [
                    {
                        "invoice_item_id": inv_item_id,
                        "return_qty": "7",
                        "batch_id": batch_good_id,
                    }
                ],
            },
        ).status_code
        == 422
    )

    # Missing batch on batch-tracked product -> rejected 422
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv["id"],
                "reason": "Missing batch",
                "items": [{"invoice_item_id": inv_item_id, "return_qty": "1"}],
            },
        ).status_code
        == 422
    )

    # Attempt RESTOCK on expired batch B-SOON -> rejected 422!
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv["id"],
                "reason": "Expired goods returned",
                "items": [
                    {
                        "invoice_item_id": inv_item_id,
                        "return_qty": "1",
                        "batch_id": batch_soon_id,
                        "disposition": "RESTOCK",
                    }
                ],
            },
        ).status_code
        == 422
    )

    # Staff can create DRAFT return but CANNOT post (403)
    draft_sr = api_client.post(
        "/api/billing/returns",
        headers=staff_headers,
        json={
            "invoice_id": inv["id"],
            "reason": "Customer returning 2 good bags & 1 expired quarantine bag",
            "post_immediately": False,
            "items": [
                {
                    "invoice_item_id": inv_item_id,
                    "return_qty": "2",
                    "batch_id": batch_good_id,
                    "disposition": "RESTOCK",
                },
                {
                    "invoice_item_id": inv_item_id,
                    "return_qty": "1",
                    "batch_id": batch_soon_id,
                    "disposition": "QUARANTINE",
                },
            ],
        },
    )
    assert draft_sr.status_code == 201, draft_sr.text
    sr_id = draft_sr.json()["id"]
    assert draft_sr.json()["status"] == "DRAFT"
    assert (
        api_client.post(f"/api/billing/returns/{sr_id}/post", headers=staff_headers, json={}).status_code
        == 403
    )

    # Snapshot preservation check: 3 bags @ original 500 = 1500 taxable + 12% GST (90+90) = 1680.00!
    assert draft_sr.json()["subtotal_taxable"] == "1500.00"
    assert draft_sr.json()["cgst_total"] == "90.00"
    assert draft_sr.json()["sgst_total"] == "90.00"
    assert draft_sr.json()["total_return_amount"] == "1680.00"

    bal_before_post = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod_fert["id"]))
    )
    sellable_before = bal_before_post.quantity_on_hand

    # Owner posts return with Idempotency-Key
    post_key = f"srp-{uuid.uuid4().hex}"
    posted_sr = api_client.post(
        f"/api/billing/returns/{sr_id}/post",
        headers={**owner_headers, "Idempotency-Key": post_key},
        json={"idempotency_key": post_key},
    )
    assert posted_sr.status_code == 200, posted_sr.text
    sr = posted_sr.json()
    assert sr["status"] == "POSTED"
    assert sr["credit_note_number"].startswith("CN-")

    # Re-posting the same posted return MUST fail with 409 (duplicate return posting prevention)
    assert (
        api_client.post(f"/api/billing/returns/{sr_id}/post", headers=owner_headers, json={}).status_code
        == 409
    )

    # Inventory verification: ONLY the 2 RESTOCK bags increased sellable qty (not the 1 QUARANTINE bag!)
    # Wait: total_return_cost used original issue WAC (NOT 500 selling price!)
    db_session.expire_all()
    bal_after_post = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod_fert["id"]))
    )
    assert bal_after_post.quantity_on_hand == sellable_before + Decimal("2.000")
    assert bal_after_post.quarantined_quantity == Decimal("1.000")
    restocked_line = next(it for it in sr["items"] if it["disposition"] == "RESTOCK")
    assert Decimal(restocked_line["restored_wac_unit_cost"]) < Decimal("500.0000")

    # Stock Movements recorded accurately
    movs = list(
        db_session.scalars(
            select(StockMovement).where(StockMovement.reference_id == uuid.UUID(sr_id))
        ).all()
    )
    assert {m.movement_type for m in movs} == {"RETURN_IN", "RETURN_QUARANTINE"}

    # Check balanced journals (Return Revenue+GST vs 2210, AND Inventory vs COGS)
    ret_je = db_session.scalar(select(JournalEntry).where(JournalEntry.id == uuid.UUID(sr["return_journal_entry_id"])))
    cogs_je = db_session.scalar(select(JournalEntry).where(JournalEntry.id == uuid.UUID(sr["cogs_journal_entry_id"])))
    assert ret_je.total_debit == ret_je.total_credit == Decimal("1680.00")
    assert cogs_je.total_debit == cogs_je.total_credit == Decimal(sr["restocked_inventory_value"])

    # Remaining eligible returnable qty on invoice = 6 - 3 = 3 bags (on B-SOON only!)
    elig = api_client.get(
        f"/api/billing/returns/eligible-invoices/{inv['id']}", headers=owner_headers
    ).json()
    assert Decimal(elig["lines"][0]["eligible_base_qty"]) == Decimal("3.000")

    # Trying to return 4 bags fails 422, returning exact 3 remaining bags as DAMAGED completes full delivered return!
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv["id"],
                "post_immediately": True,
                "reason": "Too much",
                "items": [
                    {
                        "invoice_item_id": inv_item_id,
                        "return_qty": "4",
                        "batch_id": batch_soon_id,
                        "disposition": "DAMAGED",
                    }
                ],
            },
        ).status_code
        == 422
    )
    damaged_sr = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "post_immediately": True,
            "reason": "Remaining 3 bags torn in rain",
            "items": [
                {
                    "invoice_item_id": inv_item_id,
                    "return_qty": "3",
                    "batch_id": batch_soon_id,
                    "disposition": "DAMAGED",
                }
            ],
        },
    )
    assert damaged_sr.status_code == 201, damaged_sr.text
    # Sellable qty MUST NOT increase for DAMAGED!
    db_session.expire_all()
    bal_after_dmg = db_session.scalar(
        select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod_fert["id"]))
    )
    assert bal_after_dmg.quantity_on_hand == sellable_before + Decimal("2.000")
    assert bal_after_dmg.damaged_quantity == Decimal("3.000")

    # Customer refunds & credits against first return (1680.00 unsettled):
    # 1) Create a Bank Account and issue partial BANK_REFUND 400.00 + CASH_REFUND 280.00
    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={"account_name": f"KVG Bank {suffix}", "bank_name": "KVG", "opening_balance": "5000.00"},
    ).json()
    rf1 = api_client.post(
        "/api/billing/refunds",
        headers=owner_headers,
        json={
            "sales_return_id": sr_id,
            "settlement_type": "BANK_REFUND",
            "bank_account_id": bank["id"],
            "amount": "400.00",
            "reference_number": "NEFT-771",
        },
    )
    assert rf1.status_code == 201, rf1.text

    # 2) Credit 500.00 directly against open invoice AR balance
    rf2 = api_client.post(
        "/api/billing/refunds",
        headers=owner_headers,
        json={
            "sales_return_id": sr_id,
            "settlement_type": "CREDIT_TO_INVOICE",
            "target_invoice_id": inv["id"],
            "amount": "500.00",
        },
    )
    assert rf2.status_code == 201, rf2.text
    inv_after_credit = api_client.get(f"/api/billing/invoices/{inv['id']}", headers=owner_headers).json()
    assert inv_after_credit["credit_note_applied"] == "500.00"
    assert inv_after_credit["outstanding_amount"] == "3980.00"

    # 3) Excess refund (> remaining 780.00) rejected 422
    assert (
        api_client.post(
            "/api/billing/refunds",
            headers=owner_headers,
            json={
                "sales_return_id": sr_id,
                "settlement_type": "CASH_REFUND",
                "amount": "800.00",
            },
        ).status_code
        == 422
    )

    # 4) Settle remaining 780.00 as FUTURE_ADVANCE_CREDIT -> customer unallocated advance increases by 780.00!
    rf3 = api_client.post(
        "/api/billing/refunds",
        headers=owner_headers,
        json={
            "sales_return_id": sr_id,
            "settlement_type": "FUTURE_ADVANCE_CREDIT",
            "amount": "780.00",
        },
    )
    assert rf3.status_code == 201, rf3.text
    sr_settled = api_client.get(f"/api/billing/returns/{sr_id}", headers=owner_headers).json()
    assert sr_settled["refund_status"] == "SETTLED"
    assert sr_settled["unsettled_amount"] == "0.00"

    cust_hist = api_client.get(
        f"/api/billing/customers/{cust['id']}/history", headers=owner_headers
    ).json()
    assert cust_hist["customer"]["unallocated_advance"] == "780.00"


def test_sales_return_controlled_reversal_and_period_lock(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify reversing an unsettled sales return restores stock/journals, and closed periods reject posting."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    sup = api_client.post("/api/purchasing/suppliers", headers=owner_headers, json={"name": f"RevSup {suffix}"}).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"REV-{suffix}",
            "name": f"Seed Rev {suffix}",
            "base_uom": "pkt",
            "gst_rate": "5.00",
            "default_purchase_price": "100.0000",
            "default_sale_price": "150.0000",
        },
    ).json()
    _receive_stock(
        api_client, owner_headers, supplier_id=sup["id"], product_id=prod["id"],
        qty="5", uom="pkt", unit_price="100.00"
    )
    cust = api_client.post("/api/billing/customers", headers=owner_headers, json={"name": f"RevCust {suffix}"}).json()
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "pkt", "quantity": "3"}],
        },
    ).json()
    api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={"invoice_id": inv["id"], "items": [{"invoice_item_id": inv["items"][0]["id"], "delivered_qty": "3"}]},
    )

    sr = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "post_immediately": True,
            "reason": "Wrong seed variety",
            "items": [{"invoice_item_id": inv["items"][0]["id"], "return_qty": "2", "disposition": "RESTOCK"}],
        },
    ).json()
    bal_mid = db_session.scalar(select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod["id"])))
    assert bal_mid.quantity_on_hand == Decimal("4.000")

    rev = api_client.post(
        f"/api/billing/returns/{sr['id']}/reverse",
        headers=owner_headers,
        json={"reason": "Customer kept original seeds"},
    )
    assert rev.status_code == 200, rev.text
    assert rev.json()["status"] == "REVERSED"

    db_session.expire_all()
    bal_after = db_session.scalar(select(InventoryBalance).where(InventoryBalance.product_id == uuid.UUID(prod["id"])))
    assert bal_after.quantity_on_hand == Decimal("2.000")

    # Closed accounting period & DocumentSequence governance verification
    fy = FiscalYear(
        name=f"FY-QA-{suffix}",
        start_date=date(date.today().year, 1, 1),
        end_date=date(date.today().year, 12, 31),
        status="OPEN",
    )
    db_session.add(fy)
    db_session.flush()
    period = AccountingPeriod(
        fiscal_year_id=fy.id,
        name=f"Period-{suffix}",
        start_date=date(date.today().year, 1, 1),
        end_date=date(date.today().year, 12, 31),
        status="OPEN",
    )
    db_session.add(period)
    db_session.add(
        DocumentSequence(
            document_type="EXPENSE",
            fiscal_year_id=fy.id,
            prefix="EXPSEQ",
            next_number=1,
            padding_length=4,
            is_active=True,
        )
    )
    db_session.commit()

    # DocumentSequence drives numbering when active FY sequence exists
    cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()
    seq_exp = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "category_id": cats[0]["id"],
            "paid_to": "Governance Vendor",
            "description": "Sequence test expense",
            "post_immediately": True,
            "items": [{"description": "Test charge", "quantity": "1", "unit_price": "100.00"}],
        },
    )
    assert seq_exp.status_code == 201, seq_exp.text
    assert seq_exp.json()["expense_number"].startswith("EXPSEQ-")

    # Closing the accounting period blocks new postings/returns
    period.status = "CLOSED"
    db_session.commit()
    blocked_sr = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv["id"],
            "reason": "Closed period check",
            "items": [{"invoice_item_id": inv["items"][0]["id"], "return_qty": "1"}],
        },
    )
    assert blocked_sr.status_code == 422
    blocked_exp = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "category_id": cats[0]["id"],
            "paid_to": "Blocked Vendor",
            "description": "Closed period expense",
            "items": [{"description": "Blocked charge", "quantity": "1", "unit_price": "50.00"}],
        },
    )
    assert blocked_exp.status_code == 422


def test_expenses_categories_calculations_payments_journals_immutability_and_idempotency(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Cover expense categories, deletion guard, GST ITC vs non-ITC split, draft edit, immutability, multi-payments, duplicate guard, and journals."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    # 1. Seeded 11 expense categories exist & can create/edit custom category
    cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()
    assert len(cats) >= 11
    cat_names = {c["name"] for c in cats}
    for expected in ("Rent", "Electricity", "Employee Salaries", "Transportation", "Bank Charges"):
        assert expected in cat_names

    expense_accs = [
        a for a in api_client.get("/api/accounting/accounts", headers=owner_headers).json()
        if a["account_type"] == "EXPENSE"
    ]
    new_cat = api_client.post(
        "/api/expenses/categories",
        headers=owner_headers,
        json={
            "name": f"Cold Storage {suffix}",
            "account_id": expense_accs[0]["id"],
            "default_gst_rate": "18.00",
        },
    )
    assert new_cat.status_code == 201, new_cat.text
    custom_cat_id = new_cat.json()["id"]

    # 2. Staff can create Draft expense with multi-lines (FIXED + PERCENT discount + explicit ITC vs non-ITC GST),
    # cannot post (403)
    draft_resp = api_client.post(
        "/api/expenses",
        headers=staff_headers,
        json={
            "category_id": custom_cat_id,
            "paid_to": "Belagavi Logistics",
            "description": "Cold storage & freight charge",
            "reference_number": f"BILL-{suffix}",
            "supply_type": "INTRA_STATE",
            "is_itc_eligible": False,
            "items": [
                {
                    "description": "Freight charges",
                    "quantity": "2",
                    "unit_price": "500.00",
                    "discount_type": "PERCENT",
                    "discount_value": "10.00",
                    "gst_rate": "18.00",
                    "is_itc_eligible": True,
                },
                {
                    "description": "Hamali unloading",
                    "quantity": "1",
                    "unit_price": "200.00",
                    "discount_type": "FIXED",
                    "discount_value": "20.00",
                    "gst_rate": "5.00",
                    "is_itc_eligible": False,
                },
            ],
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    exp = draft_resp.json()
    # Line 1: 1000 - 10% (100) = 900 + 162 GST (81+81 ITC) = 1062
    # Line 2: 200 - 20 = 180 + 9 GST (non-ITC capitalized into expense!) = 189
    assert exp["taxable_amount"] == "1080.00"
    assert exp["discount_total"] == "120.00"
    assert exp["itc_eligible_gst_amount"] == "162.00"
    assert exp["non_itc_gst_amount"] == "9.00"
    assert exp["total_amount"] == "1251.00"
    assert exp["outstanding_amount"] == "1251.00"

    assert (
        api_client.post(f"/api/expenses/{exp['id']}/post", headers=staff_headers, json={}).status_code
        == 403
    )

    # 3. Draft editing allowed before posting
    upd_draft = api_client.patch(
        f"/api/expenses/{exp['id']}",
        headers=staff_headers,
        json={"paid_to": "Belagavi Agro Freight Pvt Ltd"},
    )
    assert upd_draft.status_code == 200
    assert upd_draft.json()["paid_to"] == "Belagavi Agro Freight Pvt Ltd"

    # Referenced category cannot be deleted (409), only deactivated
    assert (
        api_client.delete(f"/api/expenses/categories/{custom_cat_id}", headers=owner_headers).status_code
        == 409
    )

    # 4. Owner posts expense with Idempotency-Key -> creates balanced EXPENSE journal!
    post_key = f"epost-{uuid.uuid4().hex}"
    posted = api_client.post(
        f"/api/expenses/{exp['id']}/post",
        headers={**owner_headers, "Idempotency-Key": post_key},
        json={"idempotency_key": post_key},
    )
    assert posted.status_code == 200, posted.text
    p = posted.json()
    assert p["status"] == "POSTED"

    # Duplicate post rejected 409, posted edit rejected 409, and posted DELETE rejected 409 (immutability!)
    assert api_client.post(f"/api/expenses/{exp['id']}/post", headers=owner_headers, json={}).status_code == 409
    assert (
        api_client.patch(
            f"/api/expenses/{exp['id']}",
            headers=owner_headers,
            json={"paid_to": "Silent Edit Blocked"},
        ).status_code
        == 409
    )
    assert (
        api_client.delete(f"/api/expenses/{exp['id']}", headers=owner_headers).status_code == 409
    )

    # Draft creation and deletion allowed with audit logging
    discard_draft = api_client.post(
        "/api/expenses",
        headers=staff_headers,
        json={
            "category_id": custom_cat_id,
            "paid_to": "Disposable Vendor",
            "description": "Mistaken draft expense",
            "items": [{"description": "Mistake item", "quantity": "1", "unit_price": "100.00"}],
        },
    ).json()
    del_draft_resp = api_client.delete(
        f"/api/expenses/{discard_draft['id']}", headers=staff_headers
    )
    assert del_draft_resp.status_code == 204
    assert (
        api_client.get(f"/api/expenses/{discard_draft['id']}", headers=owner_headers).status_code
        == 404
    )

    je = api_client.get(f"/api/accounting/journals/{p['journal_entry_id']}", headers=owner_headers).json()
    assert Decimal(je["total_debit"]) == Decimal(je["total_credit"]) == Decimal("1251.00")
    je_by_code = {line["account_code"]: line for line in je["lines"]}
    assert je_by_code["1310"]["debit_amount"] == "81.00"
    assert je_by_code["1320"]["debit_amount"] == "81.00"
    assert je_by_code["2120"]["credit_amount"] == "1251.00"

    # 5. Multiple partial payments (Cash 500 + Bank 751) with Idempotency-Key duplicate prevention!
    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={"account_name": f"Exp Bank {suffix}", "bank_name": "SBI", "opening_balance": "10000.00"},
    ).json()

    pay_key1 = f"ep1-{uuid.uuid4().hex}"
    pay1_body = {"expense_id": exp["id"], "payment_mode": "CASH", "amount": "500.00", "idempotency_key": pay_key1}
    pay1 = api_client.post(
        "/api/expenses/payments",
        headers={**owner_headers, "Idempotency-Key": pay_key1},
        json=pay1_body,
    )
    assert pay1.status_code == 201, pay1.text
    # Replay same payment idempotency key returns identical payment (no duplicate payment!)
    pay1_replay = api_client.post(
        "/api/expenses/payments",
        headers={**owner_headers, "Idempotency-Key": pay_key1},
        json=pay1_body,
    )
    assert pay1_replay.status_code == 201
    assert pay1.json()["id"] == pay1_replay.json()["id"]

    mid_exp = api_client.get(f"/api/expenses/{exp['id']}", headers=owner_headers).json()
    assert mid_exp["paid_amount"] == "500.00"
    assert mid_exp["outstanding_amount"] == "751.00"
    assert mid_exp["payment_status"] == "PARTIAL"

    # Overpayment rejected 422
    assert (
        api_client.post(
            "/api/expenses/payments",
            headers=owner_headers,
            json={"expense_id": exp["id"], "payment_mode": "CASH", "amount": "800.00"},
        ).status_code
        == 422
    )

    pay2 = api_client.post(
        "/api/expenses/payments",
        headers=owner_headers,
        json={
            "expense_id": exp["id"],
            "payment_mode": "BANK",
            "bank_account_id": bank["id"],
            "amount": "751.00",
            "reference_number": "UTR-EXP-99",
        },
    )
    assert pay2.status_code == 201, pay2.text
    paid_exp = api_client.get(f"/api/expenses/{exp['id']}", headers=owner_headers).json()
    assert paid_exp["paid_amount"] == "1251.00"
    assert paid_exp["outstanding_amount"] == "0.00"
    assert paid_exp["payment_status"] == "PAID"

    # Full payment directly on a posted expense + duplicate reference rejection check + search/date/status filters
    full_exp = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "category_id": custom_cat_id,
            "paid_to": f"UPI Pump Agency {suffix}",
            "description": "Generator fuel purchase",
            "post_immediately": True,
            "items": [{"description": "Diesel 10L", "quantity": "10", "unit_price": "95.00"}],
        },
    ).json()
    assert full_exp["outstanding_amount"] == "950.00"
    half_pay = api_client.post(
        "/api/expenses/payments",
        headers=owner_headers,
        json={
            "expense_id": full_exp["id"],
            "payment_mode": "UPI",
            "amount": "450.00",
            "reference_number": f"UPI-DUP-{suffix}",
        },
    )
    assert half_pay.status_code == 201, half_pay.text
    # Reusing the same active payment reference on the same expense must be rejected (409)
    dup_ref_resp = api_client.post(
        "/api/expenses/payments",
        headers=owner_headers,
        json={
            "expense_id": full_exp["id"],
            "payment_mode": "UPI",
            "amount": "500.00",
            "reference_number": f"upi-dup-{suffix.lower()}",
        },
    )
    assert dup_ref_resp.status_code == 409

    # Settle exact remaining balance -> PAID & outstanding 0.00
    full_pay_rest = api_client.post(
        "/api/expenses/payments",
        headers=owner_headers,
        json={
            "expense_id": full_exp["id"],
            "payment_mode": "OTHER",
            "amount": "500.00",
            "reference_number": f"OTH-SETTLE-{suffix}",
        },
    )
    assert full_pay_rest.status_code == 201, full_pay_rest.text
    settled_full = api_client.get(f"/api/expenses/{full_exp['id']}", headers=owner_headers).json()
    assert settled_full["payment_status"] == "PAID"
    assert settled_full["outstanding_amount"] == "0.00"

    # Search, date, category, payment_status filter, and pagination checks
    filtered_list = api_client.get(
        "/api/expenses",
        headers=owner_headers,
        params={
            "q": f"UPI Pump Agency {suffix}",
            "category_id": custom_cat_id,
            "payment_status": "PAID",
            "from_date": date.today().isoformat(),
            "to_date": date.today().isoformat(),
            "page": 1,
            "page_size": 10,
        },
    )
    assert filtered_list.status_code == 200
    assert filtered_list.json()["total"] == 1
    assert filtered_list.json()["items"][0]["id"] == full_exp["id"]

    # Print voucher & Dashboard live total_expenses check
    voucher = api_client.get(f"/api/expenses/{exp['id']}/print", headers=owner_headers).json()
    assert voucher["expense"]["expense_number"] == p["expense_number"]
    assert "One Thousand Two Hundred Fifty One Only" in voucher["amount_in_words"]

    dash = api_client.get("/api/dashboard/summary", headers=owner_headers).json()
    assert Decimal(dash["total_expenses"]) >= Decimal("1251.00")

    # Controlled reversal & replacement draft for an unpaid posted expense
    exp_unpaid = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "category_id": custom_cat_id,
            "paid_to": "Printer Shop",
            "description": "Bill rolls wrong amount",
            "post_immediately": True,
            "items": [{"description": "Thermal rolls", "quantity": "1", "unit_price": "300.00"}],
        },
    ).json()
    rev_res = api_client.post(
        f"/api/expenses/{exp_unpaid['id']}/reverse",
        headers=owner_headers,
        json={"reason": "Wrong amount billed", "create_replacement_draft": True},
    )
    assert rev_res.status_code == 200, rev_res.text
    assert rev_res.json()["status"] == "REVERSED"
    assert rev_res.json()["reversed_by_expense_id"] is not None
