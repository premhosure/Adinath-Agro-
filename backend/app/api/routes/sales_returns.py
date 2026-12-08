"""Sales Return and Customer Refund FastAPI routes under /api/billing/returns."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.sales_return import (
    CustomerRefundCreate,
    CustomerRefundResponse,
    InvoiceReturnEligibilityResponse,
    SalesReturnCreate,
    SalesReturnListResponse,
    SalesReturnPostRequest,
    SalesReturnResponse,
    SalesReturnReverseRequest,
)
from app.services.sales_return import (
    create_customer_refund,
    create_sales_return,
    get_invoice_return_eligibility,
    get_sales_return,
    list_sales_returns,
    post_sales_return,
    reverse_sales_return,
)

router = APIRouter(prefix="/billing", tags=["sales_returns"])


@router.get("/returns", response_model=SalesReturnListResponse)
def list_sales_returns_endpoint(
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    customer_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    refund_status: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> SalesReturnListResponse:
    return list_sales_returns(
        db,
        q=q,
        customer_id=customer_id,
        status_filter=status_filter,
        refund_status=refund_status,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/returns/eligible-invoices/{invoice_id}",
    response_model=InvoiceReturnEligibilityResponse,
)
def get_invoice_return_eligibility_endpoint(
    invoice_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> InvoiceReturnEligibilityResponse:
    return get_invoice_return_eligibility(db, invoice_id=invoice_id)


@router.post("/returns", response_model=SalesReturnResponse, status_code=status.HTTP_201_CREATED)
def create_sales_return_endpoint(
    payload: SalesReturnCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "return_create"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SalesReturnResponse:
    return create_sales_return(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.get("/returns/{return_id}", response_model=SalesReturnResponse)
def get_sales_return_endpoint(
    return_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("billing", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> SalesReturnResponse:
    return get_sales_return(db, return_id=return_id)


@router.post("/returns/{return_id}/post", response_model=SalesReturnResponse)
def post_sales_return_endpoint(
    return_id: uuid.UUID,
    payload: SalesReturnPostRequest,
    current_user: Annotated[User, Depends(require_permission("billing", "return_post"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> SalesReturnResponse:
    return post_sales_return(
        db,
        return_id=return_id,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/returns/{return_id}/reverse", response_model=SalesReturnResponse)
def reverse_sales_return_endpoint(
    return_id: uuid.UUID,
    payload: SalesReturnReverseRequest,
    current_user: Annotated[User, Depends(require_permission("billing", "reverse"))],
    db: Annotated[Session, Depends(get_db)],
) -> SalesReturnResponse:
    return reverse_sales_return(
        db,
        return_id=return_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/refunds", response_model=CustomerRefundResponse, status_code=status.HTTP_201_CREATED)
def create_customer_refund_endpoint(
    payload: CustomerRefundCreate,
    current_user: Annotated[User, Depends(require_permission("billing", "refund"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CustomerRefundResponse:
    return create_customer_refund(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )
