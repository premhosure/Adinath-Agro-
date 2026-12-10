"""FastAPI routes for Cash Book, UPI Register, Bank Accounts/Transfers, Statement Reconciliation, Daily Closing, Payment Summaries, and Exports."""

from datetime import date
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, File, Header, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.repositories.billing import BillingRepository
from app.schemas.accounting import BankAccountResponse
from app.schemas.cash_bank import (
    BankAccountOverviewItem,
    BankAccountUpdate,
    BankBookEntry,
    BankBookResponse,
    BankReconciliationStatementResponse,
    BankStatementImportCommitRequest,
    BankStatementImportSummary,
    BankStatementLineResponse,
    BankStatementPreviewResponse,
    BankTransferCreate,
    BankTransferResponse,
    CashBankDepositWithdrawCreate,
    CashBookResponse,
    DailyClosingCreateRequest,
    DailyClosingPreviewResponse,
    DailyClosingReopenRequest,
    DailyClosingResponse,
    IgnoreStatementLineRequest,
    ManualMatchRequest,
    PaymentSummaryResponse,
    ReconciliationCandidateItem,
    UnmatchRequest,
    UpiRegisterResponse,
)
from app.services.cash_bank import (
    commit_bank_statement_import,
    create_bank_transfer,
    create_cash_bank_deposit_withdraw,
    create_daily_closing,
    get_bank_book,
    get_bank_reconciliation_statement,
    get_cash_book,
    get_daily_closing_preview,
    get_payment_summary,
    get_upi_register,
    ignore_statement_line,
    list_bank_accounts_overview,
    list_daily_closings,
    list_line_candidates,
    manual_match_statement_line,
    preview_bank_statement,
    reopen_daily_closing,
    unmatch_statement_line,
    update_bank_account,
)
from app.services.exports import (
    build_bank_book_excel,
    build_bank_book_pdf,
    build_brs_excel,
    build_brs_pdf,
    build_cash_book_excel,
    build_cash_book_pdf,
    build_daily_closing_excel,
    build_daily_closing_pdf,
    build_payment_summary_excel,
    build_payment_summary_pdf,
    build_upi_register_excel,
    build_upi_register_pdf,
)

router = APIRouter(prefix="/cash-bank", tags=["cash-upi-bank"])


# ---------------------------------------------------------------------------
# Cash Book
# ---------------------------------------------------------------------------


@router.get("/cash-book", response_model=CashBookResponse)
def get_cash_book_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    source_type: str | None = None,
    search: str | None = None,
) -> CashBookResponse:
    return get_cash_book(
        db,
        from_date=from_date,
        to_date=to_date,
        source_type=source_type,
        search=search,
    )


@router.get("/cash-book/export/xlsx")
def export_cash_book_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    source_type: str | None = None,
    search: str | None = None,
) -> Response:
    cb = get_cash_book(db, from_date=from_date, to_date=to_date, source_type=source_type, search=search)
    shop = BillingRepository.get_shop_settings(db)
    content = build_cash_book_excel(cb, shop)
    fname = f"adinath-cash-book-{cb.from_date.isoformat()}-to-{cb.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/cash-book/export/pdf")
def export_cash_book_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    source_type: str | None = None,
    search: str | None = None,
) -> Response:
    cb = get_cash_book(db, from_date=from_date, to_date=to_date, source_type=source_type, search=search)
    shop = BillingRepository.get_shop_settings(db)
    content = build_cash_book_pdf(cb, shop)
    fname = f"adinath-cash-book-{cb.from_date.isoformat()}-to-{cb.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# UPI Transactions & Settlement Register
# ---------------------------------------------------------------------------


@router.get("/upi-transactions", response_model=UpiRegisterResponse)
def get_upi_register_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    direction: str | None = None,
    settlement_status: str | None = None,
    reconciliation_status: str | None = None,
    search: str | None = None,
) -> UpiRegisterResponse:
    return get_upi_register(
        db,
        from_date=from_date,
        to_date=to_date,
        direction=direction,
        settlement_status=settlement_status,
        reconciliation_status=reconciliation_status,
        search=search,
    )


@router.get("/upi-transactions/export/xlsx")
def export_upi_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    direction: str | None = None,
    settlement_status: str | None = None,
    reconciliation_status: str | None = None,
    search: str | None = None,
) -> Response:
    upi = get_upi_register(
        db,
        from_date=from_date,
        to_date=to_date,
        direction=direction,
        settlement_status=settlement_status,
        reconciliation_status=reconciliation_status,
        search=search,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_upi_register_excel(upi, shop)
    fname = f"adinath-upi-register-{upi.from_date.isoformat()}-to-{upi.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/upi-transactions/export/pdf")
def export_upi_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
    direction: str | None = None,
    settlement_status: str | None = None,
    reconciliation_status: str | None = None,
    search: str | None = None,
) -> Response:
    upi = get_upi_register(
        db,
        from_date=from_date,
        to_date=to_date,
        direction=direction,
        settlement_status=settlement_status,
        reconciliation_status=reconciliation_status,
        search=search,
    )
    shop = BillingRepository.get_shop_settings(db)
    content = build_upi_register_pdf(upi, shop)
    fname = f"adinath-upi-register-{upi.from_date.isoformat()}-to-{upi.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# Bank Accounts, Transfers, Cash <-> Bank, and Bank Book
# ---------------------------------------------------------------------------


@router.get("/bank-accounts", response_model=list[BankAccountOverviewItem])
def list_bank_accounts_overview_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[BankAccountOverviewItem]:
    return list_bank_accounts_overview(db)


@router.patch("/bank-accounts/{bank_account_id}", response_model=BankAccountResponse)
def update_bank_account_endpoint(
    bank_account_id: uuid.UUID,
    payload: BankAccountUpdate,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankAccountResponse:
    return update_bank_account(db, bank_account_id=bank_account_id, payload=payload, current_user=current_user)


@router.post("/bank-transfers", response_model=BankTransferResponse, status_code=status.HTTP_201_CREATED)
def create_bank_transfer_endpoint(
    payload: BankTransferCreate,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "manage"))],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> BankTransferResponse:
    return create_bank_transfer(
        db,
        payload=payload,
        current_user=current_user,
        header_idempotency_key=idempotency_key,
    )


@router.post("/cash-bank-transfer", response_model=BankBookEntry, status_code=status.HTTP_201_CREATED)
def create_cash_bank_transfer_endpoint(
    payload: CashBankDepositWithdrawCreate,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankBookEntry:
    return create_cash_bank_deposit_withdraw(db, payload=payload, current_user=current_user)


@router.get("/bank-book", response_model=BankBookResponse)
def get_bank_book_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    bank_account_id: uuid.UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
) -> BankBookResponse:
    return get_bank_book(
        db,
        bank_account_id=bank_account_id,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )


@router.get("/bank-book/export/xlsx")
def export_bank_book_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    bank_account_id: uuid.UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
) -> Response:
    bb = get_bank_book(db, bank_account_id=bank_account_id, from_date=from_date, to_date=to_date, search=search)
    shop = BillingRepository.get_shop_settings(db)
    content = build_bank_book_excel(bb, shop)
    fname = f"adinath-bank-book-{bb.from_date.isoformat()}-to-{bb.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/bank-book/export/pdf")
def export_bank_book_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    bank_account_id: uuid.UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
) -> Response:
    bb = get_bank_book(db, bank_account_id=bank_account_id, from_date=from_date, to_date=to_date, search=search)
    shop = BillingRepository.get_shop_settings(db)
    content = build_bank_book_pdf(bb, shop)
    fname = f"adinath-bank-book-{bb.from_date.isoformat()}-to-{bb.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# Bank Statement Import, Duplicate Check & Reconciliation
# ---------------------------------------------------------------------------


