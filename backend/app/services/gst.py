"""GST Compliance & Return Preparation service (GSTR-1, GSTR-2B import/reconciliation, GSTR-3B, GL Reconciliation)."""

import calendar
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.accounting import Account, Gstr2bEntry, Gstr2bImport, JournalEntry, JournalEntryLine
from app.models.auth import User
from app.models.billing import SalesInvoice, SalesReturn
from app.models.expense import Expense
from app.models.governance import AuditLog, FiscalYear
from app.models.purchasing import PurchaseReturn, Supplier, SupplierBill
from app.repositories.billing import BillingRepository
from app.schemas.gst import (
    GstComplianceOverviewResponse,
    GstGlReconciliationRow,
    GstMismatchItem,
    GstPeriodMeta,
    GstReconciliationReportResponse,
    GstTaxBreakup,
    Gstr1CustomerGstinSummaryRow,
    Gstr1InvoiceRow,
    Gstr1ReportResponse,
    Gstr2bEntryResponse,
    Gstr2bImportSummaryResponse,
    Gstr2bItcStatusUpdateRequest,
    Gstr2bMissingIn2bRow,
    Gstr2bReconciliationResponse,
    Gstr3bLiabilityRow,
    Gstr3bReportResponse,
)
from app.services.insights import _indian_fy_for_date, list_selectable_fiscal_years
from app.services.product_import import _norm_header, _parse_csv_rows, _parse_xlsx_rows

_ZERO = Decimal("0.00")
_TOLERANCE = Decimal("1.00")


def _q2(val: Decimal | int | float | str | None) -> Decimal:
    if val is None or val == "":
        return _ZERO
    cleaned = str(val).replace(",", "").replace("₹", "").strip()
    if not cleaned or cleaned.upper() in {"-", "—", "NA", "N/A"}:
        return _ZERO
    return Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _norm_inv(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"[^A-Z0-9]", "", val.strip().upper())


def _norm_gstin(val: str | None) -> str:
    return (val or "").strip().upper()


def _parse_any_date(raw: str | date | datetime | None) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Invoice date is missing.")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized invoice date format '{s}'. Expected YYYY-MM-DD or DD-MM-YYYY.")


def _resolve_gst_period(
    db: Session,
    *,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    tax_period: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> GstPeriodMeta:
    selectable_fys = list_selectable_fiscal_years(db)
    shop = BillingRepository.get_shop_settings(db)
    today = date.today()

    fy_opt = None
    if fiscal_year_id is not None:
        fy_opt = next((o for o in selectable_fys if o.id == str(fiscal_year_id)), None)
        if fy_opt is None:
            db_fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fiscal_year_id))
            if db_fy is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
            fy_s, fy_e, fy_label, resolved_id = db_fy.start_date, db_fy.end_date, db_fy.name, db_fy.id
        else:
            fy_s, fy_e, fy_label = fy_opt.start_date, fy_opt.end_date, fy_opt.label
            resolved_id = uuid.UUID(fy_opt.id) if fy_opt.id else None
    elif fy_code and fy_code.strip():
        target = fy_code.strip().lower()
        fy_opt = next((o for o in selectable_fys if o.code.lower() == target), None)
        if fy_opt is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Financial year '{fy_code}' not found.")
        fy_s, fy_e, fy_label = fy_opt.start_date, fy_opt.end_date, fy_opt.label
        resolved_id = uuid.UUID(fy_opt.id) if fy_opt.id else None
    else:
        matching = next((o for o in selectable_fys if o.start_date <= today <= o.end_date), None)
        if matching is not None:
            fy_s, fy_e, fy_label = matching.start_date, matching.end_date, matching.label
            resolved_id = uuid.UUID(matching.id) if matching.id else None
        else:
            code, fy_s, fy_e = _indian_fy_for_date(today)
            fy_label = f"FY {code} (Apr {fy_s.year} - Mar {fy_e.year})"
            resolved_id = None

    eff_period = (tax_period or "").strip()
    if from_date is not None or to_date is not None:
        eff_from = from_date or fy_s
        eff_to = to_date or fy_e
        if not eff_period:
            eff_period = eff_from.strftime("%Y-%m")
    elif eff_period:
        if not re.fullmatch(r"\d{4}-\d{2}", eff_period):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Tax period must be formatted as YYYY-MM (e.g. 2026-12).",
            )
        yr, mo = map(int, eff_period.split("-"))
        if not (1 <= mo <= 12):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid tax period month.")
        eff_from = date(yr, mo, 1)
        eff_to = date(yr, mo, calendar.monthrange(yr, mo)[1])
        # Enforce period stays inside explicitly selected FY if one was chosen
        if (fiscal_year_id is not None or (fy_code and fy_code.strip())) and (eff_to < fy_s or eff_from > fy_e):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Tax period {eff_period} falls outside selected financial year '{fy_label}'.",
            )
    else:
        eff_from = fy_s
        eff_to = fy_e
        eff_period = (today if fy_s <= today <= fy_e else fy_e).strftime("%Y-%m")

    if eff_from > eff_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )

    return GstPeriodMeta(
        fiscal_year_id=resolved_id,
        fiscal_year_label=fy_label,
        tax_period=eff_period,
        from_date=eff_from,
        to_date=eff_to,
        shop_gstin=shop.gstin,
        shop_name=shop.shop_name,
        selectable_fiscal_years=selectable_fys,
    )


def _sum_breakup(rows: list[Gstr1InvoiceRow]) -> GstTaxBreakup:
    return GstTaxBreakup(
        taxable_value=_q2(sum((r.taxable_value for r in rows), _ZERO)),
        cgst=_q2(sum((r.cgst for r in rows), _ZERO)),
        sgst=_q2(sum((r.sgst for r in rows), _ZERO)),
        igst=_q2(sum((r.igst for r in rows), _ZERO)),
        cess=_ZERO,
        total_tax=_q2(sum((r.total_tax for r in rows), _ZERO)),
        invoice_value=_q2(sum((r.document_value for r in rows), _ZERO)),
        document_count=len(rows),
    )


