"""Purchasing API endpoints: Suppliers, Supplier Products, Purchase Orders, and GRNs."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.inventory import SupplierPriceHistoryItemResponse
from app.schemas.purchasing import (
    GrnCreate,
    GrnListResponse,
    GrnResponse,
    PurchaseOrderCancelRequest,
    PurchaseOrderCreate,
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
from app.services.purchasing import (
    approve_purchase_order,
    associate_supplier_product,
    cancel_purchase_order,
    close_purchase_order,
    create_purchase_order,
    create_supplier,
    delete_draft_purchase_order,
    get_grn,
    get_purchase_order,
    get_supplier,
    list_grns,
    list_purchase_orders,
    list_supplier_price_history_api,
    list_supplier_products,
    list_suppliers,
    post_goods_receipt,
    update_purchase_order,
    update_supplier,
)

router = APIRouter(prefix="/purchasing", tags=["purchasing"])


# Suppliers
@router.get("/suppliers", response_model=SupplierListResponse, summary="List and search suppliers")
def read_suppliers(
    _user: Annotated[User, Depends(require_permission("suppliers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    search: str | None = Query(default=None, max_length=120),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SupplierListResponse:
    return list_suppliers(db, search=search, is_active=is_active, page=page, page_size=page_size)


@router.get("/suppliers/{supplier_id}", response_model=SupplierResponse, summary="Get supplier detail")
def read_supplier_detail(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("suppliers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierResponse:
    return get_supplier(db, supplier_id)


@router.post(
    "/suppliers",
    response_model=SupplierResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create supplier",
)
def add_supplier(
    payload: SupplierCreate,
    current_user: Annotated[User, Depends(require_permission("suppliers", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierResponse:
    return create_supplier(db, payload=payload, current_user=current_user)


@router.patch("/suppliers/{supplier_id}", response_model=SupplierResponse, summary="Edit supplier")
def edit_supplier(
    supplier_id: uuid.UUID,
    payload: SupplierUpdate,
    current_user: Annotated[User, Depends(require_permission("suppliers", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierResponse:
    return update_supplier(db, supplier_id=supplier_id, payload=payload, current_user=current_user)


@router.get(
    "/suppliers/{supplier_id}/products",
    response_model=list[SupplierProductResponse],
    summary="List products supplied by supplier",
)
def read_supplier_products(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("suppliers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[SupplierProductResponse]:
    return list_supplier_products(db, supplier_id=supplier_id)


@router.get(
    "/products/{product_id}/suppliers",
    response_model=list[SupplierProductResponse],
    summary="List suppliers associated with a product",
)
def read_product_suppliers(
    product_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("suppliers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[SupplierProductResponse]:
    return list_supplier_products(db, product_id=product_id)


@router.post(
    "/suppliers/{supplier_id}/products",
    response_model=SupplierProductResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Associate supplier with product and agreed rate",
)
def link_supplier_product(
    supplier_id: uuid.UUID,
    payload: SupplierProductAssociateRequest,
    current_user: Annotated[User, Depends(require_permission("suppliers", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierProductResponse:
    return associate_supplier_product(
        db,
        supplier_id=supplier_id,
        payload=payload,
        current_user=current_user,
    )


@router.get(
    "/suppliers/{supplier_id}/price-history",
    response_model=list[SupplierPriceHistoryItemResponse],
    summary="List supplier purchase price history",
)
def read_supplier_price_history(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("suppliers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    product_id: uuid.UUID | None = Query(default=None),
) -> list[SupplierPriceHistoryItemResponse]:
    return list_supplier_price_history_api(db, supplier_id=supplier_id, product_id=product_id)


# Purchase Orders
@router.get("/purchase-orders", response_model=PurchaseOrderListResponse, summary="List purchase orders")
def read_purchase_orders(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    search: str | None = Query(default=None, max_length=120),
    status_filter: str | None = Query(default=None, alias="status"),
    supplier_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PurchaseOrderListResponse:
    return list_purchase_orders(
        db,
        search=search,
        status_filter=status_filter,
        supplier_id=supplier_id,
        page=page,
        page_size=page_size,
    )


@router.get("/purchase-orders/{po_id}", response_model=PurchaseOrderResponse, summary="Get purchase order detail")
def read_purchase_order_detail(
    po_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return get_purchase_order(db, po_id)


@router.post(
    "/purchase-orders",
    response_model=PurchaseOrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create draft purchase order",
)
def add_purchase_order(
    payload: PurchaseOrderCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return create_purchase_order(db, payload=payload, current_user=current_user)


@router.patch("/purchase-orders/{po_id}", response_model=PurchaseOrderResponse, summary="Edit draft PO")
def edit_purchase_order(
    po_id: uuid.UUID,
    payload: PurchaseOrderUpdate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return update_purchase_order(db, po_id=po_id, payload=payload, current_user=current_user)


@router.delete(
    "/purchase-orders/{po_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete draft PO",
)
def delete_draft_po_route(
    po_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("purchasing", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_draft_purchase_order(db, po_id=po_id, current_user=current_user)


@router.post("/purchase-orders/{po_id}/approve", response_model=PurchaseOrderResponse, summary="Approve PO")
def approve_po_route(
    po_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("purchasing", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return approve_purchase_order(db, po_id=po_id, current_user=current_user)


@router.post("/purchase-orders/{po_id}/cancel", response_model=PurchaseOrderResponse, summary="Cancel eligible PO")
def cancel_po_route(
    po_id: uuid.UUID,
    payload: PurchaseOrderCancelRequest,
    current_user: Annotated[User, Depends(require_permission("purchasing", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return cancel_purchase_order(db, po_id=po_id, payload=payload, current_user=current_user)


@router.post("/purchase-orders/{po_id}/close", response_model=PurchaseOrderResponse, summary="Close partially received PO")
def close_po_route(
    po_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("purchasing", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseOrderResponse:
    return close_purchase_order(db, po_id=po_id, current_user=current_user)


# Goods Receipt Notes (GRN)
@router.get("/grns", response_model=GrnListResponse, summary="List posted Goods Receipt Notes")
def read_grns(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    purchase_order_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> GrnListResponse:
    return list_grns(db, purchase_order_id=purchase_order_id, page=page, page_size=page_size)


@router.get("/grns/{grn_id}", response_model=GrnResponse, summary="Get GRN detail")
def read_grn_detail(
    grn_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> GrnResponse:
    return get_grn(db, grn_id)


@router.post(
    "/grns",
    response_model=GrnResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Receive goods against approved PO (updates stock, WAC, batch, and GRNI journal)",
)
def post_grn_route(
    payload: GrnCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "receive"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> GrnResponse:
    return post_goods_receipt(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )
