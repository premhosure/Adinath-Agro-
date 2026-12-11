"""FastAPI financial statement report routes (Balance Sheet JSON, Excel, and PDF)."""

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
from app.schemas.balance_sheet import BalanceSheetResponse
from app.services.balance_sheet import build_balance_sheet_report
from app.services.exports import build_balance_sheet_excel, build_balance_sheet_pdf

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/balance-sheet", response_model=BalanceSheetResponse)
def get_balance_sheet_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = Query(default=None),
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
) -> BalanceSheetResponse:
    """Return structured Balance Sheet report computed from posted GL and COA data."""
    return build_balance_sheet_report(
        db,
        as_of_date=as_of_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )


@router.get("/balance-sheet/export/xlsx")
def export_balance_sheet_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = Query(default=None),
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
) -> Response:
    """Download Balance Sheet and Reconciliation summary as multi-sheet XLSX."""
    bs = build_balance_sheet_report(
        db,
        as_of_date=as_of_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_balance_sheet_excel(bs, shop)
    fname = f"adinath-balance-sheet-{bs.as_of_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/balance-sheet/export/pdf")
def export_balance_sheet_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = Query(default=None),
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
) -> Response:
    """Download Balance Sheet and Reconciliation report as A4 PDF."""
    bs = build_balance_sheet_report(
        db,
        as_of_date=as_of_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_balance_sheet_pdf(bs, shop)
    fname = f"adinath-balance-sheet-{bs.as_of_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