@router.post("/reconciliation/preview", response_model=BankStatementPreviewResponse)
async def preview_bank_statement_endpoint(
    bank_account_id: Annotated[uuid.UUID, Query(...)],
    file: Annotated[UploadFile, File(...)],
    _user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankStatementPreviewResponse:
    raw_bytes = await file.read()
    return preview_bank_statement(
        db,
        bank_account_id=bank_account_id,
        filename=file.filename or "statement.csv",
        raw_bytes=raw_bytes,
    )


@router.post("/reconciliation/import", response_model=BankStatementImportSummary, status_code=status.HTTP_201_CREATED)
def commit_bank_statement_import_endpoint(
    payload: BankStatementImportCommitRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankStatementImportSummary:
    return commit_bank_statement_import(db, payload=payload, current_user=current_user)


@router.get("/reconciliation/{bank_account_id}", response_model=BankReconciliationStatementResponse)
def get_bank_reconciliation_endpoint(
    bank_account_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
    match_status: str | None = None,
) -> BankReconciliationStatementResponse:
    return get_bank_reconciliation_statement(
        db,
        bank_account_id=bank_account_id,
        as_of_date=as_of_date,
        match_status=match_status,
    )


@router.get("/reconciliation/lines/{statement_line_id}/candidates", response_model=list[ReconciliationCandidateItem])
def list_statement_line_candidates_endpoint(
    statement_line_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[ReconciliationCandidateItem]:
    return list_line_candidates(db, statement_line_id=statement_line_id)


@router.post("/reconciliation/lines/{statement_line_id}/match", response_model=BankStatementLineResponse)
def match_statement_line_endpoint(
    statement_line_id: uuid.UUID,
    payload: ManualMatchRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankStatementLineResponse:
    return manual_match_statement_line(
        db,
        statement_line_id=statement_line_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/reconciliation/lines/{statement_line_id}/unmatch", response_model=BankStatementLineResponse)
def unmatch_statement_line_endpoint(
    statement_line_id: uuid.UUID,
    payload: UnmatchRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankStatementLineResponse:
    return unmatch_statement_line(
        db,
        statement_line_id=statement_line_id,
        payload=payload,
        current_user=current_user,
    )


@router.post("/reconciliation/lines/{statement_line_id}/ignore", response_model=BankStatementLineResponse)
def ignore_statement_line_endpoint(
    statement_line_id: uuid.UUID,
    payload: IgnoreStatementLineRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "reconcile"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankStatementLineResponse:
    return ignore_statement_line(
        db,
        statement_line_id=statement_line_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/reconciliation/{bank_account_id}/export/xlsx")
def export_brs_xlsx_endpoint(
    bank_account_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
) -> Response:
    brs = get_bank_reconciliation_statement(db, bank_account_id=bank_account_id, as_of_date=as_of_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_brs_excel(brs, shop)
    fname = f"adinath-brs-{brs.as_of_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/reconciliation/{bank_account_id}/export/pdf")
def export_brs_pdf_endpoint(
    bank_account_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    as_of_date: date | None = None,
) -> Response:
    brs = get_bank_reconciliation_statement(db, bank_account_id=bank_account_id, as_of_date=as_of_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_brs_pdf(brs, shop)
    fname = f"adinath-brs-{brs.as_of_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# Daily Closing & Payment Summary
# ---------------------------------------------------------------------------


@router.get("/daily-closing/preview", response_model=DailyClosingPreviewResponse)
def get_daily_closing_preview_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    closing_date: date | None = None,
) -> DailyClosingPreviewResponse:
    return get_daily_closing_preview(db, closing_date=closing_date)


@router.get("/daily-closings", response_model=list[DailyClosingResponse])
def list_daily_closings_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=30, ge=1, le=200),
) -> list[DailyClosingResponse]:
    return list_daily_closings(db, limit=limit)


@router.post("/daily-closings", response_model=DailyClosingResponse, status_code=status.HTTP_201_CREATED)
def create_daily_closing_endpoint(
    payload: DailyClosingCreateRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "close"))],
    db: Annotated[Session, Depends(get_db)],
) -> DailyClosingResponse:
    return create_daily_closing(db, payload=payload, current_user=current_user)


@router.post("/daily-closings/{closing_id}/reopen", response_model=DailyClosingResponse)
def reopen_daily_closing_endpoint(
    closing_id: uuid.UUID,
    payload: DailyClosingReopenRequest,
    current_user: Annotated[User, Depends(require_permission("cash_bank", "approve_closing"))],
    db: Annotated[Session, Depends(get_db)],
) -> DailyClosingResponse:
    return reopen_daily_closing(db, closing_id=closing_id, payload=payload, current_user=current_user)


@router.get("/daily-closing/export/xlsx")
def export_daily_closing_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    closing_date: date | None = None,
) -> Response:
    prev = get_daily_closing_preview(db, closing_date=closing_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_daily_closing_excel(prev, shop)
    fname = f"adinath-daily-closing-{prev.closing_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/daily-closing/export/pdf")
def export_daily_closing_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    closing_date: date | None = None,
) -> Response:
    prev = get_daily_closing_preview(db, closing_date=closing_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_daily_closing_pdf(prev, shop)
    fname = f"adinath-daily-closing-{prev.closing_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/payment-summary", response_model=PaymentSummaryResponse)
def get_payment_summary_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "view"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
) -> PaymentSummaryResponse:
    return get_payment_summary(db, from_date=from_date, to_date=to_date)


@router.get("/payment-summary/export/xlsx")
def export_payment_summary_xlsx_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
) -> Response:
    ps = get_payment_summary(db, from_date=from_date, to_date=to_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_payment_summary_excel(ps, shop)
    fname = f"adinath-payment-summary-{ps.from_date.isoformat()}-to-{ps.to_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/payment-summary/export/pdf")
def export_payment_summary_pdf_endpoint(
    _user: Annotated[User, Depends(require_permission("cash_bank", "export"))],
    db: Annotated[Session, Depends(get_db)],
    from_date: date | None = None,
    to_date: date | None = None,
) -> Response:
    ps = get_payment_summary(db, from_date=from_date, to_date=to_date)
    shop = BillingRepository.get_shop_settings(db)
    content = build_payment_summary_pdf(ps, shop)
    fname = f"adinath-payment-summary-{ps.from_date.isoformat()}-to-{ps.to_date.isoformat()}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
