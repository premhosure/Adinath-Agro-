"""PostgreSQL integration tests for GST Compliance & Return Reports (GSTR-1, GSTR-2B, GSTR-3B, Reconciliation, Exports)."""

from collections.abc import Generator
import io
import json
from decimal import Decimal
import uuid
import zipfile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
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
    username = f"gst_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"GST {role_name.title()}",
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


def test_gst_gstr1_gstr2b_gstr3b_reconciliation_and_exports(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify RBAC, GSTR-1 B2B/B2C/credit/debit notes, GSTR-2B import/matching/no-auto-ITC, GSTR-3B GL recon, and exports."""
    _, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")
    suffix = uuid.uuid4().hex[:6].upper()

    # 1. RBAC checks
    assert api_client.get("/api/reports/gst/summary").status_code == 401
    assert api_client.get("/api/reports/gst/summary", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/gst/export/xlsx", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/gst/export/pdf", headers=staff_headers).status_code == 403
    assert api_client.get("/api/reports/gst/summary", headers=acct_headers).status_code == 200

    # Set Store GSTIN & State Code = 29 (Karnataka) + open dedicated test FY 2085-86
    shop_upd = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={"gstin": "29AABCA1234F1Z5", "state_code": "29"},
    )
    assert shop_upd.status_code == 200, shop_upd.text
    fy = api_client.post(
        "/api/fiscal-years",
        headers=owner_headers,
        json={"indian_start_year": 2085, "status": "ACTIVE"},
    ).json()
    exp_cats = api_client.get("/api/expenses/categories", headers=owner_headers).json()

    # Out-of-FY tax_period must fail with 422
    assert (
        api_client.get(
            "/api/reports/gst/summary",
            headers=owner_headers,
            params={"fiscal_year_id": fy["id"], "tax_period": "2086-05"},
        ).status_code
        == 422
    )

    # 2. Create 18% GST catalog item & suppliers/customers (intra-state 29 + inter-state 27)
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"GST Cat {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"GST-{suffix}",
            "name": f"GST Micronutrient {suffix}",
            "category_id": cat["id"],
            "base_uom": "Unit",
            "default_purchase_price": "100.00",
            "default_sale_price": "200.00",
            "gst_rate": "18.00",
            "is_tax_inclusive": False,
        },
    ).json()

    sup_gstin_1 = "29AABCS1111F1Z2"
    sup_gstin_2 = "27AABCS2222F1Z9"
    sup1 = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Intra Supplier {suffix}", "gstin": sup_gstin_1, "state_code": "29"},
    ).json()
    sup2 = api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Inter Supplier {suffix}", "gstin": sup_gstin_2, "state_code": "27"},
    ).json()

    cust_b2b_gstin = "29AABCC3333F1Z8"
    cust_b2b = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"B2B Dealer {suffix}", "gstin": cust_b2b_gstin, "state_code": "29"},
    ).json()
    cust_b2c = api_client.post(
        "/api/billing/customers",
        headers=owner_headers,
        json={"name": f"Walkin Farmer {suffix}", "state_code": "27"},  # inter-state unregistered B2C
    ).json()

    # 3. Purchasing & Bills in May 2085 (tax_period=2085-05)
    # Bill 1 (Eligible ITC, Intra 29): Taxable 2000.00 -> CGST 180 + SGST 180 = 360.00 tax
    po1 = api_client.post(
        "/api/purchasing/purchase-orders",
        headers=owner_headers,
        json={
            "supplier_id": sup1["id"],
            "po_date": "2085-05-02",
            "items": [{"product_id": prod["id"], "entered_uom": "Unit", "ordered_qty": "20", "unit_price": "100.00", "gst_rate": "18.00"}],
        },
    ).json()
    api_client.post(f"/api/purchasing/purchase-orders/{po1['id']}/approve", headers=owner_headers)
    grn1 = api_client.post(
        "/api/purchasing/grns",
        headers=owner_headers,
        json={"purchase_order_id": po1["id"], "receipt_date": "2085-05-02", "items": [{"po_item_id": po1["items"][0]["id"], "received_qty": "20"}]},
    ).json()
    bill1 = api_client.post(
        f"/api/purchasing/grns/{grn1['id']}/bill",
        headers=owner_headers,
        json={"bill_date": "2085-05-03", "supplier_invoice_number": f"SUPINV1-{suffix}", "is_itc_eligible": True, "post_immediately": True},
    ).json()

    # Bill 2 (Ineligible ITC, Inter 27): Taxable 1000.00 -> IGST 180.00 (in-eligible)
    bill2 = api_client.post(
        "/api/purchasing/bills",
        headers=owner_headers,
        json={
            "supplier_id": sup2["id"],
            "bill_date": "2085-05-04",
            "supplier_invoice_number": f"SUPINV2-{suffix}",
            "is_itc_eligible": False,
            "post_immediately": True,
            "items": [{"description": "Blocked GST Input", "quantity": "1", "unit_price": "1000.00", "gst_rate": "18.00"}],
        },
    ).json()

    # Bill 3 (Eligible ITC Intra 29, NOT in 2B file -> test MISSING_IN_2B)
    bill3 = api_client.post(
        "/api/purchasing/bills",
        headers=owner_headers,
        json={
            "supplier_id": sup1["id"],
            "bill_date": "2085-05-05",
            "supplier_invoice_number": f"SUPINV3-{suffix}",
            "is_itc_eligible": True,
            "post_immediately": True,
            "items": [{"description": "Eligible Spare Bill", "quantity": "1", "unit_price": "500.00", "gst_rate": "18.00"}],
        },
    ).json()

    # Purchase Return Debit Note (2 units from sup1 -> Taxable 200, CGST 18, SGST 18 -> ITC Reversal 36.00)
    pret = api_client.post(
        "/api/purchasing/returns",
        headers=owner_headers,
        json={
            "supplier_id": sup1["id"],
            "supplier_bill_id": bill1["id"],
            "return_date": "2085-05-06",
            "reason": "Damaged packs returned",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Unit", "return_qty": "2", "unit_price": "100.00", "gst_rate": "18.00"}],
        },
    )
    assert pret.status_code == 201, pret.text

    # Expense with Eligible ITC (Taxable 500 -> CGST 45 + SGST 45 = 90)
    assert (
        api_client.post(
            "/api/expenses",
            headers=owner_headers,
            json={
                "expense_date": "2085-05-07",
                "category_id": exp_cats[0]["id"],
                "paid_to": "GST Transport Service",
                "description": "Freight with tax invoice",
                "supply_type": "INTRA_STATE",
                "is_itc_eligible": True,
                "post_immediately": True,
                "items": [{"description": "GTA freight", "quantity": "1", "unit_price": "500.00", "gst_rate": "18.00", "is_itc_eligible": True}],
            },
        ).status_code
        == 201
    )

    # 4. Outward B2B & B2C Sales + Sales Return Credit Note + Draft Invoice exclusion in 2085-05
    # B2B Invoice: 5 units * 200 = 1000.00 -> CGST 90 + SGST 90 = 180.00
    inv_b2b = api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust_b2b["id"],
            "invoice_date": "2085-05-10",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "5", "unit_price": "200.00"}],
        },
    ).json()
    api_client.post(
        "/api/billing/deliveries",
        headers=owner_headers,
        json={"invoice_id": inv_b2b["id"], "delivery_date": "2085-05-10", "items": [{"invoice_item_id": inv_b2b["items"][0]["id"], "delivered_qty": "5"}]},
    )
    # Sales Return Credit Note on B2B (1 unit -> Taxable 200, CGST 18 + SGST 18 = 36)
    sr_b2b = api_client.post(
        "/api/billing/returns",
        headers=owner_headers,
        json={
            "invoice_id": inv_b2b["id"],
            "return_date": "2085-05-11",
            "reason": "Excess qty returned",
            "post_immediately": True,
            "items": [{"invoice_item_id": inv_b2b["items"][0]["id"], "return_qty": "1", "disposition": "RESTOCK"}],
        },
    )
    assert sr_b2b.status_code == 201, sr_b2b.text

    # B2C Inter-state Invoice: 3 units * 200 = 600.00 -> IGST 108.00
    api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust_b2c["id"],
            "invoice_date": "2085-05-12",
            "place_of_supply_state_code": "27",
            "post_immediately": True,
            "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "3", "unit_price": "200.00"}],
        },
    )
    # Draft invoice in 2085-05 must NEVER appear in GST returns
    api_client.post(
        "/api/billing/invoices",
        headers=owner_headers,
        json={
            "customer_id": cust_b2b["id"],
            "invoice_date": "2085-05-14",
            "post_immediately": False,
            "items": [{"product_id": prod["id"], "entered_uom": "Unit", "quantity": "10", "unit_price": "200.00"}],
        },
    )

    # 5. Verify GSTR-1 preparation totals & GSTIN customer summary
    g1_resp = api_client.get(
        "/api/reports/gst/gstr1",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    )
    assert g1_resp.status_code == 200, g1_resp.text
    g1 = g1_resp.json()
    assert Decimal(g1["b2b_summary"]["taxable_value"]) == Decimal("1000.00")
    assert Decimal(g1["b2b_summary"]["cgst"]) == Decimal("90.00")
    assert Decimal(g1["b2b_summary"]["sgst"]) == Decimal("90.00")
    assert Decimal(g1["b2c_summary"]["taxable_value"]) == Decimal("600.00")
    assert Decimal(g1["b2c_summary"]["igst"]) == Decimal("108.00")
    assert Decimal(g1["credit_notes_summary"]["taxable_value"]) == Decimal("200.00")
    assert Decimal(g1["credit_notes_summary"]["total_tax"]) == Decimal("36.00")
    assert Decimal(g1["net_outward_summary"]["taxable_value"]) == Decimal("1400.00")
    assert Decimal(g1["net_outward_summary"]["cgst"]) == Decimal("72.00")
    assert Decimal(g1["net_outward_summary"]["sgst"]) == Decimal("72.00")
    assert Decimal(g1["net_outward_summary"]["igst"]) == Decimal("108.00")
    assert Decimal(g1["net_outward_summary"]["total_tax"]) == Decimal("252.00")
    assert any(c["customer_gstin"] == cust_b2b_gstin and Decimal(c["net_taxable_value"]) == Decimal("800.00") for c in g1["customer_gstin_summary"])

    # 6. Import GSTR-2B CSV (1 matched bill1, 1 ineligible bill2 with tax mismatch, 1 missing in ERP)
    csv_content = "\n".join([
        "Supplier GSTIN,Supplier Name,Invoice Number,Invoice Date,Taxable Value,CGST,SGST,IGST,ITC Availability",
        f"{sup_gstin_1},Intra Supplier,SUPINV1-{suffix},2085-05-03,2000.00,180.00,180.00,0.00,Y",
        f"{sup_gstin_2},Inter Supplier,SUPINV2-{suffix},2085-05-04,1000.00,0.00,0.00,200.00,N",
        f"29AABCM9999F1Z1,Unknown Vendor,MISS-999-{suffix},2085-05-08,500.00,45.00,45.00,0.00,Y",
    ]).encode("utf-8")

    # Staff cannot import GSTR-2B (403)
    assert (
        api_client.post(
            "/api/reports/gst/gstr2b/import",
            headers=staff_headers,
            params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
            files={"file": ("gstr2b_2085_05.csv", csv_content, "text/csv")},
        ).status_code
        == 403
    )

    imp_resp = api_client.post(
        "/api/reports/gst/gstr2b/import",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
        files={"file": ("gstr2b_2085_05.csv", csv_content, "text/csv")},
    )
    assert imp_resp.status_code == 201, imp_resp.text
    imp = imp_resp.json()
    assert imp["matched_count"] == 1
    assert imp["mismatched_count"] == 1
    assert imp["missing_in_erp_count"] == 1

    # Duplicate import rejected (409)
    assert (
        api_client.post(
            "/api/reports/gst/gstr2b/import",
            headers=acct_headers,
            params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
            files={"file": ("gstr2b_2085_05.csv", csv_content, "text/csv")},
        ).status_code
        == 409
    )

    # Check GSTR-2B state BEFORE validation: MATCHED bill1 MUST still be PENDING (never auto-claimed!)
    g2b = api_client.get(
        "/api/reports/gst/gstr2b",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    ).json()
    assert g2b["matched_count"] == 1
    assert g2b["mismatched_count"] == 1
    assert g2b["missing_in_erp_count"] == 1
    assert g2b["missing_in_2b_count"] == 1  # bill3
    assert Decimal(g2b["eligible_itc_total"]) == Decimal("0.00")
    assert Decimal(g2b["pending_itc_total"]) > Decimal("0.00")

    matched_entry = next(e for e in g2b["entries"] if e["match_status"] == "MATCHED")
    mismatched_entry = next(e for e in g2b["entries"] if e["match_status"] == "MISMATCHED")
    assert matched_entry["itc_claim_status"] == "PENDING"
    assert mismatched_entry["itc_claim_status"] == "INELIGIBLE"

    # Cannot approve ITC on mismatched/ineligible entry (422)
    assert (
        api_client.patch(
            f"/api/reports/gst/gstr2b/entries/{mismatched_entry['id']}/itc-status",
            headers=acct_headers,
            json={"itc_claim_status": "ELIGIBLE"},
        ).status_code
        == 422
    )
    # Validating MATCHED eligible entry succeeds cleanly
    val_resp = api_client.patch(
        f"/api/reports/gst/gstr2b/entries/{matched_entry['id']}/itc-status",
        headers=acct_headers,
        json={"itc_claim_status": "ELIGIBLE", "notes": "Verified against GSTR-2B & original tax invoice"},
    )
    assert val_resp.status_code == 200, val_resp.text
    assert val_resp.json()["itc_claim_status"] == "ELIGIBLE"

    # 7. Verify GSTR-3B Liability, ITC, Reversals & GL Reconciliation
    # Output Net Tax: CGST 72, SGST 72, IGST 108 -> Total 252.00
    # Eligible Books ITC: Bill1 (360) + Bill3 (90) + Expense (90) = 540.00 (CGST 270, SGST 270)
    # ITC Reversals (Purchase Return): CGST 18 + SGST 18 = 36.00 -> Net Books ITC = 504.00 (CGST 252, SGST 252)
    # Ineligible ITC: Bill2 = 180.00 IGST
    # Excess ITC Carry-Forward: CGST (252 - 72 = 180), SGST (252 - 72 = 180) -> Payable IGST 108.00, Excess CGST/SGST 360.00
    g3b = api_client.get(
        "/api/reports/gst/gstr3b",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    ).json()
    assert Decimal(g3b["net_outward_liability"]["total_tax"]) == Decimal("252.00")
    assert Decimal(g3b["eligible_itc_summary"]["total_tax"]) == Decimal("540.00")
    assert Decimal(g3b["ineligible_itc_summary"]["total_tax"]) == Decimal("180.00")
    assert Decimal(g3b["itc_reversals_summary"]["total_tax"]) == Decimal("36.00")
    assert Decimal(g3b["net_itc_available"]["total_tax"]) == Decimal("504.00")
    assert Decimal(g3b["validated_2b_itc"]) == Decimal("360.00")

    tot_row = next(r for r in g3b["tax_head_table"] if r["tax_head"] == "TOTAL")
    assert Decimal(tot_row["net_gst_payable"]) == Decimal("108.00")
    assert Decimal(tot_row["excess_itc_credit"]) == Decimal("360.00")
    assert all(gl["status"] == "MATCHED" and Decimal(gl["variance"]) == Decimal("0.00") for gl in g3b["gl_reconciliation"])

    # 8. Verify GST Reconciliation Summary & Exports (XLSX + PDF)
    recon = api_client.get(
        "/api/reports/gst/reconciliation",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    ).json()
    assert Decimal(recon["sales_vs_gl_variance"]) == Decimal("0.00")
    assert Decimal(recon["purchase_vs_gl_variance"]) == Decimal("0.00")
    assert Decimal(recon["purchase_vs_validated_2b_variance"]) == Decimal("144.00")  # 504 - 360
    assert len(recon["missing_and_mismatch_items"]) == 3  # 1 mismatched + 1 missing in ERP + 1 missing in 2B

    xlsx_resp = api_client.get(
        "/api/reports/gst/export/xlsx",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    )
    assert xlsx_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(xlsx_resp.content)) as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8")
        assert "GSTR-1" in wb
        assert "GSTR-2B" in wb

    pdf_resp = api_client.get(
        "/api/reports/gst/export/pdf",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-05"},
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    # Also verify GSTR-2B portal JSON import format works on another month cleanly
    portal_json = json.dumps({
        "data": {
            "docdata": {
                "b2b": [
                    {
                        "ctin": sup_gstin_1,
                        "trdnm": "Intra Supplier",
                        "inv": [
                            {"inum": f"JINV-{suffix}", "dt": "2085-06-05", "txval": 100.0, "cgst": 9.0, "sgst": 9.0, "igst": 0.0, "val": 118.0, "itcavl": "Y"}
                        ],
                    }
                ]
            }
        }
    }).encode("utf-8")
    j_imp = api_client.post(
        "/api/reports/gst/gstr2b/import",
        headers=acct_headers,
        params={"fiscal_year_id": fy["id"], "tax_period": "2085-06"},
        files={"file": ("gstr2b_2085_06.json", portal_json, "application/json")},
    )
    assert j_imp.status_code == 201, j_imp.text
    assert j_imp.json()["source_format"] == "JSON"
    assert j_imp.json()["missing_in_erp_count"] == 1

