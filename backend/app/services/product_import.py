"""Preview-first, idempotent Product master catalog import service (zero opening stock)."""

from __future__ import annotations

from collections import defaultdict
import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.governance import AuditLog
from app.models.inventory import InventoryBalance, Product, ProductCategory
from app.schemas.inventory import (
    CatalogImportCommitRequest,
    CatalogImportCommitResponse,
    CatalogImportCommitRowResult,
    CatalogImportHistoryItemResponse,
    CatalogImportHistoryResponse,
    CatalogImportPreviewRequest,
    CatalogImportPreviewResponse,
    CatalogImportPreviewRowResponse,
    CatalogImportSourceRow,
    CatalogImportSummaryResponse,
)
from app.services.exports import build_xlsx_workbook
from app.services.pdf_catalog_110_data import PDF_CATALOG_110_ROWS, PDF_SOURCE_DOCUMENT

_ZERO_Q3 = Decimal("0.000")
_ZERO_Q4 = Decimal("0.0000")
_ZERO_Q2 = Decimal("0.00")

_UNIT_MAP: dict[str, str] = {
    "NOS": "NOS",
    "BOTTOL": "Bottle",
    "BOTTLE": "Bottle",
    "PACKETS": "Packets",
    "PACKET": "Packets",
    "BAGS": "Bags",
    "BAG": "Bags",
    "KG": "Kg",
    "GM": "Gm",
    "LTR": "Ltr",
    "ML": "Ml",
}


def _q2(val: Decimal | str | int) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal | str | int) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _normalize_uom(raw_unit: str) -> str:
    cleaned = raw_unit.strip()
    mapped = _UNIT_MAP.get(cleaned.upper())
    return mapped if mapped else cleaned[:32]


def _make_custom_sku(serial_no: int, description: str) -> str:
    slug = re.sub(r"[^A-Z0-9]+", "-", description.upper()).strip("-")
    slug = slug[:24].rstrip("-") or f"ITEM-{serial_no}"
    return f"IMP-{serial_no:03d}-{slug}"[:64]


def _load_source_rows(
    *,
    source: str,
    custom_rows: list[CatalogImportSourceRow] | None,
    source_document_override: str | None = None,
) -> tuple[str, list[CatalogImportSourceRow]]:
    doc_override = (
        source_document_override.strip()
        if source_document_override and source_document_override.strip()
        else None
    )
    if custom_rows is not None:
        if not custom_rows:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Import rows list cannot be empty when custom rows are provided.",
            )
        return (doc_override or "custom_rows", sorted(custom_rows, key=lambda r: r.source_serial_no))

    if source != "pdf_catalog_110":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide source='pdf_catalog_110' or supply custom rows.",
        )

    parsed = [
        CatalogImportSourceRow(
            source_serial_no=int(item["source_serial_no"]),  # type: ignore[arg-type]
            original_description=str(item["original_description"]),
            hsn_sac=str(item["hsn_sac"]),
            gst_rate=Decimal(str(item["gst_rate"])),
            historical_qty=Decimal(str(item["historical_qty"])),
            original_unit=str(item["original_unit"]),
            rate_incl_tax=Decimal(str(item["rate_incl_tax"])),
            rate_excl_tax=Decimal(str(item["rate_excl_tax"])),
            source_amount=Decimal(str(item["source_amount"])),
            handwritten_selling_price=(
                Decimal(str(item["handwritten_selling_price"]))
                if item["handwritten_selling_price"] is not None
                else None
            ),
            suggested_category=str(item["suggested_category"]) if item.get("suggested_category") else None,
        )
        for item in PDF_CATALOG_110_ROWS
    ]
    return (PDF_SOURCE_DOCUMENT, parsed)


def _infer_category_name(row: CatalogImportSourceRow) -> str:
    if row.suggested_category and row.suggested_category.strip():
        return row.suggested_category.strip()
    desc_l = row.original_description.lower()
    hsn = row.hsn_sac.strip()
    if hsn.startswith("8424") or "pump" in desc_l:
        return "Farm Tools & Equipment"
    if hsn.startswith("3105") and "quantis" not in desc_l and "biozyme" not in desc_l and "biovita" not in desc_l:
        return "Fertilizers"
    if hsn.startswith("380892") or hsn.startswith("380891"):
        return "Pesticides"
    if hsn.startswith("2833") or hsn.startswith("2840"):
        return "Micronutrients"
    if hsn.startswith("3101") or hsn in {"38089330", "38089340", "29339990", "29339900", "38083030"}:
        return "Plant Growth Regulators"
    if hsn.startswith("380893"):
        return "Herbicides"
    return "Fertilizers"


def _evaluate_review_reasons(row: CatalogImportSourceRow) -> list[str]:
    reasons: list[str] = []
    if row.handwritten_selling_price is None:
        reasons.append("Missing handwritten selling price (left blank for review; not copied from purchase rate).")
    else:
        if row.handwritten_selling_price < row.rate_excl_tax:
            reasons.append(
                f"Handwritten selling price (Rs. {row.handwritten_selling_price:.2f}) is lower than "
                f"tax-exclusive purchase cost (Rs. {row.rate_excl_tax:.2f}) — review pack/margin."
            )
        elif row.handwritten_selling_price < row.rate_incl_tax:
            reasons.append(
                f"Handwritten selling price (Rs. {row.handwritten_selling_price:.2f}) is lower than "
                f"tax-inclusive purchase rate (Rs. {row.rate_incl_tax:.2f}) — verify GST/margin."
            )

    hsn_clean = row.hsn_sac.strip()
    if not hsn_clean:
        reasons.append("Missing HSN/SAC code — review tariff before GST billing.")
    elif len(hsn_clean) == 6:
        reasons.append(f"6-digit HSN code ({hsn_clean}) in source sheet — confirm 8-digit tariff if required.")
    elif len(hsn_clean) not in (4, 6, 8) or not hsn_clean.isdigit():
        reasons.append(f"Unusual HSN/SAC format ({hsn_clean}).")

    if row.rate_incl_tax <= Decimal("0") and row.rate_excl_tax <= Decimal("0"):
        reasons.append("Purchase price is 0.00 — review cost before creating POs.")

    expected_amt = _q2(row.historical_qty * row.rate_excl_tax)
    if row.historical_qty > Decimal("0") and row.source_amount > Decimal("0") and abs(expected_amt - _q2(row.source_amount)) > Decimal("0.20"):
        reasons.append(
            f"Source Amount (Rs. {row.source_amount:.2f}) differs from Qty x Rate Excl (Rs. {expected_amt:.2f})."
        )
    return reasons


def _build_preview_rows(
    db: Session,
    *,
    source: str,
    custom_rows: list[CatalogImportSourceRow] | None,
    source_document_override: str | None = None,
) -> tuple[str, list[CatalogImportPreviewRowResponse]]:
    source_document, rows = _load_source_rows(
        source=source,
        custom_rows=custom_rows,
        source_document_override=source_document_override,
    )

    existing_products = list(db.scalars(select(Product)).all())
    by_sku: dict[str, Product] = {p.sku.strip().upper(): p for p in existing_products}
    by_norm_name: dict[str, Product] = {_normalize_name(p.name): p for p in existing_products}

    # Collect row-level validation errors explicitly instead of dropping/coercing silently
    invalid_by_row_idx: list[list[str]] = []
    valid_rows_for_group: list[CatalogImportSourceRow] = []
    for r in rows:
        errs = list(r.validation_errors)
        if not r.original_description.strip() or r.original_description.startswith("[Missing Name Row"):
            if not any("Product Name" in e for e in errs):
                errs.append("Missing required Product Name / Description.")
        if r.gst_rate < Decimal("0") or r.gst_rate > Decimal("100"):
            errs.append(f"GST rate {r.gst_rate}% must be between 0% and 100%.")
        if r.rate_incl_tax < Decimal("0") or r.rate_excl_tax < Decimal("0"):
            errs.append("Purchase rate cannot be negative.")
        if r.handwritten_selling_price is not None and r.handwritten_selling_price < Decimal("0"):
            errs.append("Selling price cannot be negative.")
        invalid_by_row_idx.append(errs)
        if not errs:
            valid_rows_for_group.append(r)

    # Group valid source rows by normalized description + pack size to catch variant duplicates
    groups: dict[str, list[CatalogImportSourceRow]] = defaultdict(list)
    for r in valid_rows_for_group:
        groups[_normalize_name(r.original_description)].append(r)

    # Pick canonical representative per normalized variant group:
    # prefer rows that actually carry a handwritten selling price, then highest completeness / later complete line
    canonical_by_group: dict[str, CatalogImportSourceRow] = {}
    serials_by_group: dict[str, list[int]] = {}
    for norm_key, grp in groups.items():
        serials_by_group[norm_key] = sorted(r.source_serial_no for r in grp)
        with_sp = [r for r in grp if r.handwritten_selling_price is not None]
        canonical_by_group[norm_key] = with_sp[0] if with_sp else grp[0]

    preview_rows: list[CatalogImportPreviewRowResponse] = []
    for row_idx, r in enumerate(rows):
        row_invalid_reasons = invalid_by_row_idx[row_idx]
        if row_invalid_reasons:
            own_req_sku = r.requested_sku.strip().upper()[:64] if r.requested_sku and r.requested_sku.strip() else None
            fallback_sku = own_req_sku or _make_custom_sku(r.source_serial_no, r.original_description or "INVALID")
            preview_rows.append(
                CatalogImportPreviewRowResponse(
                    source_serial_no=r.source_serial_no,
                    original_description=r.original_description.strip(),
                    hsn_sac=r.hsn_sac.strip(),
                    gst_rate=_q2(r.gst_rate),
                    historical_qty=_q2(r.historical_qty),
                    original_unit=r.original_unit.strip() or "NOS",
                    rate_incl_tax=_q2(r.rate_incl_tax),
                    rate_excl_tax=_q2(r.rate_excl_tax),
                    source_amount=_q2(r.source_amount),
                    handwritten_selling_price=(
                        _q2(r.handwritten_selling_price) if r.handwritten_selling_price is not None else None
                    ),
                    selling_price_blank=r.handwritten_selling_price is None,
                    target_sku=fallback_sku,
                    target_name=r.original_description.strip() or f"Row {r.source_serial_no}",
                    target_category_name=_infer_category_name(r),
                    target_uom=_normalize_uom(r.original_unit),
                    is_tax_inclusive=r.is_tax_inclusive,
                    target_purchase_price=_q4(r.rate_incl_tax if r.is_tax_inclusive else r.rate_excl_tax),
                    target_selling_price=(
                        _q4(r.handwritten_selling_price) if r.handwritten_selling_price is not None else None
                    ),
                    opening_stock_qty=_ZERO_Q3,
                    action="INVALID",
                    review_required=False,
                    review_reasons=[],
                    invalid_reasons=row_invalid_reasons,
                    duplicate_of_serial_no=None,
                    duplicate_of_sku=None,
                    matched_existing_product_id=None,
                    matched_existing_sku=None,
                    matched_existing_name=None,
                    all_source_serial_nos=[r.source_serial_no],
                )
            )
            continue

        norm_key = _normalize_name(r.original_description)
        canon = canonical_by_group[norm_key]
        group_serials = serials_by_group[norm_key]

        canon_req_sku = canon.requested_sku.strip().upper()[:64] if canon.requested_sku and canon.requested_sku.strip() else None
        own_req_sku = r.requested_sku.strip().upper()[:64] if r.requested_sku and r.requested_sku.strip() else None

        target_sku = (
            canon_req_sku
            if canon_req_sku
            else (
                f"PDF-{canon.source_serial_no:03d}"
                if source == "pdf_catalog_110" and custom_rows is None
                else _make_custom_sku(canon.source_serial_no, canon.original_description)
            )
        )
        own_sku = (
            own_req_sku
            if own_req_sku
            else (
                f"PDF-{r.source_serial_no:03d}"
                if source == "pdf_catalog_110" and custom_rows is None
                else _make_custom_sku(r.source_serial_no, r.original_description)
            )
        )

        matched_prod = (
            by_sku.get(target_sku.upper())
            or by_sku.get(own_sku.upper())
            or by_norm_name.get(norm_key)
        )

        reasons = _evaluate_review_reasons(r)
        action: str
        dup_serial: int | None = None
        dup_sku: str | None = None

        if r.source_serial_no != canon.source_serial_no:
            action = "DUPLICATE"
            dup_serial = canon.source_serial_no
            dup_sku = target_sku
            reasons.append(
                f"Duplicate description/pack size of Sl. No. {canon.source_serial_no} ({canon.original_description}); skipped to avoid duplicate master."
            )
        elif matched_prod is not None:
            action = "SKIP_EXISTING"
        else:
            action = "CREATE"
            if len(group_serials) > 1:
                others = ", ".join(f"#{s}" for s in group_serials if s != r.source_serial_no)
                reasons.append(
                    f"Consolidated duplicate variant from source Sl. No. {others} under this product master."
                )

        # Informational note if duplicate was missing SP on the other row while this one has SP
        review_req = len([x for x in reasons if not x.startswith("Consolidated duplicate variant")]) > 0

        preview_rows.append(
            CatalogImportPreviewRowResponse(
                source_serial_no=r.source_serial_no,
                original_description=r.original_description.strip(),
                hsn_sac=r.hsn_sac.strip(),
                gst_rate=_q2(r.gst_rate),
                historical_qty=_q2(r.historical_qty),
                original_unit=r.original_unit.strip(),
                rate_incl_tax=_q2(r.rate_incl_tax),
                rate_excl_tax=_q2(r.rate_excl_tax),
                source_amount=_q2(r.source_amount),
                handwritten_selling_price=(
                    _q2(r.handwritten_selling_price) if r.handwritten_selling_price is not None else None
                ),
                selling_price_blank=r.handwritten_selling_price is None,
                target_sku=target_sku,
                target_name=r.original_description.strip(),
                target_category_name=_infer_category_name(r),
                target_uom=_normalize_uom(r.original_unit),
                is_tax_inclusive=r.is_tax_inclusive,
                target_purchase_price=_q4(r.rate_incl_tax if r.is_tax_inclusive else r.rate_excl_tax),
                target_selling_price=(
                    _q4(r.handwritten_selling_price) if r.handwritten_selling_price is not None else None
                ),
                opening_stock_qty=_ZERO_Q3,
                action=action,  # type: ignore[arg-type]
                review_required=review_req,
                review_reasons=reasons,
                duplicate_of_serial_no=dup_serial,
                duplicate_of_sku=dup_sku,
                matched_existing_product_id=matched_prod.id if matched_prod is not None else None,
                matched_existing_sku=matched_prod.sku if matched_prod is not None else None,
                matched_existing_name=matched_prod.name if matched_prod is not None else None,
                all_source_serial_nos=group_serials,
            )
        )

    return source_document, preview_rows


def preview_catalog_import(
    db: Session,
    *,
    payload: CatalogImportPreviewRequest,
) -> CatalogImportPreviewResponse:
    """Analyze all source catalog entries without persisting changes to PostgreSQL."""
    source_document, rows = _build_preview_rows(
        db,
        source=payload.source,
        custom_rows=payload.rows,
        source_document_override=payload.source_document,
    )
    to_create = sum(1 for r in rows if r.action == "CREATE")
    dups = sum(1 for r in rows if r.action == "DUPLICATE")
    matched = sum(1 for r in rows if r.action == "SKIP_EXISTING")
    invalid_cnt = sum(1 for r in rows if r.action == "INVALID")
    review_cnt = sum(1 for r in rows if r.review_required)
    missing_sp_cnt = sum(1 for r in rows if r.selling_price_blank)
    valid_clean = sum(1 for r in rows if r.action == "CREATE" and not r.review_required)
    new_review = sum(1 for r in rows if r.action == "CREATE" and r.review_required)
    dup_details = [
        f"Sl. #{r.source_serial_no} {r.original_description} -> duplicate of Sl. #{r.duplicate_of_serial_no} ({r.duplicate_of_sku})"
        for r in rows
        if r.action == "DUPLICATE"
    ]

    summary = CatalogImportSummaryResponse(
        source_document=source_document,
        total_rows=len(rows),
        valid_count=valid_clean,
        to_create_count=to_create,
        duplicate_count=dups,
        matched_existing_count=matched,
        review_required_count=review_cnt,
        missing_selling_price_count=missing_sp_cnt,
        invalid_count=invalid_cnt,
        new_clean_count=valid_clean,
        new_review_required_count=new_review,
        duplicate_details=dup_details,
        opening_stock_policy="ZERO_OPENING_STOCK",
    )
    return CatalogImportPreviewResponse(summary=summary, rows=rows)


def _format_trace_description(row: CatalogImportPreviewRowResponse) -> str:
    serial_str = ",".join(str(s) for s in row.all_source_serial_nos)
    sp_str = f"Rs.{row.handwritten_selling_price:.2f}" if row.handwritten_selling_price is not None else "BLANK (Review Required)"
    base = (
        f"PDF Sl.#{serial_str} | HSN {row.hsn_sac} | GST {row.gst_rate:.0f}% | "
        f"Rate Incl: Rs.{row.rate_incl_tax:.2f} | Rate Excl: Rs.{row.rate_excl_tax:.2f} | "
        f"Handwritten SP: {sp_str} | Hist Qty (Not Stock): {row.historical_qty:.2f} {row.original_unit} "
        f"(Source Amt Rs.{row.source_amount:.2f})"
    )
    if row.selling_price_blank:
        return f"[REVIEW_REQUIRED: Missing handwritten selling price] {base}"
    if row.review_required:
        return f"[REVIEW_REQUIRED] {base} | Note: {row.review_reasons[0]}"
    return base