def get_gstr1_report(
    db: Session,
    *,
    meta: GstPeriodMeta,
    supply_type: str | None = None,
    gstin_filter: str | None = None,
) -> Gstr1ReportResponse:
    """Summarize outward posted Sales Invoices (B2B/B2C), Sales Credit Notes, and Supplier Debit Notes."""
    inv_stmt = (
        select(SalesInvoice)
        .where(
            SalesInvoice.financial_status == "POSTED",
            SalesInvoice.invoice_date >= meta.from_date,
            SalesInvoice.invoice_date <= meta.to_date,
        )
        .order_by(SalesInvoice.invoice_date.asc(), SalesInvoice.invoice_number.asc())
    )
    sr_stmt = (
        select(SalesReturn)
        .where(
            SalesReturn.status == "POSTED",
            SalesReturn.return_date >= meta.from_date,
            SalesReturn.return_date <= meta.to_date,
        )
        .order_by(SalesReturn.return_date.asc(), SalesReturn.return_number.asc())
    )
    pr_stmt = (
        select(PurchaseReturn)
        .options(selectinload(PurchaseReturn.supplier))
        .where(
            PurchaseReturn.status == "POSTED",
            PurchaseReturn.return_date >= meta.from_date,
            PurchaseReturn.return_date <= meta.to_date,
        )
        .order_by(PurchaseReturn.return_date.asc(), PurchaseReturn.return_number.asc())
    )

    if supply_type and supply_type.strip().upper() in {"INTRA_STATE", "INTER_STATE"}:
        st_up = supply_type.strip().upper()
        inv_stmt = inv_stmt.where(SalesInvoice.supply_type == st_up)
        sr_stmt = sr_stmt.where(SalesReturn.supply_type == st_up)
        pr_stmt = pr_stmt.where(PurchaseReturn.supply_type == st_up)

    if gstin_filter and gstin_filter.strip():
        gpat = f"%{gstin_filter.strip().upper()}%"
        inv_stmt = inv_stmt.where(func.upper(func.coalesce(SalesInvoice.customer_gstin_snapshot, "")).like(gpat))
        sr_stmt = sr_stmt.where(func.upper(func.coalesce(SalesReturn.customer_gstin_snapshot, "")).like(gpat))

    invoices = list(db.scalars(inv_stmt).all())
    sales_returns = list(db.scalars(sr_stmt).all())
    purchase_returns = list(db.scalars(pr_stmt).all())

    b2b_rows: list[Gstr1InvoiceRow] = []
    b2c_rows: list[Gstr1InvoiceRow] = []
    cn_rows: list[Gstr1InvoiceRow] = []
    dn_rows: list[Gstr1InvoiceRow] = []

    cust_buckets: dict[tuple[uuid.UUID | None, str, str], dict] = {}

    def _get_bucket(cid: uuid.UUID | None, cname: str, cgstin: str | None, cat: str) -> dict:
        key = (cid, (cgstin or "").strip().upper(), cname.strip())
        if key not in cust_buckets:
            cust_buckets[key] = {
                "customer_id": cid,
                "customer_name": cname,
                "customer_gstin": (cgstin or "").strip().upper() or None,
                "supply_category": cat,
                "invoice_count": 0,
                "credit_note_count": 0,
                "taxable": _ZERO,
                "cgst": _ZERO,
                "sgst": _ZERO,
                "igst": _ZERO,
                "tax": _ZERO,
                "val": _ZERO,
            }
        return cust_buckets[key]

    for inv in invoices:
        gstin = _norm_gstin(inv.customer_gstin_snapshot) or None
        is_b2b = bool(gstin)
        doc_type = "B2B" if is_b2b else (
            "B2C_LARGE"
            if inv.supply_type == "INTER_STATE" and _q2(inv.grand_total) > Decimal("250000.00")
            else "B2C_SMALL"
        )
        row = Gstr1InvoiceRow(
            document_id=inv.id,
            document_number=inv.invoice_number,
            document_date=inv.invoice_date,
            document_type=doc_type,
            party_name=inv.customer_name_snapshot,
            party_gstin=gstin,
            place_of_supply=inv.place_of_supply_state_code,
            supply_type=inv.supply_type,
            taxable_value=_q2(inv.taxable_after_discount),
            cgst=_q2(inv.cgst_total),
            sgst=_q2(inv.sgst_total),
            igst=_q2(inv.igst_total),
            total_tax=_q2(inv.tax_total),
            document_value=_q2(inv.grand_total),
        )
        if is_b2b:
            b2b_rows.append(row)
        else:
            b2c_rows.append(row)

        b = _get_bucket(inv.customer_id, inv.customer_name_snapshot, gstin, "B2B" if is_b2b else "B2C")
        b["invoice_count"] += 1
        b["taxable"] = _q2(b["taxable"] + row.taxable_value)
        b["cgst"] = _q2(b["cgst"] + row.cgst)
        b["sgst"] = _q2(b["sgst"] + row.sgst)
        b["igst"] = _q2(b["igst"] + row.igst)
        b["tax"] = _q2(b["tax"] + row.total_tax)
        b["val"] = _q2(b["val"] + row.document_value)

    for sr in sales_returns:
        gstin = _norm_gstin(sr.customer_gstin_snapshot) or None
        is_b2b = bool(gstin)
        cn_no = sr.credit_note_number or sr.return_number
        row = Gstr1InvoiceRow(
            document_id=sr.id,
            document_number=cn_no,
            document_date=sr.return_date,
            document_type="CREDIT_NOTE_B2B" if is_b2b else "CREDIT_NOTE_B2C",
            party_name=sr.customer_name_snapshot,
            party_gstin=gstin,
            place_of_supply=sr.customer_state_code_snapshot,
            supply_type=sr.supply_type,
            taxable_value=_q2(sr.subtotal_taxable),
            cgst=_q2(sr.cgst_total),
            sgst=_q2(sr.sgst_total),
            igst=_q2(sr.igst_total),
            total_tax=_q2(sr.tax_total),
            document_value=_q2(sr.total_return_amount),
            original_document_number=sr.original_invoice_number,
        )
        cn_rows.append(row)

        b = _get_bucket(sr.customer_id, sr.customer_name_snapshot, gstin, "B2B" if is_b2b else "B2C")
        b["credit_note_count"] += 1
        b["taxable"] = _q2(b["taxable"] - row.taxable_value)
        b["cgst"] = _q2(b["cgst"] - row.cgst)
        b["sgst"] = _q2(b["sgst"] - row.sgst)
        b["igst"] = _q2(b["igst"] - row.igst)
        b["tax"] = _q2(b["tax"] - row.total_tax)
        b["val"] = _q2(b["val"] - row.document_value)

    for pr in purchase_returns:
        sup = pr.supplier
        sup_gstin = _norm_gstin(sup.gstin if sup else None) or None
        if gstin_filter and gstin_filter.strip() and gstin_filter.strip().upper() not in (sup_gstin or ""):
            continue
        dn_rows.append(
            Gstr1InvoiceRow(
                document_id=pr.id,
                document_number=pr.debit_note_number or pr.return_number,
                document_date=pr.return_date,
                document_type="DEBIT_NOTE_PURCHASE_RETURN",
                party_name=sup.name if sup else "Supplier",
                party_gstin=sup_gstin,
                place_of_supply=sup.state_code if sup else None,
                supply_type=pr.supply_type,
                taxable_value=_q2(pr.subtotal_taxable),
                cgst=_q2(pr.cgst_total),
                sgst=_q2(pr.sgst_total),
                igst=_q2(pr.igst_total),
                total_tax=_q2(pr.tax_total),
                document_value=_q2(pr.total_return_amount),
            )
        )

    b2b_sum = _sum_breakup(b2b_rows)
    b2c_sum = _sum_breakup(b2c_rows)
    cn_sum = _sum_breakup(cn_rows)
    dn_sum = _sum_breakup(dn_rows)

    net_outward = GstTaxBreakup(
        taxable_value=_q2(b2b_sum.taxable_value + b2c_sum.taxable_value - cn_sum.taxable_value),
        cgst=_q2(b2b_sum.cgst + b2c_sum.cgst - cn_sum.cgst),
        sgst=_q2(b2b_sum.sgst + b2c_sum.sgst - cn_sum.sgst),
        igst=_q2(b2b_sum.igst + b2c_sum.igst - cn_sum.igst),
        cess=_ZERO,
        total_tax=_q2(b2b_sum.total_tax + b2c_sum.total_tax - cn_sum.total_tax),
        invoice_value=_q2(b2b_sum.invoice_value + b2c_sum.invoice_value - cn_sum.invoice_value),
        document_count=b2b_sum.document_count + b2c_sum.document_count + cn_sum.document_count,
    )

    cust_summary = [
        Gstr1CustomerGstinSummaryRow(
            customer_id=b["customer_id"],
            customer_name=b["customer_name"],
            customer_gstin=b["customer_gstin"],
            supply_category=b["supply_category"],
            invoice_count=b["invoice_count"],
            credit_note_count=b["credit_note_count"],
            net_taxable_value=b["taxable"],
            net_cgst=b["cgst"],
            net_sgst=b["sgst"],
            net_igst=b["igst"],
            net_total_tax=b["tax"],
            net_value=b["val"],
        )
        for b in sorted(cust_buckets.values(), key=lambda x: (-x["taxable"], x["customer_name"]))
    ]

    return Gstr1ReportResponse(
        meta=meta,
        b2b_summary=b2b_sum,
        b2c_summary=b2c_sum,
        credit_notes_summary=cn_sum,
        debit_notes_summary=dn_sum,
        net_outward_summary=net_outward,
        b2b_rows=b2b_rows,
        b2c_rows=b2c_rows,
        credit_note_rows=cn_rows,
        debit_note_rows=dn_rows,
        customer_gstin_summary=cust_summary,
    )


