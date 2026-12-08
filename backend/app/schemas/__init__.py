"""Pydantic schemas for request and response serialization."""

from app.schemas.auth import (
    AuthenticatedUserResponse,
    InitialOwnerSetupRequest,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    SetupStatusResponse,
    TokenResponse,
)
from app.schemas.dashboard import (
    DashboardSummaryResponse,
    LowStockItemSummary,
    RecentActivityItem,
)
from app.schemas.health import DatabaseHealthResponse, HealthResponse
from app.schemas.inventory import (
    ProductCategoryCreate,
    ProductCategoryResponse,
    ProductCreate,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
)

__all__ = [
    "AuthenticatedUserResponse",
    "DashboardSummaryResponse",
    "DatabaseHealthResponse",
    "HealthResponse",
    "InitialOwnerSetupRequest",
    "LoginRequest",
    "LogoutRequest",
    "LowStockItemSummary",
    "ProductCategoryCreate",
    "ProductCategoryResponse",
    "ProductCreate",
    "ProductListResponse",
    "ProductResponse",
    "ProductUpdate",
    "RecentActivityItem",
    "RefreshTokenRequest",
    "SetupStatusResponse",
    "TokenResponse",
]
