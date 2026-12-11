"""Purchasing API endpoints: Suppliers, Supplier Products, Purchase Orders, and GRNs."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.accounting import BankAccountResponse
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
from app.schemas.purchasing_ap import (
    PurchaseReturnCreate,
    PurchaseReturnListResponse,
    PurchaseReturnResponse,
    PurchaseReturnReverseRequest,
    SupplierBillCreate,
    SupplierBillFromGrnCreate,
    SupplierBillListResponse,
    SupplierBillResponse,
    SupplierBillReverseRequest,
    SupplierPaymentAllocateRequest,
    SupplierPaymentCreate,
    SupplierPaymentListResponse,
    SupplierPaymentResponse,
    SupplierPaymentReverseRequest,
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
from app.services.accounting import list_bank_accounts
from app.services.purchasing_ap import (
    allocate_supplier_payment,
    create_purchase_return,
    create_supplier_bill,
    create_supplier_bill_from_grn,
    create_supplier_payment,
    delete_draft_supplier_bill,
    get_purchase_return,
    get_supplier_bill,
    get_supplier_payment,
    list_purchase_returns,
    list_supplier_bills,
    list_supplier_payments,
    post_draft_supplier_bill,
    reverse_purchase_return,
    reverse_supplier_bill,
    reverse_supplier_payment,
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


# ---------------------------------------------------------------------------
# Supplier Bills (Clearing GRNI into Accounts Payable)
# ---------------------------------------------------------------------------


@router.get("/bills", response_model=SupplierBillListResponse, summary="List supplier bills")
def read_supplier_bills(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    supplier_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    payment_status: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SupplierBillListResponse:
    return list_supplier_bills(
        db,
        supplier_id=supplier_id,
        status_filter=status_filter,
        payment_status=payment_status,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/bills/{bill_id}", response_model=SupplierBillResponse, summary="Get supplier bill detail")
def read_supplier_bill(
    bill_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierBillResponse:
    return get_supplier_bill(db, bill_id)


@router.post(
    "/bills",
    response_model=SupplierBillResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create supplier bill (clears GRNI into Accounts Payable without double-counting stock)",
)
def create_supplier_bill_route(
    payload: SupplierBillCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "bill"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> SupplierBillResponse:
    return create_supplier_bill(db, payload=payload, current_user=current_user, header_idempotency_key=idempotency_key)


@router.post(
    "/grns/{grn_id}/bill",
    response_model=SupplierBillResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Convert a posted GRN directly into a Supplier Bill",
)
def create_bill_from_grn_route(
    grn_id: uuid.UUID,
    payload: SupplierBillFromGrnCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "bill"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> SupplierBillResponse:
    return create_supplier_bill_from_grn(
        db,
        grn_id=grn_id,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/bills/{bill_id}/post", response_model=SupplierBillResponse, summary="Post draft supplier bill")
def post_supplier_bill_route(
    bill_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("purchasing", "bill"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierBillResponse:
    return post_draft_supplier_bill(db, bill_id=bill_id, current_user=current_user)


@router.delete(
    "/bills/{bill_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a DRAFT supplier bill",
)
def delete_supplier_bill_route(
    bill_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("purchasing", "bill"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_draft_supplier_bill(db, bill_id=bill_id, current_user=current_user)


@router.post("/bills/{bill_id}/reverse", response_model=SupplierBillResponse, summary="Reverse posted supplier bill")
def reverse_supplier_bill_route(
    bill_id: uuid.UUID,
    payload: SupplierBillReverseRequest,
    current_user: Annotated[User, Depends(require_permission("purchasing", "bill"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierBillResponse:
    return reverse_supplier_bill(db, bill_id=bill_id, payload=payload, current_user=current_user)


# ---------------------------------------------------------------------------
# Supplier Payments & Advances
# ---------------------------------------------------------------------------


@router.get("/payments", response_model=SupplierPaymentListResponse, summary="List supplier payments & advances")
def read_supplier_payments(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    supplier_id: uuid.UUID | None = Query(default=None),
    has_unallocated_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SupplierPaymentListResponse:
    return list_supplier_payments(
        db,
        supplier_id=supplier_id,
        has_unallocated_only=has_unallocated_only,
        page=page,
        page_size=page_size,
    )


@router.get("/payments/{payment_id}", response_model=SupplierPaymentResponse, summary="Get supplier payment detail")
def read_supplier_payment(
    payment_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierPaymentResponse:
    return get_supplier_payment(db, payment_id)


@router.post(
    "/payments",
    response_model=SupplierPaymentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record supplier payment and/or supplier advance",
)
def create_supplier_payment_route(
    payload: SupplierPaymentCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "pay"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> SupplierPaymentResponse:
    return create_supplier_payment(db, payload=payload, current_user=current_user, header_idempotency_key=idempotency_key)


@router.post(
    "/payments/{payment_id}/allocate",
    response_model=SupplierPaymentResponse,
    summary="Allocate unallocated supplier advance onto posted supplier bills",
)
def allocate_supplier_payment_route(
    payment_id: uuid.UUID,
    payload: SupplierPaymentAllocateRequest,
    current_user: Annotated[User, Depends(require_permission("purchasing", "pay"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> SupplierPaymentResponse:
    return allocate_supplier_payment(
        db,
        payment_id=payment_id,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post(
    "/payments/{payment_id}/reverse",
    response_model=SupplierPaymentResponse,
    summary="Reverse posted supplier payment or advance",
)
def reverse_supplier_payment_route(
    payment_id: uuid.UUID,
    payload: SupplierPaymentReverseRequest,
    current_user: Annotated[User, Depends(require_permission("purchasing", "pay"))],
    db: Annotated[Session, Depends(get_db)],
) -> SupplierPaymentResponse:
    return reverse_supplier_payment(db, payment_id=payment_id, payload=payload, current_user=current_user)


# ---------------------------------------------------------------------------
# Purchase Returns & Debit Notes
# ---------------------------------------------------------------------------


@router.get("/returns", response_model=PurchaseReturnListResponse, summary="List purchase returns & debit notes")
def read_purchase_returns(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    supplier_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PurchaseReturnListResponse:
    return list_purchase_returns(db, supplier_id=supplier_id, status_filter=status_filter, page=page, page_size=page_size)


@router.get("/returns/{return_id}", response_model=PurchaseReturnResponse, summary="Get purchase return detail")
def read_purchase_return(
    return_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseReturnResponse:
    return get_purchase_return(db, return_id)


@router.post(
    "/returns",
    response_model=PurchaseReturnResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create and post a purchase return & debit note",
)
def create_purchase_return_route(
    payload: PurchaseReturnCreate,
    current_user: Annotated[User, Depends(require_permission("purchasing", "return"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> PurchaseReturnResponse:
    return create_purchase_return(db, payload=payload, current_user=current_user, header_idempotency_key=idempotency_key)


@router.post(
    "/returns/{return_id}/reverse",
    response_model=PurchaseReturnResponse,
    summary="Controlled reversal of a posted purchase return",
)
def reverse_purchase_return_route(
    return_id: uuid.UUID,
    payload: PurchaseReturnReverseRequest,
    current_user: Annotated[User, Depends(require_permission("purchasing", "return"))],
    db: Annotated[Session, Depends(get_db)],
) -> PurchaseReturnResponse:
    return reverse_purchase_return(db, return_id=return_id, payload=payload, current_user=current_user)


@router.get(
    "/bank-accounts",
    response_model=list[BankAccountResponse],
    summary="List configured bank accounts for supplier payments",
)
def read_purchasing_bank_accounts(
    _user: Annotated[User, Depends(require_permission("purchasing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[BankAccountResponse]:
    return list_bank_accounts(db)