def _parse_gstr2b_file(raw_bytes: bytes, file_name: str) -> tuple[str, list[dict]]:
    ext = file_name.rsplit(".", 1)[-1].strip().lower() if "." in file_name else ""
    if ext == "json":
        try:
            doc = json.loads(raw_bytes.decode("utf-8-sig"))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Invalid GSTR-2B JSON: {exc}") from exc
        raw_items: list[dict] = []
        if isinstance(doc, list):
            raw_items = doc
        elif isinstance(doc, dict):
            if isinstance(doc.get("entries"), list):
                raw_items = doc["entries"]
            else:
                b2b_list = doc.get("data", {}).get("docdata", {}).get("b2b") or doc.get("docdata", {}).get("b2b") or []
                for sup in b2b_list:
                    sgstin = _norm_gstin(sup.get("ctin"))
                    sname = sup.get("trdnm") or sup.get("supplier_name") or sgstin or "Supplier"
                    for inv in sup.get("inv", []):
                        raw_items.append(
                            {
                                "supplier_gstin": sgstin,
                                "supplier_name": sname,
                                "invoice_number": inv.get("inum"),
                                "invoice_date": inv.get("dt"),
                                "taxable_value": inv.get("txval", 0),
                                "cgst": inv.get("cgst", 0),
                                "sgst": inv.get("sgst", 0),
                                "igst": inv.get("igst", 0),
                                "cess": inv.get("cess", 0),
                                "invoice_value": inv.get("val"),
                                "itc_availability": inv.get("itcavl", "Y"),
                            }
                        )
        parsed = []
        for idx, item in enumerate(raw_items, start=1):
            gstin = _norm_gstin(item.get("supplier_gstin") or item.get("gstin") or item.get("ctin"))
            inv_no = str(item.get("invoice_number") or item.get("inum") or "").strip().upper()
            if not gstin or not inv_no:
                continue
            inv_dt = _parse_any_date(item.get("invoice_date") or item.get("dt"))
            taxable = _q2(item.get("taxable_value") or item.get("txval") or 0)
            cgst = _q2(item.get("cgst") or item.get("cgst_amount") or 0)
            sgst = _q2(item.get("sgst") or item.get("sgst_amount") or 0)
            igst = _q2(item.get("igst") or item.get("igst_amount") or 0)
            cess = _q2(item.get("cess") or item.get("cess_amount") or 0)
            tot_tax = _q2(cgst + sgst + igst + cess)
            inv_val = _q2(item.get("invoice_value") or item.get("val")) or _q2(taxable + tot_tax)
            avl_raw = str(item.get("itc_availability") or item.get("gstr2b_itc_availability") or "AVAILABLE").strip().upper()
            avl = "INELIGIBLE" if avl_raw in {"N", "NO", "NOT_AVAILABLE", "INELIGIBLE"} else "AVAILABLE"
            parsed.append(
                {
                    "row_number": idx,
                    "supplier_gstin": gstin[:15],
                    "supplier_name": str(item.get("supplier_name") or gstin)[:160],
                    "invoice_number": inv_no[:64],
                    "invoice_date": inv_dt,
                    "taxable_value": taxable,
                    "cgst_amount": cgst,
                    "sgst_amount": sgst,
                    "igst_amount": igst,
                    "cess_amount": cess,
                    "total_tax": tot_tax,
                    "invoice_value": inv_val,
                    "gstr2b_itc_availability": avl,
                }
            )
        return "JSON", parsed

    if ext == "csv":
        fmt = "CSV"
        matrix = _parse_csv_rows(raw_bytes)
    elif ext in {"xlsx", "xlsm"}:
        fmt = "XLSX"
        matrix = _parse_xlsx_rows(raw_bytes)
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unsupported GSTR-2B file format. Upload .csv, .xlsx, or .json.",
        )

    if len(matrix) < 2:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="GSTR-2B file contains no data rows.")

    gstin_keys = {"suppliergstin", "gstinofsupplier", "gstin", "ctin"}
    inv_keys = {"invoicenumber", "invoiceno", "supplierinvoicenumber", "billnumber", "inum"}
    hdr_idx = 0
    for r_i, cand in enumerate(matrix[:10]):
        norm_set = {_norm_header(c) for c in cand if c}
        if (norm_set & gstin_keys) and (norm_set & inv_keys):
            hdr_idx = r_i
            break

    header_keys = [_norm_header(c) for c in matrix[hdr_idx]]
    data_rows = matrix[hdr_idx + 1 :]
    if not data_rows:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="GSTR-2B file contains no data rows.")

    parsed_rows: list[dict] = []
    for idx, row_vals in enumerate(data_rows, start=hdr_idx + 2):
        normed = {
            header_keys[c_idx]: ("" if row_vals[c_idx] is None else str(row_vals[c_idx]).strip())
            for c_idx in range(min(len(header_keys), len(row_vals)))
            if header_keys[c_idx]
        }
        gstin = _norm_gstin(
            normed.get("suppliergstin")
            or normed.get("gstinofsupplier")
            or normed.get("gstin")
            or normed.get("ctin")
        )
        inv_no = (
            normed.get("invoicenumber")
            or normed.get("invoiceno")
            or normed.get("supplierinvoicenumber")
            or normed.get("billnumber")
            or normed.get("inum")
            or ""
        ).strip().upper()
        if not gstin and not inv_no:
            continue
        if not gstin or not inv_no:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Row {idx} is missing Supplier GSTIN or Invoice Number.",
            )
        try:
            inv_dt = _parse_any_date(normed.get("invoicedate") or normed.get("billdate") or normed.get("dt"))
            taxable = _q2(normed.get("taxablevalue") or normed.get("taxableamount") or normed.get("txval") or 0)
            cgst = _q2(normed.get("cgst") or normed.get("cgstamount") or normed.get("centraltax") or 0)
            sgst = _q2(normed.get("sgst") or normed.get("sgstamount") or normed.get("stateutttax") or normed.get("statetax") or 0)
            igst = _q2(normed.get("igst") or normed.get("igstamount") or normed.get("integratedtax") or 0)
            cess = _q2(normed.get("cess") or normed.get("cessamount") or 0)
            tot_tax = _q2(cgst + sgst + igst + cess)
            inv_val = _q2(normed.get("invoicevalue") or normed.get("totalamount") or normed.get("val")) or _q2(taxable + tot_tax)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Row {idx}: {exc}") from exc
        avl_raw = (normed.get("itcavailability") or normed.get("itceligible") or normed.get("itcavl") or "AVAILABLE").strip().upper()
        avl = "INELIGIBLE" if avl_raw in {"N", "NO", "NOT_AVAILABLE", "INELIGIBLE", "FALSE"} else "AVAILABLE"
        parsed_rows.append(
            {
                "row_number": idx,
                "supplier_gstin": gstin[:15],
                "supplier_name": (normed.get("suppliername") or normed.get("tradename") or normed.get("tradelegalname") or gstin)[:160],
                "invoice_number": inv_no[:64],
                "invoice_date": inv_dt,
                "taxable_value": taxable,
                "cgst_amount": cgst,
                "sgst_amount": sgst,
                "igst_amount": igst,
                "cess_amount": cess,
                "total_tax": tot_tax,
                "invoice_value": inv_val,
                "gstr2b_itc_availability": avl,
            }
        )
    if not parsed_rows:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="No valid GSTR-2B rows found in file.")
    return fmt, parsed_rows


def import_gstr2b_file(
    db: Session,
    *,
    raw_bytes: bytes,
    file_name: str,
    meta: GstPeriodMeta,
    current_user: User,
) -> Gstr2bImportSummaryResponse:
    """Import a GSTR-2B CSV/XLSX/JSON file and match invoices against posted ERP Supplier Bills without auto-claiming ITC."""
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    dup = db.scalar(
        select(Gstr2bImport).where(
            Gstr2bImport.tax_period == meta.tax_period,
            Gstr2bImport.file_hash == file_hash,
        )
    )
    if dup is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This exact GSTR-2B file ('{dup.file_name}') has already been imported for tax period {meta.tax_period}.",
        )

    src_fmt, parsed_rows = _parse_gstr2b_file(raw_bytes, file_name)

    # Load POSTED SupplierBills in window (expand slightly +/- 120d so late supplier invoices still reconcile cleanly)
    window_start = date.fromordinal(meta.from_date.toordinal() - 120)
    window_end = date.fromordinal(meta.to_date.toordinal() + 30)
    bills = list(
        db.scalars(
            select(SupplierBill)
            .options(selectinload(SupplierBill.supplier))
            .where(
                SupplierBill.status == "POSTED",
                SupplierBill.bill_date >= window_start,
                SupplierBill.bill_date <= window_end,
            )
        ).all()
    )

    by_gstin_inv: dict[tuple[str, str], SupplierBill] = {}
    by_inv_only: dict[str, list[SupplierBill]] = {}
    for b in bills:
        sup_gstin = _norm_gstin(b.supplier.gstin if b.supplier else None)
        for cand_no in (b.supplier_invoice_number, b.bill_number):
            norm_no = _norm_inv(cand_no)
            if not norm_no:
                continue
            if sup_gstin:
                by_gstin_inv[(sup_gstin, norm_no)] = b
            by_inv_only.setdefault(norm_no, []).append(b)

    imp = Gstr2bImport(
        tax_period=meta.tax_period,
        fiscal_year_id=meta.fiscal_year_id,
        file_name=file_name[:255],
        file_hash=file_hash,
        source_format=src_fmt,
        total_entries=len(parsed_rows),
        matched_count=0,
        mismatched_count=0,
        missing_in_erp_count=0,
        imported_by_user_id=current_user.id,
    )
    db.add(imp)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Duplicate GSTR-2B import rejected.") from exc

    matched_cnt = 0
    mismatched_cnt = 0
    missing_cnt = 0

    for item in parsed_rows:
        gstin = item["supplier_gstin"]
        norm_no = _norm_inv(item["invoice_number"])
        candidate = by_gstin_inv.get((gstin, norm_no))
        gstin_mismatch = False
        if candidate is None and norm_no in by_inv_only:
            candidate = by_inv_only[norm_no][0]
            gstin_mismatch = True

        reasons: list[str] = []
        if candidate is None:
            match_status = "MISSING_IN_ERP"
            missing_cnt += 1
            reasons.append("No posted Supplier Bill with matching invoice number found in ERP.")
        else:
            if gstin_mismatch:
                bill_g = _norm_gstin(candidate.supplier.gstin if candidate.supplier else None) or "NONE"
                reasons.append(f"Supplier GSTIN mismatch: 2B {gstin} vs ERP {bill_g}.")
            if candidate.bill_date != item["invoice_date"]:
                reasons.append(f"Invoice date mismatch: 2B {item['invoice_date'].isoformat()} vs ERP {candidate.bill_date.isoformat()}.")
            if abs(_q2(candidate.subtotal_taxable) - item["taxable_value"]) > _TOLERANCE:
                reasons.append(f"Taxable value variance: 2B Rs. {item['taxable_value']} vs ERP Rs. {candidate.subtotal_taxable}.")
            if abs(_q2(candidate.cgst_total) - item["cgst_amount"]) > _TOLERANCE:
                reasons.append(f"CGST mismatch: 2B Rs. {item['cgst_amount']} vs ERP Rs. {candidate.cgst_total}.")
            if abs(_q2(candidate.sgst_total) - item["sgst_amount"]) > _TOLERANCE:
                reasons.append(f"SGST mismatch: 2B Rs. {item['sgst_amount']} vs ERP Rs. {candidate.sgst_total}.")
            if abs(_q2(candidate.igst_total) - item["igst_amount"]) > _TOLERANCE:
                reasons.append(f"IGST mismatch: 2B Rs. {item['igst_amount']} vs ERP Rs. {candidate.igst_total}.")

            if reasons:
                match_status = "MISMATCHED"
                mismatched_cnt += 1
            else:
                match_status = "MATCHED"
                matched_cnt += 1

        # NEVER automatically claim ITC as ELIGIBLE on import; require explicit validation unless explicitly INELIGIBLE
        if item["gstr2b_itc_availability"] == "INELIGIBLE" or (candidate is not None and not candidate.is_itc_eligible):
            claim_status = "INELIGIBLE"
        else:
            claim_status = "PENDING"

        db.add(
            Gstr2bEntry(
                import_id=imp.id,
                row_number=item["row_number"],
                supplier_gstin=gstin,
                supplier_name=item["supplier_name"],
                invoice_number=item["invoice_number"],
                invoice_date=item["invoice_date"],
                taxable_value=item["taxable_value"],
                cgst_amount=item["cgst_amount"],
                sgst_amount=item["sgst_amount"],
                igst_amount=item["igst_amount"],
                cess_amount=item["cess_amount"],
                total_tax=item["total_tax"],
                invoice_value=item["invoice_value"],
                gstr2b_itc_availability=item["gstr2b_itc_availability"],
                match_status=match_status,
                itc_claim_status=claim_status,
                matched_supplier_bill_id=candidate.id if candidate else None,
                mismatch_reasons=reasons or None,
            )
        )

    imp.matched_count = matched_cnt
    imp.mismatched_count = mismatched_cnt
    imp.missing_in_erp_count = missing_cnt

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="GSTR2B_IMPORTED",
            entity_type="gstr2b_imports",
            entity_id=imp.id,
            after_data={
                "tax_period": imp.tax_period,
                "file_name": imp.file_name,
                "total_entries": imp.total_entries,
                "matched_count": matched_cnt,
                "mismatched_count": mismatched_cnt,
                "missing_in_erp_count": missing_cnt,
            },
        )
    )
    db.commit()
    db.refresh(imp)
    return Gstr2bImportSummaryResponse(
        id=imp.id,
        tax_period=imp.tax_period,
        file_name=imp.file_name,
        source_format=imp.source_format,
        total_entries=imp.total_entries,
        matched_count=imp.matched_count,
        mismatched_count=imp.mismatched_count,
        missing_in_erp_count=imp.missing_in_erp_count,
        imported_at=imp.imported_at,
    )


def update_gstr2b_entry_itc_status(
    db: Session,
    *,
    entry_id: uuid.UUID,
    payload: Gstr2bItcStatusUpdateRequest,
    current_user: User,
) -> Gstr2bEntryResponse:
    """Explicitly validate or mark INELIGIBLE/PENDING on an imported GSTR-2B entry prior to ITC claim."""
    entry = db.scalar(select(Gstr2bEntry).where(Gstr2bEntry.id == entry_id).with_for_update(of=Gstr2bEntry))
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GSTR-2B entry not found.")

    if payload.itc_claim_status == "ELIGIBLE":
        if entry.match_status != "MATCHED" or entry.matched_supplier_bill_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot approve ITC on entry {entry.invoice_number} in status '{entry.match_status}'. Resolve mismatch or missing ERP bill first.",
            )
        bill = db.scalar(select(SupplierBill).where(SupplierBill.id == entry.matched_supplier_bill_id))
        if bill is not None and not bill.is_itc_eligible:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Linked ERP bill {bill.bill_number} is marked ITC-ineligible.",
            )
        if entry.gstr2b_itc_availability == "INELIGIBLE":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Cannot claim ITC marked ineligible in GSTR-2B.",
            )

    prev_status = entry.itc_claim_status
    entry.itc_claim_status = payload.itc_claim_status
    entry.validated_by_user_id = current_user.id
    entry.validated_at = datetime.now(timezone.utc)
    entry.validation_notes = payload.notes.strip() if payload.notes and payload.notes.strip() else None

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="GSTR2B_ITC_VALIDATED",
            entity_type="gstr2b_entries",
            entity_id=entry.id,
            before_data={"itc_claim_status": prev_status},
            after_data={
                "invoice_number": entry.invoice_number,
                "supplier_gstin": entry.supplier_gstin,
                "itc_claim_status": entry.itc_claim_status,
                "total_tax": str(entry.total_tax),
            },
        )
    )
    db.commit()
    db.refresh(entry)
    bill = db.scalar(select(SupplierBill).where(SupplierBill.id == entry.matched_supplier_bill_id)) if entry.matched_supplier_bill_id else None
    return Gstr2bEntryResponse(
        id=entry.id,
        import_id=entry.import_id,
        row_number=entry.row_number,
        supplier_gstin=entry.supplier_gstin,
        supplier_name=entry.supplier_name,
        invoice_number=entry.invoice_number,
        invoice_date=entry.invoice_date,
        taxable_value=entry.taxable_value,
        cgst_amount=entry.cgst_amount,
        sgst_amount=entry.sgst_amount,
        igst_amount=entry.igst_amount,
        cess_amount=entry.cess_amount,
        total_tax=entry.total_tax,
        invoice_value=entry.invoice_value,
        gstr2b_itc_availability=entry.gstr2b_itc_availability,
        match_status=entry.match_status,
        itc_claim_status=entry.itc_claim_status,
        matched_supplier_bill_id=entry.matched_supplier_bill_id,
        matched_bill_number=bill.bill_number if bill else None,
        matched_bill_date=bill.bill_date if bill else None,
        matched_bill_taxable=bill.subtotal_taxable if bill else None,
        matched_bill_tax=bill.tax_total if bill else None,
        mismatch_reasons=entry.mismatch_reasons or [],
        validated_at=entry.validated_at,
        validation_notes=entry.validation_notes,
    )


