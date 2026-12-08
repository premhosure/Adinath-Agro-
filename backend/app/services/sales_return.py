"""Sales Return service: return eligibility, disposition, WAC restocking, credit notes, refunds, and accounting."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.accounting import BankTransaction, JournalEntry
from app.models.auth import User
from app.models.billing import (
    CustomerReceipt,
    CustomerRefund,
    SalesInvoice,
    SalesInvoiceItem,
    SalesReturn,
    SalesReturnItem,
)
from app.models.governance import AuditLog
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    StockMovement,
)
from app.repositories.accounting import AccountingRepository
from app.repositories.billing import BillingRepository
from app.repositories.inventory import InventoryRepository
from app.repositories.sales_return import SalesReturnRepository
from app.schemas.accounting import JournalLineInput
from app.schemas.sales_return import (
    CustomerRefundCreate,
    CustomerRefundResponse,
    EligibleBatchDetail,
    EligibleReturnLineResponse,
    InvoiceReturnEligibilityResponse,
    SalesReturnCreate,
    SalesReturnItemInput,
    SalesReturnItemResponse,
    SalesReturnListResponse,
    SalesReturnPostRequest,
    SalesReturnResponse,
    SalesReturnReverseRequest,
)
from app.services.accounting import (
    create_journal_internal,
    post_customer_refund_journal,
    post_sales_return_cogs_journal,
    post_sales_return_recognition_journal,
)
from app.services.auth import get_user_permissions, get_user_roles
from app.services.governance import validate_open_posting_date
from app.services.idempotency import mark_idempotency_completed, reserve_idempotency_key

_ZERO_Q2 = Decimal("0.00")
_ZERO_Q3 = Decimal("0.000")
_ZERO_Q4 = Decimal("0.0000")


def _q2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _has_permission(db: Session, user: User, module: str, action: str) -> bool:
    roles = set(get_user_roles(db, user.id))
    if "owner" in roles or "admin" in roles:
        return True
    return f"{module.strip().lower()}:{action.strip().lower()}" in get_user_permissions(db, user.id)


def serialize_customer_refund(refund: CustomerRefund) -> CustomerRefundResponse:
    return CustomerRefundResponse(
        id=refund.id,
        refund_number=refund.refund_number,
        sales_return_id=refund.sales_return_id,
        return_number=refund.sales_return.return_number if refund.sales_return else "",
        invoice_id=refund.invoice_id,
        invoice_number=refund.invoice.invoice_number if refund.invoice else None,
        customer_id=refund.customer_id,
        customer_name=refund.customer.name if refund.customer else "",
        refund_date=refund.refund_date,
        settlement_type=refund.settlement_type,
        payment_mode=refund.payment_mode,
        bank_account_id=refund.bank_account_id,
        bank_account_name=refund.bank_account.account_name if refund.bank_account else None,
        reference_number=refund.reference_number,
        amount=_q2(refund.amount),
        status=refund.status,
        customer_receipt_id=refund.customer_receipt_id,
        journal_entry_id=refund.journal_entry_id,
        journal_entry_number=refund.journal_entry.entry_number if refund.journal_entry else None,
        notes=refund.notes,
        created_at=refund.created_at,
    )


def serialize_sales_return(sr: SalesReturn) -> SalesReturnResponse:
    return SalesReturnResponse(
        id=sr.id,
        return_number=sr.return_number,
        credit_note_number=sr.credit_note_number,
        invoice_id=sr.invoice_id,
        customer_id=sr.customer_id,
        return_date=sr.return_date,
        original_invoice_number=sr.original_invoice_number,
        original_invoice_date=sr.original_invoice_date,
        customer_name_snapshot=sr.customer_name_snapshot,
        customer_gstin_snapshot=sr.customer_gstin_snapshot,
        customer_state_code_snapshot=sr.customer_state_code_snapshot,
        supply_type=sr.supply_type,
        gst_credit_note_treatment=sr.gst_credit_note_treatment,
        status=sr.status,
        refund_status=sr.refund_status,
        reason=sr.reason,
        notes=sr.notes,
        subtotal_taxable=_q2(sr.subtotal_taxable),
        discount_reversed_total=_q2(sr.discount_reversed_total),
        cgst_total=_q2(sr.cgst_total),
        sgst_total=_q2(sr.sgst_total),
        igst_total=_q2(sr.igst_total),
        tax_total=_q2(sr.tax_total),
        round_off_amount=_q2(sr.round_off_amount),
        total_return_amount=_q2(sr.total_return_amount),
        cash_refunded_amount=_q2(sr.cash_refunded_amount),
        credited_amount=_q2(sr.credited_amount),
        unsettled_amount=_q2(sr.unsettled_amount),
        restocked_inventory_value=_q2(sr.restocked_inventory_value),
        writeoff_inventory_value=_q2(sr.writeoff_inventory_value),
        return_journal_entry_id=sr.return_journal_entry_id,
        return_journal_entry_number=(
            sr.return_journal_entry.entry_number if sr.return_journal_entry else None
        ),
        cogs_journal_entry_id=sr.cogs_journal_entry_id,
        cogs_journal_entry_number=(
            sr.cogs_journal_entry.entry_number if sr.cogs_journal_entry else None
        ),
        reversal_reason=sr.reversal_reason,
        posted_at=sr.posted_at,
        created_at=sr.created_at,
        items=[
            SalesReturnItemResponse.model_validate(item)
            for item in sr.items
        ],
        refunds=[serialize_customer_refund(ref) for ref in (sr.refunds or [])],
    )


def get_invoice_return_eligibility(
    db: Session,
    *,
    invoice_id: uuid.UUID,
) -> InvoiceReturnEligibilityResponse:
    """Inspect a posted invoice's delivered quantities, prior returns, and batch breakdown."""
    inv = BillingRepository.get_invoice(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Sales returns are only permitted on POSTED invoices (status='{inv.financial_status}').",
        )

    returned_by_item = SalesReturnRepository.get_posted_returned_base_qty_by_item(db, inv.id)
    returned_by_batch = SalesReturnRepository.get_posted_returned_base_qty_by_item_batch(db, inv.id)
    delivered_batches_map = SalesReturnRepository.get_delivered_batches_by_item(db, inv.id)
    today = datetime.now(timezone.utc).date()

    eligible_lines: list[EligibleReturnLineResponse] = []
    for item in inv.items:
        ret_so_far = _q3(returned_by_item.get(item.id, _ZERO_Q3))
        eligible = _q3(max(_ZERO_Q3, item.delivered_base_quantity - ret_so_far))
        batches_raw = delivered_batches_map.get(item.id, [])
        batch_details: list[EligibleBatchDetail] = []
        for b in batches_raw:
            b_id = b["batch_id"]  # type: ignore[assignment]
            b_del = _q3(b["delivered_base_qty"])  # type: ignore[arg-type]
            b_ret = _q3(returned_by_batch.get((item.id, b_id), _ZERO_Q3))
            b_elig = _q3(max(_ZERO_Q3, b_del - b_ret))
            exp_date = b["expiry_date"]  # type: ignore[assignment]
            batch_details.append(
                EligibleBatchDetail(
                    batch_id=b_id,
                    batch_number=b["batch_number"],  # type: ignore[arg-type]
                    expiry_date=exp_date,
                    delivered_base_qty=b_del,
                    returned_base_qty=b_ret,
                    eligible_base_qty=b_elig,
                    wac_unit_cost=_q4(b["wac_unit_cost"]),  # type: ignore[arg-type]
                    is_expired=bool(exp_date is not None and exp_date <= today),
                )
            )

        eligible_lines.append(
            EligibleReturnLineResponse(
                invoice_item_id=item.id,
                product_id=item.product_id,
                product_sku=item.product_sku_snapshot,
                product_name=item.product_name_snapshot,
                hsn_sac_code=item.hsn_sac_code_snapshot,
                base_uom=item.base_uom_snapshot,
                entered_uom=item.entered_uom,
                uom_factor=item.uom_factor,
                invoiced_base_qty=_q3(item.base_quantity),
                delivered_base_qty=_q3(item.delivered_base_quantity),
                already_returned_base_qty=ret_so_far,
                eligible_base_qty=eligible,
                unit_price=_q4(item.unit_price),
                discount_amount=_q2(item.discount_amount),
                invoice_discount_allocated=_q2(item.invoice_discount_allocated),
                gst_rate=_q2(item.gst_rate),
                is_tax_inclusive=item.is_tax_inclusive,
                taxable_amount=_q2(item.taxable_amount),
                cgst_rate=_q2(item.cgst_rate),
                cgst_amount=_q2(item.cgst_amount),
                sgst_rate=_q2(item.sgst_rate),
                sgst_amount=_q2(item.sgst_amount),
                igst_rate=_q2(item.igst_rate),
                igst_amount=_q2(item.igst_amount),
                line_total=_q2(item.line_total),
                track_batch=bool(item.product.track_batch) if item.product else False,
                track_expiry=bool(item.product.track_expiry) if item.product else False,
                delivered_batches=batch_details,
            )
        )

    return InvoiceReturnEligibilityResponse(
        invoice_id=inv.id,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        customer_id=inv.customer_id,
        customer_name=inv.customer_name_snapshot,
        customer_gstin=inv.customer_gstin_snapshot,
        customer_state_code=inv.customer_state_code_snapshot,
        supply_type=inv.supply_type,
        grand_total=_q2(inv.grand_total),
        amount_received=_q2(inv.amount_received),
        credit_note_applied=_q2(inv.credit_note_applied),
        outstanding_amount=_q2(inv.outstanding_amount),
        lines=eligible_lines,
    )


def _resolve_return_uom(
    inv_item: SalesInvoiceItem,
    product: Product | None,
    requested_uom: str | None,
) -> tuple[str, Decimal]:
    clean = (
        requested_uom.strip()
        if requested_uom and requested_uom.strip()
        else inv_item.entered_uom
    )
    if clean.lower() == inv_item.base_uom_snapshot.strip().lower():
        return inv_item.base_uom_snapshot, Decimal("1.000000")
    if clean.lower() == inv_item.entered_uom.strip().lower():
        return inv_item.entered_uom, inv_item.uom_factor
    if product is not None:
        for conv in product.uom_conversions:
            if conv.is_active and conv.uom_name.strip().lower() == clean.lower():
                return conv.uom_name, conv.factor_to_base
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Unit '{clean}' is not valid for returned product '{inv_item.product_name_snapshot}'.",
    )


def _build_return_lines(
    db: Session,
    *,
    invoice: SalesInvoice,
    items_in: list[SalesReturnItemInput],
    return_date: date,
    exclude_return_id: uuid.UUID | None = None,
) -> tuple[list[dict[str, object]], dict[str, Decimal]]:
    """Validate delivered limits, batches, expiry, snapshots, and compute proportional return amounts."""
    inv_items_map = {it.id: it for it in invoice.items}
    posted_by_item = SalesReturnRepository.get_posted_returned_base_qty_by_item(
        db, invoice.id, exclude_return_id=exclude_return_id
    )
    posted_by_batch = SalesReturnRepository.get_posted_returned_base_qty_by_item_batch(
        db, invoice.id, exclude_return_id=exclude_return_id
    )
    delivered_batches_map = SalesReturnRepository.get_delivered_batches_by_item(db, invoice.id)

    item_claimed: dict[uuid.UUID, Decimal] = {}
    batch_claimed: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = {}
    seen_keys: set[tuple[uuid.UUID, uuid.UUID | None, str]] = set()
    staged_lines: list[dict[str, object]] = []

    for idx, line_in in enumerate(items_in, start=1):
        inv_item = inv_items_map.get(line_in.invoice_item_id)
        if inv_item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more return lines do not belong to the selected invoice.",
            )

        product = inv_item.product
        entered_uom, uom_factor = _resolve_return_uom(inv_item, product, line_in.entered_uom)
        ret_qty = _q3(line_in.return_qty)
        ret_base_qty = _q3(ret_qty * uom_factor)
        if ret_base_qty <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Return quantity for '{inv_item.product_name_snapshot}' must be positive.",
            )

        dup_key = (inv_item.id, line_in.batch_id, line_in.disposition)
        if dup_key in seen_keys:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Duplicate invoice line/batch/disposition entry detected in return items.",
            )
        seen_keys.add(dup_key)

        already_returned = _q3(posted_by_item.get(inv_item.id, _ZERO_Q3))
        new_item_claimed = _q3(item_claimed.get(inv_item.id, _ZERO_Q3) + ret_base_qty)
        eligible_item = _q3(inv_item.delivered_base_quantity - already_returned)
        if inv_item.delivered_base_quantity <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Item '{inv_item.product_name_snapshot}' has zero delivered quantity and cannot be returned.",
            )
        if new_item_claimed > eligible_item:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Return quantity ({new_item_claimed} {inv_item.base_uom_snapshot}) exceeds "
                    f"eligible delivered remaining quantity ({eligible_item} {inv_item.base_uom_snapshot}) "
                    f"for '{inv_item.product_name_snapshot}'."
                ),
            )
        item_claimed[inv_item.id] = new_item_claimed

        delivered_batches = delivered_batches_map.get(inv_item.id, [])
        batch_obj: ProductBatch | None = None
        wac_cost = _ZERO_Q4

        if product and product.track_batch:
            if line_in.batch_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Batch selection is required for batch-tracked item '{inv_item.product_name_snapshot}'.",
                )
            matching_batch = next(
                (b for b in delivered_batches if b["batch_id"] == line_in.batch_id),
                None,
            )
            if matching_batch is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Selected batch was not delivered under this invoice line.",
                )
            b_del = _q3(matching_batch["delivered_base_qty"])  # type: ignore[arg-type]
            b_ret = _q3(posted_by_batch.get((inv_item.id, line_in.batch_id), _ZERO_Q3))
            b_elig = _q3(b_del - b_ret)
            b_claimed = _q3(batch_claimed.get((inv_item.id, line_in.batch_id), _ZERO_Q3) + ret_base_qty)
            if b_claimed > b_elig:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Batch '{matching_batch['batch_number']}' return qty ({b_claimed}) exceeds "
                        f"eligible delivered batch qty ({b_elig})."
                    ),
                )
            batch_claimed[(inv_item.id, line_in.batch_id)] = b_claimed
            batch_obj = db.scalar(select(ProductBatch).where(ProductBatch.id == line_in.batch_id))
            if batch_obj is not None and batch_obj.expiry_date is not None and batch_obj.expiry_date <= return_date:
                if line_in.disposition == "RESTOCK":
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=(
                            f"Expired batch '{batch_obj.batch_number}' (expired {batch_obj.expiry_date}) "
                            "cannot be RESTOCKED to sellable stock. Choose QUARANTINE, DAMAGED, or DISPOSED."
                        ),
                    )
            wac_cost = _q4(matching_batch["wac_unit_cost"])  # type: ignore[arg-type]
        else:
            if line_in.batch_id is not None:
                batch_obj = db.scalar(select(ProductBatch).where(ProductBatch.id == line_in.batch_id))
                if batch_obj is None or batch_obj.product_id != inv_item.product_id:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Invalid batch specified for this product.",
                    )
            total_del_qty = sum((Decimal(b["delivered_base_qty"]) for b in delivered_batches), _ZERO_Q3)  # type: ignore[arg-type]
            total_del_cost = sum(
                (Decimal(b["delivered_base_qty"]) * Decimal(b["wac_unit_cost"]) for b in delivered_batches),  # type: ignore[arg-type]
                _ZERO_Q2,
            )
            wac_cost = _q4(total_del_cost / total_del_qty) if total_del_qty > _ZERO_Q3 else _ZERO_Q4

        # Compute financial amounts strictly from original invoice line snapshots
        if ret_base_qty == inv_item.base_quantity and already_returned == _ZERO_Q3:
            disc_rev = _q2(inv_item.discount_amount + inv_item.invoice_discount_allocated)
            taxable = _q2(inv_item.taxable_amount)
            cgst_amt = _q2(inv_item.cgst_amount)
            sgst_amt = _q2(inv_item.sgst_amount)
            igst_amt = _q2(inv_item.igst_amount)
            tax_amt = _q2(inv_item.tax_amount)
            line_tot = _q2(inv_item.line_total)
        else:
            ratio = ret_base_qty / inv_item.base_quantity
            disc_rev = _q2((inv_item.discount_amount + inv_item.invoice_discount_allocated) * ratio)
            taxable = _q2(inv_item.taxable_amount * ratio)
            cgst_amt = _q2(inv_item.cgst_amount * ratio)
            sgst_amt = _q2(inv_item.sgst_amount * ratio)
            igst_amt = _q2(inv_item.igst_amount * ratio)
            tax_amt = _q2(cgst_amt + sgst_amt + igst_amt)
            line_tot = _q2(taxable + tax_amt)

        inv_cost_val = _q2(ret_base_qty * wac_cost)
        staged_lines.append(
            {
                "line_number": idx,
                "inv_item": inv_item,
                "product": product,
                "batch_obj": batch_obj,
                "entered_uom": entered_uom,
                "uom_factor": uom_factor,
                "return_qty": ret_qty,
                "return_base_qty": ret_base_qty,
                "discount_reversed_amount": disc_rev,
                "taxable_amount": taxable,
                "cgst_amount": cgst_amt,
                "sgst_amount": sgst_amt,
                "igst_amount": igst_amt,
                "tax_amount": tax_amt,
                "line_total": line_tot,
                "disposition": line_in.disposition,
                "restored_wac_unit_cost": wac_cost,
                "inventory_cost_value": inv_cost_val,
                "notes": line_in.notes.strip() if line_in.notes and line_in.notes.strip() else None,
            }
        )

    is_complete_single_return = (
        all(posted_by_item.get(it.id, _ZERO_Q3) == _ZERO_Q3 for it in invoice.items)
        and all(item_claimed.get(it.id, _ZERO_Q3) == it.base_quantity for it in invoice.items)
    )
    round_off = _q2(invoice.round_off_amount) if is_complete_single_return else _ZERO_Q2
    subtotal_taxable = _q2(sum((s["taxable_amount"] for s in staged_lines), _ZERO_Q2))  # type: ignore[arg-type]
    discount_reversed_total = _q2(
        sum((s["discount_reversed_amount"] for s in staged_lines), _ZERO_Q2)  # type: ignore[arg-type]
    )
    cgst_total = _q2(sum((s["cgst_amount"] for s in staged_lines), _ZERO_Q2))  # type: ignore[arg-type]
    sgst_total = _q2(sum((s["sgst_amount"] for s in staged_lines), _ZERO_Q2))  # type: ignore[arg-type]
    igst_total = _q2(sum((s["igst_amount"] for s in staged_lines), _ZERO_Q2))  # type: ignore[arg-type]
    tax_total = _q2(cgst_total + sgst_total + igst_total)
    total_return_amount = _q2(max(_ZERO_Q2, subtotal_taxable + tax_total + round_off))

    return staged_lines, {
        "subtotal_taxable": subtotal_taxable,
        "discount_reversed_total": discount_reversed_total,
        "cgst_total": cgst_total,
        "sgst_total": sgst_total,
        "igst_total": igst_total,
        "tax_total": tax_total,
        "round_off_amount": round_off,
        "total_return_amount": total_return_amount,
    }


def _apply_return_posting(
    db: Session,
    *,
    sr: SalesReturn,
    current_user: User,
) -> None:
    """Validate period/quantities/expiry, restore stock per disposition, and post separated GL journals."""
    if not _has_permission(db, current_user, "billing", "return_post"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:return_post' is required to post sales returns.",
        )
    if sr.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Sales return {sr.return_number} is already '{sr.status}' and cannot be re-posted.",
        )

    validate_open_posting_date(db, sr.return_date)
    inv = SalesReturnRepository.get_invoice_for_update(db, sr.invoice_id)
    if inv is None or inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Original invoice is not in POSTED state.",
        )

    # Lock inventory balances & re-verify remaining eligible qty under row lock
    posted_by_item = SalesReturnRepository.get_posted_returned_base_qty_by_item(db, inv.id)
    posted_by_batch = SalesReturnRepository.get_posted_returned_base_qty_by_item_batch(db, inv.id)
    delivered_batches_map = SalesReturnRepository.get_delivered_batches_by_item(db, inv.id)
    inv_items_map = {it.id: it for it in inv.items}

    product_ids = sorted({item.product_id for item in sr.items})
    inv_balances = InventoryRepository.lock_balances_for_products(db, product_ids)
    for pid in product_ids:
        if pid not in inv_balances:
            b = InventoryBalance(product_id=pid)
            db.add(b)
            db.flush()
            inv_balances[pid] = b
    now = datetime.now(timezone.utc)

    restocked_val = _ZERO_Q2
    writeoff_val = _ZERO_Q2
    item_claims: dict[uuid.UUID, Decimal] = {}
    batch_claims: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = {}

    for ret_item in sr.items:
        inv_item = inv_items_map.get(ret_item.invoice_item_id)
        if inv_item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original invoice line missing.")
        eligible = _q3(inv_item.delivered_base_quantity - posted_by_item.get(inv_item.id, _ZERO_Q3))
        item_claims[inv_item.id] = _q3(item_claims.get(inv_item.id, _ZERO_Q3) + ret_item.return_base_qty)
        if item_claims[inv_item.id] > eligible:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Insufficient eligible delivered qty for '{ret_item.product_name_snapshot}' ({eligible} remaining).",
            )

        if ret_item.batch_id is not None:
            matching_batch = next(
                (b for b in delivered_batches_map.get(inv_item.id, []) if b["batch_id"] == ret_item.batch_id),
                None,
            )
            b_del = _q3(matching_batch["delivered_base_qty"]) if matching_batch else _ZERO_Q3  # type: ignore[arg-type]
            b_ret = _q3(posted_by_batch.get((inv_item.id, ret_item.batch_id), _ZERO_Q3))
            batch_claims[(inv_item.id, ret_item.batch_id)] = _q3(
                batch_claims.get((inv_item.id, ret_item.batch_id), _ZERO_Q3) + ret_item.return_base_qty
            )
            if batch_claims[(inv_item.id, ret_item.batch_id)] > _q3(b_del - b_ret):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Return exceeds delivered quantity on selected batch.",
                )
            if (
                ret_item.disposition == "RESTOCK"
                and ret_item.expiry_date_snapshot is not None
                and ret_item.expiry_date_snapshot <= sr.return_date
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Expired goods cannot be RESTOCKED into sellable inventory.",
                )

        product = ret_item.product
        if product is not None and product.item_type == "service":
            continue

        bal = inv_balances[ret_item.product_id]
        batch_bal: BatchInventoryBalance | None = None
        if ret_item.batch_id is not None:
            batch_bal = db.scalar(
                select(BatchInventoryBalance)
                .where(BatchInventoryBalance.batch_id == ret_item.batch_id)
                .with_for_update(of=BatchInventoryBalance)
            )
            if batch_bal is None:
                batch_bal = BatchInventoryBalance(
                    product_id=ret_item.product_id,
                    batch_id=ret_item.batch_id,
                )
                db.add(batch_bal)
                db.flush()

        cost_val = _q2(ret_item.inventory_cost_value)
        if ret_item.disposition == "RESTOCK":
            new_qty = _q3(bal.quantity_on_hand + ret_item.return_base_qty)
            new_val = _q2(bal.total_inventory_value + cost_val)
            new_wac = _q4(new_val / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4
            bal.quantity_on_hand = new_qty
            bal.total_inventory_value = new_val
            bal.weighted_avg_cost = new_wac
            bal.version += 1
            bal.last_movement_at = now

            if batch_bal is not None:
                b_new_qty = _q3(batch_bal.quantity_on_hand + ret_item.return_base_qty)
                b_new_val = _q2(batch_bal.total_inventory_value + cost_val)
                batch_bal.quantity_on_hand = b_new_qty
                batch_bal.total_inventory_value = b_new_val
                batch_bal.weighted_avg_cost = (
                    _q4(b_new_val / b_new_qty) if b_new_qty > _ZERO_Q3 else _ZERO_Q4
                )
                batch_bal.version += 1
                batch_bal.last_movement_at = now

            restocked_val = _q2(restocked_val + cost_val)
            mov_type = "RETURN_IN"
        elif ret_item.disposition == "QUARANTINE":
            bal.quarantined_quantity = _q3(bal.quarantined_quantity + ret_item.return_base_qty)
            bal.version += 1
            bal.last_movement_at = now
            if batch_bal is not None:
                batch_bal.quarantined_quantity = _q3(
                    batch_bal.quarantined_quantity + ret_item.return_base_qty
                )
                batch_bal.version += 1
                batch_bal.last_movement_at = now
            mov_type = "RETURN_QUARANTINE"
        else:
            bal.damaged_quantity = _q3(bal.damaged_quantity + ret_item.return_base_qty)
            bal.version += 1
            bal.last_movement_at = now
            if batch_bal is not None:
                batch_bal.damaged_quantity = _q3(
                    batch_bal.damaged_quantity + ret_item.return_base_qty
                )
                batch_bal.version += 1
                batch_bal.last_movement_at = now
            writeoff_val = _q2(writeoff_val + cost_val)
            mov_type = "RETURN_DAMAGED" if ret_item.disposition == "DAMAGED" else "RETURN_DISPOSED"

        db.add(
            StockMovement(
                product_id=ret_item.product_id,
                batch_id=ret_item.batch_id,
                movement_type=mov_type,
                entered_qty=ret_item.return_qty,
                entered_uom=ret_item.entered_uom,
                uom_factor=ret_item.uom_factor,
                quantity_delta=ret_item.return_base_qty,
                unit_cost=ret_item.restored_wac_unit_cost,
                total_cost=cost_val,
                balance_qty_after=bal.quantity_on_hand,
                wac_after=bal.weighted_avg_cost,
                balance_value_after=bal.total_inventory_value,
                reference_type="SALES_RETURN",
                reference_id=sr.id,
                reference_number=sr.return_number,
                notes=f"Sales Return ({ret_item.disposition}) against {sr.original_invoice_number}",
                created_by_user_id=current_user.id,
            )
        )

    sr.credit_note_number = SalesReturnRepository.next_credit_note_number(db, sr.return_date)
    # Statutory GST credit-note timeline check (> Sept/Nov post-FY or > 18 months flagged for CA confirmation)
    days_elapsed = (sr.return_date - sr.original_invoice_date).days
    sr.gst_credit_note_treatment = (
        "PENDING_CA_CONFIRMATION" if days_elapsed > 540 else "APPLICABLE"
    )
    sr.restocked_inventory_value = restocked_val
    sr.writeoff_inventory_value = writeoff_val

    return_je = post_sales_return_recognition_journal(
        db,
        sales_return_id=sr.id,
        return_number=sr.return_number,
        credit_note_number=sr.credit_note_number,
        return_date=sr.return_date,
        subtotal_taxable=sr.subtotal_taxable,
        round_off_amount=sr.round_off_amount,
        cgst_total=sr.cgst_total,
        sgst_total=sr.sgst_total,
        igst_total=sr.igst_total,
        total_return_amount=sr.total_return_amount,
        customer_name=sr.customer_name_snapshot,
        user_id=current_user.id,
    )
    if return_je is not None:
        sr.return_journal_entry_id = return_je.id

    cogs_je = post_sales_return_cogs_journal(
        db,
        sales_return_id=sr.id,
        return_number=sr.return_number,
        return_date=sr.return_date,
        restocked_inventory_value=restocked_val,
        writeoff_inventory_value=writeoff_val,
        customer_name=sr.customer_name_snapshot,
        user_id=current_user.id,
    )
    if cogs_je is not None:
        sr.cogs_journal_entry_id = cogs_je.id

    sr.status = "POSTED"
    sr.refund_status = "SETTLED" if sr.total_return_amount == _ZERO_Q2 else "UNSETTLED"
    sr.unsettled_amount = sr.total_return_amount
    sr.posted_at = now
    sr.posted_by_user_id = current_user.id
    sr.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_RETURN_POSTED",
            entity_type="sales_returns",
            entity_id=sr.id,
            after_data={
                "return_number": sr.return_number,
                "credit_note_number": sr.credit_note_number,
                "original_invoice_number": sr.original_invoice_number,
                "total_return_amount": str(sr.total_return_amount),
                "restocked_inventory_value": str(restocked_val),
                "writeoff_inventory_value": str(writeoff_val),
            },
        )
    )


def create_sales_return(
    db: Session,
    *,
    payload: SalesReturnCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SalesReturnResponse:
    """Create a sales return (draft or immediately posted) against a posted invoice."""
    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type="SALES_RETURN_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("sales_return_id"):
            existing = SalesReturnRepository.get_return(db, uuid.UUID(cached_ref["sales_return_id"]))
            if existing is not None:
                return serialize_sales_return(existing)
        existing_sr = db.scalar(select(SalesReturn).where(SalesReturn.idempotency_key == effective_idem))
        if existing_sr is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another sales return.",
            )
    else:
        idem_rec = None

    inv = SalesReturnRepository.get_invoice_for_update(db, payload.invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original sales invoice not found.")
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot create sales return against '{inv.financial_status}' invoice {inv.invoice_number}.",
        )

    return_date = payload.return_date or datetime.now(timezone.utc).date()
    if return_date < inv.invoice_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Return date cannot be earlier than original invoice date.",
        )
    validate_open_posting_date(db, return_date)

    staged_lines, totals = _build_return_lines(
        db,
        invoice=inv,
        items_in=payload.items,
        return_date=return_date,
    )
    return_number = SalesReturnRepository.next_return_number(db, return_date)

    sr = SalesReturn(
        return_number=return_number,
        invoice_id=inv.id,
        customer_id=inv.customer_id,
        return_date=return_date,
        original_invoice_number=inv.invoice_number,
        original_invoice_date=inv.invoice_date,
        customer_name_snapshot=inv.customer_name_snapshot,
        customer_gstin_snapshot=inv.customer_gstin_snapshot,
        customer_state_code_snapshot=inv.customer_state_code_snapshot,
        supply_type=inv.supply_type,
        status="DRAFT",
        refund_status="UNSETTLED",
        reason=payload.reason.strip(),
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        subtotal_taxable=totals["subtotal_taxable"],
        discount_reversed_total=totals["discount_reversed_total"],
        cgst_total=totals["cgst_total"],
        sgst_total=totals["sgst_total"],
        igst_total=totals["igst_total"],
        tax_total=totals["tax_total"],
        round_off_amount=totals["round_off_amount"],
        total_return_amount=totals["total_return_amount"],
        unsettled_amount=totals["total_return_amount"],
        idempotency_key=effective_idem,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(sr)
    db.flush()

    for s in staged_lines:
        inv_item: SalesInvoiceItem = s["inv_item"]  # type: ignore[assignment]
        batch_obj: ProductBatch | None = s["batch_obj"]  # type: ignore[assignment]
        db.add(
            SalesReturnItem(
                sales_return_id=sr.id,
                line_number=s["line_number"],  # type: ignore[arg-type]
                invoice_item_id=inv_item.id,
                product_id=inv_item.product_id,
                batch_id=batch_obj.id if batch_obj else None,
                batch_number_snapshot=batch_obj.batch_number if batch_obj else None,
                expiry_date_snapshot=batch_obj.expiry_date if batch_obj else None,
                product_sku_snapshot=inv_item.product_sku_snapshot,
                product_name_snapshot=inv_item.product_name_snapshot,
                hsn_sac_code_snapshot=inv_item.hsn_sac_code_snapshot,
                base_uom_snapshot=inv_item.base_uom_snapshot,
                entered_uom=s["entered_uom"],  # type: ignore[arg-type]
                uom_factor=s["uom_factor"],  # type: ignore[arg-type]
                return_qty=s["return_qty"],  # type: ignore[arg-type]
                return_base_qty=s["return_base_qty"],  # type: ignore[arg-type]
                unit_price_snapshot=inv_item.unit_price,
                discount_reversed_amount=s["discount_reversed_amount"],  # type: ignore[arg-type]
                gst_rate_snapshot=inv_item.gst_rate,
                is_tax_inclusive=inv_item.is_tax_inclusive,
                taxable_amount=s["taxable_amount"],  # type: ignore[arg-type]
                cgst_rate=inv_item.cgst_rate,
                cgst_amount=s["cgst_amount"],  # type: ignore[arg-type]
                sgst_rate=inv_item.sgst_rate,
                sgst_amount=s["sgst_amount"],  # type: ignore[arg-type]
                igst_rate=inv_item.igst_rate,
                igst_amount=s["igst_amount"],  # type: ignore[arg-type]
                tax_amount=s["tax_amount"],  # type: ignore[arg-type]
                line_total=s["line_total"],  # type: ignore[arg-type]
                disposition=s["disposition"],  # type: ignore[arg-type]
                restored_wac_unit_cost=s["restored_wac_unit_cost"],  # type: ignore[arg-type]
                inventory_cost_value=s["inventory_cost_value"],  # type: ignore[arg-type]
                notes=s["notes"],  # type: ignore[arg-type]
            )
        )
    db.flush()
    db.refresh(sr)

    if payload.post_immediately:
        _apply_return_posting(db, sr=sr, current_user=current_user)
        db.flush()
        db.refresh(sr)
    else:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="SALES_RETURN_DRAFT_CREATED",
                entity_type="sales_returns",
                entity_id=sr.id,
                after_data={
                    "return_number": sr.return_number,
                    "invoice_number": sr.original_invoice_number,
                    "total_return_amount": str(sr.total_return_amount),
                },
            )
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"sales_return_id": str(sr.id), "return_number": sr.return_number},
        )
    db.commit()
    db.refresh(sr)
    return serialize_sales_return(sr)


def post_sales_return(
    db: Session,
    *,
    return_id: uuid.UUID,
    payload: SalesReturnPostRequest,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SalesReturnResponse:
    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type=f"SALES_RETURN_POST_{return_id}",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("sales_return_id"):
            existing = SalesReturnRepository.get_return(db, return_id)
            if existing is not None:
                return serialize_sales_return(existing)
    else:
        idem_rec = None

    sr = SalesReturnRepository.get_return_for_update(db, return_id)
    if sr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales return not found.")

    _apply_return_posting(db, sr=sr, current_user=current_user)
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"sales_return_id": str(sr.id), "return_number": sr.return_number},
        )
    db.commit()
    db.refresh(sr)
    return serialize_sales_return(sr)


def list_sales_returns(
    db: Session,
    *,
    q: str | None = None,
    customer_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    refund_status: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> SalesReturnListResponse:
    stmt = select(SalesReturn)
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                SalesReturn.return_number.ilike(term),
                SalesReturn.credit_note_number.ilike(term),
                SalesReturn.original_invoice_number.ilike(term),
                SalesReturn.customer_name_snapshot.ilike(term),
            )
        )
    if customer_id is not None:
        stmt = stmt.where(SalesReturn.customer_id == customer_id)
    if status_filter and status_filter.strip():
        stmt = stmt.where(SalesReturn.status == status_filter.strip().upper())
    if refund_status and refund_status.strip():
        stmt = stmt.where(SalesReturn.refund_status == refund_status.strip().upper())
    if from_date is not None:
        stmt = stmt.where(SalesReturn.return_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(SalesReturn.return_date <= to_date)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(SalesReturn.return_date.desc(), SalesReturn.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return SalesReturnListResponse(
        items=[serialize_sales_return(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_sales_return(db: Session, *, return_id: uuid.UUID) -> SalesReturnResponse:
    sr = SalesReturnRepository.get_return(db, return_id)
    if sr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales return not found.")
    return serialize_sales_return(sr)


def create_customer_refund(
    db: Session,
    *,
    payload: CustomerRefundCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> CustomerRefundResponse:
    """Issue a cash/bank/UPI refund, credit an open invoice balance, or issue a future customer advance."""
    if not _has_permission(db, current_user, "billing", "refund"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:refund' is required to issue customer refunds or credits.",
        )

    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type="CUSTOMER_REFUND_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("refund_id"):
            existing = db.scalar(
                select(CustomerRefund).where(CustomerRefund.id == uuid.UUID(cached_ref["refund_id"]))
            )
            if existing is not None:
                return serialize_customer_refund(existing)
        existing_ref = db.scalar(
            select(CustomerRefund).where(CustomerRefund.idempotency_key == effective_idem)
        )
        if existing_ref is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another customer refund.",
            )
    else:
        idem_rec = None

    sr = SalesReturnRepository.get_return_for_update(db, payload.sales_return_id)
    if sr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales return not found.")
    if sr.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Refunds and credits can only be issued on POSTED sales returns.",
        )

    amt = _q2(payload.amount)
    if amt > _q2(sr.unsettled_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Refund/credit amount (Rs. {amt}) exceeds eligible remaining credit "
                f"(Rs. {sr.unsettled_amount})."
            ),
        )

    refund_date = payload.refund_date or datetime.now(timezone.utc).date()
    if refund_date < sr.return_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Refund date cannot be earlier than return date.",
        )
    validate_open_posting_date(db, refund_date)

    settlement = payload.settlement_type
    mode_map = {
        "CASH_REFUND": "CASH",
        "BANK_REFUND": "BANK",
        "UPI_REFUND": "UPI",
        "CREDIT_TO_INVOICE": "CUSTOMER_CREDIT",
        "FUTURE_ADVANCE_CREDIT": "ADVANCE_CREDIT",
    }
    pay_mode = mode_map[settlement]

    target_inv: SalesInvoice | None = None
    bank_acc = None
    adv_receipt: CustomerReceipt | None = None

    if settlement in {"BANK_REFUND", "UPI_REFUND"} and payload.bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, payload.bank_account_id)
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected bank account not found or inactive.",
            )

    if settlement == "CREDIT_TO_INVOICE":
        target_inv_id = payload.target_invoice_id or sr.invoice_id
        target_inv = SalesReturnRepository.get_invoice_for_update(db, target_inv_id)
        if target_inv is None or target_inv.customer_id != sr.customer_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target invoice not found for this customer.",
            )
        if target_inv.financial_status != "POSTED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Credit can only be applied against a POSTED invoice.",
            )
        if amt > _q2(target_inv.outstanding_amount):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Credit amount (Rs. {amt}) exceeds open invoice balance "
                    f"(Rs. {target_inv.outstanding_amount})."
                ),
            )
        target_inv.credit_note_applied = _q2(target_inv.credit_note_applied + amt)
        target_inv.outstanding_amount = _q2(target_inv.outstanding_amount - amt)
        target_inv.payment_status = "PAID" if target_inv.outstanding_amount == _ZERO_Q2 else "PARTIAL"
        target_inv.updated_by_user_id = current_user.id

    refund_number = SalesReturnRepository.next_refund_number(db, refund_date)
    refund = CustomerRefund(
        refund_number=refund_number,
        sales_return_id=sr.id,
        invoice_id=target_inv.id if target_inv else None,
        customer_id=sr.customer_id,
        refund_date=refund_date,
        settlement_type=settlement,
        payment_mode=pay_mode,
        bank_account_id=bank_acc.id if bank_acc else None,
        reference_number=payload.reference_number.strip() if payload.reference_number and payload.reference_number.strip() else None,
        amount=amt,
        status="POSTED",
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        created_by_user_id=current_user.id,
        idempotency_key=effective_idem,
    )
    db.add(refund)
    db.flush()

    je = post_customer_refund_journal(
        db,
        refund_id=refund.id,
        refund_number=refund.refund_number,
        return_number=sr.return_number,
        refund_date=refund_date,
        settlement_type=settlement,
        amount=amt,
        customer_name=sr.customer_name_snapshot,
        bank_gl_account_id=bank_acc.gl_account_id if bank_acc else None,
        user_id=current_user.id,
    )
    if je is not None:
        refund.journal_entry_id = je.id

    if bank_acc is not None:
        bank_acc.current_balance = _q2(bank_acc.current_balance - amt)
        db.add(
            BankTransaction(
                bank_account_id=bank_acc.id,
                transaction_date=refund_date,
                transaction_type="WITHDRAWAL",
                amount=amt,
                counter_account_id=AccountingRepository.get_account_by_code(db, "2210").id,  # type: ignore[union-attr]
                reference_number=refund.reference_number or refund.refund_number,
                description=f"Customer refund {refund.refund_number} ({sr.customer_name_snapshot})",
                journal_entry_id=refund.journal_entry_id,
                created_by_user_id=current_user.id,
            )
        )

    if settlement == "FUTURE_ADVANCE_CREDIT":
        adv_receipt = CustomerReceipt(
            receipt_number=BillingRepository.next_receipt_number(db),
            customer_id=sr.customer_id,
            receipt_date=refund_date,
            payment_mode="OTHER",
            reference_number=sr.credit_note_number or sr.return_number,
            settlement_status="CONFIRMED",
            is_offline_entry=False,
            total_amount=amt,
            allocated_amount=_ZERO_Q2,
            unallocated_amount=amt,
            journal_entry_id=refund.journal_entry_id,
            notes=f"Available credit from Sales Return {sr.return_number} ({sr.credit_note_number})",
            confirmed_at=datetime.now(timezone.utc),
            confirmed_by_user_id=current_user.id,
            received_by_user_id=current_user.id,
        )
        db.add(adv_receipt)
        db.flush()
        refund.customer_receipt_id = adv_receipt.id

    if settlement in {"CASH_REFUND", "BANK_REFUND", "UPI_REFUND"}:
        sr.cash_refunded_amount = _q2(sr.cash_refunded_amount + amt)
    else:
        sr.credited_amount = _q2(sr.credited_amount + amt)

    sr.unsettled_amount = _q2(sr.total_return_amount - sr.cash_refunded_amount - sr.credited_amount)
    sr.refund_status = "SETTLED" if sr.unsettled_amount == _ZERO_Q2 else "PARTIAL"
    sr.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_REFUND_POSTED",
            entity_type="customer_refunds",
            entity_id=refund.id,
            after_data={
                "refund_number": refund.refund_number,
                "return_number": sr.return_number,
                "settlement_type": settlement,
                "amount": str(amt),
            },
        )
    )
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"refund_id": str(refund.id), "refund_number": refund.refund_number},
        )
    db.commit()
    db.refresh(refund)
    return serialize_customer_refund(refund)


def _create_reversal_journal_for_id(
    db: Session,
    *,
    entry_id: uuid.UUID,
    reversal_date: date,
    reason: str,
    user_id: uuid.UUID,
) -> JournalEntry:
    orig = AccountingRepository.get_journal_for_update(db, entry_id)
    if orig is None or orig.status != "POSTED" or orig.reversed_by_entry_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Associated journal entry is missing or already reversed.",
        )
    rev_lines = [
        JournalLineInput(
            account_id=line.account_id,
            description=f"Reversal of {orig.entry_number}: {line.description or ''}".strip(),
            debit_amount=line.credit_amount,
            credit_amount=line.debit_amount,
        )
        for line in orig.lines
    ]
    rev = create_journal_internal(
        db,
        entry_date=reversal_date,
        description=f"Reversal of {orig.entry_number}: {reason}",
        source_type="REVERSAL",
        source_id=orig.id,
        reference_number=orig.entry_number,
        lines=rev_lines,
        user_id=user_id,
        post_immediately=True,
        reversal_of_entry_id=orig.id,
    )
    orig.status = "REVERSED"
    orig.reversed_by_entry_id = rev.id
    return rev


def reverse_sales_return(
    db: Session,
    *,
    return_id: uuid.UUID,
    payload: SalesReturnReverseRequest,
    current_user: User,
) -> SalesReturnResponse:
    """Controlled reversal of an unsettled posted sales return and its stock/journal effects."""
    if not _has_permission(db, current_user, "billing", "reverse"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:reverse' is required to reverse a posted sales return.",
        )

    sr = SalesReturnRepository.get_return_for_update(db, return_id)
    if sr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales return not found.")
    if sr.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only POSTED sales returns can be reversed (status='{sr.status}').",
        )
    if sr.cash_refunded_amount > _ZERO_Q2 or sr.credited_amount > _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reverse a sales return with settled refunds or credits.",
        )

    rev_date = payload.reversal_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, rev_date)
    now = datetime.now(timezone.utc)

    product_ids = sorted({item.product_id for item in sr.items})
    inv_balances = InventoryRepository.lock_balances_for_products(db, product_ids)
    for item in sr.items:
        if item.product and item.product.item_type == "service":
            continue
        bal = inv_balances[item.product_id]
        batch_bal = (
            db.scalar(
                select(BatchInventoryBalance)
                .where(BatchInventoryBalance.batch_id == item.batch_id)
                .with_for_update(of=BatchInventoryBalance)
            )
            if item.batch_id
            else None
        )
        cost_val = _q2(item.inventory_cost_value)
        if item.disposition == "RESTOCK":
            available = _q3(bal.quantity_on_hand - bal.reserved_quantity)
            if item.return_base_qty > available:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cannot reverse return: restocked stock for '{item.product_name_snapshot}' has already been issued.",
                )
            new_qty = _q3(bal.quantity_on_hand - item.return_base_qty)
            new_val = _ZERO_Q2 if new_qty == _ZERO_Q3 else _q2(max(_ZERO_Q2, bal.total_inventory_value - cost_val))
            bal.quantity_on_hand = new_qty
            bal.total_inventory_value = new_val
            bal.weighted_avg_cost = _q4(new_val / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4
            bal.version += 1
            bal.last_movement_at = now
            if batch_bal is not None:
                b_new_qty = _q3(max(_ZERO_Q3, batch_bal.quantity_on_hand - item.return_base_qty))
                b_new_val = _ZERO_Q2 if b_new_qty == _ZERO_Q3 else _q2(max(_ZERO_Q2, batch_bal.total_inventory_value - cost_val))
                batch_bal.quantity_on_hand = b_new_qty
                batch_bal.total_inventory_value = b_new_val
                batch_bal.weighted_avg_cost = _q4(b_new_val / b_new_qty) if b_new_qty > _ZERO_Q3 else _ZERO_Q4
                batch_bal.version += 1
            db.add(
                StockMovement(
                    product_id=item.product_id,
                    batch_id=item.batch_id,
                    movement_type="RETURN_OUT",
                    entered_qty=item.return_qty,
                    entered_uom=item.entered_uom,
                    uom_factor=item.uom_factor,
                    quantity_delta=-item.return_base_qty,
                    unit_cost=item.restored_wac_unit_cost,
                    total_cost=cost_val,
                    balance_qty_after=bal.quantity_on_hand,
                    wac_after=bal.weighted_avg_cost,
                    balance_value_after=bal.total_inventory_value,
                    reference_type="SALES_RETURN_REVERSAL",
                    reference_id=sr.id,
                    reference_number=sr.return_number,
                    notes=f"Reversal of {sr.return_number}: {payload.reason.strip()}",
                    created_by_user_id=current_user.id,
                )
            )
        elif item.disposition == "QUARANTINE":
            bal.quarantined_quantity = _q3(max(_ZERO_Q3, bal.quarantined_quantity - item.return_base_qty))
            bal.version += 1
            if batch_bal is not None:
                batch_bal.quarantined_quantity = _q3(
                    max(_ZERO_Q3, batch_bal.quarantined_quantity - item.return_base_qty)
                )
                batch_bal.version += 1
        else:
            bal.damaged_quantity = _q3(max(_ZERO_Q3, bal.damaged_quantity - item.return_base_qty))
            bal.version += 1
            if batch_bal is not None:
                batch_bal.damaged_quantity = _q3(
                    max(_ZERO_Q3, batch_bal.damaged_quantity - item.return_base_qty)
                )
                batch_bal.version += 1

    if sr.return_journal_entry_id is not None:
        _create_reversal_journal_for_id(
            db,
            entry_id=sr.return_journal_entry_id,
            reversal_date=rev_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )
    if sr.cogs_journal_entry_id is not None:
        _create_reversal_journal_for_id(
            db,
            entry_id=sr.cogs_journal_entry_id,
            reversal_date=rev_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )

    sr.status = "REVERSED"
    sr.refund_status = "REVERSED"
    sr.unsettled_amount = _ZERO_Q2
    sr.reversal_reason = payload.reason.strip()
    sr.reversed_at = now
    sr.reversed_by_user_id = current_user.id
    sr.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_RETURN_REVERSED",
            entity_type="sales_returns",
            entity_id=sr.id,
            after_data={"return_number": sr.return_number, "reason": payload.reason.strip()},
        )
    )
    db.commit()
    db.refresh(sr)
    return serialize_sales_return(sr)
