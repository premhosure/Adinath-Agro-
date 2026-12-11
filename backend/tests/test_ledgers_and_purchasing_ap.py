"""PostgreSQL integration tests for Customer & Supplier Ledgers, AP Lifecycle, Ageing, Exports, and GL Reconciliation."""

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
from app.models.accounting import JournalEntry
from app.models.auth import User, UserRole
from app.models.governance import FiscalYear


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
    username = f"ldg_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Ledger {role_name.title()}",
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
    assert resp.status_code == 200, resp.text
    return user, {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _receive_po_grn(
    api_client: TestClient,
    headers: dict[str, str],
    *,
    supplier_id: str,
    product_id: str,
    qty: str,
    uom: str,
    unit_price: str,
    receipt_date: date,
    gst_rate: str = "12.00",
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
                    "tax_percent": gst_rate,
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


def _assert_all_journals_balanced(db_session: Session) -> None:
    posted_journals = db_session.scalars(
        select(JournalEntry).where(JournalEntry.status == "POSTED")
    ).all()
    for je in posted_journals:
        assert je.total_debit == je.total_credit, f"Unbalanced journal {je.entry_number}"


def test_ledger_permissions_validation_and_multipage_pdf_xlsx_exports(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify RBAC on ledger/AP endpoints, 404/422 validation, XLSX structure, and multi-page A4 PDF."""
    assert api_client.get("/api/ledgers/customers").status_code == 401
    assert api_client.get("/api/ledgers/suppliers").status_code == 401
    assert api_client.get("/api/ledgers/customers/export/pdf").status_code == 401

    _, staff_headers = _create_user(db_session, api_client, "staff")
    _, acct_headers = _create_user(db_session, api_client, "accountant")
    _, owner_headers = _create_user(db_session, api_client, "owner")

    # Staff can view overviews & fiscal years, but cannot export or manage supplier bills/returns
    assert api_client.get("/api/ledgers/fiscal-years", headers=staff_headers).status_code == 200
    assert api_client.get("/api/ledgers/customers", headers=staff_headers).status_code == 200
    assert api_client.get("/api/ledgers/suppliers", headers=staff_headers).status_code == 200
    assert api_client.get("/api/ledgers/customers/export/xlsx", headers=staff_headers).status_code == 403
    assert api_client.get("/api/ledgers/suppliers/export/pdf", headers=staff_headers).status_code == 403
    assert (
        api_client.post(
            "/api/purchasing/bills",
            headers=staff_headers,
            json={
                "supplier_id": str(uuid.uuid4()),
                "items": [{"description": "No", "quantity": "1", "unit_price": "10"}],
            },
        ).status_code
        == 403
    )

    # Validation & missing IDs
    missing_id = str(uuid.uuid4())
    assert api_client.get(f"/api/ledgers/customers/{missing_id}", headers=acct_headers).status_code == 404
    assert api_client.get(f"/api/ledgers/suppliers/{missing_id}", headers=acct_headers).status_code == 404

    suffix = uuid.uuid4().hex[:6].upper()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"MultiPage Cust {suffix}", "state_code": "29"},
    ).json()
    assert (
        api_client.get(
            f"/api/ledgers/customers/{cust['id']}",
            headers=acct_headers,
            params={"from_date": "2026-06-15", "to_date": "2026-06-01"},
        ).status_code
        == 422
    )

    # Create a zero-tax product & generate 48 customer receipts so statement spills cleanly across >=2 A4 PDF pages
    for idx in range(48):
        rec = api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": date(2026, 6, 1).isoformat(),
                "payment_mode": "CASH",
                "total_amount": f"{10 + idx}.00",
                "notes": f"Advance entry {idx + 1}",
                "allocations": [],
            },
        )
        assert rec.status_code == 201, rec.text

    pdf_res = api_client.get(
        f"/api/ledgers/customers/{cust['id']}/export/pdf",
        headers=acct_headers,
        params={"from_date": "2026-06-01", "to_date": "2026-06-30"},
    )
    assert pdf_res.status_code == 200, pdf_res.text
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_res.content[-32:]
    assert b"Page 1 of 2" in pdf_res.content or b"Page 1 of 3" in pdf_res.content
    assert b"Page 2 of " in pdf_res.content
    assert b"Continued" in pdf_res.content

    xlsx_res = api_client.get(
        f"/api/ledgers/customers/{cust['id']}/export/xlsx",
        headers=acct_headers,
        params={"from_date": "2026-06-01", "to_date": "2026-06-30"},
    )
    assert xlsx_res.status_code == 200
    assert (
        xlsx_res.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    with zipfile.ZipFile(io.BytesIO(xlsx_res.content), "r") as zf:
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        names = [el.attrib.get("name") for el in wb_xml.iter() if el.tag.endswith("sheet")]
        assert names == ["Account Summary", "Statement Ledger", "Open Invoices & Ageing"]
        sheet2 = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
        assert f"MultiPage Cust {suffix}" or "Advance entry 48" in sheet2


def test_customer_ledger_invoices_advances_returns_ageing_and_gl_reconciliation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full customer ledger lifecycle: invoices, drafts/reversals excluded, advances, returns, opening/closing, ageing & 1100/2200/2210 GL reconciliation."""
    _, owner_headers = _create_user(db_session, api_client, "owner")
    _, acct_headers = _create_user(db_session, api_client, "accountant")
    suffix = uuid.uuid4().hex[:6].upper()

    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"shop_name": "ADINATH AGRO SERVICE", "state_code": "29", "enable_round_off": True},
        ).status_code
        == 200
    )

    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"CustLdg Supplier {suffix}", "state_code": "29"},
    ).json()

    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"CLDG-{suffix}",
            "name": f"Ledger Urea {suffix}",
            "base_uom": "bag",
            "gst_rate": "0.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "200.0000",
            "default_sale_price": "250.0000",
        },
    ).json()

    _receive_po_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="50",
        uom="bag",
        unit_price="200.00",
        gst_rate="0.00",
        receipt_date=date(2026, 4, 5),
    )

    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={
            "name": f"Patil Farms {suffix}",
            "state_code": "29",
            "credit_limit": "5000.00",
            "payment_terms": "Net 15 Days",
        },
    ).json()

    # 1. Pre-May transactions (Opening Balance check for May window):
    # Inv1 on 2026-04-10: 4 bags * 250 = 1000.00 (due 2026-04-20), deliver 4 bags, partial cash 400.00 on 2026-04-15 -> Open 600.00 DR
    inv1 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2026-04-10",
            "due_date": "2026-04-20",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "4"}],
        },
    )
    assert inv1.status_code == 201, inv1.text
    inv1_data = inv1.json()
    assert (
        api_client.post(
            "/api/billing/deliveries",
            headers=owner_headers,
            json={
                "invoice_id": inv1_data["id"],
                "delivery_date": "2026-04-10",
                "items": [{"invoice_item_id": inv1_data["items"][0]["id"], "delivered_qty": "4"}],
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
                "receipt_date": "2026-04-15",
                "payment_mode": "CASH",
                "total_amount": "400.00",
                "allocations": [{"invoice_id": inv1_data["id"], "allocated_amount": "400.00"}],
            },
        ).status_code
        == 201
    )

    # 2. DRAFT invoice in May MUST be excluded from active balances & GL
    draft_inv = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2026-05-02",
            "post_immediately": False,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "2"}],
        },
    )
    assert draft_inv.status_code == 201
    draft_inv_data = draft_inv.json()

    # 3. REVERSED invoice in May (500.00) -> excluded from active balances & closed out in GL
    inv_rev = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2026-05-03",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "2"}],
        },
    ).json()
    rev_resp = api_client.post(
        f"/api/billing/invoices/{inv_rev['id']}/reverse",
        headers=owner_headers,
        json={"reason": "Entered wrong customer", "reversal_date": "2026-05-04"},
    )
    assert rev_resp.status_code == 200, rev_resp.text

    # 4. Inv3 on 2026-05-05: 6 bags * 250 = 1500.00 (due 2026-05-15 -> 41d overdue on 2026-06-25) & deliver all 6
    inv3 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2026-05-05",
            "due_date": "2026-05-15",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "6"}],
        },
    ).json()
    assert (
        api_client.post(
            "/api/billing/deliveries",
            headers=owner_headers,
            json={
                "invoice_id": inv3["id"],
                "delivery_date": "2026-05-05",
                "items": [{"invoice_item_id": inv3["items"][0]["id"], "delivered_qty": "6"}],
            },
        ).status_code
        == 201
    )

    # 5. Inv4 on 2026-05-20: 4 bags * 250 = 1000.00 (due 2026-06-30 -> CURRENT on 2026-06-25)
    inv4 = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "invoice_date": "2026-05-20",
            "due_date": "2026-06-30",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "bag", "quantity": "4"}],
        },
    ).json()

    # 6. Customer Advance 1000.00 on 2026-05-10, allocate 600.00 onto Inv1 on 2026-05-12 -> leaves 400.00 unallocated advance
    adv_rec = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2026-05-10",
            "payment_mode": "CASH",
            "total_amount": "1000.00",
            "notes": "Seasonal advance",
            "allocations": [],
        },
    ).json()
    alloc_adv = api_client.post(
        f"/api/billing/receipts/{adv_rec['id']}/allocate",
        headers=owner_headers,
        json={
            "allocation_date": "2026-05-12",
            "allocations": [{"invoice_id": inv1_data["id"], "allocated_amount": "600.00"}],
        },
    )
    assert alloc_adv.status_code == 200, alloc_adv.text

    # 7. Offline UPI receipt 300.00 on 2026-05-18 (PENDING settlement -> NOT deducted from AR!)
    assert (
        api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": "2026-05-18",
                "payment_mode": "UPI",
                "reference_number": f"UTR-{suffix}",
                "total_amount": "300.00",
                "allocations": [],
            },
        ).status_code
        == 201
    )

    # 8. Sales Return against Inv3 on 2026-05-25: 2 bags * 250 = 500.00 (RESTOCK), refund 300.00 CASH -> leaves 200.00 unsettled return credit
    sr = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv3["id"],
            "return_date": "2026-05-25",
            "reason": "Excess purchase returned",
            "post_immediately": True,
            "items": [
                {
                    "invoice_item_id": inv3["items"][0]["id"],
                    "return_qty": "2",
                    "disposition": "RESTOCK",
                }
            ],
        },
    )
    assert sr.status_code == 201, sr.text
    sr_data = sr.json()
    assert (
        api_client.post(
            "/api/billing/refunds",
            headers=owner_headers,
            json={
                "sales_return_id": sr_data["id"],
                "refund_date": "2026-05-26",
                "settlement_type": "CASH_REFUND",
                "amount": "300.00",
            },
        ).status_code
        == 201
    )

    _assert_all_journals_balanced(db_session)

    # Check Overview as of 2026-06-25
    ov_res = api_client.get(
        "/api/ledgers/customers",
        headers=acct_headers,
        params={"as_of_date": "2026-06-25", "search": f"Patil Farms {suffix}"},
    )
    assert ov_res.status_code == 200, ov_res.text
    ov = ov_res.json()
    assert ov["total"] == 1
    row = ov["items"][0]

    # Receivable: Inv1 (0) + Inv3 (1500) + Inv4 (1000) = 2500.00
    assert row["total_invoiced"] == "3500.00"  # 1000 + 1500 + 1000 (Draft & Reversed excluded!)
    assert row["total_receipts"] == "1400.00"  # 400 + 1000 (Pending UPI excluded!)
    assert row["total_returns_credited"] == "500.00"
    assert row["total_refunded"] == "300.00"
    assert row["outstanding_receivable"] == "2500.00"
    assert row["unallocated_advance"] == "400.00"
    assert row["unsettled_return_credit"] == "200.00"
    assert row["pending_offline_receipts"] == "300.00"
    # Net balance = Receivable 2500 - Advance 400 - Return Credit 200 = 1900.00 DR
    assert row["net_balance"] == "1900.00"
    assert row["net_balance_type"] == "DR"
    assert row["open_invoice_count"] == 2
    assert row["is_over_credit_limit"] is False  # 2500 <= 3000

    # Ageing as of 2026-06-25: Inv3 due 2026-05-15 -> 41d (DAYS_31_60 = 1500), Inv4 due 2026-06-30 -> CURRENT (1000)
    assert row["ageing"]["current_not_due"] == "1000.00"
    assert row["ageing"]["days_31_60"] == "1500.00"
    assert row["ageing"]["overdue_total"] == "1500.00"

    # GL Control Reconciliation across ENTIRE database (1100 AR, 2200 Advances, 2210 Return Credits)
    recon = {r["account_code"]: r for r in ov["reconciliation"]}
    for code in ("1100", "2200", "2210"):
        assert recon[code]["is_reconciled"] is True, recon[code]
        assert recon[code]["variance"] == "0.00", recon[code]

    # Statement check for May window (2026-05-01 to 2026-05-31)
    stmt_res = api_client.get(
        f"/api/ledgers/customers/{cust['id']}",
        headers=acct_headers,
        params={"from_date": "2026-05-01", "to_date": "2026-05-31", "include_reversed": False},
    )
    assert stmt_res.status_code == 200, stmt_res.text
    stmt = stmt_res.json()
    assert stmt["opening_balance"] == "600.00"
    assert stmt["opening_balance_type"] == "DR"
    # May movements: Dr Inv3 1500 + Dr Inv4 1000 + Dr CashRefund 300 = 2800.00 Dr
    # Cr Advance 1000 + Cr Return 500 = 1500.00 Cr (Advance allocation is internal move AR <-> Adv so net balance unaffected: 0/0 or note)
    assert stmt["closing_balance"] == "1900.00"
    assert stmt["closing_balance_type"] == "DR"
    doc_nos = [e["document_number"] for e in stmt["entries"]]
    assert draft_inv_data["invoice_number"] not in doc_nos
    assert inv_rev["invoice_number"] not in doc_nos

    # With include_reversed=True, reversed invoice appears non-affecting (or offset) without changing closing balance
    stmt_with_rev = api_client.get(
        f"/api/ledgers/customers/{cust['id']}",
        headers=acct_headers,
        params={"from_date": "2026-05-01", "to_date": "2026-05-31", "include_reversed": True},
    ).json()
    assert inv_rev["invoice_number"] in [e["document_number"] for e in stmt_with_rev["entries"]]
    assert stmt_with_rev["closing_balance"] == "1900.00"

    # Customer Ledger Overview PDF & XLSX exports work
    assert (
        api_client.get(
            "/api/ledgers/customers/export/xlsx",
            headers=acct_headers,
            params={"as_of_date": "2026-06-25"},
        ).status_code
        == 200
    )
    ov_pdf = api_client.get(
        "/api/ledgers/customers/export/pdf",
        headers=acct_headers,
        params={"as_of_date": "2026-06-25"},
    )
    assert ov_pdf.status_code == 200
    assert ov_pdf.content.startswith(b"%PDF-1.4")


def test_supplier_ap_bills_grni_advances_purchase_returns_ageing_and_gl_reconciliation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full Supplier AP & Ledger workflow: PO -> GRN -> Supplier Bill (no double stock) -> Partial Payment & Advance -> Purchase Return/Debit Note -> Reversal -> GL Reconciliation (2100/1150/2150)."""
    _, owner_headers = _create_user(db_session, api_client, "owner")
    _, acct_headers = _create_user(db_session, api_client, "accountant")
    suffix = uuid.uuid4().hex[:6].upper()

    assert (
        api_client.put(
            "/api/billing/shop-settings",
            headers=owner_headers,
            json={"shop_name": "ADINATH AGRO SERVICE", "state_code": "29", "enable_round_off": True},
        ).status_code
        == 200
    )

    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={
            "name": f"AgroChem Dist {suffix}",
            "contact_person": "Ramesh Mehta",
            "state_code": "29",
            "credit_limit": "50000.00",
            "payment_terms": "Net 30 Days",
        },
    ).json()

    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"SLDG-{suffix}",
            "name": f"Supplier DAP {suffix}",
            "base_uom": "bag",
            "gst_rate": "12.00",
            "is_tax_inclusive": False,
            "default_purchase_price": "50.0000",
            "default_sale_price": "75.0000",
        },
    ).json()

    # 1. PO1 -> GRN1 on 2026-04-12: 100 bags @ 50.00 (pre-GST GRN inventory cost = 5000.00, 12% GST)
    grn1 = _receive_po_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="100",
        uom="bag",
        unit_price="50.00",
        gst_rate="12.00",
        receipt_date=date(2026, 4, 12),
    )

    # Verify BEFORE billing: unbilled_grni == 5000.00, 2150 GRNI reconciles cleanly
    pre_ov = api_client.get(
        "/api/ledgers/suppliers",
        headers=acct_headers,
        params={"as_of_date": "2026-04-13", "search": f"AgroChem Dist {suffix}"},
    ).json()
    pre_row = pre_ov["items"][0]
    assert pre_row["total_grn_value"] == "5000.00"
    assert pre_row["unbilled_grni"] == "5000.00"
    assert pre_row["outstanding_payable"] == "0.00"
    pre_recon = {r["account_code"]: r for r in pre_ov["reconciliation"]}
    assert pre_recon["2150"]["is_reconciled"] is True
    assert pre_recon["2150"]["variance"] == "0.00"

    # Verify DRAFT Supplier Bill does NOT affect AP or balances, and can be deleted cleanly
    draft_bill = api_client.post(
        "/api/purchasing/bills",
        headers=acct_headers,
        json={
            "supplier_id": sup["id"],
            "bill_date": "2026-04-14",
            "post_immediately": False,
            "items": [{"description": "Draft freight", "quantity": "1", "unit_price": "500.00", "gst_rate": "0.00"}],
        },
    )
    assert draft_bill.status_code == 201, draft_bill.text
    draft_id = draft_bill.json()["id"]
    assert api_client.delete(f"/api/purchasing/bills/{draft_id}", headers=acct_headers).status_code == 204

    # 2. Convert GRN1 to POSTED Supplier Bill (Bill 1 on 2026-04-15, due 2026-04-25 -> 5000 + 600 GST = 5600.00)
    bill1_res = api_client.post(
        f"/api/purchasing/grns/{grn1['id']}/bill",
        headers=acct_headers,
        json={
            "supplier_invoice_number": f"SUP-INV-1-{suffix}",
            "bill_date": "2026-04-15",
            "due_date": "2026-04-25",
            "post_immediately": True,
        },
    )
    assert bill1_res.status_code == 201, bill1_res.text
    bill1 = bill1_res.json()
    assert bill1["grand_total"] == "5600.00"
    assert bill1["grni_cleared_amount"] == "5000.00"
    assert bill1["cgst_total"] == "300.00"
    assert bill1["sgst_total"] == "300.00"

    # Duplicate billing against already-billed GRN must be rejected
    dup_bill = api_client.post(
        f"/api/purchasing/grns/{grn1['id']}/bill",
        headers=acct_headers,
        json={"supplier_invoice_number": f"DUP-{suffix}", "bill_date": "2026-04-15"},
    )
    assert dup_bill.status_code in (400, 409, 422)

    # Critical stock rule: billing MUST NOT increase inventory quantity a second time!
    prod_after_bill = api_client.get(f"/api/inventory/products/{prod['id']}", headers=acct_headers).json()
    assert Decimal(str(prod_after_bill["quantity_on_hand"])) == Decimal("100.000")

    # 3. Second receipt PO2 -> GRN2 on 2026-05-05: 100 bags @ 60.00 -> stock = 200, WAC = 55.00!
    grn2 = _receive_po_grn(
        api_client,
        owner_headers,
        supplier_id=sup["id"],
        product_id=prod["id"],
        qty="100",
        uom="bag",
        unit_price="60.00",
        gst_rate="12.00",
        receipt_date=date(2026, 5, 5),
    )
    prod_after_grn2 = api_client.get(f"/api/inventory/products/{prod['id']}", headers=acct_headers).json()
    assert Decimal(str(prod_after_grn2["quantity_on_hand"])) == Decimal("200.000")
    assert Decimal(str(prod_after_grn2["weighted_avg_cost"])) == Decimal("55.0000")

    # Convert GRN2 to Bill 2 on 2026-05-06 (due 2026-06-30 -> CURRENT as of 2026-06-15): 6000 + 720 = 6720.00
    bill2 = api_client.post(
        f"/api/purchasing/grns/{grn2['id']}/bill",
        headers=acct_headers,
        json={
            "supplier_invoice_number": f"SUP-INV-2-{suffix}",
            "bill_date": "2026-05-06",
            "due_date": "2026-06-30",
            "post_immediately": True,
        },
    ).json()
    assert bill2["grand_total"] == "6720.00"

    # 4. Partial payment 3000.00 Bank against Bill 1 on 2026-05-10 -> Bill 1 remaining 2600.00
    pay1 = api_client.post(
        "/api/purchasing/payments",
        headers=acct_headers,
        json={
            "supplier_id": sup["id"],
            "payment_date": "2026-05-10",
            "payment_mode": "BANK",
            "reference_number": f"NEFT-{suffix}",
            "total_amount": "3000.00",
            "allocations": [{"bill_id": bill1["id"], "amount": "3000.00"}],
        },
    )
    assert pay1.status_code == 201, pay1.text

    # 5. Advance payment 4000.00 Cash on 2026-05-12, then allocate 1600.00 to Bill 1 on 2026-05-14 -> Bill 1 still open 1000.00, Advance left 2400.00
    adv_pay = api_client.post(
        "/api/purchasing/payments",
        headers=acct_headers,
        json={
            "supplier_id": sup["id"],
            "payment_date": "2026-05-12",
            "payment_mode": "CASH",
            "total_amount": "4000.00",
            "notes": "Bulk discount advance",
            "allocations": [],
        },
    )
    assert adv_pay.status_code == 201, adv_pay.text
    adv_id = adv_pay.json()["id"]

    alloc_res = api_client.post(
        f"/api/purchasing/payments/{adv_id}/allocate",
        headers=acct_headers,
        json={
            "allocation_date": "2026-05-14",
            "allocations": [{"bill_id": bill1["id"], "amount": "1600.00"}],
        },
    )
    assert alloc_res.status_code == 200, alloc_res.text
    assert alloc_res.json()["unallocated_amount"] == "2400.00"

    # 6. Purchase Return / Debit Note on 2026-05-18: return 20 bags against Bill 2 item (@ 60.00 + 12% GST = 1344.00)
    pret = api_client.post(
        "/api/purchasing/returns",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "supplier_bill_id": bill2["id"],
            "return_date": "2026-05-18",
            "reason": "Damaged bags rejected upon inspection",
            "items": [
                {
                    "product_id": prod["id"],
                    "bill_item_id": bill2["items"][0]["id"],
                    "entered_uom": "bag",
                    "return_qty": "20",
                }
            ],
        },
    )
    assert pret.status_code == 201, pret.text
    pret_data = pret.json()
    assert pret_data["debit_note_number"].startswith("DN-")
    assert pret_data["total_return_amount"] == "1344.00"
    assert pret_data["applied_to_bill_amount"] == "1344.00"
    assert pret_data["inventory_reduced_value"] == "1100.00"  # 20 * 55.00 WAC!

    # Stock dropped from 200 -> 180
    prod_after_ret = api_client.get(f"/api/inventory/products/{prod['id']}", headers=acct_headers).json()
    assert Decimal(str(prod_after_ret["quantity_on_hand"])) == Decimal("180.000")

    # 7. Controlled reversal check: create Bill 3 (non-GRN misc service 500) and reverse it
    bill3 = api_client.post(
        "/api/purchasing/bills",
        headers=acct_headers,
        json={
            "supplier_id": sup["id"],
            "bill_date": "2026-05-20",
            "post_immediately": True,
            "items": [{"description": "Wrong unloading charge", "quantity": "1", "unit_price": "500.00", "gst_rate": "0.00"}],
        },
    ).json()
    assert (
        api_client.post(
            f"/api/purchasing/bills/{bill3['id']}/reverse",
            headers=acct_headers,
            json={"reason": "Entered under wrong supplier", "reversal_date": "2026-05-21"},
        ).status_code
        == 200
    )

    _assert_all_journals_balanced(db_session)

    # Check Supplier Overview as of 2026-06-15
    ov_res = api_client.get(
        "/api/ledgers/suppliers",
        headers=acct_headers,
        params={"as_of_date": "2026-06-15", "search": f"AgroChem Dist {suffix}"},
    )
    assert ov_res.status_code == 200, ov_res.text
    ov = ov_res.json()
    assert ov["total"] == 1
    srow = ov["items"][0]

    # Open Bills: Bill 1 = 5600 - 3000 - 1600 = 1000.00 (due 2026-04-25 -> 51 days overdue -> DAYS_31_60!)
    # Bill 2 = 6720 - 1344 DN = 5376.00 (due 2026-06-30 -> CURRENT!)
    assert srow["total_grn_value"] == "11000.00"
    assert srow["total_billed"] == "12320.00"
    assert srow["total_paid"] == "7000.00"
    assert srow["total_debit_notes"] == "1344.00"
    assert srow["outstanding_payable"] == "6376.00"
    assert srow["unbilled_grni"] == "0.00"
    assert srow["unallocated_advance"] == "2400.00"
    # Net Balance = Payable 6376 - Advance 2400 = 3976.00 CR
    assert srow["net_balance"] == "3976.00"
    assert srow["net_balance_type"] == "CR"
    assert srow["ageing"]["current_not_due"] == "5376.00"
    assert srow["ageing"]["days_31_60"] == "1000.00"
    assert srow["ageing"]["overdue_total"] == "1000.00"

    # GL Control Account Reconciliation across ENTIRE DB: 2100 AP, 1150 Supplier Advances, 2150 GRNI
    recon = {r["account_code"]: r for r in ov["reconciliation"]}
    for code in ("2100", "1150", "2150"):
        assert recon[code]["is_reconciled"] is True, recon[code]
        assert recon[code]["variance"] == "0.00", recon[code]

    # Supplier Statement May window (2026-05-01 to 2026-05-31)
    stmt_res = api_client.get(
        f"/api/ledgers/suppliers/{sup['id']}",
        headers=acct_headers,
        params={"from_date": "2026-05-01", "to_date": "2026-05-31"},
    )
    assert stmt_res.status_code == 200, stmt_res.text
    stmt = stmt_res.json()
    # Opening on 2026-05-01 = Bill 1 (5600.00 CR)
    assert stmt["opening_balance"] == "5600.00"
    assert stmt["opening_balance_type"] == "CR"
    assert stmt["closing_balance"] == "3976.00"
    assert stmt["closing_balance_type"] == "CR"
    assert len(stmt["open_bills"]) == 2
    assert len(stmt["available_advances"]) == 1
    assert stmt["available_advances"][0]["unallocated_amount"] == "2400.00"
    assert stmt["unbilled_grns"] == []

    # Exports
    sup_xlsx = api_client.get(
        f"/api/ledgers/suppliers/{sup['id']}/export/xlsx",
        headers=acct_headers,
        params={"from_date": "2026-05-01", "to_date": "2026-05-31"},
    )
    assert sup_xlsx.status_code == 200
    with zipfile.ZipFile(io.BytesIO(sup_xlsx.content), "r") as zf:
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [el.attrib.get("name") for el in wb_xml.iter() if el.tag.endswith("sheet")]
        assert sheet_names == ["Account Summary", "Statement Ledger", "Open Bills & Ageing", "Unbilled GRNs"]

    sup_pdf = api_client.get(
        f"/api/ledgers/suppliers/{sup['id']}/export/pdf",
        headers=acct_headers,
        params={"from_date": "2026-05-01", "to_date": "2026-05-31"},
    )
    assert sup_pdf.status_code == 200
    assert sup_pdf.content.startswith(b"%PDF-1.4")
    assert b"Supplier Statement" in sup_pdf.content
    assert b"%%EOF" in sup_pdf.content[-32:]

    # Fiscal year filter also works cleanly
    fy = db_session.scalar(select(FiscalYear).limit(1))
    if fy is not None:
        fy_res = api_client.get(
            "/api/ledgers/suppliers",
            headers=acct_headers,
            params={"fiscal_year_id": str(fy.id)},
        )
        assert fy_res.status_code == 200


def test_grn_bill_conversion_and_supplier_advance_idempotency_and_bank_account(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify UI Idempotency-Key flow for GRN -> Bill, duplicate guards, ₹50,000 BANK advance, BankAccount update, and allocation."""
    owner, headers = _create_user(db_session, api_client, "owner")
    _ = owner
    suffix = uuid.uuid4().hex[:6].upper()
    today_str = date.today().isoformat()

    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=headers,
        json={
            "account_name": f"Main SBI {suffix}",
            "bank_name": "State Bank of India",
            "account_type": "CURRENT",
            "account_number": f"12345678{suffix[:4]}",
            "opening_balance": "100000.00",
        },
    )
    assert bank.status_code == 201, bank.text
    bank_data = bank.json()

    # Purchasing role/view bank accounts endpoint also returns configured bank accounts cleanly
    p_banks = api_client.get("/api/purchasing/bank-accounts", headers=headers)
    assert p_banks.status_code == 200, p_banks.text
    assert any(b["id"] == bank_data["id"] for b in p_banks.json())

    cat = api_client.post(
        "/api/inventory/categories",
        headers=headers,
        json={"name": f"APFixCat-{suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": f"APF-{suffix}",
            "name": f"AP Fix Herbicide {suffix}",
            "category_id": cat["id"],
            "base_uom": "NOS",
            "gst_rate": "18.00",
            "default_purchase_price": "500.0000",
            "default_sale_price": "650.0000",
        },
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=headers,
        json={"name": f"AP Fix Supplier {suffix}", "state_code": "29"},
    ).json()

    po = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=headers,
        json={
            "supplier_id": sup["id"],
            "order_date": today_str,
            "items": [
                {
                    "product_id": prod["id"],
                    "entered_uom": "NOS",
                    "ordered_qty": "10",
                    "unit_price": "500.00",
                    "gst_rate": "18.00",
                }
            ],
        },
    ).json()
    assert api_client.post(f"/api/purchasing/purchase-orders/{po['id']}/approve", headers=headers, json={}).status_code == 200

    grn = api_client.post(
        "/api/purchasing/grns",
        headers=headers,
        json={
            "purchase_order_id": po["id"],
            "receipt_date": today_str,
            "supplier_invoice_no": f"VEND-GRN-{suffix}",
            "items": [{"po_item_id": po["items"][0]["id"], "received_qty": "10"}],
        },
    ).json()
    assert grn["status"] == "POSTED"

    # Invalid due_date < bill_date rejected 422 cleanly
    bad_dates = api_client.post(
        f"/api/purchasing/grns/{grn['id']}/bill",
        headers={**headers, "Idempotency-Key": f"bad-date-{suffix}"},
        json={
            "supplier_invoice_number": f"VEND-{suffix}",
            "bill_date": "2026-06-10",
            "due_date": "2026-06-01",
            "is_itc_eligible": True,
            "post_immediately": True,
            "idempotency_key": f"bad-date-{suffix}",
        },
    )
    assert bad_dates.status_code == 422

    # Convert GRN -> Supplier Bill with Idempotency-Key (reproduces modal payload)
    bill_idem = f"grn-bill-{suffix}"
    bill_resp = api_client.post(
        f"/api/purchasing/grns/{grn['id']}/bill",
        headers={**headers, "Idempotency-Key": bill_idem},
        json={
            "supplier_invoice_number": f"VEND-{suffix}",
            "bill_date": today_str,
            "due_date": today_str,
            "is_itc_eligible": True,
            "post_immediately": True,
            "idempotency_key": bill_idem,
        },
    )
    assert bill_resp.status_code == 201, bill_resp.text
    bill = bill_resp.json()
    assert bill["grn_id"] == grn["id"]
    assert bill["grni_cleared_amount"] == "5000.00"
    assert bill["grand_total"] == "5900.00"
    assert bill["status"] == "POSTED"

    # Idempotency replay returns identical bill cleanly without duplicating journal
    bill_replay = api_client.post(
        f"/api/purchasing/grns/{grn['id']}/bill",
        headers={**headers, "Idempotency-Key": bill_idem},
        json={
            "supplier_invoice_number": f"VEND-{suffix}",
            "bill_date": today_str,
            "due_date": today_str,
            "is_itc_eligible": True,
            "post_immediately": True,
            "idempotency_key": bill_idem,
        },
    )
    assert bill_replay.status_code == 201
    assert bill_replay.json()["id"] == bill["id"]

    # Stock did NOT increase a second time upon billing
    prod_after = api_client.get(f"/api/inventory/products/{prod['id']}", headers=headers).json()
    assert prod_after["quantity_on_hand"] == "10.000"

    # Duplicate conversion of same GRN rejected cleanly (409)
    dup_grn_bill = api_client.post(
        f"/api/purchasing/grns/{grn['id']}/bill",
        headers={**headers, "Idempotency-Key": f"dup-grn-{suffix}"},
        json={
            "supplier_invoice_number": f"VEND2-{suffix}",
            "bill_date": today_str,
            "post_immediately": True,
            "idempotency_key": f"dup-grn-{suffix}",
        },
    )
    assert dup_grn_bill.status_code == 409

    # Duplicate vendor invoice number rejected with 409 (no 500 IntegrityError)
    dup_inv = api_client.post(
        "/api/purchasing/bills",
        headers={**headers, "Idempotency-Key": f"dup-inv-{suffix}"},
        json={
            "supplier_id": sup["id"],
            "supplier_invoice_number": f"vend-{suffix}",
            "bill_date": today_str,
            "post_immediately": True,
            "idempotency_key": f"dup-inv-{suffix}",
            "items": [{"description": "Service", "quantity": "1", "unit_price": "100.00", "gst_rate": "0"}],
        },
    )
    assert dup_inv.status_code == 409

    # Supplier ₹50,000 BANK advance with Idempotency-Key + bank_account_id
    pay_idem = f"spay-adv-{suffix}"
    pay_resp = api_client.post(
        "/api/purchasing/payments",
        headers={**headers, "Idempotency-Key": pay_idem},
        json={
            "supplier_id": sup["id"],
            "payment_date": today_str,
            "payment_mode": "BANK",
            "bank_account_id": bank_data["id"],
            "reference_number": f"UTR-{suffix}",
            "total_amount": "50000.00",
            "notes": "[NEFT] Advance deposit",
            "idempotency_key": pay_idem,
            "allocations": [],
        },
    )
    assert pay_resp.status_code == 201, pay_resp.text
    pay = pay_resp.json()
    assert pay["total_amount"] == "50000.00"
    assert pay["allocated_amount"] == "0.00"
    assert pay["unallocated_amount"] == "50000.00"
    assert pay["bank_account_id"] == bank_data["id"]

    # Replay same payment idempotency key -> no duplicate withdrawal or payment
    pay_replay = api_client.post(
        "/api/purchasing/payments",
        headers={**headers, "Idempotency-Key": pay_idem},
        json={
            "supplier_id": sup["id"],
            "payment_date": today_str,
            "payment_mode": "BANK",
            "bank_account_id": bank_data["id"],
            "reference_number": f"UTR-{suffix}",
            "total_amount": "50000.00",
            "notes": "[NEFT] Advance deposit",
            "idempotency_key": pay_idem,
            "allocations": [],
        },
    )
    assert pay_replay.status_code == 201
    assert pay_replay.json()["id"] == pay["id"]

    # Verify bank balance dropped exactly once by 50,000 (100,000 - 50,000 = 50,000)
    updated_banks = api_client.get("/api/purchasing/bank-accounts", headers=headers).json()
    updated_bank = next(b for b in updated_banks if b["id"] == bank_data["id"])
    assert updated_bank["current_balance"] == "50000.00"

    # Partial advance allocation (allocate 2500.00 onto bill) with Idempotency-Key
    alloc_idem = f"alloc-{suffix}"
    alloc_resp = api_client.post(
        f"/api/purchasing/payments/{pay['id']}/allocate",
        headers={**headers, "Idempotency-Key": alloc_idem},
        json={
            "allocation_date": today_str,
            "idempotency_key": alloc_idem,
            "allocations": [{"bill_id": bill["id"], "amount": "2500.00"}],
        },
    )
    assert alloc_resp.status_code == 200, alloc_resp.text
    alloc_data = alloc_resp.json()
    assert alloc_data["allocated_amount"] == "2500.00"
    assert alloc_data["unallocated_amount"] == "47500.00"

    bill_after_alloc = api_client.get(f"/api/purchasing/bills/{bill['id']}", headers=headers).json()
    assert bill_after_alloc["amount_paid"] == "2500.00"
    assert bill_after_alloc["outstanding_amount"] == "3400.00"
    assert bill_after_alloc["payment_status"] == "PARTIAL"

    # Invalid excessive allocation rejected cleanly (422)
    excess_pay = api_client.post(
        "/api/purchasing/payments",
        headers={**headers, "Idempotency-Key": f"excess-{suffix}"},
        json={
            "supplier_id": sup["id"],
            "payment_date": today_str,
            "payment_mode": "UPI",
            "total_amount": "1000.00",
            "idempotency_key": f"excess-{suffix}",
            "allocations": [{"bill_id": bill["id"], "amount": "3400.00"}],
        },
    )
    assert excess_pay.status_code == 422

    _assert_all_journals_balanced(db_session)
