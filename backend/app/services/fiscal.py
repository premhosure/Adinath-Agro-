"""Fiscal Year & Accounting Period governance, validations, closing, reopening, and year-end close services."""

import calendar
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.accounting import Account, BankStatementLine, DailyCashClosing, JournalEntry, JournalEntryLine
from app.models.auth import User
from app.models.billing import CustomerReceipt, SalesInvoice
from app.models.billing.sales_return import SalesReturn
from app.models.expense import Expense
from app.models.governance import AccountingPeriod, AuditLog, FiscalYear
from app.models.inventory import BatchInventoryBalance, InventoryBalance, Product, StockAdjustment
from app.models.purchasing import PurchaseReturn, SupplierBill, SupplierPayment
from app.schemas.accounting import JournalLineInput
from app.schemas.fiscal import (
    AccountingPeriodResponse,
    FiscalAccountCloseLine,
    FiscalAuditLogResponse,
    FiscalYearClosePreviewResponse,
    FiscalYearCloseRequest,
    FiscalYearCreate,
    FiscalYearResponse,
    PeriodCloseRequest,
    PeriodCloseValidationResponse,
    PeriodReopenRequest,
    PeriodValidationItem,
)
from app.services.accounting import create_journal_internal
from app.services.auth import get_user_permissions, get_user_roles
from app.services.ledger import get_customer_ledger_overview, get_supplier_ledger_overview

_ZERO = Decimal("0.00")
_ZERO_Q3 = Decimal("0.000")


def _q2(val: Decimal | int | float | None) -> Decimal:
    if val is None:
        return _ZERO
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal | int | float | None) -> Decimal:
    if val is None:
        return _ZERO_Q3
    return Decimal(str(val)).quantize(Decimal("0.000"), rounding=ROUND_HALF_UP)


def _require_fiscal_perm(db: Session, user: User, action: str) -> None:
    roles = get_user_roles(db, user.id)
    if "owner" in roles:
        return
    perms = get_user_permissions(db, user.id)
    if f"fiscal:{action}" not in perms:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission 'fiscal:{action}' is required for this operation.",
        )


def _user_names_map(db: Session, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(user_ids))).all()
    return {uid: (full_name or username) for uid, full_name, username in rows}


def _serialize_period(period: AccountingPeriod, user_map: dict[uuid.UUID, str]) -> AccountingPeriodResponse:
    return AccountingPeriodResponse(
        id=period.id,
        fiscal_year_id=period.fiscal_year_id,
        period_number=period.period_number,
        name=period.name,
        start_date=period.start_date,
        end_date=period.end_date,
        status=period.status,
        closed_at=period.closed_at,
        closed_by_user_id=period.closed_by_user_id,
        closed_by_name=user_map.get(period.closed_by_user_id) if period.closed_by_user_id else None,
        closing_notes=period.closing_notes,
        closing_warnings=period.closing_warnings if isinstance(period.closing_warnings, list) else None,
        reopened_at=period.reopened_at,
        reopened_by_user_id=period.reopened_by_user_id,
        reopened_by_name=user_map.get(period.reopened_by_user_id) if period.reopened_by_user_id else None,
        reopening_reason=period.reopening_reason,
        created_at=period.created_at,
        updated_at=period.updated_at,
    )


def _serialize_fiscal_year(db: Session, fy: FiscalYear) -> FiscalYearResponse:
    periods = list(
        db.scalars(
            select(AccountingPeriod)
            .where(AccountingPeriod.fiscal_year_id == fy.id)
            .order_by(AccountingPeriod.start_date.asc())
        ).all()
    )
    user_ids: set[uuid.UUID] = set()
    for uid in (fy.closed_by_user_id, fy.reopened_by_user_id):
        if uid:
            user_ids.add(uid)
    for p in periods:
        for uid in (p.closed_by_user_id, p.reopened_by_user_id):
            if uid:
                user_ids.add(uid)
    user_map = _user_names_map(db, user_ids)

    closing_journal_number: str | None = None
    if fy.closing_journal_entry_id:
        closing_journal_number = db.scalar(
            select(JournalEntry.entry_number).where(JournalEntry.id == fy.closing_journal_entry_id)
        )
    closing_equity_name: str | None = None
    if fy.closing_equity_account_id:
        acc_row = db.execute(
            select(Account.code, Account.name).where(Account.id == fy.closing_equity_account_id)
        ).first()
        if acc_row:
            closing_equity_name = f"{acc_row[0]} - {acc_row[1]}"

    serialized_periods = [_serialize_period(p, user_map) for p in periods]
    open_count = sum(1 for p in serialized_periods if p.status == "OPEN")
    closed_count = sum(1 for p in serialized_periods if p.status == "CLOSED")

    return FiscalYearResponse(
        id=fy.id,
        code=fy.code,
        name=fy.name,
        start_date=fy.start_date,
        end_date=fy.end_date,
        status=fy.status,
        closed_at=fy.closed_at,
        closed_by_user_id=fy.closed_by_user_id,
        closed_by_name=user_map.get(fy.closed_by_user_id) if fy.closed_by_user_id else None,
        closing_journal_entry_id=fy.closing_journal_entry_id,
        closing_journal_number=closing_journal_number,
        closing_equity_account_id=fy.closing_equity_account_id,
        closing_equity_account_name=closing_equity_name,
        closing_net_profit_loss=fy.closing_net_profit_loss,
        closing_notes=fy.closing_notes,
        closing_snapshot=fy.closing_snapshot,
        opening_snapshot=fy.opening_snapshot,
        reopened_at=fy.reopened_at,
        reopened_by_user_id=fy.reopened_by_user_id,
        reopened_by_name=user_map.get(fy.reopened_by_user_id) if fy.reopened_by_user_id else None,
        reopening_reason=fy.reopening_reason,
        open_periods_count=open_count,
        closed_periods_count=closed_count,
        total_periods_count=len(serialized_periods),
        periods=serialized_periods,
        created_at=fy.created_at,
        updated_at=fy.updated_at,
    )


