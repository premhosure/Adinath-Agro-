"""Billing API endpoints: ShopSettings, Customers, Sales Invoices, Deliveries, and Receipts."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Body, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.billing import (
    BillingProductSearchItem,
    ConfirmReceiptSettlementRequest,
    CustomerCreate,
    CustomerHistoryResponse,
    CustomerListResponse,
    CustomerReceiptAllocateRequest,
    CustomerReceiptCreate,
    CustomerReceiptListResponse,
    CustomerReceiptResponse,
    CustomerResponse,
    CustomerUpdate,
    InvoicePrintResponse,
    SalesDeliveryCreate,
    SalesDeliveryResponse,
    SalesInvoiceCreate,
    SalesInvoiceListResponse,
    SalesInvoicePostRequest,
    SalesInvoiceResponse,
    SalesInvoiceReverseRequest,
    SalesInvoiceUpdate,
    ShopSettingsResponse,
    ShopSettingsUpdate,
    SplitPaymentCreate,
)
from app.schemas.settings_validation import SettingsValidationResponse
from app.services.billing import (
    allocate_customer_advance,
    confirm_receipt_settlement,
    create_customer,
    create_delivery,
    create_invoice,
    create_receipt,
    delete_draft_invoice,
    get_customer,
    get_customer_history,
    get_invoice,
    get_invoice_print_data,
    get_shop_settings,
    list_customers,
    list_deliveries,
    list_invoices,
    list_receipts,
    post_invoice,
    record_split_payment,
    reverse_invoice,
    search_billing_products,
    update_customer,
    update_draft_invoice,
    update_shop_settings,
)
from app.services.settings_validation import validate_settings_configuration

router = APIRouter(prefix="/billing", tags=["billing"])


# ---------------------------------------------------------------------------
# Shop & Invoice Settings
# ---------------------------------------------------------------------------


@router.get("/shop-settings", response_model=ShopSettingsResponse)
def get_shop_settings_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ShopSettingsResponse:
    return get_shop_settings(db)


@router.put("/shop-settings", response_model=ShopSettingsResponse)
def update_shop_settings_endpoint(
    payload: ShopSettingsUpdate,
    current_user: Annotated[User, Depends(require_permission("settings", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ShopSettingsResponse:
    return update_shop_settings(db, payload=payload, current_user=current_user)


@router.get("/shop-settings/validation", response_model=SettingsValidationResponse)
def validate_shop_settings_endpoint(
    _user: Annotated[User, Depends(require_permission("settings", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> SettingsValidationResponse:
    """Validate all Shop, Invoice, GST, Fiscal Year, Payment Mode, and GL settings."""
    return validate_settings_configuration(db)


# ---------------------------------------------------------------------------
# Billing Product Search
# ---------------------------------------------------------------------------


@router.get("/products", response_model=list[BillingProductSearchItem])
def search_billing_products_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    limit: int = Query(default=30, ge=1, le=100),
) -> list[BillingProductSearchItem]:
    return search_billing_products(db, q=q, limit=limit)


# ---------------------------------------------------------------------------
# Customer Management
# ---------------------------------------------------------------------------


@router.get("/customers", response_model=CustomerListResponse)
def list_customers_endpoint(
    _user: Annotated[User, Depends(require_permission("customers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    category: str | None = None,
    is_active: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> CustomerListResponse:
    return list_customers(
        db,
        q=q,
        category=category,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer_endpoint(
    payload: CustomerCreate,
    current_user: Annotated[User, Depends(require_permission("customers", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> CustomerResponse:
    return create_customer(db, payload=payload, current_user=current_user)


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
def get_customer_endpoint(
    customer_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("customers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> CustomerResponse:
    return get_customer(db, customer_id=customer_id)


@router.patch("/customers/{customer_id}", response_model=CustomerResponse)
def update_customer_endpoint(
    customer_id: uuid.UUID,
    payload: CustomerUpdate,
    current_user: Annotated[User, Depends(require_permission("customers", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> CustomerResponse:
    return update_customer(db, customer_id=customer_id, payload=payload, current_user=current_user)


@router.get("/customers/{customer_id}/history", response_model=CustomerHistoryResponse)
def get_customer_history_endpoint(
    customer_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("customers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> CustomerHistoryResponse:
    return get_customer_history(db, customer_id=customer_id)


# ---------------------------------------------------------------------------
# Sales Invoices
# ---------------------------------------------------------------------------


@router.get("/invoices", response_model=SalesInvoiceListResponse)
def list_invoices_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    customer_id: uuid.UUID | None = None,
    financial_status: str | None = None,
    payment_status: str | None = None,
    delivery_status: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> SalesInvoiceListResponse:
    return list_invoices(
        db,
        q=q,
        customer_id=customer_id,
        financial_status=financial_status,
        payment_status=payment_status,
        delivery_status=delivery_status,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )


@router.post("/invoices", response_model=SalesInvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_invoice_endpoint(
    payload: SalesInvoiceCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "create"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SalesInvoiceResponse:
    return create_invoice(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.get("/invoices/{invoice_id}", response_model=SalesInvoiceResponse)
def get_invoice_endpoint(
    invoice_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> SalesInvoiceResponse:
    return get_invoice(db, invoice_id=invoice_id)


@router.patch("/invoices/{invoice_id}", response_model=SalesInvoiceResponse)
def update_draft_invoice_endpoint(
    invoice_id: uuid.UUID,
    payload: SalesInvoiceUpdate,
    current_user: Annotated[User, Depends(require_permission("billing", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> SalesInvoiceResponse:
    return update_draft_invoice(db, invoice_id=invoice_id, payload=payload, current_user=current_user)


@router.delete("/invoices/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_draft_invoice_endpoint(
    invoice_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("billing", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_draft_invoice(db, invoice_id=invoice_id, current_user=current_user)


@router.post("/invoices/{invoice_id}/post", response_model=SalesInvoiceResponse)
def post_invoice_endpoint(
    invoice_id: uuid.UUID,
    payload: SalesInvoicePostRequest,
    current_user: Annotated[User, Depends(require_permission("billing", "post"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SalesInvoiceResponse:
    return post_invoice(
        db,
        invoice_id=invoice_id,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/invoices/{invoice_id}/reverse", response_model=SalesInvoiceResponse)
def reverse_invoice_endpoint(
    invoice_id: uuid.UUID,
    payload: SalesInvoiceReverseRequest,
    current_user: Annotated[User, Depends(require_permission("billing", "reverse"))],
    db: Annotated[Session, Depends(get_db)],
) -> SalesInvoiceResponse:
    return reverse_invoice(db, invoice_id=invoice_id, payload=payload, current_user=current_user)


@router.get("/invoices/{invoice_id}/print", response_model=InvoicePrintResponse)
def get_invoice_print_endpoint(
    invoice_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> InvoicePrintResponse:
    return get_invoice_print_data(db, invoice_id=invoice_id)


# ---------------------------------------------------------------------------
# Progressive Deliveries
# ---------------------------------------------------------------------------


@router.get("/deliveries", response_model=list[SalesDeliveryResponse])
def list_deliveries_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    invoice_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
) -> list[SalesDeliveryResponse]:
    return list_deliveries(db, invoice_id=invoice_id, customer_id=customer_id)


@router.post("/deliveries", response_model=SalesDeliveryResponse, status_code=status.HTTP_201_CREATED)
def create_delivery_endpoint(
    payload: SalesDeliveryCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "deliver"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SalesDeliveryResponse:
    return create_delivery(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


# ---------------------------------------------------------------------------
# Customer Receipts & Split Payments
# ---------------------------------------------------------------------------


@router.get("/receipts", response_model=CustomerReceiptListResponse)
def list_receipts_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    customer_id: uuid.UUID | None = None,
    payment_mode: str | None = None,
    settlement_status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> CustomerReceiptListResponse:
    return list_receipts(
        db,
        customer_id=customer_id,
        payment_mode=payment_mode,
        settlement_status=settlement_status,
        page=page,
        page_size=page_size,
    )


@router.post("/receipts", response_model=CustomerReceiptResponse, status_code=status.HTTP_201_CREATED)
def create_receipt_endpoint(
    payload: CustomerReceiptCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "receipt"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CustomerReceiptResponse:
    return create_receipt(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/receipts/split", response_model=list[CustomerReceiptResponse], status_code=status.HTTP_201_CREATED)
def record_split_payment_endpoint(
    payload: SplitPaymentCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "receipt"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> list[CustomerReceiptResponse]:
    return record_split_payment(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/receipts/{receipt_id}/confirm", response_model=CustomerReceiptResponse)
def confirm_receipt_settlement_endpoint(
    receipt_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("billing", "confirm_settlement"))],
    db: Annotated[Session, Depends(get_db)],
    payload: ConfirmReceiptSettlementRequest | None = Body(default=None),
) -> CustomerReceiptResponse:
    return confirm_receipt_settlement(db, receipt_id=receipt_id, current_user=current_user, payload=payload)


@router.post("/receipts/{receipt_id}/allocate", response_model=CustomerReceiptResponse)
def allocate_customer_advance_endpoint(
    receipt_id: uuid.UUID,
    payload: CustomerReceiptAllocateRequest,
    current_user: Annotated[User, Depends(require_permission("billing", "receipt"))],
    db: Annotated[Session, Depends(get_db)],
) -> CustomerReceiptResponse:
    return allocate_customer_advance(
        db,
        receipt_id=receipt_id,
        payload=payload,
        current_user=current_user,
    )
