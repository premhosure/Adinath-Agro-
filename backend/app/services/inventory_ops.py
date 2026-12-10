"""Operational inventory services: dashboard, low-stock, global ledger, expiry management, and two-person stock adjustments."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.governance import ApprovalRequest, AuditLog
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    ProductCategory,
    ProductUomConversion,
    StockAdjustment,
    StockMovement,
)
from app.models.purchasing import Supplier, SupplierProduct
from app.repositories.inventory import InventoryRepository
from app.schemas.inventory import (
    ExpiryBatchItemResponse,
    ExpiryManagementResponse,
    InventoryDashboardResponse,
    LowStockListResponse,
    LowStockProductItem,
    StockAdjustmentCreate,
    StockAdjustmentListResponse,
    StockAdjustmentResponse,
    StockAdjustmentReviewRequest,
    StockHistoryItemResponse,
    StockHistoryListResponse,
)
from app.services.accounting import post_stock_adjustment_journal
from app.services.governance import (
    next_governed_document_number,
    validate_open_posting_date,
)
from app.services.idempotency import (
    mark_idempotency_completed,
    reserve_idempotency_key,
)

_ZERO_Q3 = Decimal("0.000")
_ZERO_Q4 = Decimal("0.0000")
_ZERO_Q2 = Decimal("0.00")


def _q2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _resolve_uom(product: Product, entered_uom: str | None) -> tuple[str, Decimal]:
    if not entered_uom or not entered_uom.strip():
        return (product.base_uom, Decimal("1.000000"))
    target = entered_uom.strip()
    if target.lower() == product.base_uom.lower():
        return (product.base_uom, Decimal("1.000000"))
    for conv in product.uom_conversions or []:
        if conv.is_active and conv.uom_name.lower() == target.lower():
            return (conv.uom_name, Decimal(conv.factor_to_base))
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Unit '{target}' is not configured for product '{product.name}'.",
    )


def _preferred_supplier_map(db: Session, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    if not product_ids:
        return {}
    rows = db.execute(
        select(SupplierProduct, Supplier)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .where(
            SupplierProduct.product_id.in_(product_ids),
            Supplier.is_active.is_(True),
        )
        .order_by(SupplierProduct.is_preferred.desc(), Supplier.name.asc())
    ).all()
    mapping: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}
    for sp, sup in rows:
        if sp.product_id not in mapping:
            mapping[sp.product_id] = (sup.id, sup.name)
    return mapping


def _build_low_stock_rows(
    db: Session,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    include_out_of_stock: bool = True,
) -> list[LowStockProductItem]:
    stmt = (
        select(Product, InventoryBalance, ProductCategory)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
        .where(Product.is_active.is_(True), Product.item_type == "goods")
    )
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.sku.ilike(term),
                Product.name.ilike(term),
                ProductCategory.name.ilike(term),
            )
        )

    rows = db.execute(stmt.order_by(Product.name.asc())).all()
    matched: list[tuple[Product, InventoryBalance | None, ProductCategory | None]] = []
    for prod, bal, cat in rows:
        qty = _q3(bal.quantity_on_hand) if bal else _ZERO_Q3
        min_lvl = _q3(prod.min_stock_level)
        is_low = (min_lvl > _ZERO_Q3 and qty <= min_lvl) or (qty <= _ZERO_Q3 and min_lvl > _ZERO_Q3)
        is_oos_with_zero_min = include_out_of_stock and qty <= _ZERO_Q3
        if is_low or is_oos_with_zero_min:
            matched.append((prod, bal, cat))

    pref_map = _preferred_supplier_map(db, [p.id for p, _, _ in matched])
    items: list[LowStockProductItem] = []
    for prod, bal, cat in matched:
        qty = _q3(bal.quantity_on_hand) if bal else _ZERO_Q3
        reserved = _q3(bal.reserved_quantity) if bal else _ZERO_Q3
        avail = _q3(max(_ZERO_Q3, qty - reserved))
        min_lvl = _q3(prod.min_stock_level)
        max_lvl = _q3(prod.max_stock_level) if prod.max_stock_level is not None else None
        reorder_qty = _q3(prod.reorder_qty)
        shortage = _q3(max(_ZERO_Q3, min_lvl - qty))
        if max_lvl is not None and max_lvl > qty:
            suggested = _q3(max(reorder_qty, max_lvl - qty))
        elif shortage > _ZERO_Q3:
            suggested = _q3(max(reorder_qty, shortage))
        else:
            suggested = reorder_qty if reorder_qty > _ZERO_Q3 else Decimal("1.000")

        pref = pref_map.get(prod.id)
        stock_status = "out_of_stock" if qty <= _ZERO_Q3 else "low_stock"
        items.append(
            LowStockProductItem(
                product_id=prod.id,
                sku=prod.sku,
                name=prod.name,
                category_id=prod.category_id,
                category_name=cat.name if cat else None,
                base_uom=prod.base_uom,
                quantity_on_hand=qty,
                reserved_quantity=reserved,
                available_quantity=avail,
                min_stock_level=min_lvl,
                max_stock_level=max_lvl,
                reorder_qty=reorder_qty,
                shortage_qty=shortage,
                suggested_order_qty=suggested,
                default_purchase_price=_q4(prod.default_purchase_price),
                weighted_avg_cost=_q4(bal.weighted_avg_cost) if bal else _ZERO_Q4,
                preferred_supplier_id=pref[0] if pref else None,
                preferred_supplier_name=pref[1] if pref else None,
                stock_status=stock_status,
            )
        )

    items.sort(key=lambda r: (0 if r.shortage_qty > _ZERO_Q3 else 1, -r.shortage_qty, r.name.lower()))
    return items


def list_low_stock_products(
    db: Session,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    include_out_of_stock: bool = True,
    page: int = 1,
    page_size: int = 25,
) -> LowStockListResponse:
    """List low-stock and out-of-stock active goods for replenishment workflows."""
    all_items = _build_low_stock_rows(
        db,
        search=search,
        category_id=category_id,
        include_out_of_stock=include_out_of_stock,
    )
    total = len(all_items)
    offset = (page - 1) * page_size
    return LowStockListResponse(
        items=all_items[offset : offset + page_size],
        total=total,
        page=page,
        page_size=page_size,
    )


def _build_expiry_rows(
    db: Session,
    *,
    within_days: int = 30,
    product_id: uuid.UUID | None = None,
    search: str | None = None,
    include_empty: bool = False,
) -> list[ExpiryBatchItemResponse]:
    today = date.today()
    stmt = (
        select(ProductBatch, BatchInventoryBalance, Product, ProductCategory)
        .join(BatchInventoryBalance, BatchInventoryBalance.batch_id == ProductBatch.id)
        .join(Product, Product.id == ProductBatch.product_id)
        .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
        .where(Product.item_type == "goods")
    )
    if product_id is not None:
        stmt = stmt.where(Product.id == product_id)
    if not include_empty:
        stmt = stmt.where(
            (BatchInventoryBalance.quantity_on_hand > 0)
            | (BatchInventoryBalance.quarantined_quantity > 0)
            | (BatchInventoryBalance.damaged_quantity > 0)
        )
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                ProductBatch.batch_number.ilike(term),
                Product.sku.ilike(term),
                Product.name.ilike(term),
            )
        )

    rows = db.execute(
        stmt.order_by(ProductBatch.expiry_date.asc().nulls_last(), Product.name.asc())
    ).all()
    items: list[ExpiryBatchItemResponse] = []
    for batch, bbal, prod, cat in rows:
        exp = batch.expiry_date
        if exp is None:
            exp_status: Literal["EXPIRED", "NEAR_EXPIRY", "VALID", "NO_EXPIRY"] = "NO_EXPIRY"
            days_left: int | None = None
        else:
            days_left = (exp - today).days
            if days_left < 0:
                exp_status = "EXPIRED"
            elif days_left <= within_days:
                exp_status = "NEAR_EXPIRY"
            else:
                exp_status = "VALID"

        items.append(
            ExpiryBatchItemResponse(
                batch_id=batch.id,
                product_id=prod.id,
                product_sku=prod.sku,
                product_name=prod.name,
                category_name=cat.name if cat else None,
                base_uom=prod.base_uom,
                batch_number=batch.batch_number,
                manufacture_date=batch.manufacture_date,
                expiry_date=exp,
                days_to_expiry=days_left,
                expiry_status=exp_status,
                quantity_on_hand=_q3(bbal.quantity_on_hand),
                reserved_quantity=_q3(bbal.reserved_quantity),
                quarantined_quantity=_q3(bbal.quarantined_quantity),
                damaged_quantity=_q3(bbal.damaged_quantity),
                weighted_avg_cost=_q4(bbal.weighted_avg_cost),
                stock_value=_q2(bbal.total_inventory_value),
                track_expiry=prod.track_expiry,
                is_active=batch.is_active,
            )
        )
    return items


def list_expiry_batches(
    db: Session,
    *,
    within_days: int = 30,
    status_filter: Literal["all", "expired", "near_expiry", "valid", "expiring"] = "all",
    product_id: uuid.UUID | None = None,
    search: str | None = None,
    include_empty: bool = False,
    page: int = 1,
    page_size: int = 25,
) -> ExpiryManagementResponse:
    """List batch-level expiry statuses, summary counts, and exposure values."""
    all_rows = _build_expiry_rows(
        db,
        within_days=within_days,
        product_id=product_id,
        search=search,
        include_empty=include_empty,
    )
    exp_rows = [r for r in all_rows if r.expiry_status == "EXPIRED"]
    near_rows = [r for r in all_rows if r.expiry_status == "NEAR_EXPIRY"]
    valid_rows = [r for r in all_rows if r.expiry_status == "VALID"]

    if status_filter == "expired":
        filtered = exp_rows
    elif status_filter == "near_expiry":
        filtered = near_rows
    elif status_filter == "expiring":
        filtered = [r for r in all_rows if r.expiry_status in {"EXPIRED", "NEAR_EXPIRY"}]
    elif status_filter == "valid":
        filtered = valid_rows
    else:
        filtered = all_rows

    total = len(filtered)
    offset = (page - 1) * page_size
    return ExpiryManagementResponse(
        within_days=within_days,
        expired_batches_count=len(exp_rows),
        near_expiry_batches_count=len(near_rows),
        valid_batches_count=len(valid_rows),
        expired_stock_value=_q2(sum((r.stock_value for r in exp_rows), _ZERO_Q2)),
        near_expiry_stock_value=_q2(sum((r.stock_value for r in near_rows), _ZERO_Q2)),
        items=filtered[offset : offset + page_size],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_inventory_dashboard(
    db: Session,
    *,
    expiry_days: int = 30,
) -> InventoryDashboardResponse:
    """Aggregate real-time Inventory Dashboard KPIs from PostgreSQL balances and batches."""
    total_active_products = db.scalar(
        select(func.count(Product.id)).where(Product.is_active.is_(True))
    ) or 0
    total_active_goods = db.scalar(
        select(func.count(Product.id)).where(
            Product.is_active.is_(True), Product.item_type == "goods"
        )
    ) or 0
    total_inactive_products = db.scalar(
        select(func.count(Product.id)).where(Product.is_active.is_(False))
    ) or 0

    bal_rows = db.execute(
        select(Product, InventoryBalance)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .where(Product.is_active.is_(True), Product.item_type == "goods")
    ).all()

    total_val = _ZERO_Q2
    total_units = _ZERO_Q3
    low_stock_cnt = 0
    out_of_stock_cnt = 0
    for prod, bal in bal_rows:
        qty = _q3(bal.quantity_on_hand) if bal else _ZERO_Q3
        val = _q2(bal.total_inventory_value) if bal else _ZERO_Q2
        total_val += val
        total_units += qty
        if qty <= _ZERO_Q3:
            out_of_stock_cnt += 1
        elif prod.min_stock_level > _ZERO_Q3 and qty <= prod.min_stock_level:
            low_stock_cnt += 1

    expiry_all = _build_expiry_rows(db, within_days=expiry_days, include_empty=False)
    expired_batches = [b for b in expiry_all if b.expiry_status == "EXPIRED"]
    near_batches = [b for b in expiry_all if b.expiry_status == "NEAR_EXPIRY"]
    expiring_preview = (expired_batches + near_batches)[:8]

    low_stock_preview = _build_low_stock_rows(db, include_out_of_stock=False)[:8]
    pending_adj = db.scalar(
        select(func.count(StockAdjustment.id)).where(StockAdjustment.status == "PENDING_APPROVAL")
    ) or 0

    return InventoryDashboardResponse(
        total_active_products=total_active_products,
        total_active_goods=total_active_goods,
        total_inactive_products=total_inactive_products,
        total_inventory_valuation=_q2(total_val),
        total_stock_units=_q3(total_units),
        low_stock_count=low_stock_cnt,
        out_of_stock_count=out_of_stock_cnt,
        near_expiry_count=len(near_batches),
        expired_count=len(expired_batches),
        pending_adjustments_count=pending_adj,
        expiry_alert_days=expiry_days,
        low_stock_preview=low_stock_preview,
        expiring_batches_preview=expiring_preview,
    )


def list_global_stock_movements(
    db: Session,
    *,
    product_id: uuid.UUID | None = None,
    movement_type: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> StockHistoryListResponse:
    """List global immutable stock history with previous/resulting running balances and filters."""
    stmt = (
        select(StockMovement, Product, ProductBatch, User)
        .join(Product, Product.id == StockMovement.product_id)
        .outerjoin(ProductBatch, ProductBatch.id == StockMovement.batch_id)
        .join(User, User.id == StockMovement.created_by_user_id)
    )
    if product_id is not None:
        stmt = stmt.where(StockMovement.product_id == product_id)
    if movement_type and movement_type.strip():
        stmt = stmt.where(StockMovement.movement_type == movement_type.strip().upper())
    if from_date is not None:
        start_dt = datetime.combine(from_date, datetime.min.time(), tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at >= start_dt)
    if to_date is not None:
        end_dt = datetime.combine(to_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at < end_dt)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.sku.ilike(term),
                Product.name.ilike(term),
                StockMovement.reference_number.ilike(term),
                StockMovement.notes.ilike(term),
                ProductBatch.batch_number.ilike(term),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    offset = (page - 1) * page_size
    rows = db.execute(
        stmt.order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    items = []
    for mov, prod, batch, usr in rows:
        resulting = _q3(mov.balance_qty_after)
        delta = _q3(mov.quantity_delta)
        previous = _q3(resulting - delta)
        items.append(
            StockHistoryItemResponse(
                id=mov.id,
                product_id=prod.id,
                product_sku=prod.sku,
                product_name=prod.name,
                base_uom=prod.base_uom,
                batch_id=mov.batch_id,
                batch_number=batch.batch_number if batch else None,
                movement_type=mov.movement_type,
                entered_qty=_q3(mov.entered_qty),
                entered_uom=mov.entered_uom,
                uom_factor=mov.uom_factor,
                previous_balance=previous,
                quantity_delta=delta,
                resulting_balance=resulting,
                unit_cost=_q4(mov.unit_cost),
                total_cost=_q2(mov.total_cost),
                wac_after=_q4(mov.wac_after),
                balance_value_after=_q2(mov.balance_value_after),
                reference_type=mov.reference_type,
                reference_id=mov.reference_id,
                reference_number=mov.reference_number,
                notes=mov.notes,
                created_by_user_id=mov.created_by_user_id,
                created_by_name=usr.full_name,
                created_at=mov.created_at,
            )
        )

    return StockHistoryListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


def _serialize_adjustment(adj: StockAdjustment) -> StockAdjustmentResponse:
    return StockAdjustmentResponse(
        id=adj.id,
        adjustment_number=adj.adjustment_number,
        product_id=adj.product_id,
        product_sku=adj.product.sku if adj.product else "",
        product_name=adj.product.name if adj.product else "",
        base_uom=adj.product.base_uom if adj.product else "",
        batch_id=adj.batch_id,
        batch_number=adj.batch.batch_number if adj.batch else adj.new_batch_number,
        new_batch_number=adj.new_batch_number,
        new_expiry_date=adj.new_expiry_date,
        adjustment_type=adj.adjustment_type,  # type: ignore[arg-type]
        entered_qty=_q3(adj.entered_qty),
        entered_uom=adj.entered_uom,
        uom_factor=adj.uom_factor,
        base_quantity=_q3(adj.base_quantity),
        unit_cost=_q4(adj.unit_cost),
        effective_date=adj.effective_date,
        reason=adj.reason,
        notes=adj.notes,
        status=adj.status,  # type: ignore[arg-type]
        approval_request_id=adj.approval_request_id,
        requested_by_user_id=adj.requested_by_user_id,
        requested_by_name=adj.requester.full_name if adj.requester else "",
        reviewed_by_user_id=adj.reviewed_by_user_id,
        reviewed_by_name=adj.reviewer.full_name if adj.reviewer else None,
        review_note=adj.review_note,
        reviewed_at=adj.reviewed_at,
        journal_entry_id=adj.journal_entry_id,
        journal_entry_number=adj.journal_entry.entry_number if adj.journal_entry else None,
        created_at=adj.created_at,
    )


def list_stock_adjustments(
    db: Session,
    *,
    status_filter: str | None = None,
    product_id: uuid.UUID | None = None,
    adjustment_type: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> StockAdjustmentListResponse:
    stmt = select(StockAdjustment).join(Product, Product.id == StockAdjustment.product_id)
    if status_filter and status_filter.strip().lower() != "all":
        stmt = stmt.where(StockAdjustment.status == status_filter.strip().upper())
    if product_id is not None:
        stmt = stmt.where(StockAdjustment.product_id == product_id)
    if adjustment_type and adjustment_type.strip().lower() != "all":
        stmt = stmt.where(StockAdjustment.adjustment_type == adjustment_type.strip().upper())
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                StockAdjustment.adjustment_number.ilike(term),
                StockAdjustment.reason.ilike(term),
                Product.sku.ilike(term),
                Product.name.ilike(term),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    offset = (page - 1) * page_size
    rows = list(
        db.scalars(
            stmt.order_by(StockAdjustment.created_at.desc(), StockAdjustment.id.desc())
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    return StockAdjustmentListResponse(
        items=[_serialize_adjustment(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def create_stock_adjustment_request(
    db: Session,
    *,
    payload: StockAdjustmentCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> StockAdjustmentResponse:
    """Create a pending stock adjustment request + approval record (never modifies stock before two-person approval)."""
    effective_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    if effective_idem is not None:
        existing = db.scalar(
            select(StockAdjustment).where(StockAdjustment.idempotency_key == effective_idem)
        )
        if existing is not None:
            return _serialize_adjustment(existing)

    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=effective_idem,
        operation_type="STOCK_ADJUSTMENT_CREATE",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("adjustment_id"):
        saved = db.scalar(
            select(StockAdjustment).where(StockAdjustment.id == uuid.UUID(cached_ref["adjustment_id"]))
        )
        if saved is not None:
            return _serialize_adjustment(saved)

    product = InventoryRepository.get_product(db, payload.product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    if product.item_type != "goods" or not product.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Stock adjustments are allowed only on active physical goods.",
        )

    reason_clean = payload.reason.strip()
    if not reason_clean:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A mandatory reason is required for every stock adjustment.",
        )

    eff_date = payload.effective_date or date.today()
    validate_open_posting_date(db, eff_date)

    entered_uom, factor = _resolve_uom(product, payload.entered_uom)
    entered_qty = _q3(payload.entered_qty)
    base_qty = _q3(entered_qty * factor)
    if base_qty <= _ZERO_Q3:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Adjusted base quantity must be positive.",
        )

    bal = product.inventory_balance
    on_hand = _q3(bal.quantity_on_hand) if bal else _ZERO_Q3
    reserved = _q3(bal.reserved_quantity) if bal else _ZERO_Q3
    cur_wac = _q4(bal.weighted_avg_cost) if bal else _ZERO_Q4

    batch_obj: ProductBatch | None = None
    new_batch_clean = (
        payload.new_batch_number.strip()
        if payload.new_batch_number and payload.new_batch_number.strip()
        else None
    )

    if payload.batch_id is not None:
        batch_obj = db.scalar(
            select(ProductBatch).where(
                ProductBatch.id == payload.batch_id,
                ProductBatch.product_id == product.id,
            )
        )
        if batch_obj is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected batch does not belong to this product.",
            )

    if payload.adjustment_type == "ADJUSTMENT_OUT":
        available = _q3(on_hand - reserved)
        if base_qty > available:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Cannot reduce {base_qty} {product.base_uom} of '{product.name}'; "
                    f"only {available} {product.base_uom} unreserved stock available."
                ),
            )
        if product.track_batch and batch_obj is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Select an existing batch to reduce stock for batch-tracked '{product.name}'.",
            )
        if batch_obj is not None:
            bbal = batch_obj.batch_balance
            b_avail = _q3((bbal.quantity_on_hand - bbal.reserved_quantity) if bbal else _ZERO_Q3)
            if base_qty > b_avail:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Batch '{batch_obj.batch_number}' only has {b_avail} {product.base_uom} available.",
                )
        unit_cost = cur_wac if cur_wac > _ZERO_Q4 else _q4(product.default_purchase_price)
    else:
        if product.track_batch and batch_obj is None and new_batch_clean is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Select an existing batch or enter a new batch number for batch-tracked '{product.name}'.",
            )
        if product.track_expiry and batch_obj is None:
            if payload.new_expiry_date is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Expiry date is required when adding a batch for expiry-tracked '{product.name}'.",
                )
            if payload.new_expiry_date <= eff_date:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Cannot add stock using an already expired expiry date.",
                )
        if payload.unit_cost is not None:
            unit_cost = _q4(payload.unit_cost)
        else:
            unit_cost = cur_wac if cur_wac > _ZERO_Q4 else _q4(product.default_purchase_price)

    adj_number = next_governed_document_number(
        db,
        document_type="STOCK_ADJUSTMENT",
        default_prefix="ADJ",
        entry_date=eff_date,
        table_model=StockAdjustment,
        column_attr=StockAdjustment.adjustment_number,
    )

    adj_id = uuid.uuid4()
    approval = ApprovalRequest(
        entity_type="stock_adjustment",
        entity_id=adj_id,
        approval_type="STOCK_ADJUSTMENT",
        requester_user_id=current_user.id,
        status="PENDING",
        reason=reason_clean,
    )
    db.add(approval)
    db.flush()

    adj = StockAdjustment(
        id=adj_id,
        adjustment_number=adj_number,
        product_id=product.id,
        batch_id=batch_obj.id if batch_obj else None,
        new_batch_number=new_batch_clean if batch_obj is None else None,
        new_expiry_date=payload.new_expiry_date if batch_obj is None else None,
        adjustment_type=payload.adjustment_type,
        entered_qty=entered_qty,
        entered_uom=entered_uom,
        uom_factor=factor,
        base_quantity=base_qty,
        unit_cost=unit_cost,
        effective_date=eff_date,
        reason=reason_clean,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        status="PENDING_APPROVAL",
        approval_request_id=approval.id,
        requested_by_user_id=current_user.id,
        idempotency_key=effective_idem,
    )
    db.add(adj)
    db.flush()
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="STOCK_ADJUSTMENT_REQUESTED",
            entity_type="stock_adjustments",
            entity_id=adj.id,
            after_data={
                "adjustment_number": adj.adjustment_number,
                "product_sku": product.sku,
                "adjustment_type": adj.adjustment_type,
                "base_quantity": str(adj.base_quantity),
                "reason": adj.reason,
                "status": adj.status,
            },
        )
    )
    if idem_rec is not None:
        mark_idempotency_completed(idem_rec, {"adjustment_id": str(adj.id)})
    db.commit()
    db.refresh(adj)
    return _serialize_adjustment(adj)


def approve_stock_adjustment(
    db: Session,
    *,
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: User,
) -> StockAdjustmentResponse:
    """Enforce strict two-person approval and atomically apply stock, batch, WAC, and GL journal."""
    adj = db.scalar(
        select(StockAdjustment)
        .where(StockAdjustment.id == adjustment_id)
        .with_for_update(of=StockAdjustment)
    )
    if adj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock adjustment request not found.")
    if adj.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stock adjustment '{adj.adjustment_number}' is already '{adj.status}'.",
        )
    if adj.requested_by_user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Two-person control prevents creators from approving their own stock adjustment request.",
        )

    validate_open_posting_date(db, adj.effective_date)
    product = InventoryRepository.get_product_for_update(db, adj.product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")

    locked_balances = InventoryRepository.lock_balances_for_products(db, [product.id])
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

    now = datetime.now(timezone.utc)
    qty = _q3(adj.base_quantity)
    old_qty = _q3(bal.quantity_on_hand)
    old_val = _q2(bal.total_inventory_value)
    old_wac = _q4(bal.weighted_avg_cost)

    batch_obj: ProductBatch | None = None
    batch_bal: BatchInventoryBalance | None = None
    if adj.batch_id is not None:
        batch_obj = db.scalar(
            select(ProductBatch).where(ProductBatch.id == adj.batch_id).with_for_update(of=ProductBatch)
        )
    elif adj.new_batch_number is not None:
        batch_obj = db.scalar(
            select(ProductBatch)
            .where(
                ProductBatch.product_id == product.id,
                func.lower(func.btrim(ProductBatch.batch_number)) == adj.new_batch_number.lower(),
            )
            .with_for_update(of=ProductBatch)
        )
        if batch_obj is None:
            batch_obj = ProductBatch(
                product_id=product.id,
                batch_number=adj.new_batch_number,
                expiry_date=adj.new_expiry_date,
                notes=f"Created via stock adjustment {adj.adjustment_number}",
                is_active=True,
            )
            db.add(batch_obj)
            db.flush()
            adj.batch_id = batch_obj.id

    if batch_obj is not None:
        batch_bal = db.scalar(
            select(BatchInventoryBalance)
            .where(BatchInventoryBalance.batch_id == batch_obj.id)
            .with_for_update(of=BatchInventoryBalance)
        )

    if adj.adjustment_type == "ADJUSTMENT_IN":
        unit_cost = _q4(adj.unit_cost)
        line_val = _q2(qty * unit_cost)
        delta_qty = qty
        new_qty = _q3(old_qty + qty)
        new_val = _q2(old_val + line_val)
        new_wac = _q4(new_val / new_qty) if new_qty > _ZERO_Q3 else _ZERO_Q4

        if batch_obj is not None:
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
            b_qty = _q3(batch_bal.quantity_on_hand + qty)
            b_val = _q2(batch_bal.total_inventory_value + line_val)
            batch_bal.quantity_on_hand = b_qty
            batch_bal.total_inventory_value = b_val
            batch_bal.weighted_avg_cost = _q4(b_val / b_qty) if b_qty > _ZERO_Q3 else _ZERO_Q4
            batch_bal.version += 1
            batch_bal.last_movement_at = now
    else:
        avail = _q3(old_qty - bal.reserved_quantity)
        if qty > avail:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Insufficient unreserved stock to approve {adj.adjustment_number}: "
                    f"requested {qty}, available {avail}."
                ),
            )
        if batch_obj is not None:
            b_avail = _q3((batch_bal.quantity_on_hand - batch_bal.reserved_quantity) if batch_bal else _ZERO_Q3)
            if batch_bal is None or qty > b_avail:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Batch '{batch_obj.batch_number}' only has {b_avail} {product.base_uom} available.",
                )
            b_unit_cost = _q4(batch_bal.weighted_avg_cost) if batch_bal.weighted_avg_cost > _ZERO_Q4 else old_wac
            b_line_val = _q2(qty * b_unit_cost)
            if b_line_val > batch_bal.total_inventory_value or _q3(batch_bal.quantity_on_hand - qty) == _ZERO_Q3:
                b_line_val = _q2(batch_bal.total_inventory_value) if _q3(batch_bal.quantity_on_hand - qty) == _ZERO_Q3 else min(b_line_val, batch_bal.total_inventory_value)
            b_new_qty = _q3(batch_bal.quantity_on_hand - qty)
            b_new_val = _q2(max(_ZERO_Q2, batch_bal.total_inventory_value - b_line_val))
            batch_bal.quantity_on_hand = b_new_qty
            batch_bal.total_inventory_value = b_new_val
            batch_bal.weighted_avg_cost = _q4(b_new_val / b_new_qty) if b_new_qty > _ZERO_Q3 else _ZERO_Q4
            batch_bal.version += 1
            batch_bal.last_movement_at = now

        unit_cost = old_wac
        delta_qty = -qty
        new_qty = _q3(old_qty - qty)
        if new_qty == _ZERO_Q3:
            line_val = old_val
            new_val = _ZERO_Q2
            new_wac = _ZERO_Q4
        else:
            line_val = min(old_val, _q2(qty * unit_cost))
            new_val = _q2(max(_ZERO_Q2, old_val - line_val))
            new_wac = _q4(new_val / new_qty)
        adj.unit_cost = unit_cost

    bal.quantity_on_hand = new_qty
    bal.total_inventory_value = new_val
    bal.weighted_avg_cost = new_wac
    bal.version += 1
    bal.last_movement_at = now

    mov = StockMovement(
        product_id=product.id,
        batch_id=batch_obj.id if batch_obj else adj.batch_id,
        movement_type=adj.adjustment_type,
        entered_qty=adj.entered_qty,
        entered_uom=adj.entered_uom,
        uom_factor=adj.uom_factor,
        quantity_delta=delta_qty,
        unit_cost=unit_cost,
        total_cost=line_val,
        balance_qty_after=new_qty,
        wac_after=new_wac,
        balance_value_after=new_val,
        reference_type="STOCK_ADJUSTMENT",
        reference_id=adj.id,
        reference_number=adj.adjustment_number,
        notes=f"{adj.reason}" + (f" ({payload.note.strip()})" if payload.note and payload.note.strip() else ""),
        created_by_user_id=current_user.id,
    )
    db.add(mov)

    journal = post_stock_adjustment_journal(
        db,
        adjustment_id=adj.id,
        adjustment_number=adj.adjustment_number,
        adjustment_type=adj.adjustment_type,
        effective_date=adj.effective_date,
        total_value=line_val,
        product_sku=product.sku,
        reason=adj.reason,
        user_id=current_user.id,
    )

    adj.status = "APPROVED"
    adj.reviewed_by_user_id = current_user.id
    adj.review_note = payload.note.strip() if payload.note and payload.note.strip() else None
    adj.reviewed_at = now
    adj.journal_entry_id = journal.id if journal is not None else None

    if adj.approval_request is not None:
        adj.approval_request.status = "APPROVED"
        adj.approval_request.approver_user_id = current_user.id
        adj.approval_request.note = adj.review_note
        adj.approval_request.approved_at = now

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="STOCK_ADJUSTMENT_APPROVED",
            entity_type="stock_adjustments",
            entity_id=adj.id,
            after_data={
                "adjustment_number": adj.adjustment_number,
                "new_qty": str(new_qty),
                "new_wac": str(new_wac),
                "journal_entry_id": str(journal.id) if journal else None,
            },
        )
    )
    db.commit()
    db.refresh(adj)
    return _serialize_adjustment(adj)


def reject_stock_adjustment(
    db: Session,
    *,
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: User,
) -> StockAdjustmentResponse:
    """Reject a pending stock adjustment request cleanly without touching stock balances."""
    adj = db.scalar(
        select(StockAdjustment)
        .where(StockAdjustment.id == adjustment_id)
        .with_for_update(of=StockAdjustment)
    )
    if adj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock adjustment request not found.")
    if adj.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stock adjustment '{adj.adjustment_number}' is already '{adj.status}'.",
        )
    if adj.requested_by_user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Creators cannot reject their own request under two-person control; use Cancel instead.",
        )

    now = datetime.now(timezone.utc)
    note_clean = payload.note.strip() if payload.note and payload.note.strip() else "Rejected by reviewer"
    adj.status = "REJECTED"
    adj.reviewed_by_user_id = current_user.id
    adj.review_note = note_clean
    adj.reviewed_at = now
    if adj.approval_request is not None:
        adj.approval_request.status = "REJECTED"
        adj.approval_request.approver_user_id = current_user.id
        adj.approval_request.note = note_clean
        adj.approval_request.approved_at = now

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="STOCK_ADJUSTMENT_REJECTED",
            entity_type="stock_adjustments",
            entity_id=adj.id,
            after_data={"adjustment_number": adj.adjustment_number, "note": note_clean},
        )
    )
    db.commit()
    db.refresh(adj)
    return _serialize_adjustment(adj)


def cancel_stock_adjustment(
    db: Session,
    *,
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: User,
) -> StockAdjustmentResponse:
    """Cancel a pending stock adjustment request by requester or admin before review."""
    adj = db.scalar(
        select(StockAdjustment)
        .where(StockAdjustment.id == adjustment_id)
        .with_for_update(of=StockAdjustment)
    )
    if adj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stock adjustment request not found.")
    if adj.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stock adjustment '{adj.adjustment_number}' is already '{adj.status}'.",
        )

    now = datetime.now(timezone.utc)
    note_clean = payload.note.strip() if payload.note and payload.note.strip() else "Cancelled before approval"
    adj.status = "CANCELLED"
    adj.review_note = note_clean
    if adj.approval_request is not None:
        adj.approval_request.status = "CANCELLED"
        adj.approval_request.note = note_clean

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="STOCK_ADJUSTMENT_CANCELLED",
            entity_type="stock_adjustments",
            entity_id=adj.id,
            after_data={"adjustment_number": adj.adjustment_number, "note": note_clean},
        )
    )
    db.commit()
    db.refresh(adj)
    return _serialize_adjustment(adj)
