"""Operating Expenses API routes: Categories, Vouchers, Payments, Reversals, and Print."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.expense import (
    ExpenseCategoryCreate,
    ExpenseCategoryResponse,
    ExpenseCategoryUpdate,
    ExpenseCreate,
    ExpenseDetailResponse,
    ExpenseListResponse,
    ExpensePaymentCreate,
    ExpensePaymentResponse,
    ExpensePostRequest,
    ExpensePrintResponse,
    ExpenseResponse,
    ExpenseReverseRequest,
    ExpenseUpdate,
)
from app.services.expense import (
    approve_expense,
    create_expense,
    create_expense_category,
    create_expense_payment,
    delete_draft_expense,
    delete_expense_category,
    get_expense,
    get_expense_print_data,
    list_expense_categories,
    list_expenses,
    post_expense,
    reverse_expense,
    reverse_expense_payment,
    update_draft_expense,
    update_expense_category,
)

router = APIRouter(prefix="/expenses", tags=["expenses"])


# ---------------------------------------------------------------------------
# Expense Categories
# ---------------------------------------------------------------------------


@router.get("/categories", response_model=list[ExpenseCategoryResponse])
def list_expense_categories_endpoint(
    _user: Annotated[User, Depends(require_permission("expenses", "view"))],
    db: Annotated[Session, Depends(get_db)],
    is_active: bool | None = None,
) -> list[ExpenseCategoryResponse]:
    return list_expense_categories(db, is_active=is_active)


@router.post(
    "/categories",
    response_model=ExpenseCategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_expense_category_endpoint(
    payload: ExpenseCategoryCreate,
    current_user: Annotated[User, Depends(require_permission("expenses", "category_manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseCategoryResponse:
    return create_expense_category(db, payload=payload, current_user=current_user)


@router.patch("/categories/{category_id}", response_model=ExpenseCategoryResponse)
def update_expense_category_endpoint(
    category_id: uuid.UUID,
    payload: ExpenseCategoryUpdate,
    current_user: Annotated[User, Depends(require_permission("expenses", "category_manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseCategoryResponse:
    return update_expense_category(
        db, category_id=category_id, payload=payload, current_user=current_user
    )


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense_category_endpoint(
    category_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("expenses", "category_manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_expense_category(db, category_id=category_id, current_user=current_user)


# ---------------------------------------------------------------------------
# Expense Payments
# ---------------------------------------------------------------------------


@router.post(
    "/payments",
    response_model=ExpensePaymentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_expense_payment_endpoint(
    payload: ExpensePaymentCreate,
    current_user: Annotated[User, Depends(require_permission("expenses", "pay"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ExpensePaymentResponse:
    return create_expense_payment(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/payments/{payment_id}/reverse", response_model=ExpensePaymentResponse)
def reverse_expense_payment_endpoint(
    payment_id: uuid.UUID,
    payload: ExpenseReverseRequest,
    current_user: Annotated[User, Depends(require_permission("expenses", "reverse"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpensePaymentResponse:
    return reverse_expense_payment(
        db, payment_id=payment_id, reason=payload.reason, current_user=current_user
    )


# ---------------------------------------------------------------------------
# Operating Expense Vouchers
# ---------------------------------------------------------------------------


@router.get("", response_model=ExpenseListResponse)
def list_expenses_endpoint(
    _user: Annotated[User, Depends(require_permission("expenses", "view"))],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    category_id: uuid.UUID | None = None,
    paid_to: str | None = None,
    payment_mode: str | None = None,
    payment_status: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> ExpenseListResponse:
    return list_expenses(
        db,
        q=q,
        category_id=category_id,
        paid_to=paid_to,
        payment_mode=payment_mode,
        payment_status=payment_status,
        status_filter=status_filter,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ExpenseDetailResponse, status_code=status.HTTP_201_CREATED)
def create_expense_endpoint(
    payload: ExpenseCreate,
    current_user: Annotated[User, Depends(require_permission("expenses", "create"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ExpenseDetailResponse:
    return create_expense(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.get("/{expense_id}", response_model=ExpenseDetailResponse)
def get_expense_endpoint(
    expense_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("expenses", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseDetailResponse:
    return get_expense(db, expense_id=expense_id)


@router.patch("/{expense_id}", response_model=ExpenseDetailResponse)
def update_draft_expense_endpoint(
    expense_id: uuid.UUID,
    payload: ExpenseUpdate,
    current_user: Annotated[User, Depends(require_permission("expenses", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseDetailResponse:
    return update_draft_expense(
        db, expense_id=expense_id, payload=payload, current_user=current_user
    )


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_draft_expense_endpoint(
    expense_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("expenses", "create"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_draft_expense(db, expense_id=expense_id, current_user=current_user)


@router.post("/{expense_id}/approve", response_model=ExpenseResponse)
def approve_expense_endpoint(
    expense_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("expenses", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseResponse:
    return approve_expense(db, expense_id=expense_id, current_user=current_user)


@router.post("/{expense_id}/post", response_model=ExpenseResponse)
def post_expense_endpoint(
    expense_id: uuid.UUID,
    payload: ExpensePostRequest,
    current_user: Annotated[User, Depends(require_permission("expenses", "post"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ExpenseResponse:
    return post_expense(
        db,
        expense_id=expense_id,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/{expense_id}/reverse", response_model=ExpenseResponse)
def reverse_expense_endpoint(
    expense_id: uuid.UUID,
    payload: ExpenseReverseRequest,
    current_user: Annotated[User, Depends(require_permission("expenses", "reverse"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpenseResponse:
    return reverse_expense(
        db, expense_id=expense_id, payload=payload, current_user=current_user
    )


@router.get("/{expense_id}/print", response_model=ExpensePrintResponse)
def get_expense_print_endpoint(
    expense_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("expenses", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ExpensePrintResponse:
    return get_expense_print_data(db, expense_id=expense_id)
