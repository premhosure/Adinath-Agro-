"""Single-store inventory category, UOM conversion, and product services."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.governance import AuditLog
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    ProductCategory,
    ProductUomConversion,
    SellingPriceHistory,
    StockMovement,
)
from app.repositories.inventory import InventoryRepository
from app.repositories.purchasing import PurchasingRepository
from app.services.accounting import post_opening_stock_journal
from app.services.governance import validate_open_posting_date
from app.schemas.inventory import (
    ProductBatchResponse,
    ProductCategoryCreate,
    ProductCategoryResponse,
    ProductCategoryUpdate,
    ProductCreate,
    ProductListResponse,
    ProductPriceHistoryResponse,
    ProductResponse,
    ProductUomConversionResponse,
    ProductUpdate,
    SellingPriceHistoryResponse,
    StockMovementResponse,
    SupplierPriceHistoryItemResponse,
    _validate_uom_pair,
)

StockStatusFilter = Literal["all", "in_stock", "low_stock", "out_of_stock", "service"]

_ZERO_QTY = Decimal("0.000")
_ZERO_PRICE = Decimal("0.0000")
_ZERO_VALUE = Decimal("0.00")


def _resolve_stock_status(
    item_type: str,
    quantity_on_hand: Decimal,
    min_stock_level: Decimal,
) -> Literal["in_stock", "low_stock", "out_of_stock", "service"]:
    if item_type == "service":
        return "service"
    if quantity_on_hand <= _ZERO_QTY:
        return "out_of_stock"
    if quantity_on_hand <= min_stock_level:
        return "low_stock"
    return "in_stock"


def _extract_uom_summary(
    product: Product,
) -> tuple[
    str | None,
    Decimal | None,
    str | None,
    Decimal | None,
    list[ProductUomConversionResponse],
]:
    purchase_uom: str | None = None
    purchase_factor: Decimal | None = None
    sales_uom: str | None = None
    sales_factor: Decimal | None = None

    conversions = [
        ProductUomConversionResponse.model_validate(conv)
        for conv in (product.uom_conversions or [])
        if conv.is_active
    ]
    for conv in conversions:
        if conv.is_purchase_unit and purchase_uom is None:
            purchase_uom = conv.uom_name
            purchase_factor = conv.factor_to_base
        if conv.is_sales_unit and sales_uom is None:
            sales_uom = conv.uom_name
            sales_factor = conv.factor_to_base

    return purchase_uom, purchase_factor, sales_uom, sales_factor, conversions


def serialize_product(product: Product) -> ProductResponse:
    """Serialize a Product ORM object with category metadata, UOMs, and stock balance."""
    balance = product.inventory_balance
    qty = balance.quantity_on_hand if balance else _ZERO_QTY
    reserved = balance.reserved_quantity if balance else _ZERO_QTY
    quarantined = balance.quarantined_quantity if balance else _ZERO_QTY
    damaged = balance.damaged_quantity if balance else _ZERO_QTY
    wac = balance.weighted_avg_cost if balance else _ZERO_PRICE
    val = balance.total_inventory_value if balance else _ZERO_VALUE
    p_uom, p_factor, s_uom, s_factor, conversions = _extract_uom_summary(product)

    return ProductResponse(
        id=product.id,
        sku=product.sku,
        barcode=product.barcode,
        name=product.name,
        description=product.description,
        category_id=product.category_id,
        category_name=product.category.name if product.category else None,
        item_type=product.item_type,
        base_uom=product.base_uom,
        purchase_uom=p_uom,
        purchase_uom_factor=p_factor,
        sales_uom=s_uom,
        sales_uom_factor=s_factor,
        default_purchase_uom=product.default_purchase_uom or p_uom or product.base_uom,
        default_sales_uom=product.default_sales_uom or s_uom or product.base_uom,
        uom_conversions=conversions,
        track_batch=product.track_batch,
        track_expiry=product.track_expiry,
        near_expiry_alert_days=product.near_expiry_alert_days,
        hsn_sac_code=product.hsn_sac_code,
        gst_rate=product.gst_rate,
        cess_rate=product.cess_rate,
        is_tax_inclusive=product.is_tax_inclusive,
        default_purchase_price=product.default_purchase_price,
        default_sale_price=product.default_sale_price,
        mrp=product.mrp,
        min_stock_level=product.min_stock_level,
        max_stock_level=product.max_stock_level,
        reorder_qty=product.reorder_qty,
        is_active=product.is_active,
        quantity_on_hand=qty,
        reserved_quantity=reserved,
        quarantined_quantity=quarantined,
        damaged_quantity=damaged,
        weighted_avg_cost=wac,
        total_inventory_value=val,
        stock_status=_resolve_stock_status(product.item_type, qty, product.min_stock_level),
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


def _product_snapshot(product: Product) -> dict[str, object]:
    p_uom, p_factor, s_uom, s_factor, _ = _extract_uom_summary(product)
    return {
        "sku": product.sku,
        "name": product.name,
        "item_type": product.item_type,
        "base_uom": product.base_uom,
        "purchase_uom": p_uom,
        "purchase_uom_factor": str(p_factor) if p_factor is not None else None,
        "sales_uom": s_uom,
        "sales_uom_factor": str(s_factor) if s_factor is not None else None,
        "default_purchase_price": str(product.default_purchase_price),
        "default_sale_price": str(product.default_sale_price),
        "gst_rate": str(product.gst_rate),
        "min_stock_level": str(product.min_stock_level),
        "max_stock_level": (
            str(product.max_stock_level) if product.max_stock_level is not None else None
        ),
        "is_active": product.is_active,
    }


def _sync_uom_conversions(
    db: Session,
    *,
    product: Product,
    base_uom: str,
    purchase_uom: str | None,
    purchase_uom_factor: Decimal | None,
    sales_uom: str | None,
    sales_uom_factor: Decimal | None,
) -> None:
    try:
        p_uom, p_factor = _validate_uom_pair(
            role_label="purchase",
            uom_name=purchase_uom,
            factor=purchase_uom_factor,
            base_uom=base_uom,
        )
        s_uom, s_factor = _validate_uom_pair(
            role_label="sales",
            uom_name=sales_uom,
            factor=sales_uom_factor,
            base_uom=base_uom,
        )
        if p_uom and s_uom and p_uom.lower() == s_uom.lower() and p_factor != s_factor:
            raise ValueError(
                "Purchase and sales conversion factors must match when using the same unit name."
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    desired: dict[str, dict[str, object]] = {}
    if p_uom is not None and p_factor is not None and p_uom.lower() != base_uom.strip().lower():
        desired[p_uom.lower()] = {
            "uom_name": p_uom,
            "factor_to_base": p_factor,
            "is_purchase_unit": True,
            "is_sales_unit": False,
        }
    if s_uom is not None and s_factor is not None and s_uom.lower() != base_uom.strip().lower():
        key = s_uom.lower()
        if key in desired:
            desired[key]["is_sales_unit"] = True
        else:
            desired[key] = {
                "uom_name": s_uom,
                "factor_to_base": s_factor,
                "is_purchase_unit": False,
                "is_sales_unit": True,
            }

    existing_by_key = {conv.uom_name.strip().lower(): conv for conv in product.uom_conversions}

    for key, conv in list(existing_by_key.items()):
        if key not in desired:
            db.delete(conv)

    for key, spec in desired.items():
        if key in existing_by_key:
            conv = existing_by_key[key]
            conv.uom_name = str(spec["uom_name"])
            conv.factor_to_base = spec["factor_to_base"]  # type: ignore[assignment]
            conv.is_purchase_unit = bool(spec["is_purchase_unit"])
            conv.is_sales_unit = bool(spec["is_sales_unit"])
            conv.is_active = True
        else:
            db.add(
                ProductUomConversion(
                    product_id=product.id,
                    uom_name=str(spec["uom_name"]),
                    factor_to_base=spec["factor_to_base"],  # type: ignore[arg-type]
                    is_purchase_unit=bool(spec["is_purchase_unit"]),
                    is_sales_unit=bool(spec["is_sales_unit"]),
                    is_active=True,
                )
            )


def _serialize_category(category: ProductCategory, product_count: int) -> ProductCategoryResponse:
    return ProductCategoryResponse(
        id=category.id,
        name=category.name,
        description=category.description,
        is_active=category.is_active,
        product_count=int(product_count or 0),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


def list_categories(
    db: Session,
    *,
    is_active: bool | None = None,
) -> list[ProductCategoryResponse]:
    """Return product categories ordered alphabetically along with product counts."""
    stmt = (
        select(ProductCategory, func.count(Product.id).label("product_count"))
        .outerjoin(Product, Product.category_id == ProductCategory.id)
        .group_by(ProductCategory.id)
        .order_by(ProductCategory.name.asc())
    )
    if is_active is not None:
        stmt = stmt.where(ProductCategory.is_active.is_(is_active))
    rows = db.execute(stmt).all()
    return [_serialize_category(cat, count) for cat, count in rows]


def get_category(db: Session, category_id: uuid.UUID) -> ProductCategoryResponse:
    """Fetch a single product category by UUID."""
    row = db.execute(
        select(ProductCategory, func.count(Product.id).label("product_count"))
        .outerjoin(Product, Product.category_id == ProductCategory.id)
        .where(ProductCategory.id == category_id)
        .group_by(ProductCategory.id)
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product category not found.",
        )
    cat, count = row
    return _serialize_category(cat, count)


def create_category(
    db: Session,
    *,
    payload: ProductCategoryCreate,
    current_user: User,
) -> ProductCategoryResponse:
    """Create a product category and record an audit log entry."""
    category = ProductCategory(
        name=payload.name,
        description=payload.description.strip() if payload.description else None,
        is_active=payload.is_active,
    )
    db.add(category)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product category with this name already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CATEGORY_CREATED",
            entity_type="product_categories",
            entity_id=category.id,
            after_data={"name": category.name, "is_active": category.is_active},
        )
    )
    db.commit()
    db.refresh(category)
    return _serialize_category(category, 0)


def update_category(
    db: Session,
    *,
    category_id: uuid.UUID,
    payload: ProductCategoryUpdate,
    current_user: User,
) -> ProductCategoryResponse:
    """Edit category metadata or active status."""
    category = db.scalar(
        select(ProductCategory).where(ProductCategory.id == category_id).with_for_update()
    )
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product category not found.",
        )

    before_data = {
        "name": category.name,
        "description": category.description,
        "is_active": category.is_active,
    }
    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is not None:
        category.name = updates["name"]
    if "description" in updates:
        desc = updates["description"]
        category.description = desc.strip() if isinstance(desc, str) and desc.strip() else None
    if "is_active" in updates and updates["is_active"] is not None:
        category.is_active = bool(updates["is_active"])

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product category with this name already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CATEGORY_UPDATED",
            entity_type="product_categories",
            entity_id=category.id,
            before_data=before_data,
            after_data={
                "name": category.name,
                "description": category.description,
                "is_active": category.is_active,
            },
        )
    )
    db.commit()
    return get_category(db, category_id)


def delete_category(
    db: Session,
    *,
    category_id: uuid.UUID,
    current_user: User,
) -> None:
    """Delete an unused category or block with 409 if referenced by products."""
    category = db.scalar(
        select(ProductCategory).where(ProductCategory.id == category_id).with_for_update()
    )
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product category not found.",
        )

    referenced_count = (
        db.scalar(select(func.count(Product.id)).where(Product.category_id == category_id)) or 0
    )
    if referenced_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete a category referenced by existing products. Deactivate it instead.",
        )

    cat_name = category.name
    db.delete(category)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CATEGORY_DELETED",
            entity_type="product_categories",
            entity_id=category_id,
            before_data={"name": cat_name},
        )
    )
    db.commit()


def list_products(
    db: Session,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    item_type: Literal["goods", "service"] | None = None,
    stock_status: StockStatusFilter = "all",
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 25,
) -> ProductListResponse:
    """Search by name or category, filter, and paginate single-store products."""
    qty_col = func.coalesce(InventoryBalance.quantity_on_hand, _ZERO_QTY)

    stmt = (
        select(Product)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
    )

    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(term),
                Product.sku.ilike(term),
                ProductCategory.name.ilike(term),
            )
        )

    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if item_type is not None:
        stmt = stmt.where(Product.item_type == item_type)
    if is_active is not None:
        stmt = stmt.where(Product.is_active.is_(is_active))

    if stock_status == "service":
        stmt = stmt.where(Product.item_type == "service")
    elif stock_status == "out_of_stock":
        stmt = stmt.where(Product.item_type == "goods", qty_col <= 0)
    elif stock_status == "low_stock":
        stmt = stmt.where(
            Product.item_type == "goods",
            qty_col > 0,
            qty_col <= Product.min_stock_level,
        )
    elif stock_status == "in_stock":
        stmt = stmt.where(
            Product.item_type == "goods",
            qty_col > Product.min_stock_level,
        )

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(db.scalar(count_stmt) or 0)

    offset = (page - 1) * page_size
    items = db.scalars(
        stmt.order_by(Product.updated_at.desc(), Product.name.asc())
        .offset(offset)
        .limit(page_size)
    ).all()

    return ProductListResponse(
        items=[serialize_product(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_product(db: Session, product_id: uuid.UUID) -> ProductResponse:
    """Fetch a single product by UUID."""
    product = db.scalar(select(Product).where(Product.id == product_id))
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    return serialize_product(product)


def create_product(
    db: Session,
    *,
    payload: ProductCreate,
    current_user: User,
) -> ProductResponse:
    """Create a product, initialize zero-balance stock record, and record audit history."""
    if payload.category_id is not None:
        category = db.scalar(select(ProductCategory).where(ProductCategory.id == payload.category_id))
        if category is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected product category was not found.",
            )

    product = Product(
        sku=payload.sku,
        barcode=payload.barcode,
        name=payload.name,
        description=payload.description,
        category_id=payload.category_id,
        item_type=payload.item_type,
        base_uom=payload.base_uom,
        default_purchase_uom=payload.default_purchase_uom,
        default_sales_uom=payload.default_sales_uom,
        track_batch=payload.track_batch,
        track_expiry=payload.track_expiry,
        near_expiry_alert_days=payload.near_expiry_alert_days,
        hsn_sac_code=payload.hsn_sac_code,
        gst_rate=payload.gst_rate,
        cess_rate=payload.cess_rate,
        is_tax_inclusive=payload.is_tax_inclusive,
        default_purchase_price=payload.default_purchase_price,
        default_sale_price=payload.default_sale_price,
        mrp=payload.mrp,
        min_stock_level=payload.min_stock_level,
        max_stock_level=payload.max_stock_level,
        reorder_qty=payload.reorder_qty,
        is_active=payload.is_active,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(product)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU or barcode already exists.",
        ) from exc

    _sync_uom_conversions(
        db,
        product=product,
        base_uom=product.base_uom,
        purchase_uom=payload.purchase_uom,
        purchase_uom_factor=payload.purchase_uom_factor,
        sales_uom=payload.sales_uom,
        sales_uom_factor=payload.sales_uom_factor,
    )

    if product.item_type == "goods":
        if payload.opening_stock is not None:
            open_in = payload.opening_stock
            eff_date = open_in.effective_date or date.today()
            validate_open_posting_date(db, eff_date)
            open_qty = open_in.quantity.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            open_cost = open_in.unit_cost.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            open_val = (open_qty * open_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            now = datetime.now(timezone.utc)
            ref_no = (open_in.reference or f"OPEN-{product.sku}").strip().upper()[:64]

            inv_bal = InventoryBalance(
                product_id=product.id,
                quantity_on_hand=open_qty,
                reserved_quantity=_ZERO_QTY,
                weighted_avg_cost=open_cost,
                total_inventory_value=open_val,
                last_movement_at=now,
            )
            db.add(inv_bal)

            batch_id: uuid.UUID | None = None
            if open_in.batch_number:
                batch_obj = ProductBatch(
                    product_id=product.id,
                    batch_number=open_in.batch_number,
                    expiry_date=open_in.expiry_date,
                    notes="Initial opening stock batch",
                    is_active=True,
                )
                db.add(batch_obj)
                db.flush()
                batch_id = batch_obj.id
                db.add(
                    BatchInventoryBalance(
                        product_id=product.id,
                        batch_id=batch_obj.id,
                        quantity_on_hand=open_qty,
                        reserved_quantity=_ZERO_QTY,
                        weighted_avg_cost=open_cost,
                        total_inventory_value=open_val,
                        last_movement_at=now,
                    )
                )

            movement = StockMovement(
                product_id=product.id,
                batch_id=batch_id,
                movement_type="OPENING_STOCK",
                entered_qty=open_qty,
                entered_uom=product.base_uom,
                uom_factor=Decimal("1.000000"),
                quantity_delta=open_qty,
                unit_cost=open_cost,
                total_cost=open_val,
                balance_qty_after=open_qty,
                wac_after=open_cost,
                balance_value_after=open_val,
                reference_type="OPENING_STOCK",
                reference_id=product.id,
                reference_number=ref_no,
                notes=f"Opening stock captured during product creation (effective {eff_date.isoformat()})",
                created_by_user_id=current_user.id,
            )
            db.add(movement)
            db.flush()

            if open_val > _ZERO_VALUE:
                post_opening_stock_journal(
                    db,
                    movement_id=movement.id,
                    product_sku=product.sku,
                    product_name=product.name,
                    effective_date=eff_date,
                    total_value=open_val,
                    reference_number=ref_no,
                    user_id=current_user.id,
                )
        else:
            db.add(
                InventoryBalance(
                    product_id=product.id,
                    quantity_on_hand=_ZERO_QTY,
                    reserved_quantity=_ZERO_QTY,
                    weighted_avg_cost=_ZERO_PRICE,
                    total_inventory_value=_ZERO_VALUE,
                )
            )

    db.flush()
    db.refresh(product)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PRODUCT_CREATED",
            entity_type="products",
            entity_id=product.id,
            after_data=_product_snapshot(product),
        )
    )
    db.commit()
    db.refresh(product)
    return serialize_product(product)


def update_product(
    db: Session,
    *,
    product_id: uuid.UUID,
    payload: ProductUpdate,
    current_user: User,
) -> ProductResponse:
    """Update an existing product and preserve audit history without altering past prices."""
    product = db.scalar(select(Product).where(Product.id == product_id).with_for_update(of=Product))
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )

    updates = payload.model_dump(exclude_unset=True)
    if "category_id" in updates and updates["category_id"] is not None:
        cat_exists = db.scalar(
            select(ProductCategory.id).where(ProductCategory.id == updates["category_id"])
        )
        if cat_exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected product category was not found.",
            )

    before_snapshot = _product_snapshot(product)
    old_sale_price = product.default_sale_price
    old_mrp = product.mrp
    price_change_reason = updates.pop("price_change_reason", None)

    uom_keys = {
        "base_uom",
        "purchase_uom",
        "purchase_uom_factor",
        "sales_uom",
        "sales_uom_factor",
    }
    uom_touched = bool(uom_keys.intersection(updates.keys()))
    cur_p_uom, cur_p_factor, cur_s_uom, cur_s_factor, _ = _extract_uom_summary(product)

    for field, value in updates.items():
        if field in {"purchase_uom", "purchase_uom_factor", "sales_uom", "sales_uom_factor"}:
            continue
        setattr(product, field, value)

    if product.max_stock_level is not None and product.max_stock_level < product.min_stock_level:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="max_stock_level cannot be less than min_stock_level.",
        )
    if product.track_expiry and not product.track_batch:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="track_batch must be enabled when track_expiry is enabled.",
        )

    next_p_uom = cur_p_uom
    next_s_uom = cur_s_uom
    if uom_touched:
        next_p_uom = updates["purchase_uom"] if "purchase_uom" in updates else cur_p_uom
        next_p_factor = (
            updates["purchase_uom_factor"] if "purchase_uom_factor" in updates else cur_p_factor
        )
        if "purchase_uom" in updates and updates["purchase_uom"] is None:
            next_p_factor = None

        next_s_uom = updates["sales_uom"] if "sales_uom" in updates else cur_s_uom
        next_s_factor = (
            updates["sales_uom_factor"] if "sales_uom_factor" in updates else cur_s_factor
        )
        if "sales_uom" in updates and updates["sales_uom"] is None:
            next_s_factor = None

        _sync_uom_conversions(
            db,
            product=product,
            base_uom=product.base_uom,
            purchase_uom=next_p_uom,
            purchase_uom_factor=next_p_factor,
            sales_uom=next_s_uom,
            sales_uom_factor=next_s_factor,
        )

    allowed_p = {product.base_uom.lower()}
    if next_p_uom:
        allowed_p.add(next_p_uom.lower())
    if product.default_purchase_uom and product.default_purchase_uom.lower() not in allowed_p:
        product.default_purchase_uom = next_p_uom or product.base_uom

    allowed_s = {product.base_uom.lower()}
    if next_s_uom:
        allowed_s.add(next_s_uom.lower())
    if product.default_sales_uom and product.default_sales_uom.lower() not in allowed_s:
        product.default_sales_uom = next_s_uom or product.base_uom

    product.updated_by_user_id = current_user.id

    if product.item_type == "goods" and product.inventory_balance is None:
        db.add(
            InventoryBalance(
                product_id=product.id,
                quantity_on_hand=_ZERO_QTY,
                reserved_quantity=_ZERO_QTY,
                weighted_avg_cost=_ZERO_PRICE,
                total_inventory_value=_ZERO_VALUE,
            )
        )

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU or barcode already exists.",
        ) from exc

    if product.default_sale_price != old_sale_price or product.mrp != old_mrp:
        db.add(
            SellingPriceHistory(
                product_id=product.id,
                old_selling_price=old_sale_price,
                new_selling_price=product.default_sale_price,
                old_mrp=old_mrp,
                new_mrp=product.mrp,
                reason=price_change_reason.strip() if isinstance(price_change_reason, str) and price_change_reason.strip() else "Catalog price update",
                changed_by_user_id=current_user.id,
            )
        )

    db.refresh(product)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PRODUCT_UPDATED",
            entity_type="products",
            entity_id=product.id,
            before_data=before_snapshot,
            after_data=_product_snapshot(product),
        )
    )
    db.commit()
    db.refresh(product)
    return serialize_product(product)


def list_product_batches(db: Session, product_id: uuid.UUID) -> list[ProductBatchResponse]:
    """Return physical batches and per-batch balances for a product."""
    if InventoryRepository.get_product(db, product_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    batches = InventoryRepository.list_product_batches(db, product_id)
    results: list[ProductBatchResponse] = []
    for batch in batches:
        bal = batch.batch_balance
        results.append(
            ProductBatchResponse(
                id=batch.id,
                product_id=batch.product_id,
                batch_number=batch.batch_number,
                manufacture_date=batch.manufacture_date,
                expiry_date=batch.expiry_date,
                is_active=batch.is_active,
                quantity_on_hand=bal.quantity_on_hand if bal else _ZERO_QTY,
                reserved_quantity=bal.reserved_quantity if bal else _ZERO_QTY,
                weighted_avg_cost=bal.weighted_avg_cost if bal else _ZERO_PRICE,
                total_inventory_value=bal.total_inventory_value if bal else _ZERO_VALUE,
                created_at=batch.created_at,
            )
        )
    return results


def list_product_movements(db: Session, product_id: uuid.UUID) -> list[StockMovementResponse]:
    """Return immutable stock ledger movements for a product."""
    if InventoryRepository.get_product(db, product_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    rows = InventoryRepository.list_stock_movements(db, product_id)
    return [
        StockMovementResponse(
            id=row.id,
            product_id=row.product_id,
            batch_id=row.batch_id,
            batch_number=row.batch.batch_number if row.batch else None,
            movement_type=row.movement_type,
            entered_qty=row.entered_qty,
            entered_uom=row.entered_uom,
            uom_factor=row.uom_factor,
            quantity_delta=row.quantity_delta,
            unit_cost=row.unit_cost,
            total_cost=row.total_cost,
            balance_qty_after=row.balance_qty_after,
            wac_after=row.wac_after,
            balance_value_after=row.balance_value_after,
            reference_type=row.reference_type,
            reference_id=row.reference_id,
            reference_number=row.reference_number,
            notes=row.notes,
            created_at=row.created_at,
        )
        for row in rows
    ]


def list_product_price_history(
    db: Session,
    product_id: uuid.UUID,
) -> ProductPriceHistoryResponse:
    """Return catalog selling price history and supplier purchase price history."""
    if InventoryRepository.get_product(db, product_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found.")
    selling_rows = InventoryRepository.list_selling_price_history(db, product_id)
    supplier_rows = PurchasingRepository.list_supplier_price_history(db, product_id=product_id)
    return ProductPriceHistoryResponse(
        selling_history=[SellingPriceHistoryResponse.model_validate(r) for r in selling_rows],
        supplier_history=[
            SupplierPriceHistoryItemResponse(
                id=r.id,
                supplier_id=r.supplier_id,
                supplier_name=r.supplier.name if r.supplier else "Unknown",
                uom_name=r.uom_name,
                purchase_price=r.purchase_price,
                source_type=r.source_type,
                source_id=r.source_id,
                created_at=r.created_at,
            )
            for r in supplier_rows
        ],
    )


def set_product_status(
    db: Session,
    *,
    product_id: uuid.UUID,
    is_active: bool,
    current_user: User,
) -> ProductResponse:
    """Activate or deactivate a product cleanly while keeping historical references intact."""
    product = db.scalar(select(Product).where(Product.id == product_id).with_for_update(of=Product))
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )

    before_active = product.is_active
    product.is_active = is_active
    product.updated_by_user_id = current_user.id
    db.flush()

    action = "PRODUCT_ACTIVATED" if is_active else "PRODUCT_DEACTIVATED"
    db.add(
        AuditLog(
            user_id=current_user.id,
            action=action,
            entity_type="products",
            entity_id=product.id,
            before_data={"is_active": before_active},
            after_data={"is_active": product.is_active},
        )
    )
    db.commit()
    db.refresh(product)
    return serialize_product(product)


def _has_historical_references(db: Session, product: Product) -> bool:
    """Check stock balance history and any FK tables referencing products.id."""
    balance = product.inventory_balance
    if balance is not None and (
        balance.quantity_on_hand > _ZERO_QTY or balance.last_movement_at is not None
    ):
        return True

    fk_rows = db.execute(
        text(
            """
            SELECT conrelid::regclass::text AS referencing_table,
                   att.attname AS column_name
            FROM pg_constraint con
            JOIN pg_attribute att
              ON att.attrelid = con.conrelid
             AND att.attnum = ANY (con.conkey)
            WHERE con.contype = 'f'
              AND con.confrelid = 'products'::regclass
            """
        )
    ).all()

    ignored_tables = {"inventory_balances", "product_uom_conversions", "public.inventory_balances", "public.product_uom_conversions"}
    for table_name, col_name in fk_rows:
        if table_name in ignored_tables:
            continue
        exists_flag = db.execute(
            text(f"SELECT 1 FROM {table_name} WHERE {col_name} = :pid LIMIT 1"),
            {"pid": product.id},
        ).scalar()
        if exists_flag is not None:
            return True
    return False


def delete_product(
    db: Session,
    *,
    product_id: uuid.UUID,
    current_user: User,
) -> None:
    """Reject deletion for referenced products and guide callers to deactivation."""
    product = db.scalar(select(Product).where(Product.id == product_id).with_for_update(of=Product))
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )

    if _has_historical_references(db, product):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Products referenced by historical transactions or stock balances cannot be deleted. "
                "Deactivate the product instead."
            ),
        )

    snapshot = _product_snapshot(product)
    if product.inventory_balance is not None:
        db.delete(product.inventory_balance)
    for conv in list(product.uom_conversions):
        db.delete(conv)
    db.flush()
    db.delete(product)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="PRODUCT_DELETED",
            entity_type="products",
            entity_id=product_id,
            before_data=snapshot,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Products referenced by historical transactions cannot be deleted. "
                "Deactivate the product instead."
            ),
        ) from exc
