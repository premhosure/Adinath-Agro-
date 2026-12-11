"""Supplier Bills (GRNI -> AP), Supplier Payments & Advances, and Purchase Returns / Debit Notes services."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.accounting import BankTransaction
from app.models.auth import User
from app.models.billing import ShopSettings
from app.models.governance import AuditLog
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    ProductUomConversion,
    StockMovement,
)
from app.models.purchasing import (
    GoodsReceiptNote,
    GoodsReceiptNoteItem,
    PurchaseReturn,
    PurchaseReturnItem,
    Supplier,
    SupplierBill,
    SupplierBillItem,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.repositories.accounting import AccountingRepository
from app.repositories.inventory import InventoryRepository
from app.repositories.purchasing import PurchasingRepository
from app.schemas.purchasing_ap import (
    PurchaseReturnCreate,
    PurchaseReturnItemResponse,
    PurchaseReturnListResponse,
    PurchaseReturnResponse,
    PurchaseReturnReverseRequest,
    SupplierBillCreate,
    SupplierBillFromGrnCreate,
    SupplierBillItemInput,
    SupplierBillItemResponse,
    SupplierBillListResponse,
    SupplierBillResponse,
    SupplierBillReverseRequest,
    SupplierPaymentAllocateRequest,
    SupplierPaymentAllocationResponse,
    SupplierPaymentCreate,
    SupplierPaymentListResponse,
    SupplierPaymentResponse,
    SupplierPaymentReverseRequest,
)
from app.services.accounting import (
    post_purchase_return_journal,
    post_supplier_advance_allocation_journal,
    post_supplier_bill_journal,
    post_supplier_payment_journal,
    reverse_journal_internal,
)
from app.services.governance import next_governed_document_number, validate_open_posting_date
from app.services.idempotency import mark_idempotency_completed, reserve_idempotency_key
from app.services.settings_validation import validate_transaction_posting_config

_ZERO_Q2 = Decimal("0.00")
_ZERO_Q3 = Decimal("0.000")
_ZERO_Q4 = Decimal("0.0000")
_HUNDRED = Decimal("100")


def _q2(val: Decimal | int | float) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal | int | float) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal | int | float) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _get_shop_settings(db: Session) -> ShopSettings | None:
    return db.scalar(select(ShopSettings).order_by(ShopSettings.created_at.asc()).limit(1))


def _determine_supplier_supply_type(
    shop: ShopSettings | None,
    supplier: Supplier,
    explicit: str | None = None,
) -> str:
    if explicit and explicit.strip():
        val = explicit.strip().upper()
        if val not in {"INTRA_STATE", "INTER_STATE"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Supply type must be INTRA_STATE or INTER_STATE.",
            )
        return val
    store_sc = shop.state_code.strip() if shop and shop.state_code else None
    sup_sc = supplier.state_code.strip() if supplier.state_code else None
    if store_sc and sup_sc and store_sc != sup_sc:
        return "INTER_STATE"
    return "INTRA_STATE"


def _compute_round_off(raw_total: Decimal, apply_round_off: bool) -> tuple[Decimal, Decimal]:
    if not apply_round_off:
        return _ZERO_Q2, _q2(raw_total)
    rounded = raw_total.quantize(Decimal("1"), rounding=ROUND_HALF_UP).quantize(Decimal("0.01"))
    return _q2(rounded - raw_total), rounded


def _resolve_uom_factor(db: Session, product: Product, entered_uom: str | None) -> tuple[str, Decimal]:
    base_norm = product.base_uom.strip()
    if not entered_uom or not entered_uom.strip() or entered_uom.strip().lower() == base_norm.lower():
        return base_norm, Decimal("1.000000")
    target = entered_uom.strip()
    conv = db.scalar(
        select(ProductUomConversion).where(
            ProductUomConversion.product_id == product.id,
            func.lower(ProductUomConversion.uom_name) == target.lower(),
            ProductUomConversion.is_active.is_(True),
        )
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unit '{target}' is not configured for product '{product.name}'.",
        )
    return conv.uom_name, Decimal(conv.factor_to_base)


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def serialize_supplier_bill(bill: SupplierBill) -> SupplierBillResponse:
    return SupplierBillResponse(
        id=bill.id,
        bill_number=bill.bill_number,
        supplier_invoice_number=bill.supplier_invoice_number,
        supplier_id=bill.supplier_id,
        supplier_name=bill.supplier.name if bill.supplier else "",
        supplier_code=bill.supplier.supplier_code if bill.supplier else "",
        grn_id=bill.grn_id,
        grn_number=bill.grn.grn_number if bill.grn else None,
        bill_date=bill.bill_date,
        due_date=bill.due_date,
        supply_type=bill.supply_type,
        status=bill.status,
        payment_status=bill.payment_status,
        is_itc_eligible=bill.is_itc_eligible,
        subtotal_taxable=_q2(bill.subtotal_taxable),
        grni_cleared_amount=_q2(bill.grni_cleared_amount),
        price_variance_amount=_q2(bill.price_variance_amount),
        cgst_total=_q2(bill.cgst_total),
        sgst_total=_q2(bill.sgst_total),
        igst_total=_q2(bill.igst_total),
        tax_total=_q2(bill.tax_total),
        round_off_amount=_q2(bill.round_off_amount),
        grand_total=_q2(bill.grand_total),
        amount_paid=_q2(bill.amount_paid),
        debit_note_applied=_q2(bill.debit_note_applied),
        outstanding_amount=_q2(bill.outstanding_amount),
        notes=bill.notes,
        journal_entry_id=bill.journal_entry_id,
        journal_entry_number=bill.journal_entry.entry_number if bill.journal_entry else None,
        reversal_of_bill_id=bill.reversal_of_bill_id,
        reversed_by_bill_id=bill.reversed_by_bill_id,
        reversal_reason=bill.reversal_reason,
        posted_at=bill.posted_at,
        created_at=bill.created_at,
        items=[
            SupplierBillItemResponse(
                id=it.id,
                line_number=it.line_number,
                grn_item_id=it.grn_item_id,
                product_id=it.product_id,
                description=it.description,
                hsn_sac_code=it.hsn_sac_code,
                entered_uom=it.entered_uom,
                quantity=_q3(it.quantity),
                unit_price=_q4(it.unit_price),
                gst_rate=_q2(it.gst_rate),
                is_itc_eligible=it.is_itc_eligible,
                taxable_amount=_q2(it.taxable_amount),
                grni_cleared_value=_q2(it.grni_cleared_value),
                cgst_amount=_q2(it.cgst_amount),
                sgst_amount=_q2(it.sgst_amount),
                igst_amount=_q2(it.igst_amount),
                tax_amount=_q2(it.tax_amount),
                line_total=_q2(it.line_total),
            )
            for it in bill.items
        ],
    )


def serialize_supplier_payment(pay: SupplierPayment) -> SupplierPaymentResponse:
    return SupplierPaymentResponse(
        id=pay.id,
        payment_number=pay.payment_number,
        supplier_id=pay.supplier_id,
        supplier_name=pay.supplier.name if pay.supplier else "",
        supplier_code=pay.supplier.supplier_code if pay.supplier else "",
        payment_date=pay.payment_date,
        payment_mode=pay.payment_mode,
        reference_number=pay.reference_number,
        status=pay.status,
        bank_account_id=pay.bank_account_id,
        total_amount=_q2(pay.total_amount),
        allocated_amount=_q2(pay.allocated_amount),
        unallocated_amount=_q2(pay.unallocated_amount),
        journal_entry_id=pay.journal_entry_id,
        journal_entry_number=pay.journal_entry.entry_number if pay.journal_entry else None,
        reversal_reason=pay.reversal_reason,
        notes=pay.notes,
        created_at=pay.created_at,
        allocations=[
            SupplierPaymentAllocationResponse(
                id=a.id,
                bill_id=a.bill_id,
                bill_number=a.bill.bill_number if a.bill else "",
                allocated_amount=_q2(a.allocated_amount),
                is_active=a.is_active,
                journal_entry_id=a.journal_entry_id,
                created_at=a.created_at,
            )
            for a in pay.allocations
        ],
    )


def serialize_purchase_return(ret: PurchaseReturn) -> PurchaseReturnResponse:
    return PurchaseReturnResponse(
        id=ret.id,
        return_number=ret.return_number,
        debit_note_number=ret.debit_note_number,
        supplier_id=ret.supplier_id,
        supplier_name=ret.supplier.name if ret.supplier else "",
        supplier_code=ret.supplier.supplier_code if ret.supplier else "",
        supplier_bill_id=ret.supplier_bill_id,
        bill_number=ret.supplier_bill.bill_number if ret.supplier_bill else None,
        grn_id=ret.grn_id,
        grn_number=ret.grn.grn_number if ret.grn else None,
        return_date=ret.return_date,
        supply_type=ret.supply_type,
        status=ret.status,
        reason=ret.reason,
        notes=ret.notes,
        subtotal_taxable=_q2(ret.subtotal_taxable),
        cgst_total=_q2(ret.cgst_total),
        sgst_total=_q2(ret.sgst_total),
        igst_total=_q2(ret.igst_total),
        tax_total=_q2(ret.tax_total),
        round_off_amount=_q2(ret.round_off_amount),
        total_return_amount=_q2(ret.total_return_amount),
        applied_to_bill_amount=_q2(ret.applied_to_bill_amount),
        grni_reduced_amount=_q2(ret.grni_reduced_amount),
        advance_credit_amount=_q2(ret.advance_credit_amount),
        inventory_reduced_value=_q2(ret.inventory_reduced_value),
        cogs_variance_amount=_q2(ret.cogs_variance_amount),
        journal_entry_id=ret.journal_entry_id,
        journal_entry_number=ret.journal_entry.entry_number if ret.journal_entry else None,
        reversal_reason=ret.reversal_reason,
        posted_at=ret.posted_at,
        created_at=ret.created_at,
        items=[
            PurchaseReturnItemResponse(
                id=it.id,
                line_number=it.line_number,
                product_id=it.product_id,
                batch_id=it.batch_id,
                batch_number=it.batch.batch_number if it.batch else None,
                bill_item_id=it.bill_item_id,
                grn_item_id=it.grn_item_id,
                product_sku_snapshot=it.product_sku_snapshot,
                product_name_snapshot=it.product_name_snapshot,
                entered_uom=it.entered_uom,
                uom_factor=Decimal(it.uom_factor),
                return_qty=_q3(it.return_qty),
                return_base_qty=_q3(it.return_base_qty),
                unit_price=_q4(it.unit_price),
                gst_rate=_q2(it.gst_rate),
                taxable_amount=_q2(it.taxable_amount),
                cgst_amount=_q2(it.cgst_amount),
                sgst_amount=_q2(it.sgst_amount),
                igst_amount=_q2(it.igst_amount),
                tax_amount=_q2(it.tax_amount),
                line_total=_q2(it.line_total),
                wac_unit_cost=_q4(it.wac_unit_cost),
                inventory_cost_value=_q2(it.inventory_cost_value),
            )
            for it in ret.items
        ],
    )


# ---------------------------------------------------------------------------
# Supplier Bills Service
# ---------------------------------------------------------------------------


def _remaining_unbilled_grni_for_item(db: Session, grn_item: GoodsReceiptNoteItem) -> Decimal:
    """Return unbilled GRN line value minus any unbilled GRNI reduction from posted purchase returns."""
    returned_unbilled = db.scalar(
        select(func.coalesce(func.sum(PurchaseReturnItem.taxable_amount), _ZERO_Q2))
        .join(PurchaseReturn, PurchaseReturn.id == PurchaseReturnItem.purchase_return_id)
        .where(
            PurchaseReturn.status == "POSTED",
            PurchaseReturn.supplier_bill_id.is_(None),
            PurchaseReturn.grn_id.is_not(None),
            PurchaseReturnItem.grn_item_id == grn_item.id,
        )
    )
    return _q2(max(_ZERO_Q2, Decimal(grn_item.line_value) - Decimal(returned_unbilled or _ZERO_Q2)))


def _build_bill_lines(
    db: Session,
    *,
    supplier_id: uuid.UUID,
    items_in: list[SupplierBillItemInput],
    supply_type: str,
    header_itc_eligible: bool,
    apply_round_off: bool,
    exclude_bill_id: uuid.UUID | None = None,
) -> tuple[list[dict[str, object]], dict[str, Decimal]]:
    seen_grn_items: set[uuid.UUID] = set()
    staged: list[dict[str, object]] = []
    subtotal_taxable = _ZERO_Q2
    grni_cleared_total = _ZERO_Q2
    cgst_total = _ZERO_Q2
    sgst_total = _ZERO_Q2
    igst_total = _ZERO_Q2

    for idx, line in enumerate(items_in, start=1):
        grn_item: GoodsReceiptNoteItem | None = None
        product: Product | None = None
        grni_val = _ZERO_Q2

        if line.grn_item_id is not None:
            if line.grn_item_id in seen_grn_items:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Duplicate GRN item in supplier bill lines.",
                )
            seen_grn_items.add(line.grn_item_id)
            grn_item = db.scalar(
                select(GoodsReceiptNoteItem).where(GoodsReceiptNoteItem.id == line.grn_item_id)
            )
            if grn_item is None or grn_item.grn is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GRN item not found.")
            if grn_item.grn.supplier_id != supplier_id or grn_item.grn.status != "POSTED":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="GRN item must belong to a POSTED GRN for the selected supplier.",
                )
            existing_stmt = select(SupplierBillItem).where(
                SupplierBillItem.grn_item_id == grn_item.id,
                SupplierBillItem.is_reversed.is_(False),
            )
            if exclude_bill_id is not None:
                existing_stmt = existing_stmt.where(SupplierBillItem.bill_id != exclude_bill_id)
            if db.scalar(existing_stmt) is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"GRN {grn_item.grn.grn_number} line for '{grn_item.product.name}' is already billed.",
                )
            grni_val = _remaining_unbilled_grni_for_item(db, grn_item)
            product = grn_item.product
        elif line.product_id is not None:
            product = db.scalar(select(Product).where(Product.id == line.product_id))
            if product is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referenced product not found.")

        desc = (line.description or "").strip() or (product.name if product else "Supplier Charge")
        hsn = (line.hsn_sac_code or "").strip() or (product.hsn_sac_code if product else None)
        uom = line.entered_uom.strip()
        qty = _q3(line.quantity)
        unit_price = _q4(line.unit_price)
        gst_rate = _q2(line.gst_rate)
        taxable = _q2(qty * unit_price)

        if supply_type == "INTRA_STATE":
            half_rate = gst_rate / Decimal("2")
            cgst = _q2((taxable * half_rate) / _HUNDRED)
            sgst = _q2((taxable * half_rate) / _HUNDRED)
            igst = _ZERO_Q2
        else:
            cgst = _ZERO_Q2
            sgst = _ZERO_Q2
            igst = _q2((taxable * gst_rate) / _HUNDRED)
        tax_amt = _q2(cgst + sgst + igst)
        line_total = _q2(taxable + tax_amt)

        subtotal_taxable = _q2(subtotal_taxable + taxable)
        grni_cleared_total = _q2(grni_cleared_total + grni_val)
        cgst_total = _q2(cgst_total + cgst)
        sgst_total = _q2(sgst_total + sgst)
        igst_total = _q2(igst_total + igst)

        staged.append(
            {
                "line_number": idx,
                "grn_item_id": grn_item.id if grn_item else None,
                "product_id": product.id if product else None,
                "description": desc,
                "hsn_sac_code": hsn,
                "entered_uom": uom,
                "quantity": qty,
                "unit_price": unit_price,
                "gst_rate": gst_rate,
                "is_itc_eligible": bool(header_itc_eligible and line.is_itc_eligible),
                "taxable_amount": taxable,
                "grni_cleared_value": grni_val,
                "cgst_amount": cgst,
                "sgst_amount": sgst,
                "igst_amount": igst,
                "tax_amount": tax_amt,
                "line_total": line_total,
            }
        )

    tax_total = _q2(cgst_total + sgst_total + igst_total)
    raw_grand = _q2(subtotal_taxable + tax_total)
    round_off, grand_total = _compute_round_off(raw_grand, apply_round_off)
    price_variance = _q2(_q2(subtotal_taxable + round_off) - grni_cleared_total)

    return staged, {
        "subtotal_taxable": subtotal_taxable,
        "grni_cleared_amount": grni_cleared_total,
        "price_variance_amount": price_variance,
        "cgst_total": cgst_total,
        "sgst_total": sgst_total,
        "igst_total": igst_total,
        "tax_total": tax_total,
        "round_off_amount": round_off,
        "grand_total": grand_total,
    }


def _apply_bill_posting(db: Session, *, bill: SupplierBill, current_user: User) -> None:
    validate_open_posting_date(db, bill.bill_date)
    validate_transaction_posting_config(
        db,
        operation="supplier bill posting",
        required_account_codes=("2150", "2100", "5100", "1310", "1320", "1330")
        if bill.is_itc_eligible and _q2(bill.tax_total) > _ZERO_Q2
        else ("2150", "2100", "5100"),
    )
    now = datetime.now(timezone.utc)
    bill.status = "POSTED"
    bill.payment_status = "UNPAID" if bill.grand_total > _ZERO_Q2 else "PAID"
    bill.amount_paid = _ZERO_Q2
    bill.debit_note_applied = _ZERO_Q2
    bill.outstanding_amount = _q2(bill.grand_total)
    bill.posted_at = now
    bill.posted_by_user_id = current_user.id

    je = post_supplier_bill_journal(
        db,
        bill_id=bill.id,
        bill_number=bill.bill_number,
        bill_date=bill.bill_date,
        supplier_name=bill.supplier.name if bill.supplier else "",
        grni_cleared_amount=bill.grni_cleared_amount,
        subtotal_taxable=bill.subtotal_taxable,
        round_off_amount=bill.round_off_amount,
        cgst_total=bill.cgst_total,
        sgst_total=bill.sgst_total,
        igst_total=bill.igst_total,
        is_itc_eligible=bill.is_itc_eligible,
        grand_total=bill.grand_total,
        user_id=current_user.id,
    )
    if je is not None:
        bill.journal_entry_id = je.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_BILL_POSTED",
            entity_type="supplier_bills",
            entity_id=bill.id,
            after_data={
                "bill_number": bill.bill_number,
                "supplier_id": str(bill.supplier_id),
                "grand_total": str(bill.grand_total),
                "grni_cleared": str(bill.grni_cleared_amount),
            },
        )
    )


def list_supplier_bills(
    db: Session,
    *,
    supplier_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    payment_status: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> SupplierBillListResponse:
    stmt = select(SupplierBill).join(Supplier, Supplier.id == SupplierBill.supplier_id)
    if supplier_id is not None:
        stmt = stmt.where(SupplierBill.supplier_id == supplier_id)
    if status_filter and status_filter.strip().lower() != "all":
        stmt = stmt.where(SupplierBill.status == status_filter.strip().upper())
    if payment_status and payment_status.strip().lower() != "all":
        stmt = stmt.where(SupplierBill.payment_status == payment_status.strip().upper())
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                SupplierBill.bill_number.ilike(term),
                SupplierBill.supplier_invoice_number.ilike(term),
                Supplier.name.ilike(term),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(SupplierBill.bill_date.desc(), SupplierBill.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return SupplierBillListResponse(
        items=[serialize_supplier_bill(b) for b in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_supplier_bill(db: Session, bill_id: uuid.UUID) -> SupplierBillResponse:
    bill = db.scalar(select(SupplierBill).where(SupplierBill.id == bill_id))
    if bill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier bill not found.")
    return serialize_supplier_bill(bill)


def create_supplier_bill(
    db: Session,
    *,
    payload: SupplierBillCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SupplierBillResponse:
    eff_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    if eff_idem:
        existing = db.scalar(select(SupplierBill).where(SupplierBill.idempotency_key == eff_idem))
        if existing is not None:
            return serialize_supplier_bill(existing)

    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=eff_idem,
        operation_type="CREATE_SUPPLIER_BILL",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("bill_id"):
        return get_supplier_bill(db, uuid.UUID(cached_ref["bill_id"]))

    supplier = PurchasingRepository.get_supplier(db, payload.supplier_id)
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")
    if payload.grn_id is not None:
        grn = db.scalar(select(GoodsReceiptNote).where(GoodsReceiptNote.id == payload.grn_id))
        if grn is None or grn.supplier_id != supplier.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Referenced GRN was not found for this supplier.",
            )

    bill_date = payload.bill_date or date.today()
    due_date = payload.due_date or bill_date
    if due_date < bill_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Due date cannot be before bill date.",
        )

    shop = _get_shop_settings(db)
    supply_type = _determine_supplier_supply_type(shop, supplier, payload.supply_type)
    staged, totals = _build_bill_lines(
        db,
        supplier_id=supplier.id,
        items_in=payload.items,
        supply_type=supply_type,
        header_itc_eligible=payload.is_itc_eligible,
        apply_round_off=payload.apply_round_off,
    )

    vendor_inv = (
        payload.supplier_invoice_number.strip()
        if payload.supplier_invoice_number and payload.supplier_invoice_number.strip()
        else None
    )
    if vendor_inv is not None:
        dup_inv = db.scalar(
            select(SupplierBill).where(
                SupplierBill.supplier_id == supplier.id,
                SupplierBill.status != "REVERSED",
                SupplierBill.supplier_invoice_number.is_not(None),
                func.upper(func.btrim(SupplierBill.supplier_invoice_number)) == vendor_inv.upper(),
            )
        )
        if dup_inv is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Supplier invoice number '{vendor_inv}' already exists on bill {dup_inv.bill_number}.",
            )

    bill_no = next_governed_document_number(
        db,
        document_type="SUPPLIER_BILL",
        entry_date=bill_date,
        default_prefix="SBILL",
        table_model=SupplierBill,
        column_attr=SupplierBill.bill_number,
        padding=4,
        enforce_open_period=bool(payload.post_immediately),
    )

    bill = SupplierBill(
        bill_number=bill_no,
        supplier_invoice_number=vendor_inv,
        supplier_id=supplier.id,
        grn_id=payload.grn_id,
        bill_date=bill_date,
        due_date=due_date,
        supply_type=supply_type,
        status="DRAFT",
        payment_status="UNPAID",
        is_itc_eligible=payload.is_itc_eligible,
        subtotal_taxable=totals["subtotal_taxable"],
        grni_cleared_amount=totals["grni_cleared_amount"],
        price_variance_amount=totals["price_variance_amount"],
        cgst_total=totals["cgst_total"],
        sgst_total=totals["sgst_total"],
        igst_total=totals["igst_total"],
        tax_total=totals["tax_total"],
        round_off_amount=totals["round_off_amount"],
        grand_total=totals["grand_total"],
        outstanding_amount=_ZERO_Q2,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        idempotency_key=eff_idem,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(bill)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A supplier bill with this supplier invoice number or idempotency key already exists.",
        ) from exc

    for rl in staged:
        db.add(
            SupplierBillItem(
                bill_id=bill.id,
                line_number=int(rl["line_number"]),  # type: ignore[arg-type]
                grn_item_id=rl["grn_item_id"],  # type: ignore[arg-type]
                product_id=rl["product_id"],  # type: ignore[arg-type]
                description=str(rl["description"]),
                hsn_sac_code=rl["hsn_sac_code"],  # type: ignore[arg-type]
                entered_uom=str(rl["entered_uom"]),
                quantity=rl["quantity"],  # type: ignore[arg-type]
                unit_price=rl["unit_price"],  # type: ignore[arg-type]
                gst_rate=rl["gst_rate"],  # type: ignore[arg-type]
                is_itc_eligible=bool(rl["is_itc_eligible"]),
                taxable_amount=rl["taxable_amount"],  # type: ignore[arg-type]
                grni_cleared_value=rl["grni_cleared_value"],  # type: ignore[arg-type]
                cgst_amount=rl["cgst_amount"],  # type: ignore[arg-type]
                sgst_amount=rl["sgst_amount"],  # type: ignore[arg-type]
                igst_amount=rl["igst_amount"],  # type: ignore[arg-type]
                tax_amount=rl["tax_amount"],  # type: ignore[arg-type]
                line_total=rl["line_total"],  # type: ignore[arg-type]
            )
        )
    db.flush()
    db.refresh(bill)

    if payload.post_immediately:
        _apply_bill_posting(db, bill=bill, current_user=current_user)
    else:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="SUPPLIER_BILL_DRAFT_CREATED",
                entity_type="supplier_bills",
                entity_id=bill.id,
                after_data={"bill_number": bill.bill_number, "grand_total": str(bill.grand_total)},
            )
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"bill_id": str(bill.id), "bill_number": bill.bill_number},
        )
    db.commit()
    db.refresh(bill)
    return serialize_supplier_bill(bill)


def create_supplier_bill_from_grn(
    db: Session,
    *,
    grn_id: uuid.UUID,
    payload: SupplierBillFromGrnCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SupplierBillResponse:
    """Create and optionally post a Supplier Bill directly from a posted GRN (clearing GRNI cleanly)."""
    grn = db.scalar(select(GoodsReceiptNote).where(GoodsReceiptNote.id == grn_id))
    if grn is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GRN not found.")
    if grn.status != "POSTED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only POSTED GRNs can be converted to supplier bills.")

    items_in: list[SupplierBillItemInput] = []
    for g_it in grn.items:
        net_val = _remaining_unbilled_grni_for_item(db, g_it)
        if net_val <= _ZERO_Q2 and Decimal(g_it.line_value) > _ZERO_Q2:
            continue
        po_it = g_it.po_item
        gst_rate = _q2(po_it.gst_rate) if po_it else _ZERO_Q2
        unit_excl = _q4(net_val / Decimal(g_it.received_qty)) if g_it.received_qty > _ZERO_Q3 else _ZERO_Q4
        items_in.append(
            SupplierBillItemInput(
                grn_item_id=g_it.id,
                product_id=g_it.product_id,
                description=g_it.product.name if g_it.product else "GRN Item",
                hsn_sac_code=g_it.product.hsn_sac_code if g_it.product else None,
                entered_uom=g_it.entered_uom,
                quantity=_q3(g_it.received_qty),
                unit_price=unit_excl,
                gst_rate=gst_rate,
                is_itc_eligible=payload.is_itc_eligible,
            )
        )
    if not items_in:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"GRN {grn.grn_number} has no remaining unbilled net value.",
        )

    bill_payload = SupplierBillCreate(
        supplier_id=grn.supplier_id,
        grn_id=grn.id,
        supplier_invoice_number=payload.supplier_invoice_number or grn.supplier_invoice_no,
        bill_date=payload.bill_date or grn.receipt_date,
        due_date=payload.due_date,
        is_itc_eligible=payload.is_itc_eligible,
        apply_round_off=payload.apply_round_off,
        post_immediately=payload.post_immediately,
        notes=payload.notes or f"Vendor bill for {grn.grn_number}",
        idempotency_key=payload.idempotency_key,
        items=items_in,
    )
    return create_supplier_bill(
        db,
        payload=bill_payload,
        current_user=current_user,
        header_idempotency_key=header_idempotency_key,
    )


def post_draft_supplier_bill(
    db: Session,
    *,
    bill_id: uuid.UUID,
    current_user: User,
) -> SupplierBillResponse:
    bill = db.scalar(select(SupplierBill).where(SupplierBill.id == bill_id).with_for_update(of=SupplierBill))
    if bill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier bill not found.")
    if bill.status != "DRAFT":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only DRAFT supplier bills can be posted.")
    _apply_bill_posting(db, bill=bill, current_user=current_user)
    db.commit()
    db.refresh(bill)
    return serialize_supplier_bill(bill)


def delete_draft_supplier_bill(
    db: Session,
    *,
    bill_id: uuid.UUID,
    current_user: User,
) -> None:
    bill = db.scalar(select(SupplierBill).where(SupplierBill.id == bill_id).with_for_update(of=SupplierBill))
    if bill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier bill not found.")
    if bill.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only DRAFT supplier bills can be deleted; reverse posted bills instead.",
        )
    before = {"bill_number": bill.bill_number, "supplier_id": str(bill.supplier_id)}
    for item in list(bill.items):
        db.delete(item)
    db.flush()
    db.delete(bill)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_BILL_DRAFT_DELETED",
            entity_type="supplier_bills",
            entity_id=bill_id,
            before_data=before,
        )
    )
    db.commit()


def reverse_supplier_bill(
    db: Session,
    *,
    bill_id: uuid.UUID,
    payload: SupplierBillReverseRequest,
    current_user: User,
) -> SupplierBillResponse:
    bill = db.scalar(select(SupplierBill).where(SupplierBill.id == bill_id).with_for_update(of=SupplierBill))
    if bill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier bill not found.")
    if bill.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only POSTED supplier bills can be reversed (status='{bill.status}').",
        )
    if bill.amount_paid > _ZERO_Q2 or bill.debit_note_applied > _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reverse a supplier bill with active payments or debit note adjustments.",
        )

    rev_date = payload.reversal_date or date.today()
    validate_open_posting_date(db, rev_date)
    now = datetime.now(timezone.utc)

    rev_bill = SupplierBill(
        bill_number=f"{bill.bill_number}-REV",
        supplier_invoice_number=None,
        supplier_id=bill.supplier_id,
        grn_id=bill.grn_id,
        bill_date=rev_date,
        due_date=rev_date,
        supply_type=bill.supply_type,
        status="REVERSED",
        payment_status="REVERSED",
        is_itc_eligible=bill.is_itc_eligible,
        subtotal_taxable=bill.subtotal_taxable,
        grni_cleared_amount=bill.grni_cleared_amount,
        price_variance_amount=bill.price_variance_amount,
        cgst_total=bill.cgst_total,
        sgst_total=bill.sgst_total,
        igst_total=bill.igst_total,
        tax_total=bill.tax_total,
        round_off_amount=bill.round_off_amount,
        grand_total=bill.grand_total,
        amount_paid=_ZERO_Q2,
        debit_note_applied=_ZERO_Q2,
        outstanding_amount=_ZERO_Q2,
        reversal_of_bill_id=bill.id,
        reversal_reason=payload.reason.strip(),
        notes=f"Reversal of {bill.bill_number}: {payload.reason.strip()}",
        posted_at=now,
        posted_by_user_id=current_user.id,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(rev_bill)
    db.flush()

    for orig_item in bill.items:
        orig_item.is_reversed = True
        db.add(
            SupplierBillItem(
                bill_id=rev_bill.id,
                line_number=orig_item.line_number,
                grn_item_id=None,
                product_id=orig_item.product_id,
                description=orig_item.description,
                hsn_sac_code=orig_item.hsn_sac_code,
                entered_uom=orig_item.entered_uom,
                quantity=orig_item.quantity,
                unit_price=orig_item.unit_price,
                gst_rate=orig_item.gst_rate,
                is_itc_eligible=orig_item.is_itc_eligible,
                taxable_amount=orig_item.taxable_amount,
                grni_cleared_value=orig_item.grni_cleared_value,
                cgst_amount=orig_item.cgst_amount,
                sgst_amount=orig_item.sgst_amount,
                igst_amount=orig_item.igst_amount,
                tax_amount=orig_item.tax_amount,
                line_total=orig_item.line_total,
                is_reversed=True,
            )
        )

    bill.status = "REVERSED"
    bill.payment_status = "REVERSED"
    bill.outstanding_amount = _ZERO_Q2
    bill.reversed_by_bill_id = rev_bill.id
    bill.reversal_reason = payload.reason.strip()
    bill.updated_by_user_id = current_user.id

    if bill.journal_entry_id is not None:
        reverse_journal_internal(
            db,
            entry_id=bill.journal_entry_id,
            reversal_date=rev_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_BILL_REVERSED",
            entity_type="supplier_bills",
            entity_id=bill.id,
            after_data={
                "bill_number": bill.bill_number,
                "reversal_bill_number": rev_bill.bill_number,
                "reason": payload.reason.strip(),
            },
        )
    )
    db.commit()
    db.refresh(bill)
    return serialize_supplier_bill(bill)


# ---------------------------------------------------------------------------
# Supplier Payments & Advances Service
# ---------------------------------------------------------------------------


def list_supplier_payments(
    db: Session,
    *,
    supplier_id: uuid.UUID | None = None,
    has_unallocated_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> SupplierPaymentListResponse:
    stmt = select(SupplierPayment)
    if supplier_id is not None:
        stmt = stmt.where(SupplierPayment.supplier_id == supplier_id)
    if has_unallocated_only:
        stmt = stmt.where(SupplierPayment.status == "POSTED", SupplierPayment.unallocated_amount > 0)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(SupplierPayment.payment_date.desc(), SupplierPayment.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return SupplierPaymentListResponse(
        items=[serialize_supplier_payment(p) for p in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_supplier_payment(db: Session, payment_id: uuid.UUID) -> SupplierPaymentResponse:
    pay = db.scalar(select(SupplierPayment).where(SupplierPayment.id == payment_id))
    if pay is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier payment not found.")
    return serialize_supplier_payment(pay)


def create_supplier_payment(
    db: Session,
    *,
    payload: SupplierPaymentCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SupplierPaymentResponse:
    eff_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    if eff_idem:
        existing = db.scalar(select(SupplierPayment).where(SupplierPayment.idempotency_key == eff_idem))
        if existing is not None:
            return serialize_supplier_payment(existing)

    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=eff_idem,
        operation_type="CREATE_SUPPLIER_PAYMENT",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("payment_id"):
        return get_supplier_payment(db, uuid.UUID(cached_ref["payment_id"]))

    supplier = PurchasingRepository.get_supplier(db, payload.supplier_id)
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")

    mode = payload.payment_mode.strip().upper()
    if mode not in {"CASH", "UPI", "BANK", "CHEQUE", "OTHER"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid payment mode.")

    pay_date = payload.payment_date or date.today()
    validate_open_posting_date(db, pay_date)
    validate_transaction_posting_config(
        db,
        operation="supplier payment",
        payment_mode=mode,
        bank_account_id=payload.bank_account_id,
        required_account_codes=("2100", "1150"),
    )

    total_amt = _q2(payload.total_amount)
    alloc_sum = _q2(sum((_q2(a.amount) for a in payload.allocations), _ZERO_Q2))
    if alloc_sum > total_amt:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Allocated bill amounts cannot exceed total payment amount.",
        )

    bank_acc = None
    if mode != "CASH" and payload.bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, payload.bank_account_id)
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected bank account not found.")

    locked_bills: list[tuple[SupplierBill, Decimal]] = []
    seen_bills: set[uuid.UUID] = set()
    for alloc in payload.allocations:
        if alloc.bill_id in seen_bills:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Duplicate bill in allocations.")
        seen_bills.add(alloc.bill_id)
        bill = db.scalar(select(SupplierBill).where(SupplierBill.id == alloc.bill_id).with_for_update(of=SupplierBill))
        if bill is None or bill.supplier_id != supplier.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier bill not found for this supplier.")
        if bill.status != "POSTED":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Bill {bill.bill_number} is not POSTED.")
        amt = _q2(alloc.amount)
        if amt > _q2(bill.outstanding_amount):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Allocation ₹{amt} exceeds open balance ₹{bill.outstanding_amount} on {bill.bill_number}.",
            )
        locked_bills.append((bill, amt))

    unalloc_amt = _q2(total_amt - alloc_sum)
    pay_no = next_governed_document_number(
        db,
        document_type="SUPPLIER_PAYMENT",
        entry_date=pay_date,
        default_prefix="SPAY",
        table_model=SupplierPayment,
        column_attr=SupplierPayment.payment_number,
        padding=4,
    )
    payment = SupplierPayment(
        payment_number=pay_no,
        supplier_id=supplier.id,
        payment_date=pay_date,
        payment_mode=mode,
        reference_number=payload.reference_number.strip() if payload.reference_number and payload.reference_number.strip() else None,
        status="POSTED",
        bank_account_id=bank_acc.id if bank_acc else None,
        total_amount=total_amt,
        allocated_amount=alloc_sum,
        unallocated_amount=unalloc_amt,
        idempotency_key=eff_idem,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        paid_by_user_id=current_user.id,
    )
    db.add(payment)
    db.flush()

    for bill, amt in locked_bills:
        db.add(
            SupplierPaymentAllocation(
                payment_id=payment.id,
                bill_id=bill.id,
                allocated_amount=amt,
                is_active=True,
                allocated_by_user_id=current_user.id,
            )
        )
        bill.amount_paid = _q2(bill.amount_paid + amt)
        bill.outstanding_amount = _q2(max(_ZERO_Q2, bill.grand_total - bill.amount_paid - bill.debit_note_applied))
        bill.payment_status = "PAID" if bill.outstanding_amount == _ZERO_Q2 else "PARTIAL"

    je = post_supplier_payment_journal(
        db,
        payment_id=payment.id,
        payment_number=payment.payment_number,
        payment_date=pay_date,
        payment_mode=mode,
        total_amount=total_amt,
        allocated_amount=alloc_sum,
        unallocated_amount=unalloc_amt,
        supplier_name=supplier.name,
        bank_gl_account_id=bank_acc.gl_account_id if bank_acc else None,
        user_id=current_user.id,
    )
    if je is not None:
        payment.journal_entry_id = je.id

    if bank_acc is not None:
        counter_code = "2100" if alloc_sum > _ZERO_Q2 else "1150"
        counter_acc = AccountingRepository.get_account_by_code(db, counter_code)
        bank_acc.current_balance = _q2(bank_acc.current_balance - total_amt)
        if counter_acc is not None:
            db.add(
                BankTransaction(
                    bank_account_id=bank_acc.id,
                    transaction_date=pay_date,
                    transaction_type="WITHDRAWAL",
                    amount=total_amt,
                    counter_account_id=counter_acc.id,
                    reference_number=payment.reference_number or payment.payment_number,
                    description=f"Supplier payment {payment.payment_number} ({supplier.name})",
                    journal_entry_id=payment.journal_entry_id,
                    created_by_user_id=current_user.id,
                )
            )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_PAYMENT_POSTED",
            entity_type="supplier_payments",
            entity_id=payment.id,
            after_data={
                "payment_number": payment.payment_number,
                "supplier_id": str(supplier.id),
                "total_amount": str(total_amt),
                "allocated_amount": str(alloc_sum),
                "unallocated_amount": str(unalloc_amt),
            },
        )
    )
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"payment_id": str(payment.id), "payment_number": payment.payment_number},
        )
    db.commit()
    db.refresh(payment)
    return serialize_supplier_payment(payment)


def allocate_supplier_payment(
    db: Session,
    *,
    payment_id: uuid.UUID,
    payload: SupplierPaymentAllocateRequest,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SupplierPaymentResponse:
    """Allocate unallocated supplier advance balance onto open posted supplier bills."""
    eff_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=eff_idem,
        operation_type="ALLOCATE_SUPPLIER_ADVANCE",
        payload={"payment_id": str(payment_id), **payload.model_dump(mode="json")},
    )
    if cached_ref and cached_ref.get("payment_id"):
        return get_supplier_payment(db, uuid.UUID(cached_ref["payment_id"]))

    payment = db.scalar(
        select(SupplierPayment).where(SupplierPayment.id == payment_id).with_for_update(of=SupplierPayment)
    )
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier payment not found.")
    if payment.status != "POSTED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Reversed payments cannot be allocated.")

    alloc_total = _q2(sum((_q2(a.amount) for a in payload.allocations), _ZERO_Q2))
    if alloc_total > _q2(payment.unallocated_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot allocate ₹{alloc_total}; only ₹{payment.unallocated_amount} supplier advance remains.",
        )

    entry_date = payload.allocation_date or date.today()
    validate_open_posting_date(db, entry_date)
    supplier_name = payment.supplier.name if payment.supplier else ""

    for alloc_in in payload.allocations:
        bill = db.scalar(
            select(SupplierBill).where(SupplierBill.id == alloc_in.bill_id).with_for_update(of=SupplierBill)
        )
        if bill is None or bill.supplier_id != payment.supplier_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bill not found for this supplier.")
        if bill.status != "POSTED":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Bill {bill.bill_number} is not POSTED.")
        amt = _q2(alloc_in.amount)
        if amt > _q2(bill.outstanding_amount):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Amount ₹{amt} exceeds open balance ₹{bill.outstanding_amount} on {bill.bill_number}.",
            )

        existing_alloc = db.scalar(
            select(SupplierPaymentAllocation).where(
                SupplierPaymentAllocation.payment_id == payment.id,
                SupplierPaymentAllocation.bill_id == bill.id,
            )
        )
        if existing_alloc is not None and existing_alloc.is_active:
            existing_alloc.allocated_amount = _q2(existing_alloc.allocated_amount + amt)
            alloc_row = existing_alloc
        elif existing_alloc is not None:
            existing_alloc.allocated_amount = amt
            existing_alloc.is_active = True
            alloc_row = existing_alloc
        else:
            alloc_row = SupplierPaymentAllocation(
                payment_id=payment.id,
                bill_id=bill.id,
                allocated_amount=amt,
                is_active=True,
                allocated_by_user_id=current_user.id,
            )
            db.add(alloc_row)
            db.flush()

        bill.amount_paid = _q2(bill.amount_paid + amt)
        bill.outstanding_amount = _q2(max(_ZERO_Q2, bill.grand_total - bill.amount_paid - bill.debit_note_applied))
        bill.payment_status = "PAID" if bill.outstanding_amount == _ZERO_Q2 else "PARTIAL"

        je = post_supplier_advance_allocation_journal(
            db,
            allocation_id=alloc_row.id,
            payment_number=payment.payment_number,
            bill_number=bill.bill_number,
            entry_date=entry_date,
            allocated_amount=amt,
            supplier_name=supplier_name,
            user_id=current_user.id,
        )
        if je is not None and alloc_row.journal_entry_id is None:
            alloc_row.journal_entry_id = je.id

    payment.allocated_amount = _q2(payment.allocated_amount + alloc_total)
    payment.unallocated_amount = _q2(payment.total_amount - payment.allocated_amount)

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_ADVANCE_ALLOCATED",
            entity_type="supplier_payments",
            entity_id=payment.id,
            after_data={
                "payment_number": payment.payment_number,
                "allocated_added": str(alloc_total),
                "remaining_advance": str(payment.unallocated_amount),
            },
        )
    )
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"payment_id": str(payment.id), "payment_number": payment.payment_number},
        )
    db.commit()
    db.refresh(payment)
    return serialize_supplier_payment(payment)


def reverse_supplier_payment(
    db: Session,
    *,
    payment_id: uuid.UUID,
    payload: SupplierPaymentReverseRequest,
    current_user: User,
) -> SupplierPaymentResponse:
    pay = db.scalar(
        select(SupplierPayment).where(SupplierPayment.id == payment_id).with_for_update(of=SupplierPayment)
    )
    if pay is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier payment not found.")
    if pay.status != "POSTED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only POSTED supplier payments can be reversed.")

    rev_date = payload.reversal_date or date.today()
    validate_open_posting_date(db, rev_date)

    for alloc in pay.allocations:
        if not alloc.is_active:
            continue
        bill = db.scalar(select(SupplierBill).where(SupplierBill.id == alloc.bill_id).with_for_update(of=SupplierBill))
        if bill is not None and bill.status == "POSTED":
            bill.amount_paid = _q2(max(_ZERO_Q2, bill.amount_paid - alloc.allocated_amount))
            bill.outstanding_amount = _q2(max(_ZERO_Q2, bill.grand_total - bill.amount_paid - bill.debit_note_applied))
            bill.payment_status = "PARTIAL" if (bill.amount_paid + bill.debit_note_applied) > _ZERO_Q2 else "UNPAID"
        alloc.is_active = False
        if alloc.journal_entry_id is not None:
            reverse_journal_internal(
                db,
                entry_id=alloc.journal_entry_id,
                reversal_date=rev_date,
                reason=f"Reverse payment {pay.payment_number}: {payload.reason.strip()}",
                user_id=current_user.id,
            )

    if pay.journal_entry_id is not None:
        rev_je = reverse_journal_internal(
            db,
            entry_id=pay.journal_entry_id,
            reversal_date=rev_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )
        pay.reversal_journal_entry_id = rev_je.id

    if pay.bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, pay.bank_account_id)
        if bank_acc is not None:
            bank_acc.current_balance = _q2(bank_acc.current_balance + pay.total_amount)
            counter_acc = AccountingRepository.get_account_by_code(db, "2100")
            if counter_acc is not None:
                db.add(
                    BankTransaction(
                        bank_account_id=bank_acc.id,
                        transaction_date=rev_date,
                        transaction_type="DEPOSIT",
                        amount=_q2(pay.total_amount),
                        counter_account_id=counter_acc.id,
                        reference_number=f"{pay.payment_number}-REV",
                        description=f"Reversal of supplier payment {pay.payment_number}",
                        journal_entry_id=pay.reversal_journal_entry_id,
                        created_by_user_id=current_user.id,
                    )
                )

    pay.status = "REVERSED"
    pay.reversal_reason = payload.reason.strip()
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_PAYMENT_REVERSED",
            entity_type="supplier_payments",
            entity_id=pay.id,
            after_data={"payment_number": pay.payment_number, "reason": payload.reason.strip()},
        )
    )
    db.commit()
    db.refresh(pay)
    return serialize_supplier_payment(pay)


# ---------------------------------------------------------------------------
# Purchase Returns & Debit Notes Service
# ---------------------------------------------------------------------------


def list_purchase_returns(
    db: Session,
    *,
    supplier_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PurchaseReturnListResponse:
    stmt = select(PurchaseReturn)
    if supplier_id is not None:
        stmt = stmt.where(PurchaseReturn.supplier_id == supplier_id)
    if status_filter and status_filter.strip().lower() != "all":
        stmt = stmt.where(PurchaseReturn.status == status_filter.strip().upper())

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(PurchaseReturn.return_date.desc(), PurchaseReturn.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return PurchaseReturnListResponse(
        items=[serialize_purchase_return(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_purchase_return(db: Session, return_id: uuid.UUID) -> PurchaseReturnResponse:
    ret = db.scalar(select(PurchaseReturn).where(PurchaseReturn.id == return_id))
    if ret is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase return not found.")
    return serialize_purchase_return(ret)


def create_purchase_return(
    db: Session,
    *,
    payload: PurchaseReturnCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> PurchaseReturnResponse:
    """Create and post/save a supplier purchase return & debit note, deducting physical stock at WAC."""
    eff_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    if eff_idem:
        existing = db.scalar(select(PurchaseReturn).where(PurchaseReturn.idempotency_key == eff_idem))
        if existing is not None:
            return serialize_purchase_return(existing)

    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=eff_idem,
        operation_type="CREATE_PURCHASE_RETURN",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("return_id"):
        return get_purchase_return(db, uuid.UUID(cached_ref["return_id"]))

    supplier = PurchasingRepository.get_supplier(db, payload.supplier_id)
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")

    bill: SupplierBill | None = None
    if payload.supplier_bill_id is not None:
        bill = db.scalar(
            select(SupplierBill)
            .where(SupplierBill.id == payload.supplier_bill_id)
            .with_for_update(of=SupplierBill)
        )
        if bill is None or bill.supplier_id != supplier.id or bill.status != "POSTED":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Referenced supplier bill must be POSTED and belong to this supplier.",
            )

    grn: GoodsReceiptNote | None = None
    if payload.grn_id is not None:
        grn = db.scalar(select(GoodsReceiptNote).where(GoodsReceiptNote.id == payload.grn_id))
        if grn is None or grn.supplier_id != supplier.id or grn.status != "POSTED":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Referenced GRN must be POSTED and belong to this supplier.",
            )

    ret_date = payload.return_date or date.today()
    shop = _get_shop_settings(db)
    supply_type = _determine_supplier_supply_type(shop, supplier, payload.supply_type)

    product_ids = sorted({item.product_id for item in payload.items})
    inv_balances = InventoryRepository.lock_balances_for_products(db, product_ids)
    products_by_id = {
        p.id: p for p in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    }

    staged_lines: list[dict[str, object]] = []
    subtotal_taxable = _ZERO_Q2
    cgst_total = _ZERO_Q2
    sgst_total = _ZERO_Q2
    igst_total = _ZERO_Q2

    for idx, line in enumerate(payload.items, start=1):
        product = products_by_id.get(line.product_id)
        if product is None or product.item_type != "goods":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Purchase returns require valid physical goods.",
            )

        grn_item: GoodsReceiptNoteItem | None = None
        if line.grn_item_id is not None:
            grn_item = db.scalar(select(GoodsReceiptNoteItem).where(GoodsReceiptNoteItem.id == line.grn_item_id))
            if grn_item is None or grn_item.product_id != product.id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referenced GRN item not found.")

        bill_item: SupplierBillItem | None = None
        if line.bill_item_id is not None:
            bill_item = db.scalar(select(SupplierBillItem).where(SupplierBillItem.id == line.bill_item_id))
            if bill_item is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Referenced bill item not found.")
            if grn_item is None and bill_item.grn_item_id is not None:
                grn_item = bill_item.grn_item

        entered_uom, factor = _resolve_uom_factor(db, product, line.entered_uom)
        ret_qty = _q3(line.return_qty)
        ret_base_qty = _q3(ret_qty * factor)

        if grn_item is not None:
            prior_ret_qty = db.scalar(
                select(func.coalesce(func.sum(PurchaseReturnItem.return_base_qty), _ZERO_Q3))
                .join(PurchaseReturn, PurchaseReturn.id == PurchaseReturnItem.purchase_return_id)
                .where(
                    PurchaseReturn.status == "POSTED",
                    PurchaseReturnItem.grn_item_id == grn_item.id,
                )
            )
            eligible = _q3(Decimal(grn_item.received_base_qty) - Decimal(prior_ret_qty or _ZERO_Q3))
            if ret_base_qty > eligible:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Cannot return {ret_base_qty} {product.base_uom}; only {eligible} {product.base_uom} eligible on GRN line.",
                )

        batch_id = line.batch_id or (grn_item.batch_id if grn_item else None)
        if product.track_batch and batch_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Batch selection is required to return batch-tracked product '{product.name}'.",
            )

        bal = inv_balances.get(product.id)
        available = _q3(bal.quantity_on_hand - bal.reserved_quantity) if bal else _ZERO_Q3
        if ret_base_qty > available:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Insufficient stock for '{product.name}' (available: {available}, requested return: {ret_base_qty}).",
            )

        unit_price = (
            _q4(line.unit_price)
            if line.unit_price is not None
            else (_q4(bill_item.unit_price) if bill_item else _q4(product.default_purchase_price))
        )
        gst_rate = (
            _q2(line.gst_rate)
            if line.gst_rate is not None
            else (_q2(bill_item.gst_rate) if bill_item else _q2(product.gst_rate))
        )
        taxable = _q2(ret_qty * unit_price)
        if supply_type == "INTRA_STATE":
            half = gst_rate / Decimal("2")
            cgst = _q2((taxable * half) / _HUNDRED)
            sgst = _q2((taxable * half) / _HUNDRED)
            igst = _ZERO_Q2
        else:
            cgst = _ZERO_Q2
            sgst = _ZERO_Q2
            igst = _q2((taxable * gst_rate) / _HUNDRED)
        tax_amt = _q2(cgst + sgst + igst)
        line_total = _q2(taxable + tax_amt)

        subtotal_taxable = _q2(subtotal_taxable + taxable)
        cgst_total = _q2(cgst_total + cgst)
        sgst_total = _q2(sgst_total + sgst)
        igst_total = _q2(igst_total + igst)

        staged_lines.append(
            {
                "line_number": idx,
                "product": product,
                "batch_id": batch_id,
                "bill_item_id": bill_item.id if bill_item else None,
                "grn_item_id": grn_item.id if grn_item else None,
                "entered_uom": entered_uom,
                "uom_factor": factor,
                "return_qty": ret_qty,
                "return_base_qty": ret_base_qty,
                "unit_price": unit_price,
                "gst_rate": gst_rate,
                "taxable_amount": taxable,
                "cgst_amount": cgst,
                "sgst_amount": sgst,
                "igst_amount": igst,
                "tax_amount": tax_amt,
                "line_total": line_total,
            }
        )

    tax_total = _q2(cgst_total + sgst_total + igst_total)
    raw_total = _q2(subtotal_taxable + tax_total)
    round_off, total_return_amount = _compute_round_off(raw_total, payload.apply_round_off)

    ret_no = next_governed_document_number(
        db,
        document_type="PURCHASE_RETURN",
        entry_date=ret_date,
        default_prefix="PRET",
        table_model=PurchaseReturn,
        column_attr=PurchaseReturn.return_number,
        padding=4,
        enforce_open_period=bool(payload.post_immediately),
    )
    ret = PurchaseReturn(
        return_number=ret_no,
        supplier_id=supplier.id,
        supplier_bill_id=bill.id if bill else None,
        grn_id=grn.id if grn else None,
        return_date=ret_date,
        supply_type=supply_type,
        status="DRAFT",
        reason=payload.reason.strip(),
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        subtotal_taxable=subtotal_taxable,
        cgst_total=cgst_total,
        sgst_total=sgst_total,
        igst_total=igst_total,
        tax_total=tax_total,
        round_off_amount=round_off,
        total_return_amount=total_return_amount,
        idempotency_key=eff_idem,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(ret)
    db.flush()

    created_items: list[PurchaseReturnItem] = []
    for rl in staged_lines:
        prod: Product = rl["product"]  # type: ignore[assignment]
        item_row = PurchaseReturnItem(
            purchase_return_id=ret.id,
            line_number=int(rl["line_number"]),  # type: ignore[arg-type]
            product_id=prod.id,
            batch_id=rl["batch_id"],  # type: ignore[arg-type]
            bill_item_id=rl["bill_item_id"],  # type: ignore[arg-type]
            grn_item_id=rl["grn_item_id"],  # type: ignore[arg-type]
            product_sku_snapshot=prod.sku,
            product_name_snapshot=prod.name,
            entered_uom=str(rl["entered_uom"]),
            uom_factor=rl["uom_factor"],  # type: ignore[arg-type]
            return_qty=rl["return_qty"],  # type: ignore[arg-type]
            return_base_qty=rl["return_base_qty"],  # type: ignore[arg-type]
            unit_price=rl["unit_price"],  # type: ignore[arg-type]
            gst_rate=rl["gst_rate"],  # type: ignore[arg-type]
            taxable_amount=rl["taxable_amount"],  # type: ignore[arg-type]
            cgst_amount=rl["cgst_amount"],  # type: ignore[arg-type]
            sgst_amount=rl["sgst_amount"],  # type: ignore[arg-type]
            igst_amount=rl["igst_amount"],  # type: ignore[arg-type]
            tax_amount=rl["tax_amount"],  # type: ignore[arg-type]
            line_total=rl["line_total"],  # type: ignore[arg-type]
        )
        db.add(item_row)
        created_items.append(item_row)
    db.flush()

    if payload.post_immediately:
        validate_open_posting_date(db, ret_date)
        now = datetime.now(timezone.utc)
        total_inv_reduced = _ZERO_Q2

        for item_row in created_items:
            bal = inv_balances[item_row.product_id]
            wac = _q4(bal.weighted_avg_cost)
            qty_out = _q3(item_row.return_base_qty)
            cost_val = _q2(qty_out * wac)
            if cost_val > bal.total_inventory_value:
                cost_val = _q2(bal.total_inventory_value)

            new_qty = _q3(bal.quantity_on_hand - qty_out)
            if new_qty < _ZERO_Q3:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Stock cannot become negative for '{item_row.product_name_snapshot}'.",
                )
            new_val = _ZERO_Q2 if new_qty == _ZERO_Q3 else _q2(max(_ZERO_Q2, bal.total_inventory_value - cost_val))
            bal.quantity_on_hand = new_qty
            bal.total_inventory_value = new_val
            bal.weighted_avg_cost = _q4(new_val / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4
            bal.version += 1
            bal.last_movement_at = now

            if item_row.batch_id is not None:
                b_bal = db.scalar(
                    select(BatchInventoryBalance)
                    .where(BatchInventoryBalance.batch_id == item_row.batch_id)
                    .with_for_update(of=BatchInventoryBalance)
                )
                if b_bal is None or _q3(b_bal.quantity_on_hand - b_bal.reserved_quantity) < qty_out:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Insufficient batch stock on '{item_row.product_name_snapshot}'.",
                    )
                b_new_qty = _q3(b_bal.quantity_on_hand - qty_out)
                b_cost_val = _q2(min(b_bal.total_inventory_value, qty_out * b_bal.weighted_avg_cost))
                b_new_val = _ZERO_Q2 if b_new_qty == _ZERO_Q3 else _q2(max(_ZERO_Q2, b_bal.total_inventory_value - b_cost_val))
                b_bal.quantity_on_hand = b_new_qty
                b_bal.total_inventory_value = b_new_val
                b_bal.weighted_avg_cost = _q4(b_new_val / b_new_qty) if b_new_qty > _ZERO_Q3 else _ZERO_Q4
                b_bal.version += 1

            item_row.wac_unit_cost = wac
            item_row.inventory_cost_value = cost_val
            total_inv_reduced = _q2(total_inv_reduced + cost_val)

            db.add(
                StockMovement(
                    product_id=item_row.product_id,
                    batch_id=item_row.batch_id,
                    movement_type="RETURN_OUT",
                    entered_qty=item_row.return_qty,
                    entered_uom=item_row.entered_uom,
                    uom_factor=item_row.uom_factor,
                    quantity_delta=-qty_out,
                    unit_cost=wac,
                    total_cost=cost_val,
                    balance_qty_after=bal.quantity_on_hand,
                    wac_after=bal.weighted_avg_cost,
                    balance_value_after=bal.total_inventory_value,
                    reference_type="PURCHASE_RETURN",
                    reference_id=ret.id,
                    reference_number=ret.return_number,
                    notes=f"Purchase return to {supplier.name}: {ret.reason}",
                    created_by_user_id=current_user.id,
                )
            )

        dn_no = next_governed_document_number(
            db,
            document_type="DEBIT_NOTE",
            entry_date=ret_date,
            default_prefix="DN",
            table_model=PurchaseReturn,
            column_attr=PurchaseReturn.debit_note_number,
            padding=4,
        )
        applied_bill = _ZERO_Q2
        grni_red = _ZERO_Q2
        adv_cred = _ZERO_Q2

        if bill is not None:
            applied_bill = _q2(min(total_return_amount, bill.outstanding_amount))
            adv_cred = _q2(total_return_amount - applied_bill)
            if applied_bill > _ZERO_Q2:
                bill.debit_note_applied = _q2(bill.debit_note_applied + applied_bill)
                bill.outstanding_amount = _q2(max(_ZERO_Q2, bill.grand_total - bill.amount_paid - bill.debit_note_applied))
                bill.payment_status = "PAID" if bill.outstanding_amount == _ZERO_Q2 else "PARTIAL"
        elif grn is not None:
            grni_red = _q2(subtotal_taxable + round_off)
            adv_cred = _q2(max(_ZERO_Q2, total_return_amount - grni_red))
        else:
            adv_cred = total_return_amount

        ret.debit_note_number = dn_no
        ret.status = "POSTED"
        ret.applied_to_bill_amount = applied_bill
        ret.grni_reduced_amount = grni_red
        ret.advance_credit_amount = adv_cred
        ret.inventory_reduced_value = total_inv_reduced
        ret.cogs_variance_amount = _q2(_q2(total_inv_reduced + ret.tax_total) - total_return_amount)
        ret.posted_at = now
        ret.posted_by_user_id = current_user.id

        je = post_purchase_return_journal(
            db,
            purchase_return_id=ret.id,
            return_number=ret.return_number,
            debit_note_number=dn_no,
            return_date=ret_date,
            applied_to_bill_amount=applied_bill,
            grni_reduced_amount=grni_red,
            advance_credit_amount=adv_cred,
            inventory_reduced_value=total_inv_reduced,
            cgst_total=ret.cgst_total,
            sgst_total=ret.sgst_total,
            igst_total=ret.igst_total,
            supplier_name=supplier.name,
            user_id=current_user.id,
        )
        if je is not None:
            ret.journal_entry_id = je.id

        db.add(
            AuditLog(
                user_id=current_user.id,
                action="PURCHASE_RETURN_POSTED",
                entity_type="purchase_returns",
                entity_id=ret.id,
                after_data={
                    "return_number": ret.return_number,
                    "debit_note_number": dn_no,
                    "total_return_amount": str(total_return_amount),
                },
            )
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"return_id": str(ret.id), "return_number": ret.return_number},
        )
    db.commit()
    db.refresh(ret)
    return serialize_purchase_return(ret)


def reverse_purchase_return(
    db: Session,
    *,
    return_id: uuid.UUID,
    payload: PurchaseReturnReverseRequest,
    current_user: User,
) -> PurchaseReturnResponse:
    """Controlled reversal of a posted purchase return: restores stock, bill balance, and reverses GL journal."""
    ret = db.scalar(select(PurchaseReturn).where(PurchaseReturn.id == return_id).with_for_update(of=PurchaseReturn))
    if ret is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase return not found.")
    if ret.status != "POSTED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only POSTED purchase returns can be reversed.")

    rev_date = payload.reversal_date or date.today()
    validate_open_posting_date(db, rev_date)
    now = datetime.now(timezone.utc)

    product_ids = sorted({it.product_id for it in ret.items})
    inv_balances = InventoryRepository.lock_balances_for_products(db, product_ids)
    for it in ret.items:
        bal = inv_balances[it.product_id]
        cost_val = _q2(it.inventory_cost_value)
        qty_in = _q3(it.return_base_qty)
        new_qty = _q3(bal.quantity_on_hand + qty_in)
        new_val = _q2(bal.total_inventory_value + cost_val)
        bal.quantity_on_hand = new_qty
        bal.total_inventory_value = new_val
        bal.weighted_avg_cost = _q4(new_val / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4
        bal.version += 1
        bal.last_movement_at = now

        if it.batch_id is not None:
            b_bal = db.scalar(
                select(BatchInventoryBalance)
                .where(BatchInventoryBalance.batch_id == it.batch_id)
                .with_for_update(of=BatchInventoryBalance)
            )
            if b_bal is not None:
                b_new_qty = _q3(b_bal.quantity_on_hand + qty_in)
                b_new_val = _q2(b_bal.total_inventory_value + cost_val)
                b_bal.quantity_on_hand = b_new_qty
                b_bal.total_inventory_value = b_new_val
                b_bal.weighted_avg_cost = _q4(b_new_val / b_new_qty) if b_new_qty > _ZERO_Q3 else _ZERO_Q4
                b_bal.version += 1

        db.add(
            StockMovement(
                product_id=it.product_id,
                batch_id=it.batch_id,
                movement_type="RETURN_IN",
                entered_qty=it.return_qty,
                entered_uom=it.entered_uom,
                uom_factor=it.uom_factor,
                quantity_delta=qty_in,
                unit_cost=it.wac_unit_cost,
                total_cost=cost_val,
                balance_qty_after=bal.quantity_on_hand,
                wac_after=bal.weighted_avg_cost,
                balance_value_after=bal.total_inventory_value,
                reference_type="PURCHASE_RETURN_REVERSAL",
                reference_id=ret.id,
                reference_number=ret.return_number,
                notes=f"Reversal of {ret.return_number}: {payload.reason.strip()}",
                created_by_user_id=current_user.id,
            )
        )

    if ret.supplier_bill_id is not None and ret.applied_to_bill_amount > _ZERO_Q2:
        bill = db.scalar(
            select(SupplierBill)
            .where(SupplierBill.id == ret.supplier_bill_id)
            .with_for_update(of=SupplierBill)
        )
        if bill is not None and bill.status == "POSTED":
            bill.debit_note_applied = _q2(max(_ZERO_Q2, bill.debit_note_applied - ret.applied_to_bill_amount))
            bill.outstanding_amount = _q2(max(_ZERO_Q2, bill.grand_total - bill.amount_paid - bill.debit_note_applied))
            bill.payment_status = "PARTIAL" if (bill.amount_paid + bill.debit_note_applied) > _ZERO_Q2 else "UNPAID"

    if ret.journal_entry_id is not None:
        rev_je = reverse_journal_internal(
            db,
            entry_id=ret.journal_entry_id,
            reversal_date=rev_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )
        ret.reversal_journal_entry_id = rev_je.id

    ret.status = "REVERSED"
    ret.reversal_reason = payload.reason.strip()
    ret.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PURCHASE_RETURN_REVERSED",
            entity_type="purchase_returns",
            entity_id=ret.id,
            after_data={"return_number": ret.return_number, "reason": payload.reason.strip()},
        )
    )
    db.commit()
    db.refresh(ret)
    return serialize_purchase_return(ret)
