"""FastAPI Business Insights analytics and export routes."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.repositories.billing import BillingRepository
from app.schemas.insights import (
    BusinessInsightsOverviewResponse,
    ExpenseAnalysisResponse,
    InventoryValuationResponse,
    ProfitLossSummary,
    SalesAnalysisResponse,
    TrendsComparisonResponse,
)
from app.services.exports import build_insights_excel, build_insights_pdf
from app.services.insights import (
    compute_expense_analysis,
    compute_inventory_valuation,
    compute_profit_and_loss,
    compute_sales_analysis,
    compute_trends_and_comparison,
    get_business_insights_overview,
    resolve_insights_date_window,
)

router = APIRouter(prefix="/insights", tags=["business-insights"])


@router.get("/overview", response_model=BusinessInsightsOverviewResponse)
def get_insights_overview_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    expiry_days: int = Query(default=30, ge=1, le=365),
) -> BusinessInsightsOverviewResponse:
    return get_business_insights_overview(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        expiry_days=expiry_days,
    )


@router.get("/profit-loss", response_model=ProfitLossSummary)
def get_profit_loss_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> ProfitLossSummary:
    _meta, s_date, e_date, _ = resolve_insights_date_window(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return compute_profit_and_loss(db, start_date=s_date, end_date=e_date)


@router.get("/sales-analysis", response_model=SalesAnalysisResponse)
def get_sales_analysis_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> SalesAnalysisResponse:
    _meta, s_date, e_date, _ = resolve_insights_date_window(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return compute_sales_analysis(db, start_date=s_date, end_date=e_date)


@router.get("/expense-analysis", response_model=ExpenseAnalysisResponse)
def get_expense_analysis_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> ExpenseAnalysisResponse:
    _meta, s_date, e_date, _ = resolve_insights_date_window(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return compute_expense_analysis(db, start_date=s_date, end_date=e_date)


@router.get("/inventory-valuation", response_model=InventoryValuationResponse)
def get_inventory_valuation_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    expiry_days: int = Query(default=30, ge=1, le=365),
) -> InventoryValuationResponse:
    return compute_inventory_valuation(db, expiry_days=expiry_days)


@router.get("/trends", response_model=TrendsComparisonResponse)
def get_trends_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> TrendsComparisonResponse:
    meta, s_date, e_date, is_fy = resolve_insights_date_window(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return compute_trends_and_comparison(
        db, meta=meta, start_date=s_date, end_date=e_date, is_fy_scope=is_fy
    )


@router.get("/export/xlsx")
def export_insights_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    expiry_days: int = Query(default=30, ge=1, le=365),
) -> Response:
    overview = get_business_insights_overview(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        expiry_days=expiry_days,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_insights_excel(overview, shop)
    fname = f"adinath-business-insights-{overview.filters.from_date.isoformat()}-to-{overview.filters.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/export/pdf")
def export_insights_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    expiry_days: int = Query(default=30, ge=1, le=365),
) -> Response:
    overview = get_business_insights_overview(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        expiry_days=expiry_days,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_insights_pdf(overview, shop)
    fname = f"adinath-business-insights-{overview.filters.from_date.isoformat()}-to-{overview.filters.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