def _build_monthly_ranges(start_date: date, end_date: date) -> list[tuple[int, str, date, date]]:
    ranges: list[tuple[int, str, date, date]] = []
    seen_names: set[str] = set()
    cur = start_date
    idx = 1
    while cur <= end_date:
        last_day = calendar.monthrange(cur.year, cur.month)[1]
        m_end = min(end_date, date(cur.year, cur.month, last_day))
        base_name = cur.strftime("%B %Y")
        name = base_name if base_name not in seen_names else f"{base_name} (#{idx})"
        seen_names.add(name)
        ranges.append((idx, name, cur, m_end))
        idx += 1
        if m_end >= end_date:
            break
        next_month = 1 if cur.month == 12 else cur.month + 1
        next_year = cur.year + 1 if cur.month == 12 else cur.year
        cur = date(next_year, next_month, 1)
    return ranges


def list_fiscal_years(db: Session, *, current_user: User) -> list[FiscalYearResponse]:
    _require_fiscal_perm(db, current_user, "view")
    fys = list(db.scalars(select(FiscalYear).order_by(FiscalYear.start_date.desc())).all())
    return [_serialize_fiscal_year(db, fy) for fy in fys]


def get_fiscal_year(db: Session, *, fy_id: uuid.UUID, current_user: User) -> FiscalYearResponse:
    _require_fiscal_perm(db, current_user, "view")
    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fy_id))
    if fy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
    return _serialize_fiscal_year(db, fy)


def create_fiscal_year(
    db: Session,
    *,
    payload: FiscalYearCreate,
    current_user: User,
) -> FiscalYearResponse:
    _require_fiscal_perm(db, current_user, "manage")

    if payload.start_date is not None and payload.end_date is not None:
        start_d = payload.start_date
        end_d = payload.end_date
        default_code = f"FY{start_d.year}-{str(end_d.year)[-2:]}" if start_d.year != end_d.year else f"FY{start_d.year}"
        default_name = f"FY {start_d.year}-{str(end_d.year)[-2:]}" if start_d.year != end_d.year else f"FY {start_d.year}"
    else:
        assert payload.indian_start_year is not None
        sy = int(payload.indian_start_year)
        start_d = date(sy, 4, 1)
        end_d = date(sy + 1, 3, 31)
        default_code = f"FY{sy}-{str(sy + 1)[-2:]}"
        default_name = f"FY {sy}-{str(sy + 1)[-2:]}"

    eff_name = (payload.name or "").strip() or default_name
    eff_code = ((payload.code or "").strip().upper() or default_code)[:32]

    overlap = db.scalar(
        select(FiscalYear).where(
            FiscalYear.start_date <= end_d,
            FiscalYear.end_date >= start_d,
        )
    )
    if overlap is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Financial year dates ({start_d.isoformat()} to {end_d.isoformat()}) overlap with "
                f"existing financial year '{overlap.name}' ({overlap.start_date.isoformat()} to {overlap.end_date.isoformat()})."
            ),
        )

    dup_name = db.scalar(select(FiscalYear).where(func.lower(FiscalYear.name) == eff_name.lower()))
    if dup_name is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A financial year named '{eff_name}' already exists.",
        )

    active_fy = db.scalar(select(FiscalYear).where(FiscalYear.status == "ACTIVE"))
    requested_status = payload.status
    if requested_status == "ACTIVE" and active_fy is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Financial year '{active_fy.name}' is currently ACTIVE. "
                "Only one active financial year is allowed at a time; create the new year as UPCOMING or close the current active year first."
            ),
        )
    eff_status = requested_status or ("ACTIVE" if active_fy is None else "UPCOMING")

    # Inherit opening snapshot from the latest prior CLOSED FY if available
    prior_closed = db.scalar(
        select(FiscalYear)
        .where(
            FiscalYear.status == "CLOSED",
            FiscalYear.end_date < start_d,
            FiscalYear.closing_snapshot.is_not(None),
        )
        .order_by(FiscalYear.end_date.desc())
        .limit(1)
    )
    opening_snapshot = None
    if prior_closed is not None and isinstance(prior_closed.closing_snapshot, dict):
        opening_snapshot = {
            "carried_forward_from_fy_id": str(prior_closed.id),
            "carried_forward_from_fy_name": prior_closed.name,
            "opening_date": start_d.isoformat(),
            "balance_sheet_accounts": prior_closed.closing_snapshot.get("balance_sheet_accounts", []),
            "assets_total": prior_closed.closing_snapshot.get("assets_total", "0.00"),
            "liabilities_total": prior_closed.closing_snapshot.get("liabilities_total", "0.00"),
            "equity_total": prior_closed.closing_snapshot.get("equity_total", "0.00"),
            "ar_subledger_total": prior_closed.closing_snapshot.get("ar_subledger_total", "0.00"),
            "ap_subledger_total": prior_closed.closing_snapshot.get("ap_subledger_total", "0.00"),
            "customer_balances": prior_closed.closing_snapshot.get("customer_balances", []),
            "supplier_balances": prior_closed.closing_snapshot.get("supplier_balances", []),
            "inventory_qty_total": prior_closed.closing_snapshot.get("inventory_qty_total", "0.000"),
            "inventory_valuation_total": prior_closed.closing_snapshot.get("inventory_valuation_total", "0.00"),
        }

    fy = FiscalYear(
        code=eff_code,
        name=eff_name,
        start_date=start_d,
        end_date=end_d,
        status=eff_status,
        opening_snapshot=opening_snapshot,
    )
    db.add(fy)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Financial year conflicts with existing calendar or active year constraints: {exc.orig}",
        ) from exc

    generated_count = 0
    if payload.generate_monthly_periods:
        for p_num, p_name, p_start, p_end in _build_monthly_ranges(start_d, end_d):
            db.add(
                AccountingPeriod(
                    fiscal_year_id=fy.id,
                    period_number=p_num,
                    name=p_name,
                    start_date=p_start,
                    end_date=p_end,
                    status="OPEN",
                )
            )
            generated_count += 1
        db.flush()

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="FISCAL_YEAR_CREATED",
            entity_type="fiscal_years",
            entity_id=fy.id,
            after_data={
                "code": fy.code,
                "name": fy.name,
                "start_date": fy.start_date.isoformat(),
                "end_date": fy.end_date.isoformat(),
                "status": fy.status,
                "monthly_periods_generated": generated_count,
                "opening_snapshot_carried_forward": opening_snapshot is not None,
            },
        )
    )
    db.commit()
    db.refresh(fy)
    return _serialize_fiscal_year(db, fy)