def get_gstr2b_reconciliation(db: Session, *, meta: GstPeriodMeta) -> Gstr2bReconciliationResponse:
    imports = list(
        db.scalars(
            select(Gstr2bImport)
            .where(Gstr2bImport.tax_period == meta.tax_period)
            .order_by(Gstr2bImport.imported_at.desc())
        ).all()
    )
    import_ids = [imp.id for imp in imports]
    entries = (
        list(
            db.scalars(
                select(Gstr2bEntry)
                .where(Gstr2bEntry.import_id.in_(import_ids))
                .order_by(Gstr2bEntry.row_number.asc())
            ).all()
        )
        if import_ids
        else []
    )
    matched_bill_ids = {e.matched_supplier_bill_id for e in entries if e.matched_supplier_bill_id is not None}
    bill_map = (
        {
            b.id: b
            for b in db.scalars(
                select(SupplierBill)
                .options(selectinload(SupplierBill.supplier))
                .where(SupplierBill.id.in_(matched_bill_ids))
            ).all()
        }
        if matched_bill_ids
        else {}
    )

    serialized_entries: list[Gstr2bEntryResponse] = []
    matched_cnt = 0
    mismatched_cnt = 0
    missing_erp_cnt = 0
    eligible_itc = _ZERO
    ineligible_itc = _ZERO
    pending_itc = _ZERO

    for e in entries:
        b = bill_map.get(e.matched_supplier_bill_id) if e.matched_supplier_bill_id else None
        if e.match_status == "MATCHED":
            matched_cnt += 1
        elif e.match_status == "MISMATCHED":
            mismatched_cnt += 1
        elif e.match_status == "MISSING_IN_ERP":
            missing_erp_cnt += 1

        if e.itc_claim_status == "ELIGIBLE":
            eligible_itc = _q2(eligible_itc + e.total_tax)
        elif e.itc_claim_status == "INELIGIBLE":
            ineligible_itc = _q2(ineligible_itc + e.total_tax)
        else:
            pending_itc = _q2(pending_itc + e.total_tax)

        serialized_entries.append(
            Gstr2bEntryResponse(
                id=e.id,
                import_id=e.import_id,
                row_number=e.row_number,
                supplier_gstin=e.supplier_gstin,
                supplier_name=e.supplier_name,
                invoice_number=e.invoice_number,
                invoice_date=e.invoice_date,
                taxable_value=e.taxable_value,
                cgst_amount=e.cgst_amount,
                sgst_amount=e.sgst_amount,
                igst_amount=e.igst_amount,
                cess_amount=e.cess_amount,
                total_tax=e.total_tax,
                invoice_value=e.invoice_value,
                gstr2b_itc_availability=e.gstr2b_itc_availability,
                match_status=e.match_status,
                itc_claim_status=e.itc_claim_status,
                matched_supplier_bill_id=e.matched_supplier_bill_id,
                matched_bill_number=b.bill_number if b else None,
                matched_bill_date=b.bill_date if b else None,
                matched_bill_taxable=b.subtotal_taxable if b else None,
                matched_bill_tax=b.tax_total if b else None,
                mismatch_reasons=e.mismatch_reasons or [],
                validated_at=e.validated_at,
                validation_notes=e.validation_notes,
            )
        )

    # Identify POSTED GST-bearing Supplier Bills inside period that are missing from imported GSTR-2B
    period_bills = list(
        db.scalars(
            select(SupplierBill)
            .options(selectinload(SupplierBill.supplier))
            .where(
                SupplierBill.status == "POSTED",
                SupplierBill.bill_date >= meta.from_date,
                SupplierBill.bill_date <= meta.to_date,
                SupplierBill.tax_total > _ZERO,
            )
            .order_by(SupplierBill.bill_date.asc(), SupplierBill.bill_number.asc())
        ).all()
    )
    missing_in_2b: list[Gstr2bMissingIn2bRow] = []
    for pb in period_bills:
        if pb.id not in matched_bill_ids:
            if not pb.is_itc_eligible:
                ineligible_itc = _q2(ineligible_itc + _q2(pb.tax_total))
            else:
                pending_itc = _q2(pending_itc + _q2(pb.tax_total))
            missing_in_2b.append(
                Gstr2bMissingIn2bRow(
                    bill_id=pb.id,
                    bill_number=pb.bill_number,
                    supplier_invoice_number=pb.supplier_invoice_number,
                    supplier_name=pb.supplier.name if pb.supplier else "Supplier",
                    supplier_gstin=_norm_gstin(pb.supplier.gstin if pb.supplier else None) or None,
                    bill_date=pb.bill_date,
                    taxable_value=_q2(pb.subtotal_taxable),
                    cgst=_q2(pb.cgst_total),
                    sgst=_q2(pb.sgst_total),
                    igst=_q2(pb.igst_total),
                    total_tax=_q2(pb.tax_total),
                    is_itc_eligible=bool(pb.is_itc_eligible),
                )
            )

    return Gstr2bReconciliationResponse(
        meta=meta,
        imports=[
            Gstr2bImportSummaryResponse(
                id=imp.id,
                tax_period=imp.tax_period,
                file_name=imp.file_name,
                source_format=imp.source_format,
                total_entries=imp.total_entries,
                matched_count=imp.matched_count,
                mismatched_count=imp.mismatched_count,
                missing_in_erp_count=imp.missing_in_erp_count,
                imported_at=imp.imported_at,
            )
            for imp in imports
        ],
        matched_count=matched_cnt,
        mismatched_count=mismatched_cnt,
        missing_in_erp_count=missing_erp_cnt,
        missing_in_2b_count=len(missing_in_2b),
        eligible_itc_total=eligible_itc,
        ineligible_itc_total=ineligible_itc,
        pending_itc_total=pending_itc,
        entries=serialized_entries,
        missing_in_2b_bills=missing_in_2b,
    )


def _gst_gl_activity(db: Session, *, from_date: date, to_date: date) -> dict[str, tuple[Account, Decimal, Decimal]]:
    codes = ["1310", "1320", "1330", "2310", "2320", "2330"]
    accs = {a.code: a for a in db.scalars(select(Account).where(Account.code.in_(codes))).all()}
    rows = db.execute(
        select(
            Account.code,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            Account.code.in_(codes),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= from_date,
            JournalEntry.entry_date <= to_date,
        )
        .group_by(Account.code)
    ).all()
    tot_map = {code: (_q2(dr), _q2(cr)) for code, dr, cr in rows}
    return {c: (accs[c], *tot_map.get(c, (_ZERO, _ZERO))) for c in codes if c in accs}


