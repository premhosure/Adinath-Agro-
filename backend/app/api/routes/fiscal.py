"""FastAPI routes for Fiscal Year & Accounting Period Management."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.auth import User
from app.schemas.fiscal import (
    AccountingPeriodResponse,
    FiscalAuditLogResponse,
    FiscalYearClosePreviewResponse,
    FiscalYearCloseRequest,
    FiscalYearCreate,
    FiscalYearResponse,
    PeriodCloseRequest,
    PeriodCloseValidationResponse,
    PeriodReopenRequest,
)
from app.services import fiscal as fiscal_service

router = APIRouter(prefix="/fiscal-years", tags=["fiscal-years"])


@router.get("", response_model=list[FiscalYearResponse])
def list_fiscal_years(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FiscalYearResponse]:
    return fiscal_service.list_fiscal_years(db, current_user=current_user)


@router.post("", response_model=FiscalYearResponse, status_code=201)
def create_fiscal_year(
    payload: FiscalYearCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearResponse:
    return fiscal_service.create_fiscal_year(db, payload=payload, current_user=current_user)


@router.get("/audit-logs", response_model=list[FiscalAuditLogResponse])
def list_fiscal_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FiscalAuditLogResponse]:
    return fiscal_service.list_fiscal_audit_logs(db, current_user=current_user, limit=limit)


@router.get("/{fy_id}", response_model=FiscalYearResponse)
def get_fiscal_year(
    fy_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearResponse:
    return fiscal_service.get_fiscal_year(db, fy_id=fy_id, current_user=current_user)


@router.post("/{fy_id}/activate", response_model=FiscalYearResponse)
def activate_fiscal_year(
    fy_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearResponse:
    return fiscal_service.activate_fiscal_year(db, fy_id=fy_id, current_user=current_user)


@router.post("/{fy_id}/generate-periods", response_model=FiscalYearResponse)
def generate_fiscal_year_periods(
    fy_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearResponse:
    return fiscal_service.generate_fiscal_year_periods(db, fy_id=fy_id, current_user=current_user)


@router.get("/periods/{period_id}/close-checks", response_model=PeriodCloseValidationResponse)
def get_period_close_checks(
    period_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PeriodCloseValidationResponse:
    return fiscal_service.get_period_close_checks(db, period_id=period_id, current_user=current_user)


@router.post("/periods/{period_id}/close", response_model=AccountingPeriodResponse)
def close_accounting_period(
    period_id: uuid.UUID,
    payload: PeriodCloseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AccountingPeriodResponse:
    return fiscal_service.close_accounting_period(
        db,
        period_id=period_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/periods/{period_id}/reopen", response_model=AccountingPeriodResponse)
def reopen_accounting_period(
    period_id: uuid.UUID,
    payload: PeriodReopenRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AccountingPeriodResponse:
    return fiscal_service.reopen_accounting_period(
        db,
        period_id=period_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/{fy_id}/year-end-preview", response_model=FiscalYearClosePreviewResponse)
def preview_fiscal_year_close(
    fy_id: uuid.UUID,
    equity_account_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearClosePreviewResponse:
    return fiscal_service.preview_fiscal_year_close(
        db,
        fy_id=fy_id,
        equity_account_id=equity_account_id,
        current_user=current_user,
    )


@router.post("/{fy_id}/close", response_model=FiscalYearResponse)
def close_fiscal_year(
    fy_id: uuid.UUID,
    payload: FiscalYearCloseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FiscalYearResponse:
    return fiscal_service.close_fiscal_year(db, fy_id=fy_id, payload=payload, current_user=current_user)