def activate_fiscal_year(
    db: Session,
    *,
    fy_id: uuid.UUID,
    current_user: User,
) -> FiscalYearResponse:
    _require_fiscal_perm(db, current_user, "manage")
    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fy_id).with_for_update(of=FiscalYear))
    if fy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
    if fy.status == "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Closed financial year '{fy.name}' cannot be activated.",
        )
    if fy.status == "ACTIVE":
        return _serialize_fiscal_year(db, fy)

    other_active = db.scalar(
        select(FiscalYear).where(FiscalYear.status == "ACTIVE", FiscalYear.id != fy.id)
    )
    if other_active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Financial year '{other_active.name}' is currently ACTIVE. "
                "Only one active financial year is allowed at a time; close it before activating another year."
            ),
        )

    before_status = fy.status
    fy.status = "ACTIVE"
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="FISCAL_YEAR_ACTIVATED",
            entity_type="fiscal_years",
            entity_id=fy.id,
            before_data={"status": before_status},
            after_data={"status": fy.status, "name": fy.name},
        )
    )
    db.commit()
    db.refresh(fy)
    return _serialize_fiscal_year(db, fy)


def generate_fiscal_year_periods(
    db: Session,
    *,
    fy_id: uuid.UUID,
    current_user: User,
) -> FiscalYearResponse:
    _require_fiscal_perm(db, current_user, "manage")
    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fy_id).with_for_update(of=FiscalYear))
    if fy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
    if fy.status == "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot generate accounting periods inside a CLOSED financial year.",
        )
    existing = list(
        db.scalars(
            select(AccountingPeriod)
            .where(AccountingPeriod.fiscal_year_id == fy.id)
            .order_by(AccountingPeriod.start_date.asc())
        ).all()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Financial year '{fy.name}' already has {len(existing)} accounting period(s).",
        )

    created = 0
    for p_num, p_name, p_start, p_end in _build_monthly_ranges(fy.start_date, fy.end_date):
        db.add(
            AccountingPeriod(
                fiscal_year_id=fy.id,
                period_number=p_num,
                name=p_name,
                start_date=p_start,
                end_date=p_end,
                status="OPEN",
            )
        )
        created += 1

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="ACCOUNTING_PERIODS_GENERATED",
            entity_type="fiscal_years",
            entity_id=fy.id,
            after_data={"fiscal_year_name": fy.name, "periods_created": created},
        )
    )
    db.commit()
    db.refresh(fy)
    return _serialize_fiscal_year(db, fy)


def _evaluate_period_close_checks(db: Session, period: AccountingPeriod, fy: FiscalYear) -> PeriodCloseValidationResponse:
    checks: list[PeriodValidationItem] = []

    # 1. Unbalanced journal entries (header mismatch OR line sums mismatch on POSTED journals in period)
    unbalanced_hdr = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.entry_date >= period.start_date,
                JournalEntry.entry_date <= period.end_date,
                JournalEntry.status.in_(("POSTED", "REVERSED")),
                or_(
                    JournalEntry.total_debit != JournalEntry.total_credit,
                    JournalEntry.total_debit <= _ZERO,
                ),
            )
        )
        or 0
    )
    line_sums = db.execute(
        select(
            JournalEntry.id,
            JournalEntry.total_debit,
            JournalEntry.total_credit,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.journal_entry_id == JournalEntry.id)
        .where(
            JournalEntry.entry_date >= period.start_date,
            JournalEntry.entry_date <= period.end_date,
            JournalEntry.status.in_(("POSTED", "REVERSED")),
        )
        .group_by(JournalEntry.id, JournalEntry.total_debit, JournalEntry.total_credit)
    ).all()
    unbalanced_lines = sum(
        1
        for _, h_dr, h_cr, l_dr, l_cr in line_sums
        if _q2(l_dr) != _q2(l_cr) or _q2(l_dr) != _q2(h_dr) or _q2(l_cr) != _q2(h_cr)
    )
    total_unbal = unbalanced_hdr + unbalanced_lines
    checks.append(
        PeriodValidationItem(
            code="UNBALANCED_JOURNALS",
            category="General Ledger",
            severity="CRITICAL",
            passed=total_unbal == 0,
            is_blocking=total_unbal > 0,
            title="Balanced Journal Entries",
            detail=(
                "All posted journal entries in this period are balanced."
                if total_unbal == 0
                else f"Found {total_unbal} unbalanced posted journal entry(s) in {period.name}."
            ),
            count=total_unbal,
        )
    )

    # 2. Unposted draft transactions in period (Sales Invoices, Supplier Bills, Expenses, Returns, Manual Journals)
    draft_inv = int(
        db.scalar(
            select(func.count(SalesInvoice.id)).where(
                SalesInvoice.financial_status == "DRAFT",
                SalesInvoice.invoice_date >= period.start_date,
                SalesInvoice.invoice_date <= period.end_date,
            )
        )
        or 0
    )
    draft_bills = int(
        db.scalar(
            select(func.count(SupplierBill.id)).where(
                SupplierBill.status == "DRAFT",
                SupplierBill.bill_date >= period.start_date,
                SupplierBill.bill_date <= period.end_date,
            )
        )
        or 0
    )
    draft_exp = int(
        db.scalar(
            select(func.count(Expense.id)).where(
                Expense.status == "DRAFT",
                Expense.expense_date >= period.start_date,
                Expense.expense_date <= period.end_date,
            )
        )
        or 0
    )
    draft_sret = int(
        db.scalar(
            select(func.count(SalesReturn.id)).where(
                SalesReturn.status == "DRAFT",
                SalesReturn.return_date >= period.start_date,
                SalesReturn.return_date <= period.end_date,
            )
        )
        or 0
    )
    draft_pret = int(
        db.scalar(
            select(func.count(PurchaseReturn.id)).where(
                PurchaseReturn.status == "DRAFT",
                PurchaseReturn.return_date >= period.start_date,
                PurchaseReturn.return_date <= period.end_date,
            )
        )
        or 0
    )
    draft_je = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.status == "DRAFT",
                JournalEntry.entry_date >= period.start_date,
                JournalEntry.entry_date <= period.end_date,
            )
        )
        or 0
    )
    unposted_count = draft_inv + draft_bills + draft_exp + draft_sret + draft_pret + draft_je
    unposted_parts = [
        f"{cnt} {lbl}"
        for lbl, cnt in (
            ("draft invoice(s)", draft_inv),
            ("draft supplier bill(s)", draft_bills),
            ("draft expense(s)", draft_exp),
            ("draft sales return(s)", draft_sret),
            ("draft purchase return(s)", draft_pret),
            ("draft journal(s)", draft_je),
        )
        if cnt > 0
    ]
    checks.append(
        PeriodValidationItem(
            code="UNPOSTED_TRANSACTIONS",
            category="Draft Documents",
            severity="CRITICAL",
            passed=unposted_count == 0,
            is_blocking=unposted_count > 0,
            title="Unposted Transactions Check",
            detail=(
                "No unposted draft accounting documents exist in this period."
                if unposted_count == 0
                else f"Post or remove unposted documents before closing: {', '.join(unposted_parts)}."
            ),
            count=unposted_count,
        )
    )

    # 3. Pending accounting operations (Pending stock adjustments, unsettled offline receipts)
    pending_adj = int(
        db.scalar(
            select(func.count(StockAdjustment.id)).where(
                StockAdjustment.status == "PENDING_APPROVAL",
                StockAdjustment.effective_date >= period.start_date,
                StockAdjustment.effective_date <= period.end_date,
            )
        )
        or 0
    )
    pending_upi_receipts = int(
        db.scalar(
            select(func.count(CustomerReceipt.id)).where(
                CustomerReceipt.settlement_status.in_(("PENDING_SETTLEMENT", "UNSETTLED")),
                CustomerReceipt.receipt_date >= period.start_date,
                CustomerReceipt.receipt_date <= period.end_date,
            )
        )
        or 0
    )
    pending_ops = pending_adj + pending_upi_receipts
    pending_parts = [
        f"{cnt} {lbl}"
        for lbl, cnt in (
            ("pending stock adjustment approval(s)", pending_adj),
            ("unconfirmed offline UPI/cheque receipt(s)", pending_upi_receipts),
        )
        if cnt > 0
    ]
    checks.append(
        PeriodValidationItem(
            code="PENDING_OPERATIONS",
            category="Pending Approvals & Settlements",
            severity="CRITICAL",
            passed=pending_ops == 0,
            is_blocking=pending_ops > 0,
            title="Pending Accounting Operations",
            detail=(
                "No pending stock approvals or unconfirmed customer settlements in this period."
                if pending_ops == 0
                else f"Resolve pending accounting operations before closing: {', '.join(pending_parts)}."
            ),
            count=pending_ops,
        )
    )

    # 4. Unreconciled cash/bank transactions (warnings for unmatched bank lines / reopened cash closings)
    unmatched_bank_lines = int(
        db.scalar(
            select(func.count(BankStatementLine.id)).where(
                BankStatementLine.transaction_date >= period.start_date,
                BankStatementLine.transaction_date <= period.end_date,
                BankStatementLine.match_status.in_(("UNMATCHED", "PARTIALLY_MATCHED")),
            )
        )
        or 0
    )
    reopened_closings = int(
        db.scalar(
            select(func.count(DailyCashClosing.id)).where(
                DailyCashClosing.closing_date >= period.start_date,
                DailyCashClosing.closing_date <= period.end_date,
                DailyCashClosing.status.in_(("DRAFT", "REOPENED")),
            )
        )
        or 0
    )
    unrec_count = unmatched_bank_lines + reopened_closings
    checks.append(
        PeriodValidationItem(
            code="UNRECONCILED_CASH_BANK",
            category="Cash & Bank Reconciliation",
            severity="WARNING",
            passed=unrec_count == 0,
            is_blocking=False,
            title="Cash & Bank Reconciliation Review",
            detail=(
                "No unreconciled bank statement lines or reopened cash closings detected in this period."
                if unrec_count == 0
                else (
                    f"{unmatched_bank_lines} unmatched/partially-matched bank statement line(s) and "
                    f"{reopened_closings} draft/reopened daily cash closing(s) exist in {period.name}. Review BRS if applicable."
                )
            ),
            count=unrec_count,
        )
    )

    # 5. Unresolved stock discrepancies (negative on-hand/reserved/value or negative batches)
    neg_stock_count = int(
        db.scalar(
            select(func.count(InventoryBalance.id)).where(
                or_(
                    InventoryBalance.quantity_on_hand < _ZERO_Q3,
                    InventoryBalance.reserved_quantity < _ZERO_Q3,
                    InventoryBalance.total_inventory_value < _ZERO,
                )
            )
        )
        or 0
    )
    neg_batch_count = int(
        db.scalar(
            select(func.count(BatchInventoryBalance.id)).where(
                or_(
                    BatchInventoryBalance.quantity_on_hand < _ZERO_Q3,
                    BatchInventoryBalance.reserved_quantity < _ZERO_Q3,
                )
            )
        )
        or 0
    )
    stock_issues = neg_stock_count + neg_batch_count
    checks.append(
        PeriodValidationItem(
            code="STOCK_DISCREPANCIES",
            category="Inventory Valuation & Stock",
            severity="CRITICAL",
            passed=stock_issues == 0,
            is_blocking=stock_issues > 0,
            title="Inventory Integrity Check",
            detail=(
                "All product and batch inventory balances are non-negative and consistent."
                if stock_issues == 0
                else f"Detected {stock_issues} negative stock/batch balance anomaly(ies) requiring correction."
            ),
            count=stock_issues,
        )
    )

    # 6. Invalid ledger balances (AR/AP control account reconciliation + negative advance balances)
    cust_ov = get_customer_ledger_overview(db, as_of_date=period.end_date, page=1, page_size=1)
    sup_ov = get_supplier_ledger_overview(db, as_of_date=period.end_date, page=1, page_size=1)
    unreconciled_controls = [
        f"{c.account_code} (var {c.variance})"
        for c in (*cust_ov.reconciliation, *sup_ov.reconciliation)
        if not c.is_reconciled
    ]
    neg_advances = int(
        db.scalar(select(func.count(CustomerReceipt.id)).where(CustomerReceipt.unallocated_amount < _ZERO)) or 0
    ) + int(
        db.scalar(select(func.count(SupplierPayment.id)).where(SupplierPayment.unallocated_amount < _ZERO)) or 0
    )
    ledger_err_count = len(unreconciled_controls) + neg_advances
    checks.append(
        PeriodValidationItem(
            code="LEDGER_RECONCILIATION",
            category="AR / AP Control Reconciliation",
            severity="CRITICAL",
            passed=ledger_err_count == 0,
            is_blocking=ledger_err_count > 0,
            title="AR & AP Subledger vs GL Control Check",
            detail=(
                "Customer AR (1100/2200/2210) and Supplier AP (2100/1150/2150) reconcile cleanly with General Ledger as of period end."
                if ledger_err_count == 0
                else f"Ledger mismatch found: {', '.join(unreconciled_controls) or f'{neg_advances} negative advance(s)'}."
            ),
            count=ledger_err_count,
        )
    )

    blocking_count = sum(1 for c in checks if not c.passed and c.is_blocking)
    warning_count = sum(1 for c in checks if not c.passed and not c.is_blocking)
    user_ids = {
        uid for uid in (period.closed_by_user_id, period.reopened_by_user_id) if uid is not None
    }
    user_map = _user_names_map(db, user_ids)

    return PeriodCloseValidationResponse(
        period=_serialize_period(period, user_map),
        fiscal_year_id=fy.id,
        fiscal_year_name=fy.name,
        can_close=blocking_count == 0 and period.status == "OPEN" and fy.status != "CLOSED",
        blocking_count=blocking_count,
        warning_count=warning_count,
        checks=checks,
    )


def get_period_close_checks(
    db: Session,
    *,
    period_id: uuid.UUID,
    current_user: User,
) -> PeriodCloseValidationResponse:
    _require_fiscal_perm(db, current_user, "view")
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.id == period_id))
    if period is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accounting period not found.")
    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == period.fiscal_year_id))
    assert fy is not None
    return _evaluate_period_close_checks(db, period, fy)


def close_accounting_period(
    db: Session,
    *,
    period_id: uuid.UUID,
    payload: PeriodCloseRequest,
    current_user: User,
) -> AccountingPeriodResponse:
    _require_fiscal_perm(db, current_user, "close")
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit confirmation is required to close an accounting period.",
        )

    period = db.scalar(
        select(AccountingPeriod).where(AccountingPeriod.id == period_id).with_for_update(of=AccountingPeriod)
    )
    if period is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accounting period not found.")
    fy = db.scalar(
        select(FiscalYear).where(FiscalYear.id == period.fiscal_year_id).with_for_update(of=FiscalYear)
    )
    assert fy is not None
    if fy.status == "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Financial year '{fy.name}' is already CLOSED.",
        )
    if period.status == "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Accounting period '{period.name}' is already CLOSED.",
        )

    validation = _evaluate_period_close_checks(db, period, fy)
    if validation.blocking_count > 0:
        blocking_msgs = [f"[{c.code}] {c.detail}" for c in validation.checks if not c.passed and c.is_blocking]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot close period '{period.name}' due to critical validation failures: {' '.join(blocking_msgs)}",
        )

    warnings_payload = [
        {"code": c.code, "title": c.title, "detail": c.detail, "count": c.count}
        for c in validation.checks
        if not c.passed and not c.is_blocking
    ]
    now = datetime.now(timezone.utc)
    period.status = "CLOSED"
    period.closed_at = now
    period.closed_by_user_id = current_user.id
    period.closing_notes = payload.notes.strip() if payload.notes and payload.notes.strip() else None
    period.closing_warnings = warnings_payload or None

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="ACCOUNTING_PERIOD_CLOSED",
            entity_type="accounting_periods",
            entity_id=period.id,
            before_data={"status": "OPEN"},
            after_data={
                "fiscal_year_id": str(fy.id),
                "fiscal_year_name": fy.name,
                "period_name": period.name,
                "status": "CLOSED",
                "closing_notes": period.closing_notes,
                "warnings_count": len(warnings_payload),
            },
        )
    )
    db.commit()
    db.refresh(period)
    user_map = _user_names_map(
        db,
        {uid for uid in (period.closed_by_user_id, period.reopened_by_user_id) if uid is not None},
    )
    return _serialize_period(period, user_map)


def reopen_accounting_period(
    db: Session,
    *,
    period_id: uuid.UUID,
    payload: PeriodReopenRequest,
    current_user: User,
) -> AccountingPeriodResponse:
    _require_fiscal_perm(db, current_user, "reopen")
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit confirmation is required to reopen a closed accounting period.",
        )
    reason_clean = payload.reason.strip()
    if len(reason_clean) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A mandatory reopening reason (at least 5 characters) is required.",
        )

    period = db.scalar(
        select(AccountingPeriod).where(AccountingPeriod.id == period_id).with_for_update(of=AccountingPeriod)
    )
    if period is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accounting period not found.")
    fy = db.scalar(
        select(FiscalYear).where(FiscalYear.id == period.fiscal_year_id).with_for_update(of=FiscalYear)
    )
    assert fy is not None
    if fy.status == "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reopen period '{period.name}' because financial year '{fy.name}' has already completed year-end closing.",
        )
    if period.status != "CLOSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Accounting period '{period.name}' is already OPEN.",
        )

    now = datetime.now(timezone.utc)
    period.status = "OPEN"
    period.reopened_at = now
    period.reopened_by_user_id = current_user.id
    period.reopening_reason = reason_clean

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="ACCOUNTING_PERIOD_REOPENED",
            entity_type="accounting_periods",
            entity_id=period.id,
            before_data={"status": "CLOSED"},
            after_data={
                "fiscal_year_id": str(fy.id),
                "fiscal_year_name": fy.name,
                "period_name": period.name,
                "status": "OPEN",
                "reopening_reason": reason_clean,
            },
        )
    )
    db.commit()
    db.refresh(period)
    user_map = _user_names_map(
        db,
        {uid for uid in (period.closed_by_user_id, period.reopened_by_user_id) if uid is not None},
    )
    return _serialize_period(period, user_map)


def _compute_year_end_state(
    db: Session,
    fy: FiscalYear,
    *,
    equity_account_id: uuid.UUID | None = None,
) -> tuple[FiscalYearClosePreviewResponse, list[dict], Account | None, list[JournalLineInput], dict]:
    periods = list(
        db.scalars(
            select(AccountingPeriod)
            .where(AccountingPeriod.fiscal_year_id == fy.id)
            .order_by(AccountingPeriod.start_date.asc())
        ).all()
    )
    open_periods = [p for p in periods if p.status != "CLOSED"]

    blockers: list[str] = []
    warnings: list[str] = []
    already_closed = fy.status == "CLOSED" or fy.closing_journal_entry_id is not None

    if already_closed:
        blockers.append(f"Financial year '{fy.name}' is already closed.")
    if len(periods) == 0:
        blockers.append("No accounting periods are configured for this financial year. Generate and close monthly periods first.")
    elif open_periods:
        names = ", ".join(p.name for p in open_periods[:4])
        extra = f" (+{len(open_periods) - 4} more)" if len(open_periods) > 4 else ""
        blockers.append(f"{len(open_periods)} monthly accounting period(s) are still OPEN: {names}{extra}.")

    # Unposted drafts inside entire FY window
    draft_counts = (
        db.scalar(
            select(func.count(SalesInvoice.id)).where(
                SalesInvoice.financial_status == "DRAFT",
                SalesInvoice.invoice_date >= fy.start_date,
                SalesInvoice.invoice_date <= fy.end_date,
            )
        )
        or 0
    ) + (
        db.scalar(
            select(func.count(SupplierBill.id)).where(
                SupplierBill.status == "DRAFT",
                SupplierBill.bill_date >= fy.start_date,
                SupplierBill.bill_date <= fy.end_date,
            )
        )
        or 0
    ) + (
        db.scalar(
            select(func.count(Expense.id)).where(
                Expense.status == "DRAFT",
                Expense.expense_date >= fy.start_date,
                Expense.expense_date <= fy.end_date,
            )
        )
        or 0
    ) + (
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.status == "DRAFT",
                JournalEntry.entry_date >= fy.start_date,
                JournalEntry.entry_date <= fy.end_date,
            )
        )
        or 0
    ) + (
        db.scalar(
            select(func.count(StockAdjustment.id)).where(
                StockAdjustment.status == "PENDING_APPROVAL",
                StockAdjustment.effective_date >= fy.start_date,
                StockAdjustment.effective_date <= fy.end_date,
            )
        )
        or 0
    )
    if draft_counts > 0:
        blockers.append(f"{draft_counts} unposted draft or pending approval record(s) still exist inside {fy.name}.")

    # Trial balance verification up to fy.end_date (all active posted entries + reversal pairs)
    tb_row = db.execute(
        select(
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date <= fy.end_date,
        )
    ).one()
    tb_dr = _q2(tb_row[0])
    tb_cr = _q2(tb_row[1])
    tb_balanced = tb_dr == tb_cr
    if not tb_balanced:
        blockers.append(f"Trial balance is out of balance as of {fy.end_date.isoformat()} (Debit {tb_dr} != Credit {tb_cr}).")

    # Check Equity target accounts (prefer 3200 Retained Earnings, fallback 3100 Owner Capital)
    equity_acc_rows = list(
        db.scalars(
            select(Account)
            .where(Account.account_type == "EQUITY", Account.is_active.is_(True))
            .order_by(Account.code.asc())
        ).all()
    )
    equity_options = [
        {"id": str(a.id), "code": a.code, "name": a.name, "label": f"{a.code} - {a.name}"}
        for a in equity_acc_rows
    ]
    target_equity: Account | None = None
    if equity_account_id is not None:
        target_equity = next((a for a in equity_acc_rows if a.id == equity_account_id), None)
        if target_equity is None:
            blockers.append("Selected target Equity account was not found or is inactive.")
    else:
        target_equity = next((a for a in equity_acc_rows if a.code == "3200"), None) or next(
            (a for a in equity_acc_rows if a.code == "3100"), equity_acc_rows[0] if equity_acc_rows else None
        )
    if target_equity is None:
        blockers.append("No active EQUITY account (such as 3200 Retained Earnings) exists in Chart of Accounts.")

    # Compute FY Revenue & Expense closing balances inside [fy.start_date, fy.end_date] (excluding YEAR_END_CLOSE)
    ie_rows = db.execute(
        select(
            Account.id,
            Account.code,
            Account.name,
            Account.account_type,
            Account.normal_balance,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            Account.account_type.in_(("REVENUE", "EXPENSE")),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= fy.start_date,
            JournalEntry.entry_date <= fy.end_date,
            JournalEntry.source_type != "YEAR_END_CLOSE",
        )
        .group_by(Account.id, Account.code, Account.name, Account.account_type, Account.normal_balance)
        .order_by(Account.code.asc())
    ).all()

    total_rev = _ZERO
    total_exp = _ZERO
    ie_close_lines: list[FiscalAccountCloseLine] = []
    closing_journal_lines: list[JournalLineInput] = []

    for acc_id, code, name, acc_type, norm_bal, dr_raw, cr_raw in ie_rows:
        dr = _q2(dr_raw)
        cr = _q2(cr_raw)
        if acc_type == "REVENUE":
            net = _q2(cr - dr)
            total_rev = _q2(total_rev + net)
            if net != _ZERO:
                closing_journal_lines.append(
                    JournalLineInput(
                        account_id=acc_id,
                        description=f"Year-end close {fy.name}: {code} {name}",
                        debit_amount=net if net > _ZERO else _ZERO,
                        credit_amount=abs(net) if net < _ZERO else _ZERO,
                    )
                )
        else:
            net = _q2(dr - cr)
            total_exp = _q2(total_exp + net)
            if net != _ZERO:
                closing_journal_lines.append(
                    JournalLineInput(
                        account_id=acc_id,
                        description=f"Year-end close {fy.name}: {code} {name}",
                        debit_amount=abs(net) if net < _ZERO else _ZERO,
                        credit_amount=net if net > _ZERO else _ZERO,
                    )
                )
        if net != _ZERO:
            ie_close_lines.append(
                FiscalAccountCloseLine(
                    account_id=acc_id,
                    account_code=code,
                    account_name=name,
                    account_type=acc_type,
                    normal_balance=norm_bal,
                    debit_total=dr,
                    credit_total=cr,
                    closing_balance=net,
                )
            )

    net_profit_loss = _q2(total_rev - total_exp)
    if net_profit_loss != _ZERO and target_equity is not None and closing_journal_lines:
        closing_journal_lines.append(
            JournalLineInput(
                account_id=target_equity.id,
                description=(
                    f"Transfer Net Profit for {fy.name} to {target_equity.name}"
                    if net_profit_loss > _ZERO
                    else f"Transfer Net Loss for {fy.name} to {target_equity.name}"
                ),
                debit_amount=abs(net_profit_loss) if net_profit_loss < _ZERO else _ZERO,
                credit_amount=net_profit_loss if net_profit_loss > _ZERO else _ZERO,
            )
        )

    # Cumulative Balance Sheet accounts (ASSET / LIABILITY / EQUITY) up to fy.end_date
    bs_rows = db.execute(
        select(
            Account.id,
            Account.code,
            Account.name,
            Account.account_type,
            Account.normal_balance,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .outerjoin(
            JournalEntryLine,
            JournalEntryLine.account_id == Account.id,
        )
        .outerjoin(
            JournalEntry,
            and_(
                JournalEntry.id == JournalEntryLine.journal_entry_id,
                JournalEntry.status.in_(("POSTED", "REVERSED")),
                JournalEntry.entry_date <= fy.end_date,
            ),
        )
        .where(Account.account_type.in_(("ASSET", "LIABILITY", "EQUITY")))
        .group_by(Account.id, Account.code, Account.name, Account.account_type, Account.normal_balance)
        .order_by(Account.code.asc())
    ).all()

    bs_preview: list[FiscalAccountCloseLine] = []
    bs_snapshot_accounts: list[dict] = []
    assets_total = _ZERO
    liabilities_total = _ZERO
    equity_total = _ZERO

    for acc_id, code, name, acc_type, norm_bal, dr_raw, cr_raw in bs_rows:
        dr = _q2(dr_raw)
        cr = _q2(cr_raw)
        # Apply preview transfer effect if not yet closed
        if not already_closed and target_equity is not None and acc_id == target_equity.id and net_profit_loss != _ZERO:
            if net_profit_loss > _ZERO:
                cr = _q2(cr + net_profit_loss)
            else:
                dr = _q2(dr + abs(net_profit_loss))

        bal = _q2(dr - cr) if norm_bal == "DEBIT" else _q2(cr - dr)
        signed_effect = _q2(dr - cr) if acc_type == "ASSET" else _q2(cr - dr)
        if acc_type == "ASSET":
            assets_total = _q2(assets_total + signed_effect)
        elif acc_type == "LIABILITY":
            liabilities_total = _q2(liabilities_total + signed_effect)
        else:
            equity_total = _q2(equity_total + signed_effect)

        if dr != _ZERO or cr != _ZERO or bal != _ZERO:
            item = FiscalAccountCloseLine(
                account_id=acc_id,
                account_code=code,
                account_name=name,
                account_type=acc_type,
                normal_balance=norm_bal,
                debit_total=dr,
                credit_total=cr,
                closing_balance=bal,
            )
            bs_preview.append(item)
            bs_snapshot_accounts.append(
                {
                    "account_id": str(acc_id),
                    "account_code": code,
                    "account_name": name,
                    "account_type": acc_type,
                    "normal_balance": norm_bal,
                    "balance": str(bal),
                }
            )

    if assets_total != _q2(liabilities_total + equity_total):
        warnings.append(
            f"Balance Sheet equation variance detected ({assets_total} vs L+E {liabilities_total + equity_total}); check opening adjustments."
        )

    # Customer & Supplier subledger carry-forward balances
    cust_ov = get_customer_ledger_overview(db, as_of_date=fy.end_date, page=1, page_size=500)
    sup_ov = get_supplier_ledger_overview(db, as_of_date=fy.end_date, page=1, page_size=500)

    # Inventory valuation carry-forward snapshot
    inv_totals = db.execute(
        select(
            func.coalesce(func.sum(InventoryBalance.quantity_on_hand), _ZERO_Q3),
            func.coalesce(func.sum(InventoryBalance.total_inventory_value), _ZERO),
        )
    ).one()
    inv_qty_total = _q3(inv_totals[0])
    inv_val_total = _q2(inv_totals[1])

    next_fy = db.scalar(
        select(FiscalYear)
        .where(FiscalYear.start_date > fy.end_date)
        .order_by(FiscalYear.start_date.asc())
        .limit(1)
    )

    if not closing_journal_lines:
        warnings.append("Zero revenue and expense activity in this financial year; closing will archive balances without generating a P&L transfer journal.")

    preview = FiscalYearClosePreviewResponse(
        fiscal_year_id=fy.id,
        fiscal_year_name=fy.name,
        start_date=fy.start_date,
        end_date=fy.end_date,
        status=fy.status,
        can_close=len(blockers) == 0,
        already_closed=already_closed,
        blockers=blockers,
        warnings=warnings,
        open_periods_count=len(open_periods),
        total_periods_count=len(periods),
        trial_balance_debit=tb_dr,
        trial_balance_credit=tb_cr,
        trial_balance_balanced=tb_balanced,
        total_revenue=total_rev,
        total_expenses=total_exp,
        net_profit_loss=net_profit_loss,
        recommended_equity_account_id=target_equity.id if target_equity else None,
        recommended_equity_account_label=f"{target_equity.code} - {target_equity.name}" if target_equity else None,
        equity_accounts=equity_options,
        income_expense_accounts=ie_close_lines,
        balance_sheet_preview=bs_preview,
        assets_total=assets_total,
        liabilities_total=liabilities_total,
        equity_total_after_close=equity_total,
        ar_subledger_total=cust_ov.summary.total_receivable,
        ap_subledger_total=sup_ov.summary.total_payable,
        inventory_qty_total=inv_qty_total,
        inventory_valuation_total=inv_val_total,
        next_fiscal_year_id=next_fy.id if next_fy else None,
        next_fiscal_year_name=next_fy.name if next_fy else None,
    )

    carry_snapshot_extra = {
        "balance_sheet_accounts": bs_snapshot_accounts,
        "assets_total": str(assets_total),
        "liabilities_total": str(liabilities_total),
        "equity_total": str(equity_total),
        "total_revenue": str(total_rev),
        "total_expenses": str(total_exp),
        "net_profit_loss": str(net_profit_loss),
        "ar_subledger_total": str(cust_ov.summary.total_receivable),
        "customer_advances_total": str(cust_ov.summary.total_unallocated_advances),
        "ap_subledger_total": str(sup_ov.summary.total_payable),
        "supplier_advances_total": str(sup_ov.summary.total_supplier_advances),
        "inventory_qty_total": str(inv_qty_total),
        "inventory_valuation_total": str(inv_val_total),
        "customer_balances": [
            {
                "customer_id": str(c.customer_id),
                "customer_name": c.name,
                "outstanding_receivable": str(c.outstanding_receivable),
                "unallocated_advance": str(c.unallocated_advance),
                "net_balance": str(c.net_balance),
            }
            for c in cust_ov.items
            if c.outstanding_receivable != _ZERO or c.unallocated_advance != _ZERO
        ],
        "supplier_balances": [
            {
                "supplier_id": str(s.supplier_id),
                "supplier_name": s.name,
                "outstanding_payable": str(s.outstanding_payable),
                "unallocated_advance": str(s.unallocated_advance),
                "net_balance": str(s.net_balance),
            }
            for s in sup_ov.items
            if s.outstanding_payable != _ZERO or s.unallocated_advance != _ZERO
        ],
    }

    return preview, bs_snapshot_accounts, target_equity, closing_journal_lines, carry_snapshot_extra


def preview_fiscal_year_close(
    db: Session,
    *,
    fy_id: uuid.UUID,
    equity_account_id: uuid.UUID | None,
    current_user: User,
) -> FiscalYearClosePreviewResponse:
    _require_fiscal_perm(db, current_user, "view")
    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fy_id))
    if fy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
    preview, _, _, _, _ = _compute_year_end_state(db, fy, equity_account_id=equity_account_id)
    return preview


