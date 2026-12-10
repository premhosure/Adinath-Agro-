"""PostgreSQL integration tests for Cash Book, UPI Register, Multi-Bank Transfers, Statement Reconciliation, Daily Closing, Payment Summary, and Exports."""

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


def _create_user(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> tuple[User, dict[str, str]]:
    suffix = uuid.uuid4().hex[:8]
    username = f"cb_{role_name}_{suffix}"
    password = "StrongPassword123!"

    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"CB {role_name.title()}",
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


def _assert_all_journals_balanced(db_session: Session) -> None:
    posted = db_session.scalars(select(JournalEntry).where(JournalEntry.status == "POSTED")).all()
    for je in posted:
        assert je.total_debit == je.total_credit, f"Unbalanced journal {je.entry_number}"


def test_cash_book_daily_closing_variance_reopen_and_gl_1010_reconciliation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Cash Book (opening, sales receipts, expenses, supplier payments, cash bank deposit) and Daily Closing variance & RBAC."""
    _, owner_headers = _create_user(db_session, api_client, "owner")
    _, staff_headers = _create_user(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    assert api_client.get("/api/cash-bank/cash-book").status_code == 401
    assert api_client.get("/api/cash-bank/cash-book", headers=staff_headers).status_code == 200
    assert api_client.get("/api/cash-bank/cash-book/export/xlsx", headers=staff_headers).status_code == 403

    # Clear baseline date window by querying/testing on isolated future test dates or checking relative delta?
    # Note: DB contains baseline seeded/live 2026-12-10 records (12,603.00 Cash GL). Use a clean isolated test window
    # after measuring baseline GL 1010 balance prior to 2026-06-01 -> wait, live records are on 2026-12-08/10!
    # Pick dates in 2027-01-05 & 2027-01-10 or read opening cash prior to 2026-06-05! Wait: let's check dynamic baseline!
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
        json={"name": f"Cash Sup {suffix}", "state_code": "29"},
    ).json()
    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Cash Cust {suffix}", "state_code": "29"},
    ).json()
    exp_cat = api_client.get("/api/expenses/categories", headers=owner_headers).json()[0]

    bank = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={
            "account_name": f"HDFC Cash Test {suffix}",
            "bank_name": "HDFC Bank",
            "masked_account_number": "111122223333",
            "opening_balance": "1000.00",
        },
    ).json()
    assert bank["masked_account_number"] == "XXXXXXXX3333"

    d_pre = date(2026, 6, 5)
    d_day = date(2026, 6, 10)

    baseline_pre = api_client.get(
        "/api/cash-bank/cash-book",
        headers=owner_headers,
        params={"from_date": d_pre.isoformat(), "to_date": d_pre.isoformat()},
    ).json()
    base_open = Decimal(baseline_pre["opening_cash_balance"])

    # Pre-window (2026-06-05): +1000 Cash Receipt, -200 Cash Expense -> +800.00 net prior to d_day
    assert (
        api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": d_pre.isoformat(),
                "payment_mode": "CASH",
                "total_amount": "1000.00",
            },
        ).status_code
        == 201
    )
    exp1 = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": d_pre.isoformat(),
            "category_id": exp_cat["id"],
            "paid_to": f"Loader {suffix}",
            "description": "Cash unloading pre",
            "post_immediately": True,
            "initial_payment": {"payment_date": d_pre.isoformat(), "payment_mode": "CASH", "amount": "200.00"},
            "items": [{"description": "Hamali", "quantity": "1", "unit_price": "200.00", "gst_rate": "0.00"}],
        },
    )
    assert exp1.status_code == 201, exp1.text

    # On d_day (2026-06-10): +1500 Cash Receipt, -300 Cash Expense, -400 Cash Supplier Payment, -500 Cash Deposit to Bank
    assert (
        api_client.post(
            "/api/billing/receipts",
            headers=owner_headers,
            json={
                "customer_id": cust["id"],
                "receipt_date": d_day.isoformat(),
                "payment_mode": "CASH",
                "total_amount": "1500.00",
            },
        ).status_code
        == 201
    )
    exp2 = api_client.post(
        "/api/expenses",
        headers=owner_headers,
        json={
            "expense_date": d_day.isoformat(),
            "category_id": exp_cat["id"],
            "paid_to": f"Tea Stall {suffix}",
            "description": "Shop tea & water",
            "post_immediately": True,
            "initial_payment": {"payment_date": d_day.isoformat(), "payment_mode": "CASH", "amount": "300.00"},
            "items": [{"description": "Tea", "quantity": "1", "unit_price": "300.00", "gst_rate": "0.00"}],
        },
    )
    assert exp2.status_code == 201, exp2.text

    sp = api_client.post(
        "/api/purchasing/payments",
        headers=owner_headers,
        json={
            "supplier_id": sup["id"],
            "payment_date": d_day.isoformat(),
            "payment_mode": "CASH",
            "total_amount": "400.00",
            "notes": "Cash advance to supplier",
            "allocations": [],
        },
    )
    assert sp.status_code == 201, sp.text

    cdep = api_client.post(
        "/api/cash-bank/cash-bank-transfer",
        headers=owner_headers,
        json={
            "bank_account_id": bank["id"],
            "transfer_type": "CASH_DEPOSIT",
            "transaction_date": d_day.isoformat(),
            "amount": "500.00",
            "reference_number": f"CDEP-{suffix}",
            "description": "Deposit counter cash to HDFC",
        },
    )
    assert cdep.status_code == 201, cdep.text

    cb = api_client.get(
        "/api/cash-bank/cash-book",
        headers=owner_headers,
        params={"from_date": d_day.isoformat(), "to_date": d_day.isoformat()},
    ).json()
    expected_open = base_open + Decimal("800.00")
    assert Decimal(cb["opening_cash_balance"]) == expected_open
    assert Decimal(cb["total_cash_receipts"]) == Decimal("1500.00")
    assert Decimal(cb["total_cash_payments"]) == Decimal("1200.00")
    expected_close = expected_open + Decimal("300.00")
    assert Decimal(cb["closing_cash_balance"]) == expected_close
    assert Decimal(cb["gl_1010_balance"]) == expected_close
    assert cb["gl_variance"] == "0.00"
    assert cb["is_reconciled"] is True

    # Daily Closing preview
    prev = api_client.get(
        "/api/cash-bank/daily-closing/preview",
        headers=staff_headers,
        params={"closing_date": d_day.isoformat()},
    ).json()
    assert Decimal(prev["expected_closing_cash"]) == expected_close
    assert Decimal(prev["bank_deposits_total"]) == Decimal("500.00")

    # Staff can submit Daily Closing without posting variance adjustment (short by 50.00)
    short_counted = expected_close - Decimal("50.00")
    cl1 = api_client.post(
        "/api/cash-bank/daily-closings",
        headers=staff_headers,
        json={
            "closing_date": d_day.isoformat(),
            "actual_cash_counted": str(short_counted),
            "denomination_breakdown": {"500": 2, "100": 1},
            "notes": "Short Rs. 50 during evening count",
            "post_variance_adjustment": False,
        },
    )
    assert cl1.status_code == 201, cl1.text
    cl1_data = cl1.json()
    assert cl1_data["cash_difference"] == "-50.00"
    assert cl1_data["status"] == "CLOSED"

    # Duplicate close for same date MUST fail (409)
    dup_cl = api_client.post(
        "/api/cash-bank/daily-closings",
        headers=owner_headers,
        json={"closing_date": d_day.isoformat(), "actual_cash_counted": str(expected_close)},
    )
    assert dup_cl.status_code == 409

    # Staff cannot reopen (403); owner can reopen and post authorized variance adjustment journal!
    assert (
        api_client.post(
            f"/api/cash-bank/daily-closings/{cl1_data['id']}/reopen",
            headers=staff_headers,
            json={"reason": "Retry"},
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/cash-bank/daily-closings/{cl1_data['id']}/reopen",
            headers=owner_headers,
            json={"reason": "Authorized cash drawer variance adjustment"},
        ).status_code
        == 200
    )

    cl2 = api_client.post(
        "/api/cash-bank/daily-closings",
        headers=owner_headers,
        json={
            "closing_date": d_day.isoformat(),
            "actual_cash_counted": str(short_counted),
            "post_variance_adjustment": True,
            "notes": "Posted cash shortage adjustment",
        },
    )
    assert cl2.status_code == 201, cl2.text
    assert cl2.json()["adjustment_journal_number"] is not None

    # Now Cash Book GL 1010 matches physical cash counted!
    cb_after = api_client.get(
        "/api/cash-bank/cash-book",
        headers=owner_headers,
        params={"from_date": d_day.isoformat(), "to_date": d_day.isoformat()},
    ).json()
    assert Decimal(cb_after["gl_1010_balance"]) == short_counted
    assert cb_after["gl_variance"] == "0.00"
    _assert_all_journals_balanced(db_session)

    # Cash Book & Daily Closing Excel/PDF exports
    assert (
        api_client.get(
            "/api/cash-bank/cash-book/export/pdf",
            headers=owner_headers,
            params={"from_date": d_day.isoformat(), "to_date": d_day.isoformat()},
        ).content.startswith(b"%PDF-1.4")
    )
    assert (
        api_client.get(
            "/api/cash-bank/daily-closing/export/pdf",
            headers=owner_headers,
            params={"closing_date": d_day.isoformat()},
        ).content.startswith(b"%PDF-1.4")
    )
    assert (
        api_client.get(
            "/api/cash-bank/daily-closing/export/xlsx",
            headers=owner_headers,
            params={"closing_date": d_day.isoformat()},
        ).status_code
        == 200
    )


def test_upi_settlement_multi_bank_transfers_csv_xlsx_reconciliation_and_payment_summary(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify UPI collections/settlements/refunds, bank transfers (non-P&L), CSV/XLSX import duplicate guard, auto & manual reconciliation, BRS, and Payment Summary."""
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

    # Create Bank A and Bank B with separate GL accounts or shared 1020
    gl_bank_a = api_client.post(
        "/api/accounting/accounts",
        headers=owner_headers,
        json={"code": f"102A{suffix[:3]}", "name": f"HDFC Main {suffix}", "account_type": "ASSET"},
    ).json()
    gl_bank_b = api_client.post(
        "/api/accounting/accounts",
        headers=owner_headers,
        json={"code": f"102B{suffix[:3]}", "name": f"SBI Reserve {suffix}", "account_type": "ASSET"},
    ).json()

    bank_a = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={
            "account_name": f"HDFC Main {suffix}",
            "bank_name": "HDFC Bank",
            "account_type": "CURRENT",
            "masked_account_number": "444455556666",
            "upi_handle": f"adinath.{suffix.lower()}@hdfcbank",
            "gl_account_id": gl_bank_a["id"],
            "opening_balance": "5000.00",
            "opening_balance_date": "2026-07-01",
        },
    ).json()
    bank_b = api_client.post(
        "/api/accounting/bank-accounts",
        headers=owner_headers,
        json={
            "account_name": f"SBI Reserve {suffix}",
            "bank_name": "State Bank of India",
            "account_type": "SAVINGS",
            "masked_account_number": "777788889999",
            "gl_account_id": gl_bank_b["id"],
            "opening_balance": "1000.00",
            "opening_balance_date": "2026-07-01",
        },
    ).json()
    assert bank_a["masked_account_number"] == "XXXXXXXX6666"
    assert bank_b["masked_account_number"] == "XXXXXXXX9999"

    # Transfer 1500.00 from Bank A -> Bank B on 2026-07-05
    tr_date = date(2026, 7, 5)
    trf = api_client.post(
        "/api/cash-bank/bank-transfers",
        headers=acct_headers,
        json={
            "from_bank_account_id": bank_a["id"],
            "to_bank_account_id": bank_b["id"],
            "transfer_date": tr_date.isoformat(),
            "amount": "1500.00",
            "reference_number": f"IMPS-{suffix}",
            "description": "Shift reserve to SBI",
        },
    )
    assert trf.status_code == 201, trf.text

    # Verify transfer is NOT treated as Revenue or Expense in P&L!
    pnl_jul = api_client.get(
        "/api/insights/profit-loss",
        headers=owner_headers,
        params={"from_date": "2026-07-01", "to_date": "2026-07-31"},
    ).json()
    assert pnl_jul["gross_sales_revenue"] == "0.00"
    assert pnl_jul["operating_expenses"] == "0.00"

    cust = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"UPI Farmer {suffix}", "state_code": "29"},
    ).json()
    sup = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"UPI Vendor {suffix}", "state_code": "29"},
    ).json()
    exp_cat = api_client.get("/api/expenses/categories", headers=owner_headers).json()[0]

    # Confirmed UPI Receipt on 2026-07-06 into Bank A: 1200.00 with UTR1
    utr1 = f"UTR{suffix}001"
    rec1 = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2026-07-06",
            "payment_mode": "UPI",
            "bank_account_id": bank_a["id"],
            "reference_number": utr1,
            "is_offline_entry": False,
            "total_amount": "1200.00",
        },
    )
    assert rec1.status_code == 201, rec1.text
    assert rec1.json()["settlement_status"] == "CONFIRMED"

    # Pending offline UPI Receipt on 2026-07-07: 800.00
    utr2 = f"UTR{suffix}002"
    rec2 = api_client.post(
        "/api/billing/receipts",
        headers=owner_headers,
        json={
            "customer_id": cust["id"],
            "receipt_date": "2026-07-07",
            "payment_mode": "UPI",
            "is_offline_entry": True,
            "total_amount": "800.00",
        },
    )
    assert rec2.status_code == 201
    assert rec2.json()["settlement_status"] == "PENDING_VERIFICATION"

    # UPI Expense on Bank A: 250.00 on 2026-07-07
    utr_exp = f"UTREXP{suffix}"
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2026-07-07",
                "category_id": exp_cat["id"],
                "paid_to": "Courier UPI",
                "description": "Parcel UPI",
                "post_immediately": True,
                "initial_payment": {
                    "payment_date": "2026-07-07",
                    "payment_mode": "UPI",
                    "bank_account_id": bank_a["id"],
                    "reference_number": utr_exp,
                    "amount": "250.00",
                },
                "items": [{"description": "Courier", "quantity": "1", "unit_price": "250.00", "gst_rate": "0.00"}],
            },
        ).status_code
        == 201
    )

    # Supplier BANK Payment from Bank A: 400.00 on 2026-07-08
    assert (
        api_client.post(
            "/api/purchasing/payments",
            headers=owner_headers,
            json={
                "supplier_id": sup["id"],
                "payment_date": "2026-07-08",
                "payment_mode": "BANK",
                "bank_account_id": bank_a["id"],
                "reference_number": f"NEFT{suffix}",
                "total_amount": "400.00",
                "allocations": [],
            },
        ).status_code
        == 201
    )

    # Confirm offline UPI rec2 into Bank A with UTR2 -> Bank A balance = 5000 - 1500 + 1200 - 250 - 400 + 800 = 4850.00
    conf_rec2 = api_client.post(
        f"/api/billing/receipts/{rec2.json()['id']}/confirm",
        headers=owner_headers,
        json={"bank_account_id": bank_a["id"], "reference_number": utr2, "settlement_date": "2026-07-07"},
    )
    assert conf_rec2.status_code == 200, conf_rec2.text
    assert conf_rec2.json()["bank_account_id"] == bank_a["id"]

    # Check Bank Book for Bank A (gl_variance == 0.00, closing == 4850.00)
    bb_a = api_client.get(
        "/api/cash-bank/bank-book",
        headers=acct_headers,
        params={"bank_account_id": bank_a["id"], "from_date": "2026-07-01", "to_date": "2026-07-31"},
    ).json()
    assert Decimal(bb_a["closing_balance"]) == Decimal("4850.00")
    assert bb_a["gl_variance"] == "0.00"
    assert bb_a["is_reconciled"] is True

    # CSV Statement Preview + Commit Import:
    # Line 1: 1200 Credit matching UTR1 (Auto-Match!)
    # Line 2: 250 Debit matching UTREXP (Auto-Match!)
    # Line 3: 500 Credit (Partial payment towards rec2's 800 BankTransaction via manual match!)
    # Line 4: 45 Debit Bank SMS charge (Unmatched -> ignore later)
    csv_text = "\n".join([
        "Date,Description,Reference,Debit,Credit,Balance",
        f"06/07/2026,UPI CR FRM FARMER {utr1},{utr1},,1200.00,4700.00",
        f"07/07/2026,UPI DR COURIER {utr_exp},{utr_exp},250.00,,4450.00",
        f"07/07/2026,UPI PARTIAL BATCH SETTLEMENT,PART-{suffix},,500.00,4950.00",
        f"08/07/2026,SMS ALERT CHARGES,CHG-{suffix},45.00,,4905.00",
    ])
    prev_csv = api_client.post(
        f"/api/cash-bank/reconciliation/preview?bank_account_id={bank_a['id']}",
        headers=acct_headers,
        files={"file": ("hdfc_jul.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert prev_csv.status_code == 200, prev_csv.text
    p_data = prev_csv.json()
    assert p_data["valid_new_rows"] == 4
    assert p_data["duplicate_rows"] == 0
    assert p_data["auto_matchable_rows"] >= 2

    imp1 = api_client.post(
        "/api/cash-bank/reconciliation/import",
        headers=acct_headers,
        json={
            "bank_account_id": bank_a["id"],
            "file_name": p_data["file_name"],
            "file_format": p_data["file_format"],
            "file_hash": p_data["file_hash"],
            "auto_match": True,
            "skip_duplicates": True,
            "lines": p_data["lines"],
        },
    )
    assert imp1.status_code == 201, imp1.text

    # Re-uploading exact same CSV MUST flag duplicate file and reject duplicate commit (409)!
    prev_dup = api_client.post(
        f"/api/cash-bank/reconciliation/preview?bank_account_id={bank_a['id']}",
        headers=acct_headers,
        files={"file": ("hdfc_jul.csv", csv_text.encode("utf-8"), "text/csv")},
    ).json()
    assert prev_dup["is_duplicate_file"] is True
    assert prev_dup["duplicate_rows"] == 4
    assert (
        api_client.post(
            "/api/cash-bank/reconciliation/import",
            headers=acct_headers,
            json={
                "bank_account_id": bank_a["id"],
                "file_name": prev_dup["file_name"],
                "file_format": prev_dup["file_format"],
                "file_hash": prev_dup["file_hash"],
                "auto_match": True,
                "skip_duplicates": True,
                "lines": prev_dup["lines"],
            },
        ).status_code
        == 409
    )

    # Excel (.xlsx) Statement Upload containing 1 duplicate line (same UTR1 line) + 1 remaining 300.00 UPI settlement line!
    xlsx_bytes = build_xlsx_workbook([
        (
            "Statement",
            [
                ["Transaction Date", "Narration", "Ref No", "Debit", "Credit", "Balance"],
                ["2026-07-06", f"UPI CR FRM FARMER {utr1}", utr1, "", "1200.00", "4700.00"],
                ["2026-07-08", f"UPI SETTLEMENT BAL {utr2}", utr2, "", "300.00", "5205.00"],
            ],
            {1},
        )
    ])
    prev_xlsx = api_client.post(
        f"/api/cash-bank/reconciliation/preview?bank_account_id={bank_a['id']}",
        headers=acct_headers,
        files={"file": ("hdfc_jul_part2.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev_xlsx.status_code == 200, prev_xlsx.text
    px = prev_xlsx.json()
    assert px["file_format"] == "XLSX"
    assert px["duplicate_rows"] == 1
    assert px["valid_new_rows"] == 1

    assert (
        api_client.post(
            "/api/cash-bank/reconciliation/import",
            headers=acct_headers,
            json={
                "bank_account_id": bank_a["id"],
                "file_name": px["file_name"],
                "file_format": px["file_format"],
                "file_hash": px["file_hash"],
                "auto_match": False,
                "skip_duplicates": True,
                "lines": px["lines"],
            },
        ).status_code
        == 201
    )

    # Inspect BRS: find the 500 & 300 unmatched credit lines and manually match BOTH partially to rec2's 800 BankTransaction!
    brs = api_client.get(
        f"/api/cash-bank/reconciliation/{bank_a['id']}",
        headers=acct_headers,
        params={"as_of_date": "2026-07-31"},
    ).json()
    assert brs["matched_line_count"] == 2
    assert brs["unmatched_line_count"] == 3  # 500 Cr, 45 Dr, 300 Cr

    line_500 = next(l for l in brs["lines"] if l["credit_amount"] == "500.00")
    line_300 = next(l for l in brs["lines"] if l["credit_amount"] == "300.00")
    line_45 = next(l for l in brs["lines"] if l["debit_amount"] == "45.00")
    cand_800 = next(c for c in brs["unmatched_erp_entries"] if c["available_amount"] == "800.00")

    # Match 500 -> rec2's BankTransaction (leaving 300 available on rec2's BankTransaction!)
    m1 = api_client.post(
        f"/api/cash-bank/reconciliation/lines/{line_500['id']}/match",
        headers=acct_headers,
        json={"allocations": [{"erp_source_type": cand_800["erp_source_type"], "erp_source_id": cand_800["erp_source_id"], "matched_amount": "500.00"}]},
    )
    assert m1.status_code == 200, m1.text
    assert m1.json()["match_status"] == "MATCHED"

    # Match remaining 300 -> rec2's BankTransaction -> rec2 is now MATCHED!
    m2 = api_client.post(
        f"/api/cash-bank/reconciliation/lines/{line_300['id']}/match",
        headers=acct_headers,
        json={"allocations": [{"erp_source_type": cand_800["erp_source_type"], "erp_source_id": cand_800["erp_source_id"], "matched_amount": "300.00"}]},
    )
    assert m2.status_code == 200, m2.text

    # Verify UPI Register shows BOTH rec1 & rec2 MATCHED to bank statements!
    upi_reg = api_client.get(
        "/api/cash-bank/upi-transactions",
        headers=acct_headers,
        params={"from_date": "2026-07-01", "to_date": "2026-07-31"},
    ).json()
    upi_by_ref = {u["upi_reference"]: u for u in upi_reg["items"] if u["upi_reference"]}
    assert upi_by_ref[utr1]["reconciliation_status"] == "MATCHED"
    assert upi_by_ref[utr2]["reconciliation_status"] == "MATCHED"
    assert upi_by_ref[utr_exp]["reconciliation_status"] == "MATCHED"

    # Test Ignore + Unmatch round-trip on line_45 & line_300
    assert (
        api_client.post(
            f"/api/cash-bank/reconciliation/lines/{line_45['id']}/ignore",
            headers=acct_headers,
            json={"reason": "Small SMS charge pending monthly bank fee entry"},
        ).json()["match_status"]
        == "IGNORED"
    )
    unm = api_client.post(
        f"/api/cash-bank/reconciliation/lines/{line_300['id']}/unmatch",
        headers=acct_headers,
        json={"reason": "Verify unmatch audit trail"},
    )
    assert unm.status_code == 200
    assert unm.json()["match_status"] == "UNMATCHED"

    # Check Payment Summary (July window)
    ps = api_client.get(
        "/api/cash-bank/payment-summary",
        headers=acct_headers,
        params={"from_date": "2026-07-01", "to_date": "2026-07-31"},
    ).json()
    assert Decimal(ps["total_customer_receipts"]) == Decimal("2000.00")
    assert Decimal(ps["total_supplier_payments"]) == Decimal("400.00")
    assert Decimal(ps["total_expenses"]) == Decimal("250.00")
    assert Decimal(ps["total_bank_transfers"]) == Decimal("1500.00")
    assert len(ps["monthly_series"]) == 1

    # Verify remaining Excel & PDF export endpoints return valid binary documents
    for path, params in (
        ("/api/cash-bank/upi-transactions/export/xlsx", {"from_date": "2026-07-01", "to_date": "2026-07-31"}),
        ("/api/cash-bank/upi-transactions/export/pdf", {"from_date": "2026-07-01", "to_date": "2026-07-31"}),
        ("/api/cash-bank/bank-book/export/xlsx", {"bank_account_id": bank_a["id"], "from_date": "2026-07-01", "to_date": "2026-07-31"}),
        ("/api/cash-bank/bank-book/export/pdf", {"bank_account_id": bank_a["id"], "from_date": "2026-07-01", "to_date": "2026-07-31"}),
        (f"/api/cash-bank/reconciliation/{bank_a['id']}/export/xlsx", {"as_of_date": "2026-07-31"}),
        (f"/api/cash-bank/reconciliation/{bank_a['id']}/export/pdf", {"as_of_date": "2026-07-31"}),
        ("/api/cash-bank/payment-summary/export/xlsx", {"from_date": "2026-07-01", "to_date": "2026-07-31"}),
        ("/api/cash-bank/payment-summary/export/pdf", {"from_date": "2026-07-01", "to_date": "2026-07-31"}),
    ):
        res = api_client.get(path, headers=acct_headers, params=params)
        assert res.status_code == 200, f"Export {path} failed: {res.text}"
        if path.endswith("/pdf"):
            assert res.content.startswith(b"%PDF-1.4")
            assert b"%%EOF" in res.content[-32:]
        else:
            with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
                assert "xl/workbook.xml" in zf.namelist()
                ET.fromstring(zf.read("xl/workbook.xml"))

    _assert_all_journals_balanced(db_session)
