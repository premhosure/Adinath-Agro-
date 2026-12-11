"""Purchasing services: Suppliers, Supplier Products, Purchase Orders, and GRNs with WAC."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import User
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
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    SupplierBill,
    SupplierPriceHistory,
    SupplierProduct,
)
from app.repositories.inventory import InventoryRepository
from app.repositories.purchasing import PurchasingRepository
from app.schemas.inventory import SupplierPriceHistoryItemResponse
from app.schemas.purchasing import (
    GrnCreate,
    GrnItemResponse,
    GrnListResponse,
    GrnResponse,
    PurchaseOrderCancelRequest,
    PurchaseOrderCreate,
    PurchaseOrderItemInput,
    PurchaseOrderItemResponse,
    PurchaseOrderListResponse,
    PurchaseOrderResponse,
    PurchaseOrderUpdate,
    SupplierCreate,
    SupplierListResponse,
    SupplierProductAssociateRequest,
    SupplierProductResponse,
    SupplierResponse,
    SupplierUpdate,
)
from app.services.accounting import post_grn_journal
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


def _resolve_product_uom(
    product: Product,
    requested_uom: str | None,
) -> tuple[str, Decimal]:
    """Resolve entered UOM and conversion factor against the product's UOM rules."""
    uom_clean = requested_uom.strip() if requested_uom and requested_uom.strip() else (
        product.default_purchase_uom or product.base_uom
    )
    if uom_clean.lower() == product.base_uom.strip().lower():
        return product.base_uom, Decimal("1.000000")

    for conv in product.uom_conversions:
        if conv.is_active and conv.uom_name.strip().lower() == uom_clean.lower():
            return conv.uom_name, conv.factor_to_base

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            f"Unit '{uom_clean}' is not configured on product '{product.name}' "
            f"(base unit: {product.base_uom})."
        ),
    )


def _serialize_supplier(sup: Supplier, product_count: int) -> SupplierResponse:
    return SupplierResponse(
        id=sup.id,
        supplier_code=sup.supplier_code,
        name=sup.name,
        contact_person=sup.contact_person,
        phone=sup.phone,
        email=sup.email,
        business_name=sup.business_name,
        address=sup.address,
        gstin=sup.gstin,
        state_code=sup.state_code,
        credit_limit=sup.credit_limit,
        payment_terms=sup.payment_terms,
        is_active=sup.is_active,
        product_count=int(product_count or 0),
        created_at=sup.created_at,
        updated_at=sup.updated_at,
    )


def _serialize_supplier_product(sp: SupplierProduct) -> SupplierProductResponse:
    return SupplierProductResponse(
        id=sp.id,
        supplier_id=sp.supplier_id,
        supplier_name=sp.supplier.name if sp.supplier else "",
        supplier_code=sp.supplier.supplier_code if sp.supplier else "",
        product_id=sp.product_id,
        product_sku=sp.product.sku if sp.product else "",
        product_name=sp.product.name if sp.product else "",
        base_uom=sp.product.base_uom if sp.product else "",
        supplier_sku=sp.supplier_sku,
        purchase_uom=sp.purchase_uom,
        agreed_price=sp.agreed_price,
        last_purchase_price=sp.last_purchase_price,
        is_preferred=sp.is_preferred,
        lead_time_days=sp.lead_time_days,
        is_active=sp.is_active,
        created_at=sp.created_at,
    )


def serialize_po(po: PurchaseOrder) -> PurchaseOrderResponse:
    return PurchaseOrderResponse(
        id=po.id,
        po_number=po.po_number,
        supplier_id=po.supplier_id,
        supplier_name=po.supplier.name if po.supplier else "",
        supplier_code=po.supplier.supplier_code if po.supplier else "",
        po_date=po.po_date,
        expected_delivery_date=po.expected_delivery_date,
        status=po.status,  # type: ignore[arg-type]
        payment_terms=po.payment_terms,
        notes=po.notes,
        subtotal=po.subtotal,
        discount_total=po.discount_total,
        tax_total=po.tax_total,
        grand_total=po.grand_total,
        approved_at=po.approved_at,
        cancelled_at=po.cancelled_at,
        cancel_reason=po.cancel_reason,
        created_at=po.created_at,
        items=[
            PurchaseOrderItemResponse(
                id=item.id,
                line_number=item.line_number,
                product_id=item.product_id,
                product_sku=item.product.sku if item.product else "",
                product_name=item.product.name if item.product else "",
                base_uom=item.product.base_uom if item.product else "",
                track_batch=bool(item.product.track_batch) if item.product else False,
                track_expiry=bool(item.product.track_expiry) if item.product else False,
                entered_uom=item.entered_uom,
                uom_factor=item.uom_factor,
                ordered_qty=item.ordered_qty,
                ordered_base_qty=item.ordered_base_qty,
                received_base_qty=item.received_base_qty,
                pending_base_qty=max(_ZERO_Q3, item.ordered_base_qty - item.received_base_qty),
                unit_price=item.unit_price,
                discount_amount=item.discount_amount,
                gst_rate=item.gst_rate,
                is_tax_inclusive=item.is_tax_inclusive,
                taxable_amount=item.taxable_amount,
                tax_amount=item.tax_amount,
                line_total=item.line_total,
                base_unit_cost=item.base_unit_cost,
            )
            for item in po.items
        ],
    )


def serialize_grn(
    grn: GoodsReceiptNote,
    *,
    billed_bill_id: uuid.UUID | None = None,
    billed_bill_number: str | None = None,
) -> GrnResponse:
    return GrnResponse(
        id=grn.id,
        grn_number=grn.grn_number,
        purchase_order_id=grn.purchase_order_id,
        po_number=grn.purchase_order.po_number if grn.purchase_order else "",
        supplier_id=grn.supplier_id,
        supplier_name=grn.supplier.name if grn.supplier else "",
        receipt_date=grn.receipt_date,
        supplier_invoice_no=grn.supplier_invoice_no,
        notes=grn.notes,
        status=grn.status,
        journal_entry_id=grn.journal_entry_id,
        journal_entry_number=grn.journal_entry.entry_number if grn.journal_entry else None,
        billed_bill_id=billed_bill_id,
        billed_bill_number=billed_bill_number,
        total_received_value=grn.total_received_value,
        posted_at=grn.posted_at,
        items=[
            GrnItemResponse(
                id=line.id,
                po_item_id=line.po_item_id,
                product_id=line.product_id,
                product_sku=line.product.sku if line.product else "",
                product_name=line.product.name if line.product else "",
                base_uom=line.product.base_uom if line.product else "",
                batch_id=line.batch_id,
                batch_number=line.batch_number,
                expiry_date=line.expiry_date,
                entered_uom=line.entered_uom,
                uom_factor=line.uom_factor,
                received_qty=line.received_qty,
                received_base_qty=line.received_base_qty,
                unit_cost_per_base=line.unit_cost_per_base,
                line_value=line.line_value,
            )
            for line in grn.items
        ],
    )


# ---------------------------------------------------------------------------
# Supplier Management
# ---------------------------------------------------------------------------


def list_suppliers(
    db: Session,
    *,
    search: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> SupplierListResponse:
    stmt = (
        select(Supplier, func.count(SupplierProduct.id).label("product_count"))
        .outerjoin(SupplierProduct, SupplierProduct.supplier_id == Supplier.id)
        .group_by(Supplier.id)
    )
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Supplier.name.ilike(term),
                Supplier.business_name.ilike(term),
                Supplier.supplier_code.ilike(term),
                Supplier.phone.ilike(term),
                Supplier.gstin.ilike(term),
            )
        )
    if is_active is not None:
        stmt = stmt.where(Supplier.is_active.is_(is_active))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.execute(
        stmt.order_by(Supplier.name.asc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return SupplierListResponse(
        items=[_serialize_supplier(sup, cnt) for sup, cnt in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_supplier(db: Session, supplier_id: uuid.UUID) -> SupplierResponse:
    row = db.execute(
        select(Supplier, func.count(SupplierProduct.id).label("product_count"))
        .outerjoin(SupplierProduct, SupplierProduct.supplier_id == Supplier.id)
        .where(Supplier.id == supplier_id)
        .group_by(Supplier.id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")
    sup, cnt = row
    return _serialize_supplier(sup, cnt)


def create_supplier(
    db: Session,
    *,
    payload: SupplierCreate,
    current_user: User,
) -> SupplierResponse:
    code = (
        payload.supplier_code.strip().upper()
        if payload.supplier_code and payload.supplier_code.strip()
        else PurchasingRepository.next_supplier_code(db)
    )
    sup = Supplier(
        supplier_code=code,
        name=payload.name,
        contact_person=payload.contact_person,
        phone=payload.phone,
        email=str(payload.email) if payload.email else None,
        business_name=payload.business_name,
        address=payload.address,
        gstin=payload.gstin,
        state_code=payload.state_code,
        credit_limit=payload.credit_limit,
        payment_terms=payload.payment_terms,
        is_active=payload.is_active,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(sup)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A supplier with this code or GSTIN already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_CREATED",
            entity_type="suppliers",
            entity_id=sup.id,
            after_data={"supplier_code": sup.supplier_code, "name": sup.name, "gstin": sup.gstin},
        )
    )
    db.commit()
    return get_supplier(db, sup.id)


def update_supplier(
    db: Session,
    *,
    supplier_id: uuid.UUID,
    payload: SupplierUpdate,
    current_user: User,
) -> SupplierResponse:
    sup = db.scalar(select(Supplier).where(Supplier.id == supplier_id).with_for_update(of=Supplier))
    if sup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")

    updates = payload.model_dump(exclude_unset=True)
    for field, val in updates.items():
        if field == "email" and val is not None:
            setattr(sup, field, str(val))
        else:
            setattr(sup, field, val)

    if sup.gstin and sup.state_code and sup.gstin[:2] != sup.state_code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="State code must match the first two digits of GSTIN.",
        )

    sup.updated_by_user_id = current_user.id
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A supplier with this GSTIN already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SUPPLIER_UPDATED",
            entity_type="suppliers",
            entity_id=sup.id,
            after_data={"name": sup.name, "gstin": sup.gstin, "is_active": sup.is_active},
        )
    )
    db.commit()
    return get_supplier(db, sup.id)


def list_supplier_products(
    db: Session,
    *,
    supplier_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
) -> list[SupplierProductResponse]:
    stmt = select(SupplierProduct).order_by(
        SupplierProduct.is_preferred.desc(), SupplierProduct.created_at.desc()
    )
    if supplier_id is not None:
        stmt = stmt.where(SupplierProduct.supplier_id == supplier_id)
    if product_id is not None:
        stmt = stmt.where(SupplierProduct.product_id == product_id)
    return [_serialize_supplier_product(sp) for sp in db.scalars(stmt).all()]


def associate_supplier_product(
    db: Session,
    *,
    supplier_id: uuid.UUID,
    payload: SupplierProductAssociateRequest,
    current_user: User,
) -> SupplierProductResponse:
    """Associate a supplier with a product, maintain preferred flag, and log price history."""
    sup = PurchasingRepository.get_supplier(db, supplier_id)
    if sup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")
    product = InventoryRepository.get_product(db, payload.product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")

    resolved_uom, _ = _resolve_product_uom(product, payload.purchase_uom or product.base_uom)

    if payload.is_preferred and payload.is_active:
        db.execute(
            update(SupplierProduct)
            .where(
                SupplierProduct.product_id == payload.product_id,
                SupplierProduct.supplier_id != supplier_id,
                SupplierProduct.is_preferred.is_(True),
            )
            .values(is_preferred=False)
        )

    existing = db.scalar(
        select(SupplierProduct)
        .where(
            SupplierProduct.supplier_id == supplier_id,
            SupplierProduct.product_id == payload.product_id,
        )
        .with_for_update(of=SupplierProduct)
    )
    if existing is None:
        sp = SupplierProduct(
            supplier_id=supplier_id,
            product_id=payload.product_id,
            supplier_sku=payload.supplier_sku.strip() if payload.supplier_sku else None,
            purchase_uom=resolved_uom,
            agreed_price=payload.agreed_price,
            is_preferred=payload.is_preferred,
            lead_time_days=payload.lead_time_days,
            is_active=payload.is_active,
        )
        db.add(sp)
        db.flush()
    else:
        sp = existing
        sp.supplier_sku = payload.supplier_sku.strip() if payload.supplier_sku else None
        sp.purchase_uom = resolved_uom
        sp.agreed_price = payload.agreed_price
        sp.is_preferred = payload.is_preferred
        sp.lead_time_days = payload.lead_time_days
        sp.is_active = payload.is_active
        db.flush()

    db.add(
        SupplierPriceHistory(
            supplier_id=supplier_id,
            product_id=payload.product_id,
            uom_name=resolved_uom,
            purchase_price=payload.agreed_price,
            source_type="ASSOCIATION",
            source_id=sp.id,
            recorded_by_user_id=current_user.id,
        )
    )
    db.commit()
    db.refresh(sp)
    return _serialize_supplier_product(sp)


def list_supplier_price_history_api(
    db: Session,
    *,
    supplier_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
) -> list[SupplierPriceHistoryItemResponse]:
    rows = PurchasingRepository.list_supplier_price_history(
        db, supplier_id=supplier_id, product_id=product_id
    )
    return [
        SupplierPriceHistoryItemResponse(
            id=r.id,
            supplier_id=r.supplier_id,
            supplier_name=r.supplier.name if r.supplier else "",
            uom_name=r.uom_name,
            purchase_price=r.purchase_price,
            source_type=r.source_type,
            source_id=r.source_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Purchase Orders
# ---------------------------------------------------------------------------


def _build_po_items(
    db: Session,
    *,
    po: PurchaseOrder,
    supplier_id: uuid.UUID,
    item_inputs: list[PurchaseOrderItemInput],
    user_id: uuid.UUID,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    product_ids = [item.product_id for item in item_inputs]
    products = {
        p.id: p for p in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    }

    subtotal = _ZERO_Q2
    discount_total = _ZERO_Q2
    tax_total = _ZERO_Q2
    grand_total = _ZERO_Q2

    for idx, line in enumerate(item_inputs, start=1):
        product = products.get(line.product_id)
        if product is None or not product.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more products in the purchase order do not exist or are inactive.",
            )
        if product.item_type != "goods":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Service item '{product.name}' cannot be received into inventory via PO.",
            )

        entered_uom, factor = _resolve_product_uom(product, line.entered_uom)
        ordered_base_qty = _q3(line.ordered_qty * factor)
        if ordered_base_qty <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Calculated base quantity must be positive.",
            )

        gross = line.ordered_qty * line.unit_price
        discount = _q2(line.discount_amount)
        if discount > gross:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Discount exceeds line gross amount for '{product.name}'.",
            )

        gst_rate = line.gst_rate if line.gst_rate is not None else product.gst_rate
        tax_inclusive = (
            line.is_tax_inclusive if line.is_tax_inclusive is not None else product.is_tax_inclusive
        )
        net_amount = gross - discount

        if tax_inclusive and gst_rate > Decimal("0"):
            divisor = Decimal("1") + (gst_rate / Decimal("100"))
            taxable = _q2(net_amount / divisor)
            line_total = _q2(net_amount)
            tax_amt = line_total - taxable
        else:
            taxable = _q2(net_amount)
            tax_amt = _q2(taxable * gst_rate / Decimal("100"))
            line_total = taxable + tax_amt

        base_unit_cost = _q4(taxable / ordered_base_qty)

        db.add(
            PurchaseOrderItem(
                purchase_order_id=po.id,
                line_number=idx,
                product_id=product.id,
                entered_uom=entered_uom,
                uom_factor=factor,
                ordered_qty=_q3(line.ordered_qty),
                ordered_base_qty=ordered_base_qty,
                received_base_qty=_ZERO_Q3,
                unit_price=_q4(line.unit_price),
                discount_amount=discount,
                gst_rate=gst_rate,
                is_tax_inclusive=tax_inclusive,
                taxable_amount=taxable,
                tax_amount=tax_amt,
                line_total=line_total,
                base_unit_cost=base_unit_cost,
            )
        )
        db.add(
            SupplierPriceHistory(
                supplier_id=supplier_id,
                product_id=product.id,
                uom_name=entered_uom,
                purchase_price=_q4(line.unit_price),
                source_type="PO",
                source_id=po.id,
                recorded_by_user_id=user_id,
            )
        )

        subtotal += taxable
        discount_total += discount
        tax_total += tax_amt
        grand_total += line_total

    return subtotal, discount_total, tax_total, grand_total


def list_purchase_orders(
    db: Session,
    *,
    search: str | None = None,
    status_filter: str | None = None,
    supplier_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PurchaseOrderListResponse:
    stmt = select(PurchaseOrder).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                PurchaseOrder.po_number.ilike(term),
                Supplier.name.ilike(term),
                Supplier.supplier_code.ilike(term),
            )
        )
    if status_filter:
        stmt = stmt.where(PurchaseOrder.status == status_filter.strip().upper())
    if supplier_id is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(PurchaseOrder.po_date.desc(), PurchaseOrder.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PurchaseOrderListResponse(
        items=[serialize_po(po) for po in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_purchase_order(db: Session, po_id: uuid.UUID) -> PurchaseOrderResponse:
    po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id))
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    return serialize_po(po)


def create_purchase_order(
    db: Session,
    *,
    payload: PurchaseOrderCreate,
    current_user: User,
) -> PurchaseOrderResponse:
    supplier = PurchasingRepository.get_supplier(db, payload.supplier_id)
    if supplier is None or not supplier.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected supplier was not found or is inactive.",
        )

    po_date = payload.po_date or date.today()
    if payload.expected_delivery_date and payload.expected_delivery_date < po_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Expected delivery date cannot be earlier than PO date.",
        )

    po = PurchaseOrder(
        po_number=PurchasingRepository.next_po_number(db),
        supplier_id=supplier.id,
        po_date=po_date,
        expected_delivery_date=payload.expected_delivery_date,
        status="DRAFT",
        payment_terms=payload.payment_terms.strip()
        if payload.payment_terms and payload.payment_terms.strip()
        else supplier.payment_terms,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(po)
    db.flush()

    subtotal, discount_total, tax_total, grand_total = _build_po_items(
        db,
        po=po,
        supplier_id=supplier.id,
        item_inputs=payload.items,
        user_id=current_user.id,
    )
    po.subtotal = subtotal
    po.discount_total = discount_total
    po.tax_total = tax_total
    po.grand_total = grand_total

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PO_CREATED",
            entity_type="purchase_orders",
            entity_id=po.id,
            after_data={"po_number": po.po_number, "grand_total": str(grand_total)},
        )
    )
    db.commit()
    db.refresh(po)
    return serialize_po(po)


def update_purchase_order(
    db: Session,
    *,
    po_id: uuid.UUID,
    payload: PurchaseOrderUpdate,
    current_user: User,
) -> PurchaseOrderResponse:
    po = PurchasingRepository.get_po_for_update(db, po_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only DRAFT purchase orders can be edited.",
        )

    updates = payload.model_dump(exclude_unset=True)
    if "expected_delivery_date" in updates:
        if updates["expected_delivery_date"] and updates["expected_delivery_date"] < po.po_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Expected delivery date cannot be earlier than PO date.",
            )
        po.expected_delivery_date = updates["expected_delivery_date"]
    if "payment_terms" in updates:
        pt = updates["payment_terms"]
        po.payment_terms = pt.strip() if isinstance(pt, str) and pt.strip() else None
    if "notes" in updates:
        n = updates["notes"]
        po.notes = n.strip() if isinstance(n, str) and n.strip() else None

    if payload.items is not None:
        for old_item in list(po.items):
            db.delete(old_item)
        db.flush()
        subtotal, discount_total, tax_total, grand_total = _build_po_items(
            db,
            po=po,
            supplier_id=po.supplier_id,
            item_inputs=payload.items,
            user_id=current_user.id,
        )
        po.subtotal = subtotal
        po.discount_total = discount_total
        po.tax_total = tax_total
        po.grand_total = grand_total

    po.updated_by_user_id = current_user.id
    db.commit()
    db.refresh(po)
    return serialize_po(po)


def approve_purchase_order(
    db: Session,
    *,
    po_id: uuid.UUID,
    current_user: User,
) -> PurchaseOrderResponse:
    po = PurchasingRepository.get_po_for_update(db, po_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve PO in status '{po.status}'. Only DRAFT POs can be approved.",
        )
    if not po.items:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot approve a purchase order without items.",
        )

    po.status = "APPROVED"
    po.approved_at = datetime.now(timezone.utc)
    po.approved_by_user_id = current_user.id
    po.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PO_APPROVED",
            entity_type="purchase_orders",
            entity_id=po.id,
            after_data={"po_number": po.po_number, "status": "APPROVED"},
        )
    )
    db.commit()
    db.refresh(po)
    return serialize_po(po)


def cancel_purchase_order(
    db: Session,
    *,
    po_id: uuid.UUID,
    payload: PurchaseOrderCancelRequest,
    current_user: User,
) -> PurchaseOrderResponse:
    po = PurchasingRepository.get_po_for_update(db, po_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status not in {"DRAFT", "APPROVED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order in status '{po.status}' cannot be cancelled.",
        )
    if any(item.received_base_qty > _ZERO_Q3 for item in po.items):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel a purchase order that already has received goods.",
        )

    po.status = "CANCELLED"
    po.cancelled_at = datetime.now(timezone.utc)
    po.cancelled_by_user_id = current_user.id
    po.cancel_reason = payload.reason.strip()
    po.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PO_CANCELLED",
            entity_type="purchase_orders",
            entity_id=po.id,
            after_data={"po_number": po.po_number, "reason": po.cancel_reason},
        )
    )
    db.commit()
    db.refresh(po)
    return serialize_po(po)


def delete_draft_purchase_order(
    db: Session,
    *,
    po_id: uuid.UUID,
    current_user: User,
) -> None:
    """Allow deleting unapproved DRAFT purchase orders while blocking APPROVED/received POs."""
    po = PurchasingRepository.get_po_for_update(db, po_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order in status '{po.status}' cannot be deleted. Cancel or keep approved records.",
        )
    if any(item.received_base_qty > _ZERO_Q3 for item in po.items) or (
        db.scalar(select(GoodsReceiptNote.id).where(GoodsReceiptNote.purchase_order_id == po.id).limit(1))
        is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Purchase order with goods receipts cannot be deleted.",
        )

    before = {
        "po_number": po.po_number,
        "supplier_id": str(po.supplier_id),
        "grand_total": str(po.grand_total),
    }
    price_hist = list(
        db.scalars(
            select(SupplierPriceHistory).where(
                SupplierPriceHistory.source_type == "PO",
                SupplierPriceHistory.source_id == po.id,
            )
        ).all()
    )
    for row in price_hist:
        db.delete(row)
    for item in list(po.items):
        db.delete(item)
    db.flush()
    db.delete(po)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PO_DRAFT_DELETED",
            entity_type="purchase_orders",
            entity_id=po_id,
            before_data=before,
        )
    )
    db.commit()


def close_purchase_order(
    db: Session,
    *,
    po_id: uuid.UUID,
    current_user: User,
) -> PurchaseOrderResponse:
    po = PurchasingRepository.get_po_for_update(db, po_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status != "PARTIALLY_RECEIVED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only PARTIALLY_RECEIVED purchase orders can be short-closed.",
        )
    po.status = "CLOSED"
    po.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PO_CLOSED",
            entity_type="purchase_orders",
            entity_id=po.id,
            after_data={"po_number": po.po_number, "status": "CLOSED"},
        )
    )
    db.commit()
    db.refresh(po)
    return serialize_po(po)


# ---------------------------------------------------------------------------
# Goods Receipt Notes (GRN), WAC Valuation, Batch Tracking, GRNI Journal
# ---------------------------------------------------------------------------


def list_grns(
    db: Session,
    *,
    purchase_order_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> GrnListResponse:
    stmt = select(GoodsReceiptNote)
    if purchase_order_id is not None:
        stmt = stmt.where(GoodsReceiptNote.purchase_order_id == purchase_order_id)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(GoodsReceiptNote.receipt_date.desc(), GoodsReceiptNote.posted_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    grn_ids = [grn.id for grn in rows]
    billed_map: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}
    if grn_ids:
        bills = db.execute(
            select(SupplierBill.grn_id, SupplierBill.id, SupplierBill.bill_number).where(
                SupplierBill.grn_id.in_(grn_ids),
                SupplierBill.status != "REVERSED",
            )
        ).all()
        for gid, bid, bnum in bills:
            if gid is not None and gid not in billed_map:
                billed_map[gid] = (bid, bnum)

    return GrnListResponse(
        items=[
            serialize_grn(
                grn,
                billed_bill_id=billed_map[grn.id][0] if grn.id in billed_map else None,
                billed_bill_number=billed_map[grn.id][1] if grn.id in billed_map else None,
            )
            for grn in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_grn(db: Session, grn_id: uuid.UUID) -> GrnResponse:
    grn = db.scalar(select(GoodsReceiptNote).where(GoodsReceiptNote.id == grn_id))
    if grn is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GRN not found.")
    bill_row = db.execute(
        select(SupplierBill.id, SupplierBill.bill_number).where(
            SupplierBill.grn_id == grn.id,
            SupplierBill.status != "REVERSED",
        ).limit(1)
    ).first()
    return serialize_grn(
        grn,
        billed_bill_id=bill_row[0] if bill_row else None,
        billed_bill_number=bill_row[1] if bill_row else None,
    )


def post_goods_receipt(
    db: Session,
    *,
    payload: GrnCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> GrnResponse:
    """Receive goods against an approved PO, update WAC + batch balances + GRNI journal."""
    effective_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None

    if effective_idem is not None:
        existing_grn = db.scalar(
            select(GoodsReceiptNote).where(GoodsReceiptNote.idempotency_key == effective_idem)
        )
        if existing_grn is not None:
            return serialize_grn(existing_grn)

    idem_record, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=effective_idem,
        operation_type="POST_GRN",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("grn_id"):
        return get_grn(db, uuid.UUID(cached_ref["grn_id"]))

    po = PurchasingRepository.get_po_for_update(db, payload.purchase_order_id)
    if po is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase order not found.")
    if po.status not in {"APPROVED", "PARTIALLY_RECEIVED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot receive goods against PO in status '{po.status}'. Approve PO first.",
        )

    po_items_by_id = {item.id: item for item in po.items}
    receipt_date = payload.receipt_date or date.today()
    validate_open_posting_date(db, receipt_date)
    now = datetime.now(timezone.utc)

    # First pass: validate lines, UOMs, batch/expiry rules, and remaining quantities.
    resolved_lines: list[dict[str, object]] = []
    pending_claims: dict[uuid.UUID, Decimal] = {}
    involved_product_ids: list[uuid.UUID] = []

    for line in payload.items:
        po_item = po_items_by_id.get(line.po_item_id)
        if po_item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more PO line items do not belong to this purchase order.",
            )
        product = po_item.product
        involved_product_ids.append(product.id)

        if line.entered_uom and line.entered_uom.strip():
            entered_uom, factor = _resolve_product_uom(product, line.entered_uom)
        else:
            entered_uom = po_item.entered_uom
            factor = po_item.uom_factor

        received_base_qty = _q3(line.received_qty * factor)
        if received_base_qty <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Received base quantity must be positive.",
            )

        pending_claims[po_item.id] = pending_claims.get(po_item.id, _ZERO_Q3) + received_base_qty
        remaining = po_item.ordered_base_qty - po_item.received_base_qty
        if pending_claims[po_item.id] > remaining:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Cannot receive {pending_claims[po_item.id]} {product.base_uom} of '{product.name}'; "
                    f"only {remaining} {product.base_uom} remaining on {po.po_number}."
                ),
            )

        batch_no = line.batch_number.strip() if line.batch_number and line.batch_number.strip() else None
        if product.track_batch and not batch_no:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Batch number is required for batch-tracked product '{product.name}'.",
            )
        if product.track_expiry:
            if line.expiry_date is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Expiry date is required for expiry-tracked product '{product.name}'.",
                )
            if line.expiry_date <= receipt_date:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Cannot receive expired batch for '{product.name}' (expiry={line.expiry_date}).",
                )

        unit_cost_per_base = po_item.base_unit_cost
        line_value = _q2(received_base_qty * unit_cost_per_base)

        resolved_lines.append(
            {
                "po_item": po_item,
                "product": product,
                "entered_uom": entered_uom,
                "uom_factor": factor,
                "received_qty": _q3(line.received_qty),
                "received_base_qty": received_base_qty,
                "batch_number": batch_no,
                "manufacture_date": line.manufacture_date,
                "expiry_date": line.expiry_date,
                "unit_cost_per_base": unit_cost_per_base,
                "line_value": line_value,
            }
        )

    # Lock inventory balances in deterministic ascending product_id order.
    locked_balances = InventoryRepository.lock_balances_for_products(db, involved_product_ids)

    grn_number = PurchasingRepository.next_grn_number(db)
    total_received_value = _q2(sum((rl["line_value"] for rl in resolved_lines), _ZERO_Q2))  # type: ignore[arg-type]

    grn = GoodsReceiptNote(
        grn_number=grn_number,
        purchase_order_id=po.id,
        supplier_id=po.supplier_id,
        receipt_date=receipt_date,
        supplier_invoice_no=(
            payload.supplier_invoice_no.strip()
            if payload.supplier_invoice_no and payload.supplier_invoice_no.strip()
            else None
        ),
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        status="POSTED",
        idempotency_key=effective_idem,
        total_received_value=total_received_value,
        posted_at=now,
        posted_by_user_id=current_user.id,
    )
    db.add(grn)
    db.flush()

    for rl in resolved_lines:
        po_item: PurchaseOrderItem = rl["po_item"]  # type: ignore[assignment]
        product: Product = rl["product"]  # type: ignore[assignment]
        received_qty: Decimal = rl["received_qty"]  # type: ignore[assignment]
        received_base_qty: Decimal = rl["received_base_qty"]  # type: ignore[assignment]
        unit_cost_per_base: Decimal = rl["unit_cost_per_base"]  # type: ignore[assignment]
        line_value: Decimal = rl["line_value"]  # type: ignore[assignment]
        batch_no: str | None = rl["batch_number"]  # type: ignore[assignment]

        bal = locked_balances.get(product.id)
        if bal is None:
            bal = InventoryBalance(
                product_id=product.id,
                quantity_on_hand=_ZERO_Q3,
                reserved_quantity=_ZERO_Q3,
                weighted_avg_cost=_ZERO_Q4,
                total_inventory_value=_ZERO_Q2,
                version=1,
            )
            db.add(bal)
            db.flush()
            locked_balances[product.id] = bal

        new_qty = _q3(bal.quantity_on_hand + received_base_qty)
        new_value = _q2(bal.total_inventory_value + line_value)
        new_wac = _q4(new_value / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4

        bal.quantity_on_hand = new_qty
        bal.total_inventory_value = new_value
        bal.weighted_avg_cost = new_wac
        bal.version += 1
        bal.last_movement_at = now

        batch_obj: ProductBatch | None = None
        if batch_no is not None:
            batch_obj = db.scalar(
                select(ProductBatch)
                .where(
                    ProductBatch.product_id == product.id,
                    func.lower(func.btrim(ProductBatch.batch_number)) == batch_no.lower(),
                )
                .with_for_update(of=ProductBatch)
            )
            if batch_obj is None:
                batch_obj = ProductBatch(
                    product_id=product.id,
                    batch_number=batch_no,
                    manufacture_date=rl["manufacture_date"],  # type: ignore[arg-type]
                    expiry_date=rl["expiry_date"],  # type: ignore[arg-type]
                    is_active=True,
                )
                db.add(batch_obj)
                db.flush()
            elif rl["expiry_date"] is not None:
                batch_obj.expiry_date = rl["expiry_date"]  # type: ignore[assignment]

            batch_bal = db.scalar(
                select(BatchInventoryBalance)
                .where(BatchInventoryBalance.batch_id == batch_obj.id)
                .with_for_update(of=BatchInventoryBalance)
            )
            if batch_bal is None:
                batch_bal = BatchInventoryBalance(
                    product_id=product.id,
                    batch_id=batch_obj.id,
                    quantity_on_hand=_ZERO_Q3,
                    reserved_quantity=_ZERO_Q3,
                    weighted_avg_cost=_ZERO_Q4,
                    total_inventory_value=_ZERO_Q2,
                    version=1,
                )
                db.add(batch_bal)
                db.flush()

            b_qty = _q3(batch_bal.quantity_on_hand + received_base_qty)
            b_val = _q2(batch_bal.total_inventory_value + line_value)
            batch_bal.quantity_on_hand = b_qty
            batch_bal.total_inventory_value = b_val
            batch_bal.weighted_avg_cost = _q4(b_val / b_qty) if b_qty > _ZERO_Q3 else _ZERO_Q4
            batch_bal.version += 1
            batch_bal.last_movement_at = now

        db.add(
            GoodsReceiptNoteItem(
                grn_id=grn.id,
                po_item_id=po_item.id,
                product_id=product.id,
                batch_id=batch_obj.id if batch_obj else None,
                batch_number=batch_no,
                expiry_date=rl["expiry_date"],  # type: ignore[arg-type]
                entered_uom=str(rl["entered_uom"]),
                uom_factor=rl["uom_factor"],  # type: ignore[arg-type]
                received_qty=received_qty,
                received_base_qty=received_base_qty,
                unit_cost_per_base=unit_cost_per_base,
                line_value=line_value,
            )
        )
        db.add(
            StockMovement(
                product_id=product.id,
                batch_id=batch_obj.id if batch_obj else None,
                movement_type="GRN_RECEIPT",
                entered_qty=received_qty,
                entered_uom=str(rl["entered_uom"]),
                uom_factor=rl["uom_factor"],  # type: ignore[arg-type]
                quantity_delta=received_base_qty,
                unit_cost=unit_cost_per_base,
                total_cost=line_value,
                balance_qty_after=new_qty,
                wac_after=new_wac,
                balance_value_after=new_value,
                reference_type="GRN",
                reference_id=grn.id,
                reference_number=grn.grn_number,
                notes=f"Receipt against {po.po_number}",
                created_by_user_id=current_user.id,
            )
        )

        po_item.received_base_qty = _q3(po_item.received_base_qty + received_base_qty)

        sp = db.scalar(
            select(SupplierProduct)
            .where(
                SupplierProduct.supplier_id == po.supplier_id,
                SupplierProduct.product_id == product.id,
            )
            .with_for_update(of=SupplierProduct)
        )
        if sp is not None:
            sp.last_purchase_price = po_item.unit_price
        db.add(
            SupplierPriceHistory(
                supplier_id=po.supplier_id,
                product_id=product.id,
                uom_name=po_item.entered_uom,
                purchase_price=po_item.unit_price,
                source_type="GRN",
                source_id=grn.id,
                recorded_by_user_id=current_user.id,
            )
        )

    po.status = (
        "FULLY_RECEIVED"
        if all(item.received_base_qty >= item.ordered_base_qty for item in po.items)
        else "PARTIALLY_RECEIVED"
    )
    po.updated_by_user_id = current_user.id

    je = post_grn_journal(
        db,
        grn_id=grn.id,
        grn_number=grn.grn_number,
        receipt_date=receipt_date,
        total_value=total_received_value,
        supplier_name=po.supplier.name if po.supplier else "Supplier",
        user_id=current_user.id,
    )
    grn.journal_entry_id = je.id if je else None

    mark_idempotency_completed(
        idem_record,
        {"grn_id": str(grn.id), "grn_number": grn.grn_number},
    )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="GRN_POSTED",
            entity_type="goods_receipt_notes",
            entity_id=grn.id,
            after_data={
                "grn_number": grn.grn_number,
                "po_number": po.po_number,
                "total_received_value": str(total_received_value),
                "journal_entry_id": str(grn.journal_entry_id) if grn.journal_entry_id else None,
            },
        )
    )
    db.commit()
    db.refresh(grn)
    return serialize_grn(grn)
