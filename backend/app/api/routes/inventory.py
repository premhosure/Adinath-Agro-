"""Inventory category, product, batch, stock movement, and price history endpoints."""

from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.inventory import (
    ProductBatchResponse,
    ProductCategoryCreate,
    ProductCategoryResponse,
    ProductCategoryUpdate,
    ProductCreate,
    ProductListResponse,
    ProductPriceHistoryResponse,
    ProductResponse,
    ProductStatusUpdate,
    ProductUpdate,
    StockMovementResponse,
)
from app.services.inventory import (
    StockStatusFilter,
    create_category,
    create_product,
    delete_category,
    delete_product,
    get_category,
    get_product,
    list_categories,
    list_product_batches,
    list_product_movements,
    list_product_price_history,
    list_products,
    set_product_status,
    update_category,
    update_product,
)

router = APIRouter(prefix="/inventory", tags=["inventory"])


@router.get(
    "/categories",
    response_model=list[ProductCategoryResponse],
    status_code=status.HTTP_200_OK,
    summary="List product categories",
)
def read_categories(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    is_active: bool | None = Query(default=None),
) -> list[ProductCategoryResponse]:
    """List product categories optionally filtered by active flag."""
    return list_categories(db, is_active=is_active)


@router.get(
    "/categories/{category_id}",
    response_model=ProductCategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get product category details",
)
def read_category_detail(
    category_id: uuid.UUID,
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductCategoryResponse:
    """Fetch a single product category by ID."""
    return get_category(db, category_id)


@router.post(
    "/categories",
    response_model=ProductCategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create product category",
)
def create_product_category(
    payload: ProductCategoryCreate,
    current_user: Annotated[User, Depends(require_permission("categories", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductCategoryResponse:
    """Create a new product category."""
    return create_category(db, payload=payload, current_user=current_user)


@router.patch(
    "/categories/{category_id}",
    response_model=ProductCategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Edit product category",
)
def edit_product_category(
    category_id: uuid.UUID,
    payload: ProductCategoryUpdate,
    current_user: Annotated[User, Depends(require_permission("categories", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductCategoryResponse:
    """Update a category's name, description, or active status."""
    return update_category(
        db,
        category_id=category_id,
        payload=payload,
        current_user=current_user,
    )


@router.delete(
    "/categories/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete unused product category",
)
def remove_product_category(
    category_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("categories", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    """Delete an unreferenced product category (blocks if referenced by products)."""
    delete_category(db, category_id=category_id, current_user=current_user)


@router.get(
    "/products",
    response_model=ProductListResponse,
    status_code=status.HTTP_200_OK,
    summary="Search and list inventory products",
)
def read_products(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    search: str | None = Query(default=None, max_length=120),
    category_id: uuid.UUID | None = Query(default=None),
    item_type: Literal["goods", "service"] | None = Query(default=None),
    stock_status: StockStatusFilter = Query(default="all"),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> ProductListResponse:
    """Search by product name or category, filter, and paginate products."""
    return list_products(
        db,
        search=search,
        category_id=category_id,
        item_type=item_type,
        stock_status=stock_status,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/products/{product_id}",
    response_model=ProductResponse,
    status_code=status.HTTP_200_OK,
    summary="Get product details",
)
def read_product_detail(
    product_id: uuid.UUID,
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductResponse:
    """Fetch a single product by ID."""
    return get_product(db, product_id)


@router.get(
    "/products/{product_id}/batches",
    response_model=list[ProductBatchResponse],
    status_code=status.HTTP_200_OK,
    summary="List product batches and batch balances",
)
def read_product_batches(
    product_id: uuid.UUID,
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[ProductBatchResponse]:
    """List physical batches with quantity on hand and expiry dates."""
    return list_product_batches(db, product_id)


@router.get(
    "/products/{product_id}/movements",
    response_model=list[StockMovementResponse],
    status_code=status.HTTP_200_OK,
    summary="List immutable stock movements",
)
def read_product_movements(
    product_id: uuid.UUID,
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[StockMovementResponse]:
    """Return immutable stock ledger entries for a product."""
    return list_product_movements(db, product_id)


@router.get(
    "/products/{product_id}/price-history",
    response_model=ProductPriceHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="List selling and supplier price history",
)
def read_product_price_history(
    product_id: uuid.UUID,
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductPriceHistoryResponse:
    """Return historical catalog selling price updates and supplier purchase rates."""
    return list_product_price_history(db, product_id)


@router.post(
    "/products",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create product",
)
def create_inventory_product(
    payload: ProductCreate,
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductResponse:
    """Create a product without fabricating opening stock."""
    return create_product(db, payload=payload, current_user=current_user)


@router.patch(
    "/products/{product_id}",
    response_model=ProductResponse,
    status_code=status.HTTP_200_OK,
    summary="Edit product details",
)
def edit_inventory_product(
    product_id: uuid.UUID,
    payload: ProductUpdate,
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductResponse:
    """Update product attributes and record selling price history in PostgreSQL."""
    return update_product(
        db,
        product_id=product_id,
        payload=payload,
        current_user=current_user,
    )


@router.patch(
    "/products/{product_id}/status",
    response_model=ProductResponse,
    status_code=status.HTTP_200_OK,
    summary="Activate or deactivate product",
)
def toggle_inventory_product_status(
    product_id: uuid.UUID,
    payload: ProductStatusUpdate,
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> ProductResponse:
    """Toggle a product's active catalog status."""
    return set_product_status(
        db,
        product_id=product_id,
        is_active=payload.is_active,
        current_user=current_user,
    )


@router.delete(
    "/products/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete unreferenced product",
)
def remove_inventory_product(
    product_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("categories", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    """Delete an unreferenced zero-stock product (blocks historical references with 409)."""
    delete_product(db, product_id=product_id, current_user=current_user)
