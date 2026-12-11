"""FastAPI financial statement & GST compliance report routes."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.repositories.billing import BillingRepository
from app.schemas.balance_sheet import BalanceSheetResponse
from app.schemas.gst import (
    GstComplianceOverviewResponse,
    GstReconciliationReportResponse,
    Gstr1ReportResponse,
    Gstr2bEntryResponse,
    Gstr2bImportSummaryResponse,
    Gstr2bItcStatusUpdateRequest,
    Gstr2bReconciliationResponse,
    Gstr3bReportResponse,
)
from app.services.balance_sheet import build_balance_sheet_report
from app.services.exports import (
    build_balance_sheet_excel,
    build_balance_sheet_pdf,
    build_gst_excel,
    build_gst_pdf,
)
from app.services import gst as gst_service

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


@router.get("/gst/summary", response_model=GstComplianceOverviewResponse)
def get_gst_summary_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    supply_type: str | None = Query(default=None),
    gstin: str | None = Query(default=None),
) -> GstComplianceOverviewResponse:
    """Return combined GST Summary, GSTR-1, GSTR-2B, GSTR-3B, and Ledger Reconciliation preparation draft."""
    return gst_service.get_gst_compliance_overview(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
        supply_type=supply_type,
        gstin_filter=gstin,
    )


@router.get("/gst/gstr1", response_model=Gstr1ReportResponse)
def get_gstr1_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    supply_type: str | None = Query(default=None),
    gstin: str | None = Query(default=None),
) -> Gstr1ReportResponse:
    meta = gst_service._resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    return gst_service.get_gstr1_report(db, meta=meta, supply_type=supply_type, gstin_filter=gstin)


@router.get("/gst/gstr2b", response_model=Gstr2bReconciliationResponse)
def get_gstr2b_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> Gstr2bReconciliationResponse:
    meta = gst_service._resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    return gst_service.get_gstr2b_reconciliation(db, meta=meta)


@router.post("/gst/gstr2b/import", response_model=Gstr2bImportSummaryResponse, status_code=status.HTTP_201_CREATED)
async def import_gstr2b_endpoint(
    file: UploadFile = File(...),
    tax_period: str | None = Query(default=None),
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    current_user: User = Depends(require_permission("accounting", "manage")),
    db: Session = Depends(get_db),
) -> Gstr2bImportSummaryResponse:
    """Import GSTR-2B CSV, XLSX, or JSON file and match against ERP Supplier Bills."""
    raw = await file.read()
    if not raw or len(raw) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded GSTR-2B file must be non-empty and under 5 MB.",
        )
    meta = gst_service._resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
    )
    return gst_service.import_gstr2b_file(
        db,
        raw_bytes=raw,
        file_name=file.filename or "gstr2b-import.csv",
        meta=meta,
        current_user=current_user,
    )


@router.patch("/gst/gstr2b/entries/{entry_id}/itc-status", response_model=Gstr2bEntryResponse)
def update_gstr2b_itc_status_endpoint(
    entry_id: uuid.UUID,
    payload: Gstr2bItcStatusUpdateRequest,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> Gstr2bEntryResponse:
    """Explicitly validate or mark INELIGIBLE/PENDING on an imported GSTR-2B entry."""
    return gst_service.update_gstr2b_entry_itc_status(
        db,
        entry_id=entry_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/gst/gstr3b", response_model=Gstr3bReportResponse)
def get_gstr3b_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> Gstr3bReportResponse:
    meta = gst_service._resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    return gst_service.get_gstr3b_report(db, meta=meta)


@router.get("/gst/reconciliation", response_model=GstReconciliationReportResponse)
def get_gst_reconciliation_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> GstReconciliationReportResponse:
    meta = gst_service._resolve_gst_period(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    return gst_service.get_gst_reconciliation_report(db, meta=meta)


@router.get("/gst/export/xlsx")
def export_gst_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> Response:
    overview = gst_service.get_gst_compliance_overview(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_gst_excel(overview, shop)
    fname = f"adinath-gst-return-prep-{overview.meta.tax_period}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/gst/export/pdf")
def export_gst_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("reports", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    fy_code: str | None = Query(default=None),
    tax_period: str | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> Response:
    overview = gst_service.get_gst_compliance_overview(
        db,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
        tax_period=tax_period,
        from_date=from_date,
        to_date=to_date,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_gst_pdf(overview, shop)
    fname = f"adinath-gst-return-prep-{overview.meta.tax_period}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
