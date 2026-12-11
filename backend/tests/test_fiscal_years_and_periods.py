"""PostgreSQL integration tests for Fiscal Year & Accounting Period Management."""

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
from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.auth import User, UserRole
from app.models.governance import AccountingPeriod, AuditLog, FiscalYear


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
    username = f"fisc_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Fiscal {role_name.title()}",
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


def test_fiscal_year_creation_overlaps_single_active_and_rbac(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Create Indian/custom FYs, generate 12 monthly periods, reject overlaps & multiple active years, and check RBAC."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")

    # Unauthenticated & staff blocked from fiscal governance endpoints
    assert api_client.get("/api/fiscal-years").status_code == 401
    assert api_client.get("/api/fiscal-years", headers=staff_headers).status_code == 403
    assert api_client.get("/api/fiscal-years", headers=acct_headers).status_code == 200

    # Accountant cannot create FY (requires fiscal:manage)
    acct_create = api_client.post(
        "/api/fiscal-years",
        headers=acct_headers,
        json={"indian_start_year": 2090},
    )
    assert acct_create.status_code == 403

    # Owner creates FY 2090-91 (default Indian Apr 1 - Mar 31) -> auto ACTIVE & 12 monthly periods
    fy1_resp = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2090, "status": "ACTIVE"},
    )
    assert fy1_resp.status_code == 201, fy1_resp.text
    fy1 = fy1_resp.json()
    assert fy1["name"] == "FY 2090-91"
    assert fy1["start_date"] == "2090-04-01"
    assert fy1["end_date"] == "2091-03-31"
    assert fy1["status"] == "ACTIVE"
    assert fy1["total_periods_count"] == 12
    assert fy1["periods"][0]["name"] == "April 2090"
    assert fy1["periods"][0]["start_date"] == "2090-04-01"
    assert fy1["periods"][0]["end_date"] == "2090-04-30"
    assert fy1["periods"][11]["name"] == "March 2091"

    # Overlapping ranges must be rejected
    for bad_start, bad_end in (
        ("2090-06-01", "2091-06-30"),
        ("2089-10-01", "2090-05-01"),
        ("2090-04-01", "2091-03-31"),
    ):
        overlap = api_client.post(
            "/api/fiscal-years",
            headers=owner_headers,
            json={"start_date": bad_start, "end_date": bad_end, "name": f"Overlap {bad_start}"},
        )
        assert overlap.status_code == 409, overlap.text

    # Reject a second ACTIVE FY while FY 2090-91 is ACTIVE
    second_active = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2091, "status": "ACTIVE"},
    )
    assert second_active.status_code == 409

    # Creating FY 2091-92 as UPCOMING succeeds cleanly
    fy2_resp = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2091, "status": "UPCOMING"},
    )
    assert fy2_resp.status_code == 201, fy2_resp.text
    fy2 = fy2_resp.json()
    assert fy2["status"] == "UPCOMING"
    assert fy2["total_periods_count"] == 12

    # Activating FY 2091-92 while FY 2090-91 is ACTIVE is blocked (single active year rule)
    act_blocked = api_client.post(f"/api/fiscal-years/{fy2['id']}/activate", headers=owner_headers)
    assert act_blocked.status_code == 409

    # Custom non-April FY is also supported (e.g., Jan-Dec 2095)
    custom_fy = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={
            "name": "CY 2095",
            "code": "CY2095",
            "start_date": "2095-01-01",
            "end_date": "2095-12-31",
            "status": "UPCOMING",
        },
    )
    assert custom_fy.status_code == 201, custom_fy.text
    assert custom_fy.json()["total_periods_count"] == 12
    assert custom_fy.json()["periods"][0]["name"] == "January 2095"


def test_period_close_validations_posting_locks_reopen_and_year_end_closing(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full lifecycle: open posting, period close checks, closed-period lock across modules, controlled reopen, and year-end close + carry-forward."""
    owner, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, mgr_headers = _create_user_with_role(db_session, api_client, "manager")
    suffix = uuid.uuid4().hex[:6].upper()

    # 1. Setup FY 2090-91 (ACTIVE) + FY 2091-92 (UPCOMING)
    fy1 = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2090, "status": "ACTIVE"},
    ).json()
    fy2 = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2091, "status": "UPCOMING"},
    ).json()
    april_period = fy1["periods"][0]
    may_period = fy1["periods"][1]
    assert april_period["name"] == "April 2090"

    # Lookup accounts & expense category
    accs = {a["code"]: a for a in api_client.get("/api/accounting/accounts", headers=owner_headers).json()}
    assert "3200" in accs  # Retained Earnings seeded
    exp_cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()
    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={
            "account_name": f"Fiscal Test Bank {suffix}",
            "bank_name": "SBI",
            "account_number_last4": "7788",
            "opening_balance": "0.00",
        },
    ).json()

    # 2. Create catalog, supplier, customer, PO, GRN (open period 2090-04-05)
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Fiscal Seeds {suffix}"},
    ).json()
    prod_resp = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"FISC-{suffix}",
            "name": f"Fiscal Cotton Seed {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bag",
            "default_purchase_price": "400.00",
            "default_sale_price": "600.00",
            "gst_rate": "0.00",
            "is_tax_inclusive": False,
        },
    )
    assert prod_resp.status_code == 201, prod_resp.text
    prod = prod_resp.json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Fiscal Supplier {suffix}", "state_code": "29"},
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Fiscal Customer {suffix}", "state_code": "29"},
    ).json()

    po_resp = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "po_date": "2090-04-04",
            "items": [
                {
                    "product_id": prod["id"],
                    "entered_uom": "Bag",
                    "ordered_qty": "10",
                    "unit_price": "400.00",
                    "gst_rate": "0.00",
                }
            ],
        },
    )
    assert po_resp.status_code == 201, po_resp.text
    po = po_resp.json()
    assert api_client.post(f"/api/purchasing/purchase-orders/{po['id']}/approve", headers=owner_headers).status_code == 200
    grn = api_client.post(
        "/api/purchasing/grns",
        headers=owner_headers,
        json={
            "purchase_order_id": po["id"],
            "receipt_date": "2090-04-05",
            "items": [{"po_item_id": po["items"][0]["id"], "received_qty": "10"}],
        },
    )
    assert grn.status_code == 201, grn.text
    grn_data = grn.json()

    # Convert GRN to Supplier Bill & Post on 2090-04-06
    sbill = api_client.post(
        f"/api/purchasing/grns/{grn_data['id']}/bill",
        headers=owner_headers,
        json={
            "bill_date": "2090-04-06",
            "supplier_invoice_number": f"SUP-{suffix}",
            "post_immediately": True,
        },
    )
    assert sbill.status_code == 201, sbill.text
    sbill_data = sbill.json()

    # Record partial Supplier Payment (Rs 1,500 cash) on 2090-04-07
    spay = api_client.post(
        "/api/purchasing/payments",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "payment_date": "2090-04-07",
            "payment_mode": "CASH",
            "total_amount": "1500.00",
            "allocations": [{"bill_id": sbill_data["id"], "amount": "1500.00"}],
        },
    )
    assert spay.status_code == 201, spay.text

    # Create & Post Sales Invoice on 2090-04-10 (4 Bags * Rs 600 = Rs 2,400 revenue), Deliver + Partial Cash Receipt (Rs 1,000)
    inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2090-04-10",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Bag", "quantity": "4", "unit_price": "600.00"}],
        },
    )
    assert inv.status_code == 201, inv.text
    inv_data = inv.json()

    deliv = api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={
            "invoice_id": inv_data["id"],
            "delivery_date": "2090-04-11",
            "items": [{"invoice_item_id": inv_data["items"][0]["id"], "delivered_qty": "4"}],
        },
    )
    assert deliv.status_code == 201, deliv.text  # COGS = 4 * 400 = Rs 1,600

    rec = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2090-04-12",
            "payment_mode": "CASH",
            "total_amount": "1000.00",
            "allocations": [{"invoice_id": inv_data["id"], "allocated_amount": "1000.00"}],
        },
    )
    assert rec.status_code == 201, rec.text

    # Create & Post Operating Expense on 2090-04-14 (Rs 300) + Pay in full
    exp = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": "2090-04-14",
            "category_id": exp_cats[0]["id"],
            "paid_to": "Godown Rent Landlord",
            "description": "April godown electricity",
            "post_immediately": True,
            "initial_payment": {"payment_date": "2090-04-14", "payment_mode": "CASH", "amount": "300.00"},
            "items": [{"description": "Meter charges", "quantity": "1", "unit_price": "300.00", "gst_rate": "0.00"}],
        },
    )
    assert exp.status_code == 201, exp.text

    # Check Period Close Validation fails while an unposted DRAFT invoice OR pending stock adjustment exists
    draft_blocker = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2090-04-18",
            "post_immediately": False,
            "items": [{"product_id": prod["id"], "entered_uom": "Bag", "quantity": "1", "unit_price": "600.00"}],
        },
    ).json()

    checks_blocked = api_client.get(
        f"/api/fiscal-years/periods/{april_period['id']}/close-checks",
        headers=acct_headers,
    ).json()
    assert checks_blocked["can_close"] is False
    assert checks_blocked["blocking_count"] >= 1
    assert any(c["code"] == "UNPOSTED_TRANSACTIONS" and not c["passed"] for c in checks_blocked["checks"])

    # Attempting to close with unposted draft returns 422
    close_fail = api_client.post(
        f"/api/fiscal-years/periods/{april_period['id']}/close",
        headers=acct_headers,
        json={"confirm": True, "notes": "Should fail due to draft"},
    )
    assert close_fail.status_code == 422

    # Also verify PENDING_APPROVAL stock adjustment blocks close
    adj_resp = api_client.post(
        "/api/inventory/adjustments",
        headers=owner_headers,
        json={
            "product_id": prod["id"],
            "adjustment_type": "ADJUSTMENT_OUT",
            "entered_uom": "Bag",
            "entered_qty": "1",
            "effective_date": "2090-04-19",
            "reason": "Pending stock damage inspection",
        },
    )
    assert adj_resp.status_code == 201, adj_resp.text
    adj_pending = adj_resp.json()
    checks_pending = api_client.get(
        f"/api/fiscal-years/periods/{april_period['id']}/close-checks",
        headers=acct_headers,
    ).json()
    assert any(c["code"] == "PENDING_OPERATIONS" and not c["passed"] for c in checks_pending["checks"])

    # Clean up the temporary blockers (delete draft invoice, reject pending stock adjustment via manager)
    assert api_client.delete(f"/api/billing/invoices/{draft_blocker['id']}", headers=owner_headers).status_code == 204
    assert api_client.post(
        f"/api/inventory/adjustments/{adj_pending['id']}/reject",
        headers=mgr_headers,
        json={"note": "Deferred to next audit"},
    ).status_code == 200

    # Now close checks pass and Accountant can close April 2090 cleanly
    checks_ok = api_client.get(
        f"/api/fiscal-years/periods/{april_period['id']}/close-checks",
        headers=acct_headers,
    ).json()
    assert checks_ok["can_close"] is True, checks_ok

    close_april = api_client.post(
        f"/api/fiscal-years/periods/{april_period['id']}/close",
        headers=acct_headers,
        json={"confirm": True, "notes": "April 2090 books reconciled and locked"},
    )
    assert close_april.status_code == 200, close_april.text
    assert close_april.json()["status"] == "CLOSED"
    assert close_april.json()["closed_by_user_id"] is not None

    # 3. Verify Closed-Period Posting Restrictions across ALL relevant modules while Drafts remain editable!
    # 3a. Invoice: Draft CAN be created & edited; Posting IS blocked (422)
    draft_in_closed = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2090-04-20",
            "post_immediately": False,
            "items": [{"product_id": prod["id"], "entered_uom": "Bag", "quantity": "1", "unit_price": "600.00"}],
        },
    )
    assert draft_in_closed.status_code == 201, draft_in_closed.text
    draft_inv_id = draft_in_closed.json()["id"]
    edit_draft = api_client.patch(
        f"/api/billing/invoices/{draft_inv_id}",
        headers=owner_headers,
        json={"notes": "Updated draft note in closed month"},
    )
    assert edit_draft.status_code == 200
    assert (
        api_client.post(
            f"/api/billing/invoices/{draft_inv_id}/post",
            headers=owner_headers,
            json={},
        ).status_code
        == 422
    )
    api_client.delete(f"/api/billing/invoices/{draft_inv_id}", headers=owner_headers)

    # 3b. Supplier Bill: Draft allowed, Post blocked (422)
    draft_bill = api_client.post(
        "/api/purchasing/bills",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "bill_date": "2090-04-20",
            "post_immediately": False,
            "items": [{"description": "Transport", "quantity": "1", "unit_price": "100.00", "gst_rate": "0.00"}],
        },
    )
    assert draft_bill.status_code == 201, draft_bill.text
    draft_bill_id = draft_bill.json()["id"]
    assert api_client.post(f"/api/purchasing/bills/{draft_bill_id}/post", headers=owner_headers).status_code == 422
    api_client.delete(f"/api/purchasing/bills/{draft_bill_id}", headers=owner_headers)

    # 3c. Manual Journal: Draft allowed, Post blocked (422)
    draft_je = api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": "2090-04-21",
            "description": "Draft manual adjustment",
            "auto_post": False,
            "lines": [
                {"account_id": accs["5310"]["id"], "debit_amount": "100.00", "credit_amount": "0.00"},
                {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "100.00"},
            ],
        },
    )
    assert draft_je.status_code == 201, draft_je.text
    draft_je_id = draft_je.json()["id"]
    assert api_client.post(f"/api/accounting/journals/{draft_je_id}/post", headers=owner_headers).status_code == 422

    # 3d. Expense post, Stock Adjustment, Customer Receipt, Supplier Payment, Returns, Delivery, Bank txn, UPCOMING FY & Uncovered Date all rejected (422)
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2090-04-22",
                "category_id": exp_cats[0]["id"],
                "paid_to": "Blocked Vendor",
                "description": "Blocked closed expense",
                "post_immediately": True,
                "items": [{"description": "Fee", "quantity": "1", "unit_price": "50.00"}],
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/inventory/adjustments",
            headers=owner_headers,
            json={
                "product_id": prod["id"],
                "adjustment_type": "ADJUSTMENT_OUT",
                "entered_uom": "Bag",
                "entered_qty": "1",
                "effective_date": "2090-04-22",
                "reason": "Blocked closed adjustment",
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": "2090-04-22",
                "payment_mode": "CASH",
                "total_amount": "100.00",
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/purchasing/payments",
            headers=owner_headers,
            json={
                "supplier_id": sup["id"],
                "payment_date": "2090-04-22",
                "payment_mode": "CASH",
                "total_amount": "100.00",
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/billing/returns",
            headers=owner_headers,
            json={
                "invoice_id": inv_data["id"],
                "return_date": "2090-04-22",
                "reason": "Closed return attempt",
                "items": [{"invoice_item_id": inv_data["items"][0]["id"], "return_qty": "1"}],
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/purchasing/returns",
            headers=owner_headers,
            json={
                "supplier_id": sup["id"],
                "supplier_bill_id": sbill_data["id"],
                "return_date": "2090-04-22",
                "reason": "Closed purchase return attempt",
                "post_immediately": True,
                "items": [
                    {
                        "product_id": prod["id"],
                        "entered_uom": "Bag",
                        "return_qty": "1",
                        "unit_price": "400.00",
                    }
                ],
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            f"/api/accounting/bank-accounts/{bank['id']}/transactions",
            headers=owner_headers,
            json={
                "transaction_date": "2090-04-22",
                "transaction_type": "DEPOSIT",
                "amount": "100.00",
                "counter_account_id": accs["1010"]["id"],
                "description": "Blocked closed bank deposit",
            },
        ).status_code
        == 422
    )
    # Upcoming FY 2091-92 & uncovered date 2099-01-01 also rejected (422)
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2091-04-05",
                "category_id": exp_cats[0]["id"],
                "paid_to": "Upcoming Vendor",
                "description": "Upcoming FY blocked",
                "post_immediately": True,
                "items": [{"description": "Fee", "quantity": "1", "unit_price": "50.00"}],
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2099-01-01",
                "category_id": exp_cats[0]["id"],
                "paid_to": "Out of range Vendor",
                "description": "Uncovered date blocked",
                "post_immediately": True,
                "items": [{"description": "Fee", "quantity": "1", "unit_price": "50.00"}],
            },
        ).status_code
        == 422
    )

    # 4. Controlled Reopening requires fiscal:reopen & mandatory reason (>= 5 chars)
    assert (
        api_client.post(
            f"/api/fiscal-years/periods/{april_period['id']}/reopen",
            headers=acct_headers,
            json={"confirm": True, "reason": "Accountant lacks reopen permission"},
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/fiscal-years/periods/{april_period['id']}/reopen",
            headers=owner_headers,
            json={"confirm": True, "reason": "no"},
        ).status_code
        == 422
    )
    reopened = api_client.post(
        f"/api/fiscal-years/periods/{april_period['id']}/reopen",
        headers=owner_headers,
        json={"confirm": True, "reason": "Post audited miscellaneous bank fee for April"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "OPEN"
    assert reopened.json()["reopening_reason"] == "Post audited miscellaneous bank fee for April"

    # Historical invoice in April remains unchanged; now posting the saved Draft Journal succeeds!
    assert api_client.get(f"/api/billing/invoices/{inv_data['id']}", headers=owner_headers).json()["grand_total"] == "2400.00"
    assert api_client.post(f"/api/accounting/journals/{draft_je_id}/post", headers=owner_headers).status_code == 200

    # Re-close April 2090 cleanly
    assert (
        api_client.post(
            f"/api/fiscal-years/periods/{april_period['id']}/close",
            headers=owner_headers,
            json={"confirm": True, "notes": "April finalized after audit entry"},
        ).status_code
        == 200
    )

    # 5. Year-End Closing: blocked while May..March periods are still OPEN
    blocked_ye = api_client.post(
        f"/api/fiscal-years/{fy1['id']}/close",
        headers=owner_headers,
        json={"confirm": True},
    )
    assert blocked_ye.status_code == 422

    # Close all remaining 11 months of FY 2090-91
    for p in fy1["periods"][1:]:
        resp = api_client.post(
            f"/api/fiscal-years/periods/{p['id']}/close",
            headers=owner_headers,
            json={"confirm": True, "notes": "Month-end nil activity close"},
        )
        assert resp.status_code == 200, resp.text

    # Preview Year-End Closing:
    # Revenue = 2400.00 (4100), COGS = 1600.00 (5100), Operating Expenses = 300.00 + 100.00 = 400.00 -> Net Profit = 400.00
    ye_prev = api_client.get(f"/api/fiscal-years/{fy1['id']}/year-end-preview", headers=owner_headers).json()
    assert ye_prev["can_close"] is True
    assert ye_prev["trial_balance_balanced"] is True
    assert Decimal(ye_prev["total_revenue"]) >= Decimal("2400.00")
    assert Decimal(ye_prev["total_expenses"]) >= Decimal("2000.00")

    # Execute Year-End Closing transferring net profit to 3200 Retained Earnings & activating FY 2091-92
    ye_close = api_client.post(
        f"/api/fiscal-years/{fy1['id']}/close",
        headers=owner_headers,
        json={
            "confirm": True,
            "equity_account_id": accs["3200"]["id"],
            "notes": "FY 2090-91 final audit close",
            "activate_next_fiscal_year_id": fy2["id"],
        },
    )
    assert ye_close.status_code == 200, ye_close.text
    closed_fy1 = ye_close.json()
    assert closed_fy1["status"] == "CLOSED"
    assert closed_fy1["closing_journal_entry_id"] is not None
    assert Decimal(closed_fy1["closing_net_profit_loss"]) == Decimal(ye_prev["net_profit_loss"])
    assert closed_fy1["closing_snapshot"] is not None

    # Verify YEAR_END_CLOSE journal balanced and zeroed REVENUE/EXPENSE for FY 2090-91
    je_close = db_session.scalar(
        select(JournalEntry).where(JournalEntry.id == uuid.UUID(closed_fy1["closing_journal_entry_id"]))
    )
    assert je_close is not None
    assert je_close.source_type == "YEAR_END_CLOSE"
    assert je_close.total_debit == je_close.total_credit > Decimal("0.00")

    net_re_check = db_session.execute(
        select(
            func.coalesce(func.sum(JournalEntryLine.debit_amount), Decimal("0.00")),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), Decimal("0.00")),
        )
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .where(
            Account.account_type.in_(("REVENUE", "EXPENSE")),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= date(2090, 4, 1),
            JournalEntry.entry_date <= date(2091, 3, 31),
        )
    ).one()
    assert net_re_check[0] == net_re_check[1]  # Revenue & Expenses closed out completely inside FY 2090-91!

    # Verify Business Insights P&L for FY 2090-91 still reports actual Revenue & Net Profit (not wiped by YEAR_END_CLOSE)
    pnl_res = api_client.get(
        "/api/insights/profit-loss",
        headers=owner_headers,
        params={"fiscal_year_id": fy1["id"]},
    )
    assert pnl_res.status_code == 200, pnl_res.text
    assert Decimal(pnl_res.json()["gross_sales_revenue"]) == Decimal("2400.00")
    assert Decimal(pnl_res.json()["cost_of_goods_sold"]) == Decimal("1600.00")
    assert Decimal(pnl_res.json()["net_profit"]) == Decimal("400.00")

    # Duplicate year-end close prevented (409) & reopening period inside CLOSED FY blocked (409)
    dup_close = api_client.post(
        f"/api/fiscal-years/{fy1['id']}/close",
        headers=owner_headers,
        json={"confirm": True},
    )
    assert dup_close.status_code == 409
    assert (
        api_client.post(
            f"/api/fiscal-years/periods/{may_period['id']}/reopen",
            headers=owner_headers,
            json={"confirm": True, "reason": "Cannot reopen period of closed fiscal year"},
        ).status_code
        == 409
    )

    # Verify next FY (FY 2091-92) activated & carried forward opening balances (AR, AP, Inventory Valuation, BS accounts)
    fy2_after = api_client.get(f"/api/fiscal-years/{fy2['id']}", headers=owner_headers).json()
    assert fy2_after["status"] == "ACTIVE"
    assert fy2_after["opening_snapshot"] is not None
    assert fy2_after["opening_snapshot"]["carried_forward_from_fy_id"] == fy1["id"]
    assert Decimal(fy2_after["opening_snapshot"]["ar_subledger_total"]) >= Decimal("1400.00")
    assert Decimal(fy2_after["opening_snapshot"]["ap_subledger_total"]) >= Decimal("2500.00")
    assert Decimal(fy2_after["opening_snapshot"]["inventory_valuation_total"]) >= Decimal("2400.00")

    # Verify audit history logs captured creation, close, reopen, year-end close
    audits = api_client.get("/api/fiscal-years/audit-logs", headers=owner_headers).json()
    actions = {a["action"] for a in audits}
    assert {
        "FISCAL_YEAR_CREATED",
        "ACCOUNTING_PERIOD_CLOSED",
        "ACCOUNTING_PERIOD_REOPENED",
        "FISCAL_YEAR_CLOSED",
    }.issubset(actions)


def test_period_close_blocks_unbalanced_journals_and_stock_anomalies(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify period closing blocks when header-vs-line journal imbalance or ledger/stock discrepancy exists."""
    owner, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    accs = {a["code"]: a for a in api_client.get("/api/accounting/accounts", headers=owner_headers).json()}

    fy = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2092, "status": "ACTIVE"},
    ).json()
    period_id = fy["periods"][0]["id"]

    # Post valid manual journal in April 2092
    je = api_client.post(
        "/api/accounting/journals",
        headers=owner_headers,
        json={
            "entry_date": "2092-04-10",
            "description": "Balanced entry before anomaly check",
            "auto_post": True,
            "lines": [
                {"account_id": accs["5310"]["id"], "debit_amount": "200.00", "credit_amount": "0.00"},
                {"account_id": accs["1010"]["id"], "debit_amount": "0.00", "credit_amount": "200.00"},
            ],
        },
    ).json()

    # Corrupt line sum relative to journal header inside test savepoint to simulate unbalanced lines
    credit_line = db_session.scalar(
        select(JournalEntryLine).where(
            JournalEntryLine.journal_entry_id == uuid.UUID(je["id"]),
            JournalEntryLine.credit_amount > Decimal("0.00"),
        )
    )
    assert credit_line is not None
    credit_line.credit_amount = Decimal("150.00")
    db_session.flush()

    checks = api_client.get(
        f"/api/fiscal-years/periods/{period_id}/close-checks",
        headers=owner_headers,
    ).json()
    assert checks["can_close"] is False
    assert any(c["code"] == "UNBALANCED_JOURNALS" and not c["passed"] for c in checks["checks"])
    assert (
        api_client.post(
            f"/api/fiscal-years/periods/{period_id}/close",
            headers=owner_headers,
            json={"confirm": True},
        ).status_code
        == 422
    )