def close_fiscal_year(
    db: Session,
    *,
    fy_id: uuid.UUID,
    payload: FiscalYearCloseRequest,
    current_user: User,
) -> FiscalYearResponse:
    _require_fiscal_perm(db, current_user, "close")
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit confirmation is required to execute financial year closing.",
        )

    fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fy_id).with_for_update(of=FiscalYear))
    if fy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial year not found.")
    if fy.status == "CLOSED" or fy.closing_journal_entry_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Financial year '{fy.name}' has already been closed. Duplicate year-end closing is not allowed.",
        )

    preview, _, target_equity, closing_journal_lines, snapshot_data = _compute_year_end_state(
        db,
        fy,
        equity_account_id=payload.equity_account_id,
    )
    if not preview.can_close:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot close financial year '{fy.name}': {' '.join(preview.blockers)}",
        )

    closing_je: JournalEntry | None = None
    if closing_journal_lines:
        closing_je = create_journal_internal(
            db,
            entry_date=fy.end_date,
            description=(
                f"Year-End Closing Entry for {fy.name} "
                f"(Net {'Profit' if preview.net_profit_loss >= _ZERO else 'Loss'}: Rs. {abs(preview.net_profit_loss)})"
            ),
            source_type="YEAR_END_CLOSE",
            source_id=fy.id,
            reference_number=fy.code or fy.name,
            lines=closing_journal_lines,
            user_id=current_user.id,
            post_immediately=True,
            enforce_open_period=False,
        )

    now = datetime.now(timezone.utc)
    prev_status = fy.status
    fy.status = "CLOSED"
    fy.closed_at = now
    fy.closed_by_user_id = current_user.id
    fy.closing_journal_entry_id = closing_je.id if closing_je else None
    fy.closing_equity_account_id = target_equity.id if target_equity else None
    fy.closing_net_profit_loss = preview.net_profit_loss
    fy.closing_notes = payload.notes.strip() if payload.notes and payload.notes.strip() else None
    fy.closing_snapshot = snapshot_data

    # Carry forward balances into the next financial year if it already exists
    next_fy_target: FiscalYear | None = None
    if payload.activate_next_fiscal_year_id is not None:
        next_fy_target = db.scalar(
            select(FiscalYear)
            .where(FiscalYear.id == payload.activate_next_fiscal_year_id)
            .with_for_update(of=FiscalYear)
        )
        if next_fy_target is None or next_fy_target.start_date <= fy.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Selected next financial year is invalid.",
            )
    else:
        next_fy_target = db.scalar(
            select(FiscalYear)
            .where(FiscalYear.start_date > fy.end_date)
            .order_by(FiscalYear.start_date.asc())
            .with_for_update(of=FiscalYear)
            .limit(1)
        )

    if next_fy_target is not None:
        next_fy_target.opening_snapshot = {
            "carried_forward_from_fy_id": str(fy.id),
            "carried_forward_from_fy_name": fy.name,
            "opening_date": next_fy_target.start_date.isoformat(),
            **{
                k: snapshot_data[k]
                for k in (
                    "balance_sheet_accounts",
                    "assets_total",
                    "liabilities_total",
                    "equity_total",
                    "ar_subledger_total",
                    "customer_advances_total",
                    "ap_subledger_total",
                    "supplier_advances_total",
                    "inventory_qty_total",
                    "inventory_valuation_total",
                    "customer_balances",
                    "supplier_balances",
                )
            },
        }
        if payload.activate_next_fiscal_year_id is not None and next_fy_target.status == "UPCOMING":
            other_active = db.scalar(
                select(FiscalYear).where(FiscalYear.status == "ACTIVE", FiscalYear.id != next_fy_target.id)
            )
            if other_active is None:
                next_fy_target.status = "ACTIVE"

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="FISCAL_YEAR_CLOSED",
            entity_type="fiscal_years",
            entity_id=fy.id,
            before_data={"status": prev_status},
            after_data={
                "name": fy.name,
                "status": "CLOSED",
                "closing_journal_number": closing_je.entry_number if closing_je else None,
                "net_profit_loss": str(preview.net_profit_loss),
                "equity_account_id": str(target_equity.id) if target_equity else None,
                "carried_forward_to_fy": next_fy_target.name if next_fy_target else None,
            },
        )
    )
    db.commit()
    db.refresh(fy)
    return _serialize_fiscal_year(db, fy)


def list_fiscal_audit_logs(
    db: Session,
    *,
    current_user: User,
    limit: int = 50,
) -> list[FiscalAuditLogResponse]:
    _require_fiscal_perm(db, current_user, "view")
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type.in_(("fiscal_years", "accounting_periods")))
            .order_by(AuditLog.created_at.desc())
            .limit(min(max(limit, 1), 200))
        ).all()
    )
    user_ids = {r.user_id for r in rows if r.user_id is not None}
    user_map = _user_names_map(db, user_ids)
    return [
        FiscalAuditLogResponse(
            id=r.id,
            user_id=r.user_id,
            actor_name=user_map.get(r.user_id) if r.user_id else None,
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            before_data=r.before_data,
            after_data=r.after_data,
            created_at=r.created_at,
        )
        for r in rows
    ]