def get_gstr3b_report(
    db: Session,
    *,
    meta: GstPeriodMeta,
    gstr1: Gstr1ReportResponse | None = None,
    gstr2b: Gstr2bReconciliationResponse | None = None,
) -> Gstr3bReportResponse:
    g1 = gstr1 or get_gstr1_report(db, meta=meta)
    g2b = gstr2b or get_gstr2b_reconciliation(db, meta=meta)

    out_gross = GstTaxBreakup(
        taxable_value=_q2(g1.b2b_summary.taxable_value + g1.b2c_summary.taxable_value),
        cgst=_q2(g1.b2b_summary.cgst + g1.b2c_summary.cgst),
        sgst=_q2(g1.b2b_summary.sgst + g1.b2c_summary.sgst),
        igst=_q2(g1.b2b_summary.igst + g1.b2c_summary.igst),
        total_tax=_q2(g1.b2b_summary.total_tax + g1.b2c_summary.total_tax),
        invoice_value=_q2(g1.b2b_summary.invoice_value + g1.b2c_summary.invoice_value),
        document_count=g1.b2b_summary.document_count + g1.b2c_summary.document_count,
    )
    cn_adj = g1.credit_notes_summary
    net_out = g1.net_outward_summary

    bills = list(
        db.scalars(
            select(SupplierBill)
            .where(
                SupplierBill.status == "POSTED",
                SupplierBill.bill_date >= meta.from_date,
                SupplierBill.bill_date <= meta.to_date,
            )
        ).all()
    )
    exps = list(
        db.scalars(
            select(Expense)
            .options(selectinload(Expense.items))
            .where(
                Expense.status == "POSTED",
                Expense.expense_date >= meta.from_date,
                Expense.expense_date <= meta.to_date,
            )
        ).all()
    )
    prets = list(
        db.scalars(
            select(PurchaseReturn)
            .where(
                PurchaseReturn.status == "POSTED",
                PurchaseReturn.return_date >= meta.from_date,
                PurchaseReturn.return_date <= meta.to_date,
            )
        ).all()
    )

    el_taxable, el_cgst, el_sgst, el_igst, el_cnt = _ZERO, _ZERO, _ZERO, _ZERO, 0
    inel_taxable, inel_cgst, inel_sgst, inel_igst, inel_cnt = _ZERO, _ZERO, _ZERO, _ZERO, 0

    for b in bills:
        if b.is_itc_eligible:
            el_taxable = _q2(el_taxable + _q2(b.subtotal_taxable))
            el_cgst = _q2(el_cgst + _q2(b.cgst_total))
            el_sgst = _q2(el_sgst + _q2(b.sgst_total))
            el_igst = _q2(el_igst + _q2(b.igst_total))
            el_cnt += 1
        else:
            inel_taxable = _q2(inel_taxable + _q2(b.subtotal_taxable))
            inel_cgst = _q2(inel_cgst + _q2(b.cgst_total))
            inel_sgst = _q2(inel_sgst + _q2(b.sgst_total))
            inel_igst = _q2(inel_igst + _q2(b.igst_total))
            inel_cnt += 1

    for e in exps:
        if e.items:
            has_el, has_inel = False, False
            for li in e.items:
                if li.is_itc_eligible:
                    has_el = True
                    el_taxable = _q2(el_taxable + _q2(li.taxable_amount))
                    el_cgst = _q2(el_cgst + _q2(li.cgst_amount))
                    el_sgst = _q2(el_sgst + _q2(li.sgst_amount))
                    el_igst = _q2(el_igst + _q2(li.igst_amount))
                else:
                    has_inel = True
                    inel_taxable = _q2(inel_taxable + _q2(li.taxable_amount))
                    inel_cgst = _q2(inel_cgst + _q2(li.cgst_amount))
                    inel_sgst = _q2(inel_sgst + _q2(li.sgst_amount))
                    inel_igst = _q2(inel_igst + _q2(li.igst_amount))
            if has_el:
                el_cnt += 1
            if has_inel:
                inel_cnt += 1
        elif e.is_itc_eligible:
            el_taxable = _q2(el_taxable + _q2(e.taxable_amount))
            el_cgst = _q2(el_cgst + _q2(e.cgst_amount))
            el_sgst = _q2(el_sgst + _q2(e.sgst_amount))
            el_igst = _q2(el_igst + _q2(e.igst_amount))
            el_cnt += 1
        else:
            inel_taxable = _q2(inel_taxable + _q2(e.taxable_amount))
            inel_cgst = _q2(inel_cgst + _q2(e.cgst_amount))
            inel_sgst = _q2(inel_sgst + _q2(e.sgst_amount))
            inel_igst = _q2(inel_igst + _q2(e.igst_amount))
            inel_cnt += 1

    rev_taxable, rev_cgst, rev_sgst, rev_igst = _ZERO, _ZERO, _ZERO, _ZERO
    for pr in prets:
        rev_taxable = _q2(rev_taxable + _q2(pr.subtotal_taxable))
        rev_cgst = _q2(rev_cgst + _q2(pr.cgst_total))
        rev_sgst = _q2(rev_sgst + _q2(pr.sgst_total))
        rev_igst = _q2(rev_igst + _q2(pr.igst_total))

    el_sum = GstTaxBreakup(
        taxable_value=el_taxable,
        cgst=el_cgst,
        sgst=el_sgst,
        igst=el_igst,
        total_tax=_q2(el_cgst + el_sgst + el_igst),
        document_count=el_cnt,
    )
    inel_sum = GstTaxBreakup(
        taxable_value=inel_taxable,
        cgst=inel_cgst,
        sgst=inel_sgst,
        igst=inel_igst,
        total_tax=_q2(inel_cgst + inel_sgst + inel_igst),
        document_count=inel_cnt,
    )
    rev_sum = GstTaxBreakup(
        taxable_value=rev_taxable,
        cgst=rev_cgst,
        sgst=rev_sgst,
        igst=rev_igst,
        total_tax=_q2(rev_cgst + rev_sgst + rev_igst),
        document_count=len(prets),
    )
    net_itc = GstTaxBreakup(
        taxable_value=_q2(el_sum.taxable_value - rev_sum.taxable_value),
        cgst=_q2(el_sum.cgst - rev_sum.cgst),
        sgst=_q2(el_sum.sgst - rev_sum.sgst),
        igst=_q2(el_sum.igst - rev_sum.igst),
        total_tax=_q2(el_sum.total_tax - rev_sum.total_tax),
        document_count=el_cnt + len(prets),
    )

    val2b_cgst = _q2(sum((e.cgst_amount for e in g2b.entries if e.itc_claim_status == "ELIGIBLE"), _ZERO))
    val2b_sgst = _q2(sum((e.sgst_amount for e in g2b.entries if e.itc_claim_status == "ELIGIBLE"), _ZERO))
    val2b_igst = _q2(sum((e.igst_amount for e in g2b.entries if e.itc_claim_status == "ELIGIBLE"), _ZERO))
    val2b_tot = _q2(val2b_cgst + val2b_sgst + val2b_igst)

    head_rows: list[Gstr3bLiabilityRow] = []
    for head, o_tax, b_itc, r_itc, n_itc, i_itc, v2b in (
        ("IGST", net_out.igst, el_sum.igst, rev_sum.igst, net_itc.igst, inel_sum.igst, val2b_igst),
        ("CGST", net_out.cgst, el_sum.cgst, rev_sum.cgst, net_itc.cgst, inel_sum.cgst, val2b_cgst),
        ("SGST", net_out.sgst, el_sum.sgst, rev_sum.sgst, net_itc.sgst, inel_sum.sgst, val2b_sgst),
    ):
        diff = _q2(o_tax - n_itc)
        head_rows.append(
            Gstr3bLiabilityRow(
                tax_head=head,
                output_tax_liability=o_tax,
                eligible_itc_books=b_itc,
                itc_reversed=r_itc,
                net_eligible_itc=n_itc,
                ineligible_itc_books=i_itc,
                validated_2b_eligible_itc=v2b,
                net_gst_payable=diff if diff > _ZERO else _ZERO,
                excess_itc_credit=abs(diff) if diff < _ZERO else _ZERO,
            )
        )
    tot_payable = _q2(sum((r.net_gst_payable for r in head_rows), _ZERO))
    tot_excess = _q2(sum((r.excess_itc_credit for r in head_rows), _ZERO))
    head_rows.append(
        Gstr3bLiabilityRow(
            tax_head="TOTAL",
            output_tax_liability=net_out.total_tax,
            eligible_itc_books=el_sum.total_tax,
            itc_reversed=rev_sum.total_tax,
            net_eligible_itc=net_itc.total_tax,
            ineligible_itc_books=inel_sum.total_tax,
            validated_2b_eligible_itc=val2b_tot,
            net_gst_payable=tot_payable,
            excess_itc_credit=tot_excess,
        )
    )

    gl_map = _gst_gl_activity(db, from_date=meta.from_date, to_date=meta.to_date)
    gl_rec_rows: list[GstGlReconciliationRow] = []
    warnings: list[str] = []

    for code, reg_amt, is_output, note in (
        ("2310", net_out.cgst, True, "Net Output CGST on invoices less sales credit notes"),
        ("2320", net_out.sgst, True, "Net Output SGST on invoices less sales credit notes"),
        ("2330", net_out.igst, True, "Net Output IGST on invoices less sales credit notes"),
        ("1310", net_itc.cgst, False, "Net Input CGST ITC on bills/expenses less debit notes"),
        ("1320", net_itc.sgst, False, "Net Input SGST ITC on bills/expenses less debit notes"),
        ("1330", net_itc.igst, False, "Net Input IGST ITC on bills/expenses less debit notes"),
    ):
        if code not in gl_map:
            continue
        acc, dr, cr = gl_map[code]
        gl_net = _q2(cr - dr) if is_output else _q2(dr - cr)
        var = _q2(reg_amt - gl_net)
        st = "MATCHED" if var == _ZERO else "DISCREPANCY"
        gl_rec_rows.append(
            GstGlReconciliationRow(
                account_code=code,
                account_name=acc.name,
                register_net_amount=reg_amt,
                gl_net_amount=gl_net,
                variance=var,
                status=st,
                note=note,
            )
        )
        if st == "DISCREPANCY":
            warnings.append(f"GL reconciliation variance on {code} ({acc.name}): Register Rs. {reg_amt} vs GL Rs. {gl_net} (diff Rs. {var}).")

    if g2b.pending_itc_total > _ZERO:
        warnings.append(f"Rs. {g2b.pending_itc_total} in input GST remains PENDING GSTR-2B validation before claiming ITC.")
    if net_itc.total_tax > _ZERO and g2b.imports and net_itc.total_tax > val2b_tot:
        warnings.append(
            f"Books net ITC (Rs. {net_itc.total_tax}) exceeds GSTR-2B validated eligible ITC (Rs. {val2b_tot}) by Rs. {_q2(net_itc.total_tax - val2b_tot)}."
        )

    return Gstr3bReportResponse(
        meta=meta,
        outward_taxable_supplies=out_gross,
        credit_note_adjustments=cn_adj,
        net_outward_liability=net_out,
        eligible_itc_summary=el_sum,
        ineligible_itc_summary=inel_sum,
        itc_reversals_summary=rev_sum,
        net_itc_available=net_itc,
        validated_2b_itc=val2b_tot,
        pending_2b_itc=g2b.pending_itc_total,
        tax_head_table=head_rows,
        gl_reconciliation=gl_rec_rows,
        warnings=warnings,
    )


def get_gst_reconciliation_report(
    db: Session,
    *,
    meta: GstPeriodMeta,
    gstr1: Gstr1ReportResponse | None = None,
    gstr2b: Gstr2bReconciliationResponse | None = None,
    gstr3b: Gstr3bReportResponse | None = None,
) -> GstReconciliationReportResponse:
    g1 = gstr1 or get_gstr1_report(db, meta=meta)
    g2b = gstr2b or get_gstr2b_reconciliation(db, meta=meta)
    g3b = gstr3b or get_gstr3b_report(db, meta=meta, gstr1=g1, gstr2b=g2b)

    out_gl = _q2(
        sum((r.gl_net_amount for r in g3b.gl_reconciliation if r.account_code in {"2310", "2320", "2330"}), _ZERO)
    )
    in_gl = _q2(
        sum((r.gl_net_amount for r in g3b.gl_reconciliation if r.account_code in {"1310", "1320", "1330"}), _ZERO)
    )

    items: list[GstMismatchItem] = []
    for e in g2b.entries:
        if e.match_status in {"MISMATCHED", "MISSING_IN_ERP"}:
            items.append(
                GstMismatchItem(
                    category=e.match_status,
                    reference_number=e.invoice_number,
                    party_name=e.supplier_name,
                    party_gstin=e.supplier_gstin,
                    document_date=e.invoice_date,
                    register_tax=e.matched_bill_tax or _ZERO,
                    comparison_tax=e.total_tax,
                    variance=_q2((e.matched_bill_tax or _ZERO) - e.total_tax),
                    detail="; ".join(e.mismatch_reasons) if e.mismatch_reasons else e.match_status,
                )
            )
    for b in g2b.missing_in_2b_bills:
        items.append(
            GstMismatchItem(
                category="MISSING_IN_2B",
                reference_number=b.supplier_invoice_number or b.bill_number,
                party_name=b.supplier_name,
                party_gstin=b.supplier_gstin,
                document_date=b.bill_date,
                register_tax=b.total_tax,
                comparison_tax=_ZERO,
                variance=b.total_tax,
                detail="Posted ERP Supplier Bill not matched in imported GSTR-2B for this period.",
            )
        )

    matched_2b_tax = _q2(sum((e.total_tax for e in g2b.entries if e.match_status == "MATCHED"), _ZERO))
    warnings = list(g3b.warnings)
    if g2b.missing_in_2b_count > 0:
        warnings.append(f"{g2b.missing_in_2b_count} GST-bearing ERP supplier bill(s) lack a matching GSTR-2B entry.")
    if g2b.mismatched_count > 0:
        warnings.append(f"{g2b.mismatched_count} GSTR-2B invoice(s) have date, GSTIN, taxable, or tax amount mismatches.")
    if g2b.missing_in_erp_count > 0:
        warnings.append(f"{g2b.missing_in_erp_count} GSTR-2B invoice(s) do not exist in posted ERP Supplier Bills.")

    return GstReconciliationReportResponse(
        meta=meta,
        sales_register_tax=g1.net_outward_summary.total_tax,
        gstr1_net_tax=g1.net_outward_summary.total_tax,
        output_gl_tax=out_gl,
        sales_vs_gstr1_variance=_ZERO,
        sales_vs_gl_variance=_q2(g1.net_outward_summary.total_tax - out_gl),
        purchase_eligible_itc_tax=g3b.eligible_itc_summary.total_tax,
        purchase_ineligible_itc_tax=g3b.ineligible_itc_summary.total_tax,
        purchase_itc_reversals=g3b.itc_reversals_summary.total_tax,
        gstr3b_net_itc=g3b.net_itc_available.total_tax,
        input_gl_net_itc=in_gl,
        purchase_vs_gl_variance=_q2(g3b.net_itc_available.total_tax - in_gl),
        gstr2b_matched_tax=matched_2b_tax,
        gstr2b_validated_eligible_tax=g3b.validated_2b_itc,
        purchase_vs_validated_2b_variance=_q2(g3b.net_itc_available.total_tax - g3b.validated_2b_itc),
        missing_and_mismatch_items=items,
        warnings=warnings,
    )


def get_gst_compliance_overview(
    db: Session,
    *,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    tax_period: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    supply_type: str | None = None,
    gstin_filter: str | None = None,
) -> GstComplianceOverviewResponse:
    meta = _resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    g1 = get_gstr1_report(db, meta=meta, supply_type=supply_type, gstin_filter=gstin_filter)
    g2b = get_gstr2b_reconciliation(db, meta=meta)
    g3b = get_gstr3b_report(db, meta=meta, gstr1=g1, gstr2b=g2b)
    rec = get_gst_reconciliation_report(db, meta=meta, gstr1=g1, gstr2b=g2b, gstr3b=g3b)
    return GstComplianceOverviewResponse(
        meta=meta,
        gstr1=g1,
        gstr2b=g2b,
        gstr3b=g3b,
        reconciliation=rec,
    )