def commit_catalog_import(
    db: Session,
    *,
    payload: CatalogImportCommitRequest,
    current_user: User,
) -> CatalogImportCommitResponse:
    """Commit confirmed catalog product masters ONLY (strictly 0.000 opening stock, idempotent)."""
    if not payload.confirmed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit confirmation (confirmed=true) is required before importing product masters.",
        )

    source_document, preview_rows = _build_preview_rows(
        db,
        source=payload.source,
        custom_rows=payload.rows,
        source_document_override=payload.source_document,
    )
    selected_set = set(payload.selected_serial_nos) if payload.selected_serial_nos is not None else None

    # Pre-index existing categories case-insensitively
    categories_by_lower: dict[str, ProductCategory] = {
        cat.name.strip().lower(): cat
        for cat in db.scalars(select(ProductCategory)).all()
    }

    created_count = 0
    skipped_dup_count = 0
    skipped_existing_count = 0
    skipped_review_count = 0
    skipped_invalid_count = 0
    failed_count = 0
    review_created_count = 0
    results: list[CatalogImportCommitRowResult] = []
    created_ids: list[str] = []

    for row in preview_rows:
        if row.action == "INVALID":
            skipped_invalid_count += 1
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.target_sku,
                    product_name=row.target_name,
                    status="SKIPPED_INVALID",
                    review_required=False,
                    opening_stock_qty=_ZERO_Q3,
                    message="; ".join(row.invalid_reasons) or "Invalid product row.",
                )
            )
            continue

        if row.action == "DUPLICATE":
            skipped_dup_count += 1
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.target_sku,
                    product_name=row.target_name,
                    product_id=row.matched_existing_product_id,
                    status="SKIPPED_DUPLICATE",
                    review_required=row.review_required,
                    opening_stock_qty=_ZERO_Q3,
                    message=f"Duplicate of Sl. No. {row.duplicate_of_serial_no} ({row.duplicate_of_sku})",
                )
            )
            continue

        if row.action == "SKIP_EXISTING":
            skipped_existing_count += 1
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.matched_existing_sku or row.target_sku,
                    product_name=row.matched_existing_name or row.target_name,
                    product_id=row.matched_existing_product_id,
                    status="SKIPPED_EXISTING",
                    review_required=row.review_required,
                    opening_stock_qty=_ZERO_Q3,
                    message=f"Preserved existing product master ({row.matched_existing_sku}).",
                )
            )
            continue

        if selected_set is not None and row.source_serial_no not in selected_set:
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.target_sku,
                    product_name=row.target_name,
                    status="SKIPPED_UNSELECTED",
                    review_required=row.review_required,
                    opening_stock_qty=_ZERO_Q3,
                    message="Excluded by user selection in preview.",
                )
            )
            continue

        if row.review_required and not payload.include_review_rows:
            skipped_review_count += 1
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.target_sku,
                    product_name=row.target_name,
                    status="SKIPPED_REVIEW",
                    review_required=True,
                    opening_stock_qty=_ZERO_Q3,
                    message=row.review_reasons[0] if row.review_reasons else "Skipped review-flagged entry.",
                )
            )
            continue

        try:
            with db.begin_nested():
                cat_key = row.target_category_name.strip().lower()
                category = categories_by_lower.get(cat_key)
                if category is None:
                    category = ProductCategory(
                        name=row.target_category_name.strip(),
                        description="Created during catalog import",
                        is_active=True,
                    )
                    db.add(category)
                    db.flush()
                    categories_by_lower[cat_key] = category

                sale_price = (
                    row.target_selling_price if row.target_selling_price is not None else _ZERO_Q4
                )
                product = Product(
                    sku=row.target_sku,
                    barcode=None,
                    name=row.target_name,
                    description=_format_trace_description(row),
                    category_id=category.id,
                    item_type="goods",
                    base_uom=row.target_uom,
                    default_purchase_uom=row.target_uom,
                    default_sales_uom=row.target_uom,
                    track_batch=False,
                    track_expiry=False,
                    near_expiry_alert_days=30,
                    hsn_sac_code=row.hsn_sac or None,
                    gst_rate=row.gst_rate,
                    cess_rate=_ZERO_Q2,
                    is_tax_inclusive=row.is_tax_inclusive,
                    default_purchase_price=row.target_purchase_price,
                    default_sale_price=sale_price,
                    mrp=None,
                    min_stock_level=_ZERO_Q3,
                    max_stock_level=None,
                    reorder_qty=_ZERO_Q3,
                    is_active=True,
                    created_by_user_id=current_user.id,
                    updated_by_user_id=current_user.id,
                )
                db.add(product)
                db.flush()

                # Strictly zero opening stock — historical invoice quantities MUST NOT create stock!
                db.add(
                    InventoryBalance(
                        product_id=product.id,
                        quantity_on_hand=_ZERO_Q3,
                        reserved_quantity=_ZERO_Q3,
                        weighted_avg_cost=_ZERO_Q4,
                        total_inventory_value=_ZERO_Q2,
                    )
                )
                db.flush()

            created_count += 1
            if row.review_required:
                review_created_count += 1
            created_ids.append(str(product.id))
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=product.sku,
                    product_name=product.name,
                    product_id=product.id,
                    status="CREATED",
                    review_required=row.review_required,
                    opening_stock_qty=_ZERO_Q3,
                    message=(
                        "Imported with 0.000 opening stock (flagged for review)."
                        if row.review_required
                        else "Imported cleanly with 0.000 opening stock."
                    ),
                )
            )
        except Exception as exc:  # pragma: no cover - defensive row isolation
            failed_count += 1
            results.append(
                CatalogImportCommitRowResult(
                    source_serial_no=row.source_serial_no,
                    target_sku=row.target_sku,
                    product_name=row.target_name,
                    status="FAILED",
                    review_required=row.review_required,
                    opening_stock_qty=_ZERO_Q3,
                    message=str(exc)[:240],
                )
            )

    import_batch_id = uuid.uuid4()
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PRODUCT_CATALOG_IMPORT_COMMITTED",
            entity_type="products",
            entity_id=import_batch_id,
            after_data={
                "import_batch_id": str(import_batch_id),
                "source_document": source_document,
                "total_rows": len(preview_rows),
                "created_count": created_count,
                "skipped_duplicate_count": skipped_dup_count,
                "skipped_existing_count": skipped_existing_count,
                "skipped_review_count": skipped_review_count,
                "skipped_invalid_count": skipped_invalid_count,
                "failed_count": failed_count,
                "review_required_created_count": review_created_count,
                "opening_stock_policy": "ZERO_OPENING_STOCK",
            },
        )
    )
    db.commit()

    return CatalogImportCommitResponse(
        source_document=source_document,
        total_rows=len(preview_rows),
        created_count=created_count,
        skipped_duplicate_count=skipped_dup_count,
        skipped_existing_count=skipped_existing_count,
        skipped_review_count=skipped_review_count,
        skipped_invalid_count=skipped_invalid_count,
        failed_count=failed_count,
        review_required_created_count=review_created_count,
        results=results,
    )


_TEMPLATE_HEADERS = [
    "Sl No",
    "SKU",
    "Product Name",
    "Category",
    "HSN/SAC",
    "GST Rate %",
    "Unit",
    "Purchase Price",
    "Selling Price",
    "Tax Inclusive",
]


def _col_ref_to_zero_idx(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_xlsx_rows(raw_bytes: bytes) -> list[list[str]]:
    """Extract matrix of string cell values from the first worksheet of an .xlsx workbook."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded .xlsx file is not a valid Excel OpenXML workbook.",
        ) from exc

    with zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall(f"{ns}si"):
                parts = [t.text or "" for t in si.iter(f"{ns}t")]
                shared_strings.append("".join(parts))

        sheet_names = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        if not sheet_names:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Uploaded Excel workbook does not contain any readable worksheet.",
            )
        ws_root = ET.fromstring(zf.read(sheet_names[0]))

    matrix: list[list[str]] = []
    for row_el in ws_root.iter(f"{ns}row"):
        row_cells: dict[int, str] = {}
        max_col = -1
        for cell_el in row_el.findall(f"{ns}c"):
            ref = cell_el.attrib.get("r", "")
            c_idx = _col_ref_to_zero_idx(ref) if ref else (max_col + 1)
            max_col = max(max_col, c_idx)
            c_type = cell_el.attrib.get("t", "")

            if c_type == "inlineStr":
                text_val = "".join(t.text or "" for t in cell_el.iter(f"{ns}t"))
            else:
                v_el = cell_el.find(f"{ns}v")
                raw_v = (v_el.text or "") if v_el is not None else ""
                if c_type == "s" and raw_v.isdigit():
                    s_idx = int(raw_v)
                    text_val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                elif c_type == "b":
                    text_val = "TRUE" if raw_v == "1" else "FALSE"
                else:
                    text_val = raw_v
            row_cells[c_idx] = text_val.strip()

        if max_col >= 0:
            row_vals = [row_cells.get(i, "") for i in range(max_col + 1)]
            if any(v for v in row_vals):
                matrix.append(row_vals)
    return matrix


def _parse_csv_rows(raw_bytes: bytes) -> list[list[str]]:
    text_data: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text_data = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text_data is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unable to decode CSV file using UTF-8 or Windows-1252.",
        )
    reader = csv.reader(io.StringIO(text_data))
    return [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", h.lower())


def _parse_decimal_checked(
    raw: str | None,
    *,
    field_label: str,
    max_val: Decimal | None = None,
) -> tuple[Decimal | None, str | None]:
    if raw is None:
        return None, None
    cleaned = raw.strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("%", "").strip()
    if not cleaned or cleaned.upper() in {"-", "—", "NA", "N/A", "NONE", "NULL"}:
        return None, None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None, f"{field_label} '{raw.strip()}' is not a valid number."
    if val < Decimal("0"):
        return None, f"{field_label} ({val}) cannot be negative."
    if max_val is not None and val > max_val:
        return None, f"{field_label} ({val}) cannot exceed {max_val}."
    return val, None


def _parse_decimal(raw: str | None, *, default: Decimal | None = None) -> Decimal | None:
    val, _err = _parse_decimal_checked(raw, field_label="Value")
    return val if val is not None else default


def _parse_bool(raw: str | None, *, default: bool = True) -> bool:
    if not raw or not raw.strip():
        return default
    low = raw.strip().lower()
    if low in {"false", "no", "0", "n", "excl", "exclusive", "tax exclusive"}:
        return False
    if low in {"true", "yes", "1", "y", "incl", "inclusive", "tax inclusive"}:
        return True
    return default


def parse_spreadsheet_to_catalog_rows(
    *,
    filename: str,
    raw_bytes: bytes,
) -> list[CatalogImportSourceRow]:
    """Parse uploaded CSV or XLSX bytes into validated CatalogImportSourceRow items."""
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Uploaded file is empty.")
    if len(raw_bytes) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Spreadsheet upload exceeds 5 MB limit.",
        )

    lower_name = (filename or "").lower()
    if lower_name.endswith(".xlsx"):
        matrix = _parse_xlsx_rows(raw_bytes)
    elif lower_name.endswith(".csv"):
        matrix = _parse_csv_rows(raw_bytes)
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unsupported spreadsheet format. Upload a .csv or .xlsx file.",
        )

    if len(matrix) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Spreadsheet must contain a header row and at least one product data row.",
        )

    headers = [_norm_header(h) for h in matrix[0]]

    def _find_col(aliases: tuple[str, ...]) -> int | None:
        for idx, h in enumerate(headers):
            if h in aliases:
                return idx
        return None

    col_sl = _find_col(("slno", "sl", "serialno", "serial", "sno", "lineno"))
    col_sku = _find_col(("sku", "productsku", "itemcode", "code"))
    col_name = _find_col(("productname", "descriptionofgoods", "description", "name", "itemname", "product"))
    col_cat = _find_col(("category", "categoryname", "productcategory"))
    col_hsn = _find_col(("hsnsac", "hsn", "sac", "hsncode"))
    col_gst = _find_col(("gstrate", "gst", "gstratepct", "taxrate", "gstpercentage"))
    col_unit = _find_col(("unit", "baseuom", "uom", "per", "baseunit"))
    col_qty = _find_col(("quantity", "historicalqty", "qty"))
    col_rate_incl = _find_col(("rateincloftax", "rateincl", "purchasepriceincl", "purchaseprice", "purchaserate", "costprice"))
    col_rate_excl = _find_col(("rate", "rateexcl", "rateexcloftax", "purchasepriceexcl"))
    col_amt = _find_col(("amount", "sourceamount", "totalamount"))
    col_sp = _find_col(("sellingprice", "sellingpricehandwritten", "handwrittensellingprice", "saleprice", "mrp"))
    col_incl_flag = _find_col(("taxinclusive", "istaxinclusive", "taxmode"))

    if col_name is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Missing required 'Product Name' or 'Description' column header in spreadsheet.",
        )

    parsed_rows: list[CatalogImportSourceRow] = []
    auto_serial = 1
    for row_idx, row_vals in enumerate(matrix[1:], start=2):
        def _cell(c_idx: int | None) -> str:
            if c_idx is None or c_idx >= len(row_vals):
                return ""
            return row_vals[c_idx].strip()

        raw_desc = _cell(col_name)
        raw_sku = _cell(col_sku)
        row_errors: list[str] = []

        if not raw_desc and not any(_cell(i) for i in range(len(headers))):
            continue
        desc = raw_desc
        if not desc:
            desc = f"[Missing Name Row {row_idx}]"
            row_errors.append("Missing required Product Name / Description.")

        if len(raw_sku) > 64:
            row_errors.append("SKU exceeds maximum 64 characters.")

        raw_unit = _cell(col_unit)
        if len(raw_unit) > 32:
            row_errors.append("Unit exceeds maximum 32 characters.")

        sl_val = _cell(col_sl)
        sl_no = int(Decimal(sl_val)) if sl_val.isdigit() and int(sl_val) > 0 else auto_serial
        auto_serial = max(auto_serial + 1, sl_no + 1)

        gst_parsed, gst_err = _parse_decimal_checked(_cell(col_gst), field_label="GST Rate", max_val=Decimal("100"))
        if gst_err:
            row_errors.append(gst_err)
        gst_rate = gst_parsed if gst_parsed is not None else Decimal("0.00")

        is_incl = _parse_bool(_cell(col_incl_flag), default=True)
        rate_incl, rate_incl_err = _parse_decimal_checked(_cell(col_rate_incl), field_label="Purchase Price (Incl)")
        if rate_incl_err:
            row_errors.append(rate_incl_err)
        rate_excl, rate_excl_err = _parse_decimal_checked(_cell(col_rate_excl), field_label="Purchase Price (Excl)")
        if rate_excl_err:
            row_errors.append(rate_excl_err)

        if rate_incl is None and rate_excl is not None:
            rate_incl = _q2(rate_excl * (Decimal("1") + gst_rate / Decimal("100")))
        elif rate_excl is None and rate_incl is not None:
            div = Decimal("1") + (gst_rate / Decimal("100"))
            rate_excl = _q2(rate_incl / div) if div > Decimal("0") else rate_incl
        elif rate_incl is None and rate_excl is None:
            rate_incl = _ZERO_Q2
            rate_excl = _ZERO_Q2

        qty_parsed, qty_err = _parse_decimal_checked(_cell(col_qty), field_label="Historical Qty")
        if qty_err:
            row_errors.append(qty_err)
        amt_parsed, amt_err = _parse_decimal_checked(_cell(col_amt), field_label="Source Amount")
        if amt_err:
            row_errors.append(amt_err)
        sp_parsed, sp_err = _parse_decimal_checked(_cell(col_sp), field_label="Selling Price")
        if sp_err:
            row_errors.append(sp_err)

        parsed_rows.append(
            CatalogImportSourceRow(
                source_serial_no=sl_no,
                requested_sku=raw_sku[:64] or None,
                original_description=desc[:200],
                hsn_sac=_cell(col_hsn)[:16],
                gst_rate=_q2(min(Decimal("100"), max(Decimal("0"), gst_rate))),
                historical_qty=_q2(qty_parsed or _ZERO_Q2),
                original_unit=(raw_unit or "NOS")[:32],
                rate_incl_tax=_q2(rate_incl or _ZERO_Q2),
                rate_excl_tax=_q2(rate_excl or _ZERO_Q2),
                source_amount=_q2(amt_parsed or _ZERO_Q2),
                handwritten_selling_price=_q2(sp_parsed) if sp_parsed is not None else None,
                suggested_category=_cell(col_cat) or None,
                is_tax_inclusive=is_incl,
                validation_errors=row_errors,
            )
        )

    if not parsed_rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No non-empty product rows found in uploaded spreadsheet.",
        )
    return parsed_rows


def build_catalog_template_csv() -> bytes:
    """Return a clean header-only CSV template for bulk product catalog imports."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(_TEMPLATE_HEADERS)
    return buf.getvalue().encode("utf-8")


def build_catalog_template_xlsx() -> bytes:
    """Return a clean header-only Excel (.xlsx) template reusing OOXML workbook builder."""
    return build_xlsx_workbook([("Catalog Template", [_TEMPLATE_HEADERS], {1})])


def list_catalog_import_history(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
) -> CatalogImportHistoryResponse:
    """Return preserved bulk product catalog import commits from audit logs."""
    stmt = (
        select(AuditLog, User)
        .join(User, User.id == AuditLog.user_id)
        .where(AuditLog.action == "PRODUCT_CATALOG_IMPORT_COMMITTED")
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    offset = (page - 1) * page_size
    rows = db.execute(
        stmt.order_by(AuditLog.created_at.desc()).offset(offset).limit(page_size)
    ).all()

    items: list[CatalogImportHistoryItemResponse] = []
    for log, usr in rows:
        data = log.after_data or {}
        items.append(
            CatalogImportHistoryItemResponse(
                id=log.id,
                import_batch_id=data.get("import_batch_id"),
                source_document=str(data.get("source_document") or "catalog_import"),
                total_rows=int(data.get("total_rows") or 0),
                created_count=int(data.get("created_count") or 0),
                skipped_duplicate_count=int(data.get("skipped_duplicate_count") or 0),
                skipped_existing_count=int(data.get("skipped_existing_count") or 0),
                skipped_review_count=int(data.get("skipped_review_count") or 0),
                failed_count=int(data.get("failed_count") or 0),
                review_required_created_count=int(data.get("review_required_created_count") or 0),
                opening_stock_policy=str(data.get("opening_stock_policy") or "ZERO_OPENING_STOCK"),
                imported_by_user_id=log.user_id,
                imported_by_name=usr.full_name,
                created_at=log.created_at,
            )
        )
    return CatalogImportHistoryResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )
