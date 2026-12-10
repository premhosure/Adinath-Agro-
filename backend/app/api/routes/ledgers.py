"""FastAPI routes for Customer Ledger, Supplier Ledger, Statements, Ageing, and Exports."""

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
from app.schemas.insights import FiscalYearFilterOption
from app.schemas.ledger import (
    CustomerLedgerOverviewResponse,
    CustomerStatementResponse,
    SupplierLedgerOverviewResponse,
    SupplierStatementResponse,
)
from app.services.exports import (
    build_customer_ledger_excel,
    build_customer_ledger_pdf,
    build_customer_statement_excel,
    build_customer_statement_pdf,
    build_supplier_ledger_excel,
    build_supplier_ledger_pdf,
    build_supplier_statement_excel,
    build_supplier_statement_pdf,
)
from app.services.insights import list_selectable_fiscal_years, resolve_insights_date_window
from app.services.ledger import (
    get_customer_ledger_overview,
    get_customer_statement,
    get_supplier_ledger_overview,
    get_supplier_statement,
)

router = APIRouter(prefix="/ledgers", tags=["ledgers"])


def _resolve_overview_window(
    db: Session,
    *,
    as_of_date: date | None,
    fiscal_year_id: uuid.UUID | None,
    fy_code: str | None,
) -> tuple[date, date | None, date | None]:
    if as_of_date is not None:
        return as_of_date, None, None
    if fiscal_year_id is not None or (fy_code and fy_code.strip().upper() != "CUSTOM"):
        _meta, s_date, e_date, _ = resolve_insights_date_window(
            db, fiscal_year_id=fiscal_year_id, fy_code=fy_code
        )
        today = date.today()
        eff_as_of = min(e_date, today) if s_date <= today <= e_date else e_date
        return eff_as_of, s_date, e_date
    return date.today(), None, None


def _resolve_statement_dates(
    db: Session,
    *,
    from_date: date | None,
    to_date: date | None,
    fiscal_year_id: uuid.UUID | None,
    fy_code: str | None,
) -> tuple[date | None, date | None]:
    if fiscal_year_id is not None or (fy_code and fy_code.strip().upper() != "CUSTOM"):
        _meta, s_date, e_date, _ = resolve_insights_date_window(
            db,
            from_date=from_date,
            to_date=to_date,
            fiscal_year_id=fiscal_year_id,
            fy_code=fy_code,
        )
        today = date.today()
        eff_to = to_date or (min(e_date, today) if s_date <= today <= e_date else e_date)
        return (from_date or s_date), eff_to
    return from_date, to_date


@router.get("/fiscal-years", response_model=list[FiscalYearFilterOption])
def list_ledger_fiscal_years_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[FiscalYearFilterOption]:
    return list_selectable_fiscal_years(db)


# ---------------------------------------------------------------------------
# Customer Ledger Endpoints
# ---------------------------------------------------------------------------


@router.get("/customers", response_model=CustomerLedgerOverviewResponse)
def get_customer_ledger_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    category: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> CustomerLedgerOverviewResponse:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    res = get_customer_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        category=category,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    res.from_date = fy_from
    res.to_date = fy_to
    return res


@router.get("/customers/export/xlsx")
def export_customer_ledger_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    category: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
) -> Response:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    overview = get_customer_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        category=category,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=1,
        page_size=2000,
    )
    overview.from_date = fy_from
    overview.to_date = fy_to
    shop = BillingRepository.get_shop_settings(db)
    content = build_customer_ledger_excel(overview, shop)
    fname = f"adinath-customer-ledger-{eff_as_of.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/customers/export/pdf")
def export_customer_ledger_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    category: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
) -> Response:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    overview = get_customer_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        category=category,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=1,
        page_size=2000,
    )
    overview.from_date = fy_from
    overview.to_date = fy_to
    shop = BillingRepository.get_shop_settings(db)
    content = build_customer_ledger_pdf(overview, shop)
    fname = f"adinath-customer-ledger-{eff_as_of.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/customers/{customer_id}", response_model=CustomerStatementResponse)
def get_customer_statement_endpoint(
    customer_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> CustomerStatementResponse:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return get_customer_statement(
        db,
        customer_id=customer_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )


@router.get("/customers/{customer_id}/export/xlsx")
def export_customer_statement_xlsx_endpoint(
    customer_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> Response:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    stmt = get_customer_statement(
        db,
        customer_id=customer_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_customer_statement_excel(stmt, shop)
    fname = f"customer-statement-{stmt.customer.customer_code}-{stmt.from_date.isoformat()}-to-{stmt.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/customers/{customer_id}/export/pdf")
def export_customer_statement_pdf_endpoint(
    customer_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> Response:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    stmt = get_customer_statement(
        db,
        customer_id=customer_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_customer_statement_pdf(stmt, shop)
    fname = f"customer-statement-{stmt.customer.customer_code}-{stmt.from_date.isoformat()}-to-{stmt.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# Supplier Ledger Endpoints
# ---------------------------------------------------------------------------


@router.get("/suppliers", response_model=SupplierLedgerOverviewResponse)
def get_supplier_ledger_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> SupplierLedgerOverviewResponse:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    res = get_supplier_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    res.from_date = fy_from
    res.to_date = fy_to
    return res


@router.get("/suppliers/export/xlsx")
def export_supplier_ledger_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
) -> Response:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    overview = get_supplier_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=1,
        page_size=2000,
    )
    overview.from_date = fy_from
    overview.to_date = fy_to
    shop = BillingRepository.get_shop_settings(db)
    content = build_supplier_ledger_excel(overview, shop)
    fname = f"adinath-supplier-ledger-{eff_as_of.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/suppliers/export/pdf")
def export_supplier_ledger_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    search: str | None = None,
    status_filter: str = Query(default="all"),
    balance_filter: str = Query(default="all"),
    sort_by: str = Query(default="net_balance"),
    sort_dir: str = Query(default="desc"),
) -> Response:
    eff_as_of, fy_from, fy_to = _resolve_overview_window(
        db, as_of_date=as_of_date, fiscal_year_id=fiscal_year_id, fy_code=fy_code
    )
    overview = get_supplier_ledger_overview(
        db,
        as_of_date=eff_as_of,
        search=search,
        status_filter=status_filter,
        balance_filter=balance_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=1,
        page_size=2000,
    )
    overview.from_date = fy_from
    overview.to_date = fy_to
    shop = BillingRepository.get_shop_settings(db)
    content = build_supplier_ledger_pdf(overview, shop)
    fname = f"adinath-supplier-ledger-{eff_as_of.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/suppliers/{supplier_id}", response_model=SupplierStatementResponse)
def get_supplier_statement_endpoint(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> SupplierStatementResponse:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    return get_supplier_statement(
        db,
        supplier_id=supplier_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )


@router.get("/suppliers/{supplier_id}/export/xlsx")
def export_supplier_statement_xlsx_endpoint(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> Response:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    stmt = get_supplier_statement(
        db,
        supplier_id=supplier_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_supplier_statement_excel(stmt, shop)
    fname = f"supplier-statement-{stmt.supplier.supplier_code}-{stmt.from_date.isoformat()}-to-{stmt.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/suppliers/{supplier_id}/export/pdf")
def export_supplier_statement_pdf_endpoint(
    supplier_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("ledgers", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> Response:
    eff_from, eff_to = _resolve_statement_dates(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    stmt = get_supplier_statement(
        db,
        supplier_id=supplier_id,
        from_date=eff_from,
        to_date=eff_to,
        transaction_type=transaction_type,
        include_reversed=include_reversed,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_supplier_statement_pdf(stmt, shop)
    fname = f"supplier-statement-{stmt.supplier.supplier_code}-{stmt.from_date.isoformat()}-to-{stmt.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )

