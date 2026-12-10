"""Inventory category, product, batch, stock movement, adjustment, expiry, import, and dashboard endpoints."""

from datetime import date
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Depends, File, Header, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.inventory import (
    CatalogImportCommitRequest,
    CatalogImportCommitResponse,
    CatalogImportHistoryResponse,
    CatalogImportPreviewRequest,
    CatalogImportPreviewResponse,
    ExpiryManagementResponse,
    InventoryDashboardResponse,
    LowStockListResponse,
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
    StockAdjustmentCreate,
    StockAdjustmentListResponse,
    StockAdjustmentResponse,
    StockAdjustmentReviewRequest,
    StockHistoryListResponse,
    StockMovementResponse,
)
from app.services.inventory_ops import (
    approve_stock_adjustment,
    cancel_stock_adjustment,
    create_stock_adjustment_request,
    get_inventory_dashboard,
    list_expiry_batches,
    list_global_stock_movements,
    list_low_stock_products,
    list_stock_adjustments,
    reject_stock_adjustment,
)
from app.services.product_import import (
    build_catalog_template_csv,
    build_catalog_template_xlsx,
    commit_catalog_import,
    list_catalog_import_history,
    parse_spreadsheet_to_catalog_rows,
    preview_catalog_import,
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


@router.post(
    "/products/import/preview",
    response_model=CatalogImportPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Preview 110-product PDF catalog import without writing to PostgreSQL",
)
def preview_inventory_catalog_import(
    payload: CatalogImportPreviewRequest,
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> CatalogImportPreviewResponse:
    """Return all parsed source rows, duplicates, review flags, and existing-product matches."""
    _ = current_user
    return preview_catalog_import(db, payload=payload)


@router.post(
    "/products/import/commit",
    response_model=CatalogImportCommitResponse,
    status_code=status.HTTP_200_OK,
    summary="Commit confirmed catalog product masters with zero opening stock",
)
def commit_inventory_catalog_import(
    payload: CatalogImportCommitRequest,
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> CatalogImportCommitResponse:
    """Idempotently create confirmed product masters only (zero opening stock, no GRNs/journals)."""
    return commit_catalog_import(db, payload=payload, current_user=current_user)


@router.post(
    "/products/import/upload-preview",
    response_model=CatalogImportPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Parse uploaded CSV or Excel (.xlsx) catalog and preview before confirmation",
)
async def upload_and_preview_catalog_import(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> CatalogImportPreviewResponse:
    """Validate uploaded .csv or .xlsx spreadsheet rows without writing to PostgreSQL."""
    _ = current_user
    raw_bytes = await file.read()
    filename = file.filename or "spreadsheet.csv"
    rows = parse_spreadsheet_to_catalog_rows(filename=filename, raw_bytes=raw_bytes)
    return preview_catalog_import(
        db,
        payload=CatalogImportPreviewRequest(
            source="custom",
            source_document=filename,
            rows=rows,
        ),
    )


@router.get(
    "/products/import/template.csv",
    status_code=status.HTTP_200_OK,
    summary="Download CSV catalog import template",
)
def download_import_template_csv(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
) -> Response:
    """Download clean header-only CSV template for bulk product imports."""
    return Response(
        content=build_catalog_template_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="adinath-catalog-import-template.csv"'},
    )


@router.get(
    "/products/import/template.xlsx",
    status_code=status.HTTP_200_OK,
    summary="Download Excel (.xlsx) catalog import template",
)
def download_import_template_xlsx(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
) -> Response:
    """Download clean header-only Excel (.xlsx) template for bulk product imports."""
    return Response(
        content=build_catalog_template_xlsx(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="adinath-catalog-import-template.xlsx"'},
    )


@router.get(
    "/products/import/history",
    response_model=CatalogImportHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="List historical catalog import commits",
)
def read_catalog_import_history(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> CatalogImportHistoryResponse:
    """Return preserved catalog import commits from audit logs."""
    return list_catalog_import_history(db, page=page, page_size=page_size)


@router.get(
    "/dashboard",
    response_model=InventoryDashboardResponse,
    status_code=status.HTTP_200_OK,
    summary="Inventory dashboard metrics and alerts",
)
def read_inventory_dashboard(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    expiry_days: int = Query(default=30, ge=1, le=365),
) -> InventoryDashboardResponse:
    """Return real-time PostgreSQL inventory KPIs, low-stock, and expiring batch alerts."""
    return get_inventory_dashboard(db, expiry_days=expiry_days)


@router.get(
    "/low-stock",
    response_model=LowStockListResponse,
    status_code=status.HTTP_200_OK,
    summary="List low-stock and out-of-stock products",
)
def read_low_stock_products(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    search: str | None = Query(default=None, max_length=120),
    category_id: uuid.UUID | None = Query(default=None),
    include_out_of_stock: bool = Query(default=True),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> LowStockListResponse:
    """List products below minimum stock with preferred supplier and suggested order quantities."""
    return list_low_stock_products(
        db,
        search=search,
        category_id=category_id,
        include_out_of_stock=include_out_of_stock,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/movements",
    response_model=StockHistoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="List global immutable stock history ledger",
)
def read_global_stock_movements(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    product_id: uuid.UUID | None = Query(default=None),
    movement_type: str | None = Query(default=None, max_length=32),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> StockHistoryListResponse:
    """Filterable stock movement ledger with previous/resulting balances across all operations."""
    return list_global_stock_movements(
        db,
        product_id=product_id,
        movement_type=movement_type,
        from_date=from_date,
        to_date=to_date,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/expiry",
    response_model=ExpiryManagementResponse,
    status_code=status.HTTP_200_OK,
    summary="List batch-wise expiry tracking status",
)
def read_expiry_batches(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    within_days: int = Query(default=30, ge=1, le=365),
    status_filter: Literal["all", "expired", "near_expiry", "valid", "expiring"] = Query(default="all"),
    product_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    include_empty: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> ExpiryManagementResponse:
    """Return batch expiry status, near-expiry/expired counts, and stock valuation exposure."""
    return list_expiry_batches(
        db,
        within_days=within_days,
        status_filter=status_filter,
        product_id=product_id,
        search=search,
        include_empty=include_empty,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/adjustments",
    response_model=StockAdjustmentListResponse,
    status_code=status.HTTP_200_OK,
    summary="List two-person stock adjustment requests",
)
def read_stock_adjustments(
    _current_user: Annotated[User, Depends(require_permission("inventory_catalog", "view"))],
    db: Annotated[Session, Depends(get_db)],
    status_filter: str | None = Query(default="all", alias="status"),
    product_id: uuid.UUID | None = Query(default=None),
    adjustment_type: str | None = Query(default="all"),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> StockAdjustmentListResponse:
    """List pending, approved, rejected, and cancelled stock adjustments."""
    return list_stock_adjustments(
        db,
        status_filter=status_filter,
        product_id=product_id,
        adjustment_type=adjustment_type,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/adjustments",
    response_model=StockAdjustmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Request a stock adjustment (requires second-person approval)",
)
def create_inventory_adjustment_request(
    payload: StockAdjustmentCreate,
    current_user: Annotated[User, Depends(require_permission("inventory_stock", "adjust"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> StockAdjustmentResponse:
    """Create a PENDING_APPROVAL stock adjustment request without changing stock until approved."""
    return create_stock_adjustment_request(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post(
    "/adjustments/{adjustment_id}/approve",
    response_model=StockAdjustmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve stock adjustment (strict two-person check)",
)
def approve_inventory_adjustment_request(
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: Annotated[User, Depends(require_permission("inventory_stock", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> StockAdjustmentResponse:
    """Approve a second user's stock adjustment, updating WAC balances, ledger, and GL."""
    return approve_stock_adjustment(
        db,
        adjustment_id=adjustment_id,
        payload=payload,
        current_user=current_user,
    )


@router.post(
    "/adjustments/{adjustment_id}/reject",
    response_model=StockAdjustmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject stock adjustment (strict two-person check)",
)
def reject_inventory_adjustment_request(
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: Annotated[User, Depends(require_permission("inventory_stock", "approve"))],
    db: Annotated[Session, Depends(get_db)],
) -> StockAdjustmentResponse:
    """Reject a second user's stock adjustment without changing stock balances."""
    return reject_stock_adjustment(
        db,
        adjustment_id=adjustment_id,
        payload=payload,
        current_user=current_user,
    )


@router.post(
    "/adjustments/{adjustment_id}/cancel",
    response_model=StockAdjustmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel pending stock adjustment request",
)
def cancel_inventory_adjustment_request(
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentReviewRequest,
    current_user: Annotated[User, Depends(require_permission("inventory_stock", "adjust"))],
    db: Annotated[Session, Depends(get_db)],
) -> StockAdjustmentResponse:
    """Cancel a still-pending stock adjustment before review."""
    return cancel_stock_adjustment(
        db,
        adjustment_id=adjustment_id,
        payload=payload,
        current_user=current_user,
    )
