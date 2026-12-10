"""Cash Book, UPI Collection Register, Bank Book/Transfers, Bank Statement Import & Reconciliation, Daily Closing, and Payment Summary services."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import (
    Account,
    BankAccount,
    BankReconciliationMatch,
    BankStatementImport,
    BankStatementLine,
    BankTransaction,
    DailyCashClosing,
    JournalEntry,
    JournalEntryLine,
)
from app.models.auth import User
from app.models.billing import CustomerReceipt, CustomerRefund
from app.models.expense import ExpensePayment
from app.models.governance import AuditLog
from app.models.purchasing import SupplierPayment
from app.repositories.accounting import AccountingRepository
from app.schemas.accounting import BankAccountResponse, JournalLineInput
from app.schemas.cash_bank import (
    BankAccountOverviewItem,
    BankAccountUpdate,
    BankBookEntry,
    BankBookResponse,
    BankReconciliationMatchDetail,
    BankReconciliationStatementResponse,
    BankStatementImportCommitRequest,
    BankStatementImportSummary,
    BankStatementLineResponse,
    BankStatementPreviewLine,
    BankStatementPreviewResponse,
    BankTransferCreate,
    BankTransferResponse,
    CashBankDepositWithdrawCreate,
    CashBookEntry,
    CashBookResponse,
    DailyClosingCreateRequest,
    DailyClosingPreviewResponse,
    DailyClosingReopenRequest,
    DailyClosingResponse,
    DailyPaymentSummaryBucket,
    IgnoreStatementLineRequest,
    ManualMatchRequest,
    MonthlyPaymentSummaryBucket,
    PaymentCategorySummaryRow,
    PaymentModeSummaryRow,
    PaymentSummaryResponse,
    ReconciliationCandidateItem,
    UnmatchRequest,
    UpiRegisterResponse,
    UpiRegisterSummary,
    UpiTransactionRow,
)
from app.services.accounting import _serialize_bank_account, create_journal_internal
from app.services.auth import get_user_permissions, get_user_roles
from app.services.governance import validate_open_posting_date
from app.services.idempotency import mark_idempotency_completed, reserve_idempotency_key
from app.services.product_import import _norm_header, _parse_csv_rows, _parse_xlsx_rows

_ZERO = Decimal("0.00")
_UTR_PATTERNS = (
    re.compile(r"(?:UPI|UTR|IMPS|NEFT|RTGS|REF|TXN|RRN)[:/\-\s#]*([A-Z0-9]{6,22})", re.IGNORECASE),
    re.compile(r"\b(\d{12})\b"),
)


def _q2(val: Decimal | int | float | str | None) -> Decimal:
    if val is None or val == "":
        return _ZERO
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _has_perm(db: Session, user: User, module: str, action: str) -> bool:
    roles = get_user_roles(db, user.id)
    if "owner" in roles or "admin" in roles:
        return True
    perms = get_user_permissions(db, user.id)
    return f"{module}:{action}" in perms


def _default_window(from_date: date | None, to_date: date | None) -> tuple[date, date]:
    eff_to = to_date or date.today()
    eff_from = from_date or eff_to.replace(day=1)
    if eff_from > eff_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )
    return eff_from, eff_to


def _gl_net_balance_up_to(
    db: Session,
    *,
    account_ids: list[uuid.UUID],
    end_date: date,
    inclusive: bool = True,
) -> Decimal:
    if not account_ids:
        return _ZERO
    cond = (
        JournalEntry.entry_date <= end_date
        if inclusive
        else JournalEntry.entry_date < end_date
    )
    dr, cr = db.execute(
        select(
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            JournalEntryLine.account_id.in_(account_ids),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            cond,
        )
    ).one()
    return _q2(_q2(dr) - _q2(cr))


# ---------------------------------------------------------------------------
# Cash Book
# ---------------------------------------------------------------------------


def get_cash_book(
    db: Session,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    source_type: str | None = None,
    search: str | None = None,
) -> CashBookResponse:
    eff_from, eff_to = _default_window(from_date, to_date)
    cash_acc = AccountingRepository.get_account_by_code(db, "1010")
    if cash_acc is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="GL Account 1010 (Cash in Hand) is missing.")

    opening_cash = _gl_net_balance_up_to(db, account_ids=[cash_acc.id], end_date=eff_from, inclusive=False)
    gl_end = _gl_net_balance_up_to(db, account_ids=[cash_acc.id], end_date=eff_to, inclusive=True)

    rows = db.execute(
        select(JournalEntryLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            JournalEntryLine.account_id == cash_acc.id,
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= eff_from,
            JournalEntry.entry_date <= eff_to,
        )
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.created_at.asc(), JournalEntryLine.line_number.asc())
    ).all()

    # Load linked subledger labels without duplicate queries
    rec_ids = [je.source_id for _, je in rows if je.source_type == "CUSTOMER_RECEIPT" and je.source_id]
    epay_ids = [je.source_id for _, je in rows if je.source_type == "EXPENSE_PAYMENT" and je.source_id]
    spay_ids = [je.source_id for _, je in rows if je.source_type == "SUPPLIER_PAYMENT" and je.source_id]
    ref_ids = [je.source_id for _, je in rows if je.source_type == "CUSTOMER_REFUND" and je.source_id]
    btxn_ids = [je.source_id for _, je in rows if je.source_type == "BANK" and je.source_id]

    rec_map = {r.id: r for r in db.scalars(select(CustomerReceipt).where(CustomerReceipt.id.in_(rec_ids))).all()} if rec_ids else {}
    epay_map = {e.id: e for e in db.scalars(select(ExpensePayment).where(ExpensePayment.id.in_(epay_ids))).all()} if epay_ids else {}
    spay_map = {s.id: s for s in db.scalars(select(SupplierPayment).where(SupplierPayment.id.in_(spay_ids))).all()} if spay_ids else {}
    ref_map = {f.id: f for f in db.scalars(select(CustomerRefund).where(CustomerRefund.id.in_(ref_ids))).all()} if ref_ids else {}
    btxn_map = {b.id: b for b in db.scalars(select(BankTransaction).where(BankTransaction.id.in_(btxn_ids))).all()} if btxn_ids else {}

    src_filter = source_type.strip().upper() if source_type and source_type.strip() else None
    q_filter = search.strip().lower() if search and search.strip() else None

    running = opening_cash
    tot_rec = _ZERO
    tot_pay = _ZERO
    cash_cust_rec = _ZERO
    cash_exp = _ZERO
    cash_sup = _ZERO
    cash_ref = _ZERO
    bank_dep = _ZERO
    bank_wd = _ZERO
    other_cash = _ZERO
    entries: list[CashBookEntry] = []

    for line, je in rows:
        debit = _q2(line.debit_amount)
        credit = _q2(line.credit_amount)
        running = _q2(running + debit - credit)
        tot_rec = _q2(tot_rec + debit)
        tot_pay = _q2(tot_pay + credit)

        category_label = "Journal Entry"
        doc_no = je.reference_number or je.entry_number
        party = "Counter / General Ledger"
        desc = line.description or je.description

        if je.source_type == "CUSTOMER_RECEIPT" and je.source_id in rec_map:
            r = rec_map[je.source_id]
            category_label = "Customer Cash Receipt"
            doc_no = r.receipt_number
            party = r.customer.name if r.customer else "Customer"
            cash_cust_rec = _q2(cash_cust_rec + debit - credit)
        elif je.source_type == "EXPENSE_PAYMENT" and je.source_id in epay_map:
            ep = epay_map[je.source_id]
            category_label = "Cash Expense Payment"
            doc_no = ep.payment_number
            party = ep.expense.paid_to if ep.expense else "Expense"
            cash_exp = _q2(cash_exp + credit - debit)
        elif je.source_type == "SUPPLIER_PAYMENT" and je.source_id in spay_map:
            sp = spay_map[je.source_id]
            category_label = "Supplier Cash Payment"
            doc_no = sp.payment_number
            party = sp.supplier.name if sp.supplier else "Supplier"
            cash_sup = _q2(cash_sup + credit - debit)
        elif je.source_type == "CUSTOMER_REFUND" and je.source_id in ref_map:
            rf = ref_map[je.source_id]
            category_label = "Customer Cash Refund"
            doc_no = rf.refund_number
            party = rf.customer.name if rf.customer else "Customer"
            cash_ref = _q2(cash_ref + credit - debit)
        elif je.source_type == "BANK" and je.source_id in btxn_map:
            bt = btxn_map[je.source_id]
            bname = bt.bank_account.account_name if bt.bank_account else "Bank"
            if credit > _ZERO:
                category_label = "Cash Deposit to Bank"
                bank_dep = _q2(bank_dep + credit)
            else:
                category_label = "Cash Withdrawal from Bank"
                bank_wd = _q2(bank_wd + debit)
            doc_no = bt.reference_number or je.entry_number
            party = bname
        elif je.source_type == "PETTY_CASH":
            category_label = "Petty Cash Transfer"
            party = "Petty Cash Fund"
            other_cash = _q2(other_cash + debit - credit)
        elif je.source_type == "CASH_ADJUSTMENT":
            category_label = "Cash Over/Short Adjustment"
            party = "Daily Cash Closing"
            other_cash = _q2(other_cash + debit - credit)
        else:
            if je.source_type == "REVERSAL":
                category_label = "GL Reversal"
            other_cash = _q2(other_cash + debit - credit)

        if src_filter and je.source_type != src_filter:
            continue
        if q_filter:
            hay = f"{doc_no} {party} {desc} {je.entry_number} {category_label}".lower()
            if q_filter not in hay:
                continue

        entries.append(
            CashBookEntry(
                entry_id=line.id,
                entry_date=je.entry_date,
                source_type=je.source_type,
                category_label=category_label,
                document_number=doc_no,
                party_or_counter=party,
                description=desc,
                reference_number=je.reference_number,
                journal_entry_number=je.entry_number,
                receipt_amount=debit,
                payment_amount=credit,
                running_balance=running,
                status=je.status,
            )
        )

    closing_cash = _q2(opening_cash + tot_rec - tot_pay)
    variance = _q2(closing_cash - gl_end)
    return CashBookResponse(
        from_date=eff_from,
        to_date=eff_to,
        opening_cash_balance=opening_cash,
        total_cash_receipts=tot_rec,
        total_cash_payments=tot_pay,
        closing_cash_balance=closing_cash,
        gl_1010_balance=gl_end,
        gl_variance=variance,
        is_reconciled=(variance == _ZERO),
        cash_customer_receipts=cash_cust_rec,
        cash_expenses=cash_exp,
        cash_supplier_payments=cash_sup,
        cash_refunds=cash_ref,
        bank_cash_deposits=bank_dep,
        bank_cash_withdrawals=bank_wd,
        other_cash_entries=other_cash,
        entries=entries,
    )


# ---------------------------------------------------------------------------
# Active Bank Reconciliation Match Helpers
# ---------------------------------------------------------------------------


def _load_active_match_index(
    db: Session,
) -> tuple[
    dict[tuple[str, uuid.UUID], Decimal],
    dict[tuple[str, uuid.UUID], list[str]],
    dict[uuid.UUID, Decimal],
    dict[uuid.UUID, list[str]],
]:
    """Return active reconciliation sums and statement refs keyed by (source_type, source_id) and journal_id."""
    matches = db.execute(
        select(BankReconciliationMatch, BankStatementLine, BankStatementImport)
        .join(BankStatementLine, BankStatementLine.id == BankReconciliationMatch.statement_line_id)
        .join(BankStatementImport, BankStatementImport.id == BankStatementLine.import_id)
        .where(BankReconciliationMatch.is_active.is_(True))
    ).all()

    by_src_amt: dict[tuple[str, uuid.UUID], Decimal] = defaultdict(lambda: _ZERO)
    by_src_refs: dict[tuple[str, uuid.UUID], list[str]] = defaultdict(list)
    btxn_ids: list[uuid.UUID] = []

    for m, line, imp in matches:
        key = (m.erp_source_type, m.erp_source_id)
        by_src_amt[key] = _q2(by_src_amt[key] + _q2(m.matched_amount))
        ref_lbl = f"{imp.import_batch_number}#L{line.line_number}"
        if ref_lbl not in by_src_refs[key]:
            by_src_refs[key].append(ref_lbl)
        if m.erp_source_type == "BANK_TXN":
            btxn_ids.append(m.erp_source_id)

    by_je_amt: dict[uuid.UUID, Decimal] = defaultdict(lambda: _ZERO)
    by_je_refs: dict[uuid.UUID, list[str]] = defaultdict(list)
    if btxn_ids:
        btxns = db.scalars(select(BankTransaction).where(BankTransaction.id.in_(btxn_ids))).all()
        for bt in btxns:
            if bt.journal_entry_id is not None:
                bkey = ("BANK_TXN", bt.id)
                by_je_amt[bt.journal_entry_id] = _q2(by_je_amt[bt.journal_entry_id] + by_src_amt[bkey])
                for ref in by_src_refs[bkey]:
                    if ref not in by_je_refs[bt.journal_entry_id]:
                        by_je_refs[bt.journal_entry_id].append(ref)

    return by_src_amt, by_src_refs, by_je_amt, by_je_refs


def _reconcile_status_for_tx(
    *,
    source_type: str,
    source_id: uuid.UUID,
    journal_entry_id: uuid.UUID | None,
    amount: Decimal,
    settlement_status: str,
    by_src_amt: dict[tuple[str, uuid.UUID], Decimal],
    by_src_refs: dict[tuple[str, uuid.UUID], list[str]],
    by_je_amt: dict[uuid.UUID, Decimal],
    by_je_refs: dict[uuid.UUID, list[str]],
) -> tuple[str, Decimal, list[str]]:
    direct_amt = by_src_amt.get((source_type, source_id), _ZERO)
    refs = list(by_src_refs.get((source_type, source_id), []))
    if journal_entry_id is not None and direct_amt < amount:
        via_je = by_je_amt.get(journal_entry_id, _ZERO)
        if via_je > _ZERO:
            direct_amt = min(amount, _q2(direct_amt + via_je))
            for r in by_je_refs.get(journal_entry_id, []):
                if r not in refs:
                    refs.append(r)

    if settlement_status == "PENDING_VERIFICATION" and direct_amt == _ZERO:
        return "PENDING_SETTLEMENT", _ZERO, refs
    if direct_amt >= amount:
        return "MATCHED", _q2(direct_amt), refs
    if direct_amt > _ZERO:
        return "PARTIAL", _q2(direct_amt), refs
    return "UNMATCHED", _ZERO, refs


# ---------------------------------------------------------------------------
# UPI Collection & Payment Register
# ---------------------------------------------------------------------------


def get_upi_register(
    db: Session,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    direction: str | None = None,
    settlement_status: str | None = None,
    reconciliation_status: str | None = None,
    search: str | None = None,
) -> UpiRegisterResponse:
    eff_from, eff_to = _default_window(from_date, to_date)
    by_src_amt, by_src_refs, by_je_amt, by_je_refs = _load_active_match_index(db)

    all_rows: list[UpiTransactionRow] = []

    # 1. Customer UPI Receipts
    cust_recs = db.scalars(
        select(CustomerReceipt).where(
            CustomerReceipt.payment_mode == "UPI",
            CustomerReceipt.receipt_date >= eff_from,
            CustomerReceipt.receipt_date <= eff_to,
        )
    ).all()
    for r in cust_recs:
        amt = _q2(r.total_amount)
        rstat, m_amt, refs = _reconcile_status_for_tx(
            source_type="CUSTOMER_RECEIPT",
            source_id=r.id,
            journal_entry_id=r.journal_entry_id,
            amount=amt,
            settlement_status=r.settlement_status,
            by_src_amt=by_src_amt,
            by_src_refs=by_src_refs,
            by_je_amt=by_je_amt,
            by_je_refs=by_je_refs,
        )
        all_rows.append(
            UpiTransactionRow(
                source_type="CUSTOMER_RECEIPT",
                source_id=r.id,
                transaction_date=r.receipt_date,
                direction="INFLOW",
                document_number=r.receipt_number,
                party_name=r.customer.name if r.customer else "Customer",
                upi_reference=r.reference_number,
                bank_account_id=r.bank_account_id,
                bank_account_name=r.bank_account.account_name if r.bank_account else None,
                amount=amt,
                settlement_status=r.settlement_status,
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_bank_amount=m_amt,
                matched_statement_refs=refs,
                journal_entry_number=r.journal_entry.entry_number if r.journal_entry else None,
                notes=r.notes,
            )
        )

    # 2. Expense UPI Payments (POSTED)
    exp_pays = db.scalars(
        select(ExpensePayment).where(
            ExpensePayment.payment_mode == "UPI",
            ExpensePayment.status == "POSTED",
            ExpensePayment.payment_date >= eff_from,
            ExpensePayment.payment_date <= eff_to,
        )
    ).all()
    for ep in exp_pays:
        amt = _q2(ep.amount)
        rstat, m_amt, refs = _reconcile_status_for_tx(
            source_type="EXPENSE_PAYMENT",
            source_id=ep.id,
            journal_entry_id=ep.journal_entry_id,
            amount=amt,
            settlement_status="POSTED",
            by_src_amt=by_src_amt,
            by_src_refs=by_src_refs,
            by_je_amt=by_je_amt,
            by_je_refs=by_je_refs,
        )
        all_rows.append(
            UpiTransactionRow(
                source_type="EXPENSE_PAYMENT",
                source_id=ep.id,
                transaction_date=ep.payment_date,
                direction="OUTFLOW",
                document_number=ep.payment_number,
                party_name=ep.expense.paid_to if ep.expense else "Expense",
                upi_reference=ep.reference_number,
                bank_account_id=ep.bank_account_id,
                bank_account_name=ep.bank_account.account_name if ep.bank_account else None,
                amount=amt,
                settlement_status="POSTED",
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_bank_amount=m_amt,
                matched_statement_refs=refs,
                journal_entry_number=ep.journal_entry.entry_number if ep.journal_entry else None,
                notes=ep.notes,
            )
        )

    # 3. Supplier UPI Payments (POSTED)
    sup_pays = db.scalars(
        select(SupplierPayment).where(
            SupplierPayment.payment_mode == "UPI",
            SupplierPayment.status == "POSTED",
            SupplierPayment.payment_date >= eff_from,
            SupplierPayment.payment_date <= eff_to,
        )
    ).all()
    for sp in sup_pays:
        amt = _q2(sp.total_amount)
        rstat, m_amt, refs = _reconcile_status_for_tx(
            source_type="SUPPLIER_PAYMENT",
            source_id=sp.id,
            journal_entry_id=sp.journal_entry_id,
            amount=amt,
            settlement_status="POSTED",
            by_src_amt=by_src_amt,
            by_src_refs=by_src_refs,
            by_je_amt=by_je_amt,
            by_je_refs=by_je_refs,
        )
        all_rows.append(
            UpiTransactionRow(
                source_type="SUPPLIER_PAYMENT",
                source_id=sp.id,
                transaction_date=sp.payment_date,
                direction="OUTFLOW",
                document_number=sp.payment_number,
                party_name=sp.supplier.name if sp.supplier else "Supplier",
                upi_reference=sp.reference_number,
                bank_account_id=sp.bank_account_id,
                bank_account_name=sp.bank_account.account_name if sp.bank_account else None,
                amount=amt,
                settlement_status="POSTED",
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_bank_amount=m_amt,
                matched_statement_refs=refs,
                journal_entry_number=sp.journal_entry.entry_number if sp.journal_entry else None,
                notes=sp.notes,
            )
        )

    # 4. Customer UPI Refunds (POSTED)
    cust_refs = db.scalars(
        select(CustomerRefund).where(
            CustomerRefund.payment_mode == "UPI",
            CustomerRefund.status == "POSTED",
            CustomerRefund.refund_date >= eff_from,
            CustomerRefund.refund_date <= eff_to,
        )
    ).all()
    for rf in cust_refs:
        amt = _q2(rf.amount)
        rstat, m_amt, refs = _reconcile_status_for_tx(
            source_type="CUSTOMER_REFUND",
            source_id=rf.id,
            journal_entry_id=rf.journal_entry_id,
            amount=amt,
            settlement_status="POSTED",
            by_src_amt=by_src_amt,
            by_src_refs=by_src_refs,
            by_je_amt=by_je_amt,
            by_je_refs=by_je_refs,
        )
        all_rows.append(
            UpiTransactionRow(
                source_type="CUSTOMER_REFUND",
                source_id=rf.id,
                transaction_date=rf.refund_date,
                direction="OUTFLOW",
                document_number=rf.refund_number,
                party_name=rf.customer.name if rf.customer else "Customer",
                upi_reference=rf.reference_number,
                bank_account_id=rf.bank_account_id,
                bank_account_name=rf.bank_account.account_name if rf.bank_account else None,
                amount=amt,
                settlement_status="POSTED",
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_bank_amount=m_amt,
                matched_statement_refs=refs,
                journal_entry_number=rf.journal_entry.entry_number if rf.journal_entry else None,
                notes=rf.notes,
            )
        )

    all_rows.sort(key=lambda x: (x.transaction_date, x.document_number), reverse=True)

    # Global UPI KPIs in active window
    confirmed_coll = _q2(sum((r.amount for r in all_rows if r.source_type == "CUSTOMER_RECEIPT" and r.settlement_status == "CONFIRMED"), _ZERO))
    pending_coll = _q2(sum((r.amount for r in all_rows if r.source_type == "CUSTOMER_RECEIPT" and r.settlement_status == "PENDING_VERIFICATION"), _ZERO))
    pending_cnt = sum(1 for r in all_rows if r.source_type == "CUSTOMER_RECEIPT" and r.settlement_status == "PENDING_VERIFICATION")
    upi_exp = _q2(sum((r.amount for r in all_rows if r.source_type == "EXPENSE_PAYMENT"), _ZERO))
    upi_sup = _q2(sum((r.amount for r in all_rows if r.source_type == "SUPPLIER_PAYMENT"), _ZERO))
    upi_ref = _q2(sum((r.amount for r in all_rows if r.source_type == "CUSTOMER_REFUND"), _ZERO))
    tot_out = _q2(upi_exp + upi_sup + upi_ref)
    matched_amt = _q2(sum((r.matched_bank_amount for r in all_rows), _ZERO))
    unmatched_amt = _q2(sum((_q2(r.amount - r.matched_bank_amount) for r in all_rows), _ZERO))
    matched_cnt = sum(1 for r in all_rows if r.reconciliation_status == "MATCHED")
    unmatched_cnt = sum(1 for r in all_rows if r.reconciliation_status in {"UNMATCHED", "PARTIAL", "PENDING_SETTLEMENT"})

    filtered = all_rows
    if direction and direction.strip():
        d_up = direction.strip().upper()
        filtered = [r for r in filtered if r.direction == d_up]
    if settlement_status and settlement_status.strip():
        s_up = settlement_status.strip().upper()
        filtered = [r for r in filtered if r.settlement_status == s_up]
    if reconciliation_status and reconciliation_status.strip():
        rec_up = reconciliation_status.strip().upper()
        filtered = [r for r in filtered if r.reconciliation_status == rec_up]
    if search and search.strip():
        q_low = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if q_low in f"{r.document_number} {r.party_name} {r.upi_reference or ''} {r.bank_account_name or ''} {r.notes or ''}".lower()
        ]

    return UpiRegisterResponse(
        from_date=eff_from,
        to_date=eff_to,
        summary=UpiRegisterSummary(
            total_collections_all=_q2(confirmed_coll + pending_coll),
            confirmed_collections=confirmed_coll,
            pending_verification_collections=pending_coll,
            pending_count=pending_cnt,
            upi_expenses=upi_exp,
            upi_supplier_payments=upi_sup,
            upi_refunds=upi_ref,
            total_outflows=tot_out,
            net_upi_flow=_q2(confirmed_coll - tot_out),
            matched_to_bank_amount=matched_amt,
            unmatched_amount=unmatched_amt,
            matched_count=matched_cnt,
            unmatched_count=unmatched_cnt,
        ),
        items=filtered,
    )


# ---------------------------------------------------------------------------
# Bank Accounts Overview, Updates, Transfers, Cash <-> Bank, and Bank Book
# ---------------------------------------------------------------------------


def list_bank_accounts_overview(db: Session) -> list[BankAccountOverviewItem]:
    banks = db.scalars(select(BankAccount).order_by(BankAccount.account_name.asc())).all()
    if not banks:
        return []
    line_stats = db.execute(
        select(
            BankStatementLine.bank_account_id,
            BankStatementLine.match_status,
            func.count(BankStatementLine.id),
            func.max(BankStatementLine.transaction_date),
        ).group_by(BankStatementLine.bank_account_id, BankStatementLine.match_status)
    ).all()

    unrec_counts: dict[uuid.UUID, int] = defaultdict(int)
    matched_counts: dict[uuid.UUID, int] = defaultdict(int)
    last_dates: dict[uuid.UUID, date] = {}
    for bid, mstat, cnt, mdate in line_stats:
        if mstat in {"UNMATCHED", "PARTIAL"}:
            unrec_counts[bid] += int(cnt)
        elif mstat == "MATCHED":
            matched_counts[bid] += int(cnt)
        if mdate is not None:
            prev = last_dates.get(bid)
            if prev is None or mdate > prev:
                last_dates[bid] = mdate

    out: list[BankAccountOverviewItem] = []
    for b in banks:
        base = _serialize_bank_account(b).model_dump()
        out.append(
            BankAccountOverviewItem(
                **base,
                unreconciled_statement_lines=unrec_counts.get(b.id, 0),
                matched_statement_lines=matched_counts.get(b.id, 0),
                last_statement_date=last_dates.get(b.id),
            )
        )
    return out


def update_bank_account(
    db: Session,
    *,
    bank_account_id: uuid.UUID,
    payload: BankAccountUpdate,
    current_user: User,
) -> BankAccountResponse:
    bank = AccountingRepository.get_bank_account_for_update(db, bank_account_id)
    if bank is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found.")

    before = {"account_name": bank.account_name, "is_active": bank.is_active, "upi_handle": bank.upi_handle}
    if payload.account_name is not None:
        bank.account_name = payload.account_name
    if payload.bank_name is not None:
        bank.bank_name = payload.bank_name
    if payload.account_type is not None:
        bank.account_type = payload.account_type
    if payload.masked_account_number is not None:
        bank.masked_account_number = payload.masked_account_number
    if payload.ifsc_code is not None:
        bank.ifsc_code = payload.ifsc_code
    if payload.branch is not None:
        bank.branch = payload.branch.strip() if payload.branch.strip() else None
    if payload.upi_handle is not None:
        bank.upi_handle = payload.upi_handle.strip() if payload.upi_handle.strip() else None
    if payload.is_active is not None:
        bank.is_active = payload.is_active

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_ACCOUNT_UPDATED",
            entity_type="bank_accounts",
            entity_id=bank.id,
            before_data=before,
            after_data={"account_name": bank.account_name, "is_active": bank.is_active, "upi_handle": bank.upi_handle},
        )
    )
    db.commit()
    db.refresh(bank)
    return _serialize_bank_account(bank)


def create_bank_transfer(
    db: Session,
    *,
    payload: BankTransferCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> BankTransferResponse:
    """Atomically transfer funds between two BankAccounts without recording revenue or expense."""
    eff_idem = (header_idempotency_key or payload.idempotency_key or "").strip() or None
    idem_rec, cached_ref = reserve_idempotency_key(
        db,
        user_id=current_user.id,
        idempotency_key=eff_idem,
        operation_type="BANK_TRANSFER",
        payload=payload.model_dump(mode="json"),
    )
    if cached_ref and cached_ref.get("from_transaction_id"):
        return BankTransferResponse(**cached_ref)

    first_id, second_id = sorted([payload.from_bank_account_id, payload.to_bank_account_id])
    b1 = AccountingRepository.get_bank_account_for_update(db, first_id)
    b2 = AccountingRepository.get_bank_account_for_update(db, second_id)
    from_bank = b1 if first_id == payload.from_bank_account_id else b2
    to_bank = b2 if first_id == payload.from_bank_account_id else b1

    if from_bank is None or not from_bank.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source bank account not found or inactive.")
    if to_bank is None or not to_bank.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Destination bank account not found or inactive.")

    tx_date = payload.transfer_date or date.today()
    validate_open_posting_date(db, tx_date)

    amt = _q2(payload.amount)
    if _q2(from_bank.current_balance) < amt:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Insufficient balance in {from_bank.account_name} (Available: Rs. {from_bank.current_balance}).",
        )

    from_bank.current_balance = _q2(from_bank.current_balance - amt)
    to_bank.current_balance = _q2(to_bank.current_balance + amt)

    ref = payload.reference_number.strip() if payload.reference_number and payload.reference_number.strip() else None
    desc = payload.description.strip()

    from_txn = BankTransaction(
        bank_account_id=from_bank.id,
        transaction_date=tx_date,
        transaction_type="TRANSFER",
        transfer_direction="OUT",
        amount=amt,
        counter_account_id=to_bank.gl_account_id,
        reference_number=ref,
        description=f"Transfer to {to_bank.account_name}: {desc}",
        created_by_user_id=current_user.id,
    )
    to_txn = BankTransaction(
        bank_account_id=to_bank.id,
        transaction_date=tx_date,
        transaction_type="TRANSFER",
        transfer_direction="IN",
        amount=amt,
        counter_account_id=from_bank.gl_account_id,
        reference_number=ref,
        description=f"Transfer from {from_bank.account_name}: {desc}",
        created_by_user_id=current_user.id,
    )
    db.add(from_txn)
    db.add(to_txn)
    db.flush()
    from_txn.paired_transaction_id = to_txn.id
    to_txn.paired_transaction_id = from_txn.id

    je = create_journal_internal(
        db,
        entry_date=tx_date,
        description=f"Bank Transfer: {from_bank.account_name} -> {to_bank.account_name} ({desc})",
        source_type="BANK_TRANSFER",
        source_id=from_txn.id,
        reference_number=ref,
        lines=[
            JournalLineInput(
                account_id=to_bank.gl_account_id,
                debit_amount=amt,
                description=f"Transfer received in {to_bank.account_name}",
            ),
            JournalLineInput(
                account_id=from_bank.gl_account_id,
                credit_amount=amt,
                description=f"Transfer sent from {from_bank.account_name}",
            ),
        ],
        user_id=current_user.id,
        post_immediately=True,
    )
    from_txn.journal_entry_id = je.id
    to_txn.journal_entry_id = je.id

    res = BankTransferResponse(
        from_transaction_id=from_txn.id,
        to_transaction_id=to_txn.id,
        from_bank_account_name=from_bank.account_name,
        to_bank_account_name=to_bank.account_name,
        transfer_date=tx_date,
        amount=amt,
        reference_number=ref,
        journal_entry_id=je.id,
        journal_entry_number=je.entry_number,
    )
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_TRANSFER_POSTED",
            entity_type="bank_transactions",
            entity_id=from_txn.id,
            after_data=res.model_dump(mode="json"),
        )
    )
    if idem_rec is not None:
        mark_idempotency_completed(idem_rec, res.model_dump(mode="json"))
    db.commit()
    return res


def create_cash_bank_deposit_withdraw(
    db: Session,
    *,
    payload: CashBankDepositWithdrawCreate,
    current_user: User,
) -> BankBookEntry:
    """Move cash between Cash in Hand (1010) and a Bank Account (updates both Cash Book & Bank Book)."""
    bank = AccountingRepository.get_bank_account_for_update(db, payload.bank_account_id)
    if bank is None or not bank.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found or inactive.")
    cash_acc = AccountingRepository.get_account_by_code(db, "1010")
    if cash_acc is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="GL Account 1010 missing.")

    tx_date = payload.transaction_date or date.today()
    validate_open_posting_date(db, tx_date)

    amt = _q2(payload.amount)
    is_deposit = payload.transfer_type == "CASH_DEPOSIT"
    if not is_deposit and _q2(bank.current_balance) < amt:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Insufficient bank balance in {bank.account_name} for cash withdrawal.",
        )

    bank.current_balance = _q2(bank.current_balance + amt if is_deposit else bank.current_balance - amt)
    ref = payload.reference_number.strip() if payload.reference_number and payload.reference_number.strip() else None
    desc = payload.description.strip()

    txn = BankTransaction(
        bank_account_id=bank.id,
        transaction_date=tx_date,
        transaction_type="DEPOSIT" if is_deposit else "WITHDRAWAL",
        transfer_direction="IN" if is_deposit else "OUT",
        amount=amt,
        counter_account_id=cash_acc.id,
        reference_number=ref,
        description=desc,
        created_by_user_id=current_user.id,
    )
    db.add(txn)
    db.flush()

    lines = (
        [
            JournalLineInput(account_id=bank.gl_account_id, debit_amount=amt, description=f"Cash deposited into {bank.account_name}: {desc}"),
            JournalLineInput(account_id=cash_acc.id, credit_amount=amt, description=f"Cash deposited into {bank.account_name}"),
        ]
        if is_deposit
        else [
            JournalLineInput(account_id=cash_acc.id, debit_amount=amt, description=f"Cash withdrawn from {bank.account_name}"),
            JournalLineInput(account_id=bank.gl_account_id, credit_amount=amt, description=f"Cash withdrawn from {bank.account_name}: {desc}"),
        ]
    )
    je = create_journal_internal(
        db,
        entry_date=tx_date,
        description=f"{'Cash Deposit to' if is_deposit else 'Cash Withdrawal from'} {bank.account_name}: {desc}",
        source_type="BANK",
        source_id=txn.id,
        reference_number=ref,
        lines=lines,
        user_id=current_user.id,
        post_immediately=True,
    )
    txn.journal_entry_id = je.id
    db.commit()
    db.refresh(txn)
    return BankBookEntry(
        entry_id=txn.id,
        entry_date=txn.transaction_date,
        bank_account_id=bank.id,
        bank_account_name=bank.account_name,
        transaction_type=txn.transaction_type,
        transfer_direction=txn.transfer_direction,
        document_or_ref=ref or je.entry_number,
        counter_account_name=cash_acc.name,
        description=desc,
        journal_entry_number=je.entry_number,
        deposit_amount=amt if is_deposit else _ZERO,
        withdrawal_amount=_ZERO if is_deposit else amt,
        running_balance=bank.current_balance,
        reconciliation_status="UNMATCHED",
        matched_amount=_ZERO,
    )


def get_bank_book(
    db: Session,
    *,
    bank_account_id: uuid.UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
) -> BankBookResponse:
    eff_from, eff_to = _default_window(from_date, to_date)
    bank_items = list_bank_accounts_overview(db)
    target_bank = next((b for b in bank_items if b.id == bank_account_id), None) if bank_account_id else None
    if bank_account_id is not None and target_bank is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found.")

    by_src_amt, _, _, _ = _load_active_match_index(db)

    # Compute opening & period BankTransactions
    bt_stmt = select(BankTransaction).order_by(BankTransaction.transaction_date.asc(), BankTransaction.created_at.asc())
    if bank_account_id is not None:
        bt_stmt = bt_stmt.where(BankTransaction.bank_account_id == bank_account_id)
    all_btxns = db.scalars(bt_stmt).all()

    base_opening = _q2(
        target_bank.opening_balance
        if target_bank is not None
        else sum((_q2(b.opening_balance) for b in bank_items), _ZERO)
    )
    opening_bal = base_opening
    period_txns: list[tuple[date, datetime, BankTransaction]] = []
    for t in all_btxns:
        is_in = t.transaction_type == "DEPOSIT" or t.transfer_direction == "IN"
        amt = _q2(t.amount)
        if t.transaction_date < eff_from:
            opening_bal = _q2(opening_bal + amt if is_in else opening_bal - amt)
        elif t.transaction_date <= eff_to:
            period_txns.append((t.transaction_date, t.created_at, t))

    # GL Bank Accounts balance (Account 1020 + any custom bank GL accounts)
    gl_bank_ids = list({b.gl_account_id for b in bank_items})
    acc_1020 = AccountingRepository.get_account_by_code(db, "1020")
    if acc_1020 and acc_1020.id not in gl_bank_ids:
        gl_bank_ids.append(acc_1020.id)

    # Check unassigned GL entries on bank GLs (entries without a BankTransaction record, e.g. unassigned UPI expenses)
    all_bt_je_ids = {t.journal_entry_id for t in all_btxns if t.journal_entry_id is not None}
    unassigned_rows = (
        db.execute(
            select(JournalEntryLine, JournalEntry)
            .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
            .where(
                JournalEntryLine.account_id.in_(gl_bank_ids),
                JournalEntry.status.in_(("POSTED", "REVERSED")),
                JournalEntry.entry_date <= eff_to,
            )
            .order_by(JournalEntry.entry_date.asc(), JournalEntry.created_at.asc())
        ).all()
        if bank_account_id is None and gl_bank_ids
        else []
    )
    unassigned_1020_total = _ZERO
    unassigned_period: list[tuple[date, datetime, JournalEntryLine, JournalEntry]] = []
    # Also exclude bank opening balance journals so opening balance isn't double counted!
    bank_ids_set = {b.id for b in bank_items}
    for line, je in unassigned_rows:
        if je.id in all_bt_je_ids:
            continue
        if je.source_type == "BANK" and je.source_id in bank_ids_set:
            continue
        if je.reversal_of_entry_id and je.reversal_of_entry_id in all_bt_je_ids:
            continue
        delta = _q2(_q2(line.debit_amount) - _q2(line.credit_amount))
        unassigned_1020_total = _q2(unassigned_1020_total + delta)
        if je.entry_date < eff_from:
            opening_bal = _q2(opening_bal + delta)
        else:
            unassigned_period.append((je.entry_date, je.created_at, line, je))

    # Merge chronological Bank Book entries
    combined: list[tuple] = []
    for dt, ts, t in period_txns:
        combined.append((dt, ts, "BT", t))
    for dt, ts, line, je in unassigned_period:
        combined.append((dt, ts, "GL", (line, je)))
    combined.sort(key=lambda item: (item[0], item[1]))

    q_low = search.strip().lower() if search and search.strip() else None
    running = opening_bal
    tot_dep = _ZERO
    tot_wd = _ZERO
    entries: list[BankBookEntry] = []

    for _dt, _ts, kind, obj in combined:
        if kind == "BT":
            t: BankTransaction = obj
            is_in = t.transaction_type == "DEPOSIT" or t.transfer_direction == "IN"
            amt = _q2(t.amount)
            dep = amt if is_in else _ZERO
            wd = _ZERO if is_in else amt
            running = _q2(running + dep - wd)
            tot_dep = _q2(tot_dep + dep)
            tot_wd = _q2(tot_wd + wd)
            m_amt = by_src_amt.get(("BANK_TXN", t.id), _ZERO)
            rstat = "MATCHED" if m_amt >= amt else ("PARTIAL" if m_amt > _ZERO else "UNMATCHED")
            b_name = t.bank_account.account_name if t.bank_account else "Bank"
            doc_ref = t.reference_number or (t.journal_entry.entry_number if t.journal_entry else str(t.id)[:8])
            c_name = t.counter_account.name if t.counter_account else ""
            je_no = t.journal_entry.entry_number if t.journal_entry else None
            row = BankBookEntry(
                entry_id=t.id,
                entry_date=t.transaction_date,
                bank_account_id=t.bank_account_id,
                bank_account_name=b_name,
                transaction_type=t.transaction_type,
                transfer_direction=t.transfer_direction or ("IN" if is_in else "OUT"),
                document_or_ref=doc_ref,
                counter_account_name=c_name,
                description=t.description,
                journal_entry_number=je_no,
                deposit_amount=dep,
                withdrawal_amount=wd,
                running_balance=running,
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_amount=m_amt,
            )
        else:
            line, je = obj
            dep = _q2(line.debit_amount)
            wd = _q2(line.credit_amount)
            running = _q2(running + dep - wd)
            tot_dep = _q2(tot_dep + dep)
            tot_wd = _q2(tot_wd + wd)
            m_amt = by_src_amt.get((je.source_type, je.source_id), _ZERO) if je.source_id else _ZERO
            amt = max(dep, wd)
            rstat = "MATCHED" if m_amt >= amt and amt > _ZERO else ("PARTIAL" if m_amt > _ZERO else "UNMATCHED")
            row = BankBookEntry(
                entry_id=line.id,
                entry_date=je.entry_date,
                bank_account_id=None,
                bank_account_name="Unassigned Bank Control (1020)",
                transaction_type=je.source_type,
                transfer_direction="IN" if dep > _ZERO else "OUT",
                document_or_ref=je.reference_number or je.entry_number,
                counter_account_name="Bank Control (1020)",
                description=line.description or je.description,
                journal_entry_number=je.entry_number,
                deposit_amount=dep,
                withdrawal_amount=wd,
                running_balance=running,
                reconciliation_status=rstat,  # type: ignore[arg-type]
                matched_amount=m_amt,
            )

        if q_low:
            hay = f"{row.bank_account_name} {row.document_or_ref} {row.description} {row.counter_account_name} {row.journal_entry_number or ''}".lower()
            if q_low not in hay:
                continue
        entries.append(row)

    closing_bal = _q2(opening_bal + tot_dep - tot_wd)
    if target_bank is not None:
        gl_bal = _gl_net_balance_up_to(db, account_ids=[target_bank.gl_account_id], end_date=eff_to, inclusive=True)
        # Note: if multiple banks share GL 1020, variance against 1020 is only expected exact at consolidated scope
        shared_gl_count = sum(1 for b in bank_items if b.gl_account_id == target_bank.gl_account_id)
        variance = _q2(closing_bal - gl_bal) if shared_gl_count == 1 else _ZERO
    else:
        gl_bal = _gl_net_balance_up_to(db, account_ids=gl_bank_ids, end_date=eff_to, inclusive=True)
        variance = _q2(closing_bal - gl_bal)

    return BankBookResponse(
        bank_account=target_bank,
        bank_accounts=bank_items,
        from_date=eff_from,
        to_date=eff_to,
        opening_balance=opening_bal,
        total_deposits=tot_dep,
        total_withdrawals=tot_wd,
        closing_balance=closing_bal,
        gl_bank_balance=gl_bal,
        unassigned_1020_balance=unassigned_1020_total,
        gl_variance=variance,
        is_reconciled=(variance == _ZERO),
        entries=entries,
    )


# ---------------------------------------------------------------------------
# Bank Statement Import, Duplicate Guard, Auto & Manual Reconciliation, BRS
# ---------------------------------------------------------------------------


def _parse_statement_date(raw: str) -> date | None:
    s = raw.strip()
    if not s:
        return None
    # Handle Excel serial dates (e.g. "46366" or "46366.0")
    if re.fullmatch(r"\d{5}(?:\.\d+)?", s):
        days = int(float(s))
        if 30000 <= days <= 70000:
            return date(1899, 12, 30) + timedelta(days=days)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(s[:15], fmt).date()
        except ValueError:
            continue
    return None


def _parse_amount_cell(raw: str) -> Decimal:
    cleaned = re.sub(r"[₹,\s]", "", str(raw or "")).strip()
    if not cleaned or cleaned in {"-", "--", "NIL", "NA"}:
        return _ZERO
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    cleaned = re.sub(r"(DR|CR)$", "", cleaned, flags=re.IGNORECASE).strip()
    try:
        return _q2(Decimal(cleaned))
    except Exception:
        return _ZERO


def _extract_utr(desc: str, ref: str | None) -> str | None:
    for pat in _UTR_PATTERNS:
        if ref:
            m = pat.search(ref)
            if m:
                return m.group(1).upper()
        m2 = pat.search(desc or "")
        if m2:
            return m2.group(1).upper()
    if ref and len(ref.strip()) >= 4:
        return ref.strip().upper()[:64]
    return None


def _next_statement_batch_number(db: Session) -> str:
    last_no = db.scalar(
        select(BankStatementImport.import_batch_number)
        .order_by(BankStatementImport.created_at.desc())
        .limit(1)
    )
    if not last_no:
        return "STMT-0001"
    m = re.search(r"(\d+)$", last_no)
    seq = int(m.group(1)) + 1 if m else 1
    return f"STMT-{seq:04d}"


def _build_reconciliation_pool(
    db: Session,
    *,
    bank_account: BankAccount,
    as_of_date: date | None = None,
) -> list[ReconciliationCandidateItem]:
    """Return all eligible ERP cash/bank/UPI items for matching against this bank account."""
    matched_rows = db.execute(
        select(
            BankReconciliationMatch.erp_source_type,
            BankReconciliationMatch.erp_source_id,
            func.coalesce(func.sum(BankReconciliationMatch.matched_amount), _ZERO),
        )
        .where(BankReconciliationMatch.is_active.is_(True))
        .group_by(BankReconciliationMatch.erp_source_type, BankReconciliationMatch.erp_source_id)
    ).all()
    matched_map = {(stype, sid): _q2(tot) for stype, sid, tot in matched_rows}

    candidates: list[ReconciliationCandidateItem] = []
    bt_je_ids: set[uuid.UUID] = set()

    # 1. BankTransactions directly belonging to this bank account
    bt_stmt = select(BankTransaction).where(BankTransaction.bank_account_id == bank_account.id)
    if as_of_date is not None:
        bt_stmt = bt_stmt.where(BankTransaction.transaction_date <= as_of_date)
    for t in db.scalars(bt_stmt.order_by(BankTransaction.transaction_date.desc())).all():
        if t.journal_entry_id:
            bt_je_ids.add(t.journal_entry_id)
        is_in = t.transaction_type == "DEPOSIT" or t.transfer_direction == "IN"
        amt = _q2(t.amount)
        already = matched_map.get(("BANK_TXN", t.id), _ZERO)
        avail = _q2(amt - already)
        if avail <= _ZERO:
            continue
        candidates.append(
            ReconciliationCandidateItem(
                erp_source_type="BANK_TXN",
                erp_source_id=t.id,
                transaction_date=t.transaction_date,
                direction="INFLOW" if is_in else "OUTFLOW",
                document_number=t.reference_number or (t.journal_entry.entry_number if t.journal_entry else str(t.id)[:8]),
                reference_number=t.reference_number,
                party_or_description=f"{t.transaction_type}: {t.description}",
                amount=amt,
                already_matched_amount=already,
                available_amount=avail,
            )
        )

    is_default_bank_gl = bank_account.gl_account is not None and bank_account.gl_account.code == "1020"

    # 2. Non-cash Customer Receipts (including PENDING_VERIFICATION UPI collections so owner can reconcile bank credits to UPI!)
    rec_stmt = select(CustomerReceipt).where(CustomerReceipt.payment_mode != "CASH")
    if as_of_date is not None:
        rec_stmt = rec_stmt.where(CustomerReceipt.receipt_date <= as_of_date)
    for r in db.scalars(rec_stmt.order_by(CustomerReceipt.receipt_date.desc())).all():
        if r.journal_entry_id and r.journal_entry_id in bt_je_ids:
            continue
        if r.bank_account_id is not None and r.bank_account_id != bank_account.id:
            continue
        if r.bank_account_id is None and not is_default_bank_gl:
            continue
        amt = _q2(r.total_amount)
        already = matched_map.get(("CUSTOMER_RECEIPT", r.id), _ZERO)
        avail = _q2(amt - already)
        if avail <= _ZERO:
            continue
        candidates.append(
            ReconciliationCandidateItem(
                erp_source_type="CUSTOMER_RECEIPT",
                erp_source_id=r.id,
                transaction_date=r.receipt_date,
                direction="INFLOW",
                document_number=r.receipt_number,
                reference_number=r.reference_number,
                party_or_description=f"{r.payment_mode} Receipt — {r.customer.name if r.customer else 'Customer'} ({r.settlement_status})",
                amount=amt,
                already_matched_amount=already,
                available_amount=avail,
                is_posted_in_book=(r.settlement_status == "CONFIRMED"),
            )
        )

    # 3. Non-cash Expense Payments (without BankTransaction)
    ep_stmt = select(ExpensePayment).where(ExpensePayment.payment_mode != "CASH", ExpensePayment.status == "POSTED")
    if as_of_date is not None:
        ep_stmt = ep_stmt.where(ExpensePayment.payment_date <= as_of_date)
    for ep in db.scalars(ep_stmt).all():
        if ep.journal_entry_id and ep.journal_entry_id in bt_je_ids:
            continue
        if ep.bank_account_id is not None and ep.bank_account_id != bank_account.id:
            continue
        if ep.bank_account_id is None and not is_default_bank_gl:
            continue
        amt = _q2(ep.amount)
        already = matched_map.get(("EXPENSE_PAYMENT", ep.id), _ZERO)
        avail = _q2(amt - already)
        if avail <= _ZERO:
            continue
        candidates.append(
            ReconciliationCandidateItem(
                erp_source_type="EXPENSE_PAYMENT",
                erp_source_id=ep.id,
                transaction_date=ep.payment_date,
                direction="OUTFLOW",
                document_number=ep.payment_number,
                reference_number=ep.reference_number,
                party_or_description=f"{ep.payment_mode} Expense — {ep.expense.paid_to if ep.expense else ''}",
                amount=amt,
                already_matched_amount=already,
                available_amount=avail,
            )
        )

    # 4. Non-cash Supplier Payments (without BankTransaction)
    sp_stmt = select(SupplierPayment).where(SupplierPayment.payment_mode != "CASH", SupplierPayment.status == "POSTED")
    if as_of_date is not None:
        sp_stmt = sp_stmt.where(SupplierPayment.payment_date <= as_of_date)
    for sp in db.scalars(sp_stmt).all():
        if sp.journal_entry_id and sp.journal_entry_id in bt_je_ids:
            continue
        if sp.bank_account_id is not None and sp.bank_account_id != bank_account.id:
            continue
        if sp.bank_account_id is None and not is_default_bank_gl:
            continue
        amt = _q2(sp.total_amount)
        already = matched_map.get(("SUPPLIER_PAYMENT", sp.id), _ZERO)
        avail = _q2(amt - already)
        if avail <= _ZERO:
            continue
        candidates.append(
            ReconciliationCandidateItem(
                erp_source_type="SUPPLIER_PAYMENT",
                erp_source_id=sp.id,
                transaction_date=sp.payment_date,
                direction="OUTFLOW",
                document_number=sp.payment_number,
                reference_number=sp.reference_number,
                party_or_description=f"{sp.payment_mode} Supplier Payment — {sp.supplier.name if sp.supplier else ''}",
                amount=amt,
                already_matched_amount=already,
                available_amount=avail,
            )
        )

    # 5. Non-cash Customer Refunds (without BankTransaction)
    rf_stmt = select(CustomerRefund).where(CustomerRefund.payment_mode.in_(("BANK", "UPI")), CustomerRefund.status == "POSTED")
    if as_of_date is not None:
        rf_stmt = rf_stmt.where(CustomerRefund.refund_date <= as_of_date)
    for rf in db.scalars(rf_stmt).all():
        if rf.journal_entry_id and rf.journal_entry_id in bt_je_ids:
            continue
        if rf.bank_account_id is not None and rf.bank_account_id != bank_account.id:
            continue
        if rf.bank_account_id is None and not is_default_bank_gl:
            continue
        amt = _q2(rf.amount)
        already = matched_map.get(("CUSTOMER_REFUND", rf.id), _ZERO)
        avail = _q2(amt - already)
        if avail <= _ZERO:
            continue
        candidates.append(
            ReconciliationCandidateItem(
                erp_source_type="CUSTOMER_REFUND",
                erp_source_id=rf.id,
                transaction_date=rf.refund_date,
                direction="OUTFLOW",
                document_number=rf.refund_number,
                reference_number=rf.reference_number,
                party_or_description=f"{rf.payment_mode} Refund — {rf.customer.name if rf.customer else ''}",
                amount=amt,
                already_matched_amount=already,
                available_amount=avail,
            )
        )

    candidates.sort(key=lambda c: (c.transaction_date, c.document_number), reverse=True)
    return candidates


def _score_candidate(
    *,
    tx_date: date | None,
    direction: str,
    amount: Decimal,
    ref_or_utr: str | None,
    description: str,
    cand: ReconciliationCandidateItem,
) -> int:
    if cand.direction != direction or cand.available_amount <= _ZERO:
        return 0
    score = 0
    if cand.available_amount == amount:
        score += 55
    elif abs(cand.available_amount - amount) <= Decimal("1.00"):
        score += 20
    elif cand.available_amount > amount:
        score += 15

    if tx_date is not None:
        days_diff = abs((tx_date - cand.transaction_date).days)
        if days_diff == 0:
            score += 30
        elif days_diff <= 2:
            score += 20
        elif days_diff <= 7:
            score += 8

    clean_cand_ref = (cand.reference_number or "").strip().upper()
    clean_stmt_ref = (ref_or_utr or "").strip().upper()
    desc_up = (description or "").upper()
    if clean_cand_ref and len(clean_cand_ref) >= 4:
        if clean_stmt_ref and clean_cand_ref == clean_stmt_ref:
            score += 50
        elif clean_cand_ref in desc_up:
            score += 40
    if cand.document_number.upper() in desc_up:
        score += 30
    return score


def preview_bank_statement(
    db: Session,
    *,
    bank_account_id: uuid.UUID,
    filename: str,
    raw_bytes: bytes,
) -> BankStatementPreviewResponse:
    bank = AccountingRepository.get_bank_account_for_update(db, bank_account_id)
    if bank is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found.")

    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        file_format = "XLSX"
        matrix = _parse_xlsx_rows(raw_bytes)
    elif lower.endswith(".csv"):
        file_format = "CSV"
        matrix = _parse_csv_rows(raw_bytes)
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unsupported statement format. Upload a .csv or .xlsx bank statement file.",
        )

    if len(matrix) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Statement file must include a header row and at least one transaction row.",
        )

    # Locate header row (some bank exports have metadata rows before table headers)
    header_idx = 0
    for idx, row in enumerate(matrix[:10]):
        normed = {_norm_header(c) for c in row if c}
        if any(k in normed for k in {"date", "txndate", "transactiondate", "valuedate"}) and any(
            k in normed for k in {"debit", "credit", "withdrawal", "deposit", "amount", "withdrawalamt", "depositamt"}
        ):
            header_idx = idx
            break

    raw_headers = matrix[header_idx]
    col_map: dict[str, int] = {}
    for idx, h in enumerate(raw_headers):
        nh = _norm_header(h)
        if nh in {"date", "txndate", "transactiondate", "txndt", "postingdate"} and "date" not in col_map:
            col_map["date"] = idx
        elif nh in {"valuedate", "valdt"} and "value_date" not in col_map:
            col_map["value_date"] = idx
        elif nh in {"description", "narration", "particulars", "remarks", "details", "transactionremarks"} and "desc" not in col_map:
            col_map["desc"] = idx
        elif nh in {"ref", "refno", "referenceno", "referencenumber", "chqno", "chequeno", "chqrefno", "utr", "utrno", "upiutr"} and "ref" not in col_map:
            col_map["ref"] = idx
        elif nh in {"debit", "withdrawal", "withdrawalamt", "dr", "debitamount"} and "debit" not in col_map:
            col_map["debit"] = idx
        elif nh in {"credit", "deposit", "depositamt", "cr", "creditamount"} and "credit" not in col_map:
            col_map["credit"] = idx
        elif nh in {"amount", "txnamount"} and "amount" not in col_map:
            col_map["amount"] = idx
        elif nh in {"drcr", "type", "indicator"} and "drcr" not in col_map:
            col_map["drcr"] = idx
        elif nh in {"balance", "closingbalance", "runningbalance", "availablebalance"} and "balance" not in col_map:
            col_map["balance"] = idx

    if "date" not in col_map and "value_date" in col_map:
        col_map["date"] = col_map["value_date"]

    if "date" not in col_map or ("debit" not in col_map and "credit" not in col_map and "amount" not in col_map):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not identify Date and Debit/Credit or Amount columns in bank statement header.",
        )

    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    dup_import = db.scalar(
        select(BankStatementImport).where(
            BankStatementImport.bank_account_id == bank.id,
            BankStatementImport.file_hash == file_hash,
        )
    )
    existing_fps = set(
        db.scalars(
            select(BankStatementLine.line_fingerprint).where(BankStatementLine.bank_account_id == bank.id)
        ).all()
    )
    candidates = _build_reconciliation_pool(db, bank_account=bank)

    def _cell(r: list[str], key: str) -> str:
        cidx = col_map.get(key)
        return r[cidx].strip() if cidx is not None and cidx < len(r) else ""

    seen_in_file: dict[str, int] = defaultdict(int)
    preview_lines: list[BankStatementPreviewLine] = []
    valid_cnt = 0
    dup_cnt = 0
    invalid_cnt = 0
    auto_cnt = 0
    min_d: date | None = None
    max_d: date | None = None
    first_bal: Decimal | None = None
    last_bal: Decimal | None = None

    for line_no, r in enumerate(matrix[header_idx + 1 :], start=1):
        dt_str = _cell(r, "date")
        tx_date = _parse_statement_date(dt_str)
        val_date = _parse_statement_date(_cell(r, "value_date"))
        desc = _cell(r, "desc") or "Bank transaction"
        ref = _cell(r, "ref") or None
        utr = _extract_utr(desc, ref)

        debit = _parse_amount_cell(_cell(r, "debit"))
        credit = _parse_amount_cell(_cell(r, "credit"))
        if debit == _ZERO and credit == _ZERO and "amount" in col_map:
            amt_raw = _parse_amount_cell(_cell(r, "amount"))
            drcr = _cell(r, "drcr").upper()
            if amt_raw < _ZERO or drcr in {"DR", "DEBIT", "WITHDRAWAL"}:
                debit = abs(amt_raw)
            else:
                credit = abs(amt_raw)

        bal_raw = _cell(r, "balance")
        stmt_bal = _parse_amount_cell(bal_raw) if bal_raw else None

        err_msg: str | None = None
        if tx_date is None:
            err_msg = f"Invalid or missing transaction date '{dt_str}'."
        elif debit == _ZERO and credit == _ZERO:
            err_msg = "Either Debit or Credit amount must be positive."
        elif debit > _ZERO and credit > _ZERO:
            err_msg = "A statement line cannot have both Debit and Credit amounts."

        fp: str | None = None
        dup_db = False
        dup_file = False
        suggested: ReconciliationCandidateItem | None = None

        if err_msg is None and tx_date is not None:
            norm_desc = re.sub(r"\s+", " ", desc.lower()).strip()
            ref_key = (utr or ref or "").strip().upper()
            base_sig = f"{bank.id}|{tx_date.isoformat()}|{norm_desc}|{debit:.2f}|{credit:.2f}|{ref_key}"
            seen_in_file[base_sig] += 1
            occ = seen_in_file[base_sig]
            # If UTR/Ref exists, even duplicate row inside same file carries same fingerprint so duplicate payment is caught!
            fp_input = base_sig if ref_key else f"{base_sig}|#{occ}"
            fp = hashlib.sha256(fp_input.encode("utf-8")).hexdigest()
            dup_db = fp in existing_fps
            dup_file = bool(ref_key and occ > 1)
            if dup_db or dup_file:
                dup_cnt += 1
            else:
                valid_cnt += 1
                if min_d is None or tx_date < min_d:
                    min_d = tx_date
                if max_d is None or tx_date > max_d:
                    max_d = tx_date
                if stmt_bal is not None:
                    if first_bal is None:
                        first_bal = stmt_bal
                    last_bal = stmt_bal

                direction = "INFLOW" if credit > _ZERO else "OUTFLOW"
                line_amt = credit if credit > _ZERO else debit
                best_cand: ReconciliationCandidateItem | None = None
                best_score = 0
                for cand in candidates:
                    sc = _score_candidate(
                        tx_date=tx_date,
                        direction=direction,
                        amount=line_amt,
                        ref_or_utr=utr or ref,
                        description=desc,
                        cand=cand,
                    )
                    if sc > best_score:
                        best_score = sc
                        best_cand = cand
                if best_cand is not None and best_score >= 70:
                    suggested = best_cand.model_copy(update={"score": best_score})
                    auto_cnt += 1
        else:
            invalid_cnt += 1

        preview_lines.append(
            BankStatementPreviewLine(
                line_number=line_no,
                transaction_date=tx_date,
                value_date=val_date,
                description=desc[:500],
                reference_number=ref[:120] if ref else None,
                upi_utr=utr[:64] if utr else None,
                debit_amount=debit,
                credit_amount=credit,
                statement_balance=stmt_bal,
                is_duplicate_in_db=dup_db,
                is_duplicate_in_file=dup_file,
                validation_error=err_msg,
                line_fingerprint=fp,
                suggested_candidate=suggested,
                raw_data={"row": r},
            )
        )

    return BankStatementPreviewResponse(
        bank_account_id=bank.id,
        bank_account_name=bank.account_name,
        file_name=filename,
        file_format=file_format,
        file_hash=file_hash,
        is_duplicate_file=dup_import is not None,
        total_rows=len(preview_lines),
        valid_new_rows=valid_cnt,
        duplicate_rows=dup_cnt,
        invalid_rows=invalid_cnt,
        auto_matchable_rows=auto_cnt,
        statement_from_date=min_d,
        statement_to_date=max_d,
        opening_balance=first_bal,
        closing_balance=last_bal,
        lines=preview_lines,
    )


def _serialize_statement_line(
    line: BankStatementLine,
    *,
    batch_number: str,
    bank_name: str,
    cand_lookup: dict[tuple[str, uuid.UUID], tuple[str, date, str, Decimal]],
) -> BankStatementLineResponse:
    net_amt = _q2(line.debit_amount + line.credit_amount)
    direction = "INFLOW" if line.credit_amount > _ZERO else "OUTFLOW"
    match_details: list[BankReconciliationMatchDetail] = []
    for m in line.matches:
        if not m.is_active:
            continue
        doc_no, erp_dt, desc, erp_amt = cand_lookup.get(
            (m.erp_source_type, m.erp_source_id),
            (str(m.erp_source_id)[:8], line.transaction_date, m.erp_source_type, m.matched_amount),
        )
        match_details.append(
            BankReconciliationMatchDetail(
                match_id=m.id,
                erp_source_type=m.erp_source_type,
                erp_source_id=m.erp_source_id,
                document_number=doc_no,
                erp_date=erp_dt,
                party_or_desc=desc,
                erp_amount=erp_amt,
                matched_amount=m.matched_amount,
                match_method=m.match_method,
                notes=m.notes,
                matched_at=m.created_at,
            )
        )
    return BankStatementLineResponse(
        id=line.id,
        import_id=line.import_id,
        import_batch_number=batch_number,
        bank_account_id=line.bank_account_id,
        bank_account_name=bank_name,
        line_number=line.line_number,
        transaction_date=line.transaction_date,
        value_date=line.value_date,
        description=line.description,
        reference_number=line.reference_number,
        upi_utr=line.upi_utr,
        debit_amount=_q2(line.debit_amount),
        credit_amount=_q2(line.credit_amount),
        net_amount=net_amt,
        direction=direction,  # type: ignore[arg-type]
        statement_balance=line.statement_balance,
        match_status=line.match_status,
        matched_amount=_q2(line.matched_amount),
        remaining_amount=_q2(net_amt - _q2(line.matched_amount)),
        reconciliation_notes=line.reconciliation_notes,
        matches=match_details,
    )


def _lookup_erp_match_metadata(
    db: Session,
    matches: list[BankReconciliationMatch],
) -> dict[tuple[str, uuid.UUID], tuple[str, date, str, Decimal]]:
    out: dict[tuple[str, uuid.UUID], tuple[str, date, str, Decimal]] = {}
    by_type: dict[str, list[uuid.UUID]] = defaultdict(list)
    for m in matches:
        if m.is_active:
            by_type[m.erp_source_type].append(m.erp_source_id)

    if by_type["BANK_TXN"]:
        for t in db.scalars(select(BankTransaction).where(BankTransaction.id.in_(by_type["BANK_TXN"]))).all():
            out[("BANK_TXN", t.id)] = (
                t.reference_number or (t.journal_entry.entry_number if t.journal_entry else str(t.id)[:8]),
                t.transaction_date,
                f"{t.transaction_type}: {t.description}",
                _q2(t.amount),
            )
    if by_type["CUSTOMER_RECEIPT"]:
        for r in db.scalars(select(CustomerReceipt).where(CustomerReceipt.id.in_(by_type["CUSTOMER_RECEIPT"]))).all():
            out[("CUSTOMER_RECEIPT", r.id)] = (
                r.receipt_number,
                r.receipt_date,
                f"{r.payment_mode} Receipt — {r.customer.name if r.customer else ''}",
                _q2(r.total_amount),
            )
    if by_type["EXPENSE_PAYMENT"]:
        for ep in db.scalars(select(ExpensePayment).where(ExpensePayment.id.in_(by_type["EXPENSE_PAYMENT"]))).all():
            out[("EXPENSE_PAYMENT", ep.id)] = (
                ep.payment_number,
                ep.payment_date,
                f"{ep.payment_mode} Expense — {ep.expense.paid_to if ep.expense else ''}",
                _q2(ep.amount),
            )
    if by_type["SUPPLIER_PAYMENT"]:
        for sp in db.scalars(select(SupplierPayment).where(SupplierPayment.id.in_(by_type["SUPPLIER_PAYMENT"]))).all():
            out[("SUPPLIER_PAYMENT", sp.id)] = (
                sp.payment_number,
                sp.payment_date,
                f"{sp.payment_mode} Supplier Payment — {sp.supplier.name if sp.supplier else ''}",
                _q2(sp.total_amount),
            )
    if by_type["CUSTOMER_REFUND"]:
        for rf in db.scalars(select(CustomerRefund).where(CustomerRefund.id.in_(by_type["CUSTOMER_REFUND"]))).all():
            out[("CUSTOMER_REFUND", rf.id)] = (
                rf.refund_number,
                rf.refund_date,
                f"{rf.payment_mode} Refund — {rf.customer.name if rf.customer else ''}",
                _q2(rf.amount),
            )
    return out


def commit_bank_statement_import(
    db: Session,
    *,
    payload: BankStatementImportCommitRequest,
    current_user: User,
) -> BankStatementImportSummary:
    bank = AccountingRepository.get_bank_account_for_update(db, payload.bank_account_id)
    if bank is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found.")

    dup_file = db.scalar(
        select(BankStatementImport).where(
            BankStatementImport.bank_account_id == bank.id,
            BankStatementImport.file_hash == payload.file_hash,
        )
    )
    if dup_file is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This bank statement file was already imported as batch {dup_file.import_batch_number}.",
        )

    existing_fps = set(
        db.scalars(
            select(BankStatementLine.line_fingerprint).where(BankStatementLine.bank_account_id == bank.id)
        ).all()
    )

    to_import: list[BankStatementPreviewLine] = []
    dup_count = 0
    for row in payload.lines:
        if row.validation_error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Line {row.line_number}: {row.validation_error}",
            )
        if not row.line_fingerprint or row.transaction_date is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Line {row.line_number} is missing parsed transaction date or fingerprint.",
            )
        is_dup = row.is_duplicate_in_db or row.is_duplicate_in_file or (row.line_fingerprint in existing_fps)
        if is_dup:
            dup_count += 1
            if not payload.skip_duplicates:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Duplicate bank transaction detected at line {row.line_number} ({row.description}).",
                )
            continue
        existing_fps.add(row.line_fingerprint)
        to_import.append(row)

    if not to_import:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No new valid statement transactions remain to import after filtering duplicates.",
        )

    batch_no = _next_statement_batch_number(db)
    dates = [r.transaction_date for r in to_import if r.transaction_date is not None]
    bals = [r.statement_balance for r in to_import if r.statement_balance is not None]
    imp = BankStatementImport(
        import_batch_number=batch_no,
        bank_account_id=bank.id,
        file_name=payload.file_name.strip(),
        file_format=payload.file_format,
        file_hash=payload.file_hash,
        statement_from_date=min(dates) if dates else None,
        statement_to_date=max(dates) if dates else None,
        opening_balance=bals[0] if bals else None,
        closing_balance=bals[-1] if bals else None,
        total_rows=len(payload.lines),
        imported_rows=len(to_import),
        duplicate_rows=dup_count,
        imported_by_user_id=current_user.id,
    )
    db.add(imp)
    db.flush()

    used_erp_avail: dict[tuple[str, uuid.UUID], Decimal] = {}
    if payload.auto_match:
        pool = _build_reconciliation_pool(db, bank_account=bank)
        used_erp_avail = {(c.erp_source_type, c.erp_source_id): c.available_amount for c in pool}

    now = datetime.now(timezone.utc)
    for idx, r in enumerate(to_import, start=1):
        line = BankStatementLine(
            import_id=imp.id,
            bank_account_id=bank.id,
            line_number=r.line_number or idx,
            transaction_date=r.transaction_date,  # type: ignore[arg-type]
            value_date=r.value_date,
            description=r.description,
            reference_number=r.reference_number,
            upi_utr=r.upi_utr,
            debit_amount=_q2(r.debit_amount),
            credit_amount=_q2(r.credit_amount),
            statement_balance=r.statement_balance,
            raw_data=r.raw_data,
            line_fingerprint=r.line_fingerprint or "",
            match_status="UNMATCHED",
            matched_amount=_ZERO,
        )
        db.add(line)
        db.flush()

        if payload.auto_match and r.suggested_candidate is not None and r.suggested_candidate.is_posted_in_book and r.suggested_candidate.score >= 85:
            cand = r.suggested_candidate
            ckey = (cand.erp_source_type, cand.erp_source_id)
            line_amt = _q2(r.credit_amount if r.credit_amount > _ZERO else r.debit_amount)
            avail = used_erp_avail.get(ckey, _ZERO)
            if avail >= line_amt:
                method = "AUTO_REFERENCE" if r.upi_utr and cand.reference_number and r.upi_utr.upper() == cand.reference_number.strip().upper() else "AUTO_EXACT"
                db.add(
                    BankReconciliationMatch(
                        statement_line_id=line.id,
                        bank_account_id=bank.id,
                        erp_source_type=cand.erp_source_type,
                        erp_source_id=cand.erp_source_id,
                        matched_amount=line_amt,
                        match_method=method,
                        is_active=True,
                        notes=f"Auto-matched during import {batch_no}",
                        matched_by_user_id=current_user.id,
                    )
                )
                used_erp_avail[ckey] = _q2(avail - line_amt)
                line.matched_amount = line_amt
                line.match_status = "MATCHED"
                line.matched_at = now
                line.matched_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_STATEMENT_IMPORTED",
            entity_type="bank_statement_imports",
            entity_id=imp.id,
            after_data={
                "batch_number": batch_no,
                "bank_account_id": str(bank.id),
                "imported_rows": imp.imported_rows,
                "duplicate_rows": imp.duplicate_rows,
            },
        )
    )
    db.commit()
    db.refresh(imp)
    return BankStatementImportSummary(
        id=imp.id,
        import_batch_number=imp.import_batch_number,
        bank_account_id=imp.bank_account_id,
        bank_account_name=bank.account_name,
        file_name=imp.file_name,
        file_format=imp.file_format,
        statement_from_date=imp.statement_from_date,
        statement_to_date=imp.statement_to_date,
        opening_balance=imp.opening_balance,
        closing_balance=imp.closing_balance,
        total_rows=imp.total_rows,
        imported_rows=imp.imported_rows,
        duplicate_rows=imp.duplicate_rows,
        imported_by_name=current_user.full_name,
        created_at=imp.created_at,
    )


def manual_match_statement_line(
    db: Session,
    *,
    statement_line_id: uuid.UUID,
    payload: ManualMatchRequest,
    current_user: User,
) -> BankStatementLineResponse:
    line = db.scalar(
        select(BankStatementLine)
        .where(BankStatementLine.id == statement_line_id)
        .with_for_update(of=BankStatementLine)
    )
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank statement line not found.")
    if line.match_status == "IGNORED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ignored statement line cannot be matched unless restored.")

    bank = AccountingRepository.get_bank_account_for_update(db, line.bank_account_id)
    assert bank is not None

    line_total = _q2(line.debit_amount + line.credit_amount)
    line_dir = "INFLOW" if line.credit_amount > _ZERO else "OUTFLOW"
    remaining_line = _q2(line_total - _q2(line.matched_amount))

    req_sum = _q2(sum((_q2(a.matched_amount) for a in payload.allocations), _ZERO))
    if req_sum > remaining_line:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Requested match amount (Rs. {req_sum}) exceeds remaining unmatched statement amount (Rs. {remaining_line}).",
        )

    pool = {
        (c.erp_source_type, c.erp_source_id): c
        for c in _build_reconciliation_pool(db, bank_account=bank)
    }
    now = datetime.now(timezone.utc)

    for alloc in payload.allocations:
        ckey = (alloc.erp_source_type, alloc.erp_source_id)
        cand = pool.get(ckey)
        if cand is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Selected ERP record ({alloc.erp_source_type}) is unavailable or already fully matched.",
            )
        if not cand.is_posted_in_book:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Confirm offline UPI settlement for {cand.document_number} before reconciling to the bank statement.",
            )
        if cand.direction != line_dir:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Direction mismatch: statement line is {line_dir}, while {cand.document_number} is {cand.direction}.",
            )
        amt = _q2(alloc.matched_amount)
        if amt > cand.available_amount:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Amount Rs. {amt} exceeds unmatched ERP balance Rs. {cand.available_amount} on {cand.document_number}.",
            )
        existing_pair = next(
            (m for m in line.matches if m.is_active and m.erp_source_type == alloc.erp_source_type and m.erp_source_id == alloc.erp_source_id),
            None,
        )
        if existing_pair is not None:
            existing_pair.matched_amount = _q2(existing_pair.matched_amount + amt)
            existing_pair.match_method = "MANUAL"
            existing_pair.notes = payload.notes or existing_pair.notes
        else:
            db.add(
                BankReconciliationMatch(
                    statement_line_id=line.id,
                    bank_account_id=bank.id,
                    erp_source_type=alloc.erp_source_type,
                    erp_source_id=alloc.erp_source_id,
                    matched_amount=amt,
                    match_method="MANUAL",
                    is_active=True,
                    notes=payload.notes,
                    matched_by_user_id=current_user.id,
                )
            )

    line.matched_amount = _q2(_q2(line.matched_amount) + req_sum)
    line.match_status = "MATCHED" if line.matched_amount >= line_total else "PARTIAL"
    line.matched_at = now
    line.matched_by_user_id = current_user.id
    if payload.notes:
        line.reconciliation_notes = payload.notes

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_RECONCILIATION_MATCHED",
            entity_type="bank_statement_lines",
            entity_id=line.id,
            after_data={"matched_amount": str(line.matched_amount), "match_status": line.match_status},
        )
    )
    db.commit()
    db.refresh(line)
    meta = _lookup_erp_match_metadata(db, line.matches)
    return _serialize_statement_line(
        line,
        batch_number=line.statement_import.import_batch_number,
        bank_name=bank.account_name,
        cand_lookup=meta,
    )


def unmatch_statement_line(
    db: Session,
    *,
    statement_line_id: uuid.UUID,
    payload: UnmatchRequest,
    current_user: User,
) -> BankStatementLineResponse:
    line = db.scalar(
        select(BankStatementLine)
        .where(BankStatementLine.id == statement_line_id)
        .with_for_update(of=BankStatementLine)
    )
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank statement line not found.")

    active_matches = [m for m in line.matches if m.is_active]
    if payload.match_id is not None:
        active_matches = [m for m in active_matches if m.id == payload.match_id]
        if not active_matches:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active match record not found on this line.")

    if line.match_status == "IGNORED" and not active_matches:
        line.match_status = "UNMATCHED"
        line.reconciliation_notes = payload.reason.strip()
    elif not active_matches:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Statement line has no active matches to unmatch.")
    else:
        now = datetime.now(timezone.utc)
        for m in active_matches:
            m.is_active = False
            m.unmatched_by_user_id = current_user.id
            m.unmatched_at = now
        remaining = _q2(sum((_q2(m.matched_amount) for m in line.matches if m.is_active), _ZERO))
        line.matched_amount = remaining
        line_total = _q2(line.debit_amount + line.credit_amount)
        line.match_status = "MATCHED" if remaining >= line_total and remaining > _ZERO else ("PARTIAL" if remaining > _ZERO else "UNMATCHED")
        line.reconciliation_notes = f"Unmatched: {payload.reason.strip()}"

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_RECONCILIATION_UNMATCHED",
            entity_type="bank_statement_lines",
            entity_id=line.id,
            after_data={"match_status": line.match_status, "reason": payload.reason.strip()},
        )
    )
    db.commit()
    db.refresh(line)
    meta = _lookup_erp_match_metadata(db, line.matches)
    return _serialize_statement_line(
        line,
        batch_number=line.statement_import.import_batch_number,
        bank_name=line.bank_account.account_name if line.bank_account else "",
        cand_lookup=meta,
    )


def ignore_statement_line(
    db: Session,
    *,
    statement_line_id: uuid.UUID,
    payload: IgnoreStatementLineRequest,
    current_user: User,
) -> BankStatementLineResponse:
    line = db.scalar(
        select(BankStatementLine)
        .where(BankStatementLine.id == statement_line_id)
        .with_for_update(of=BankStatementLine)
    )
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank statement line not found.")
    if any(m.is_active for m in line.matches):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Unmatch existing reconciliation links before ignoring this line.")
    line.match_status = "IGNORED"
    line.reconciliation_notes = payload.reason.strip()
    line.matched_at = datetime.now(timezone.utc)
    line.matched_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="BANK_STATEMENT_LINE_IGNORED",
            entity_type="bank_statement_lines",
            entity_id=line.id,
            after_data={"reason": line.reconciliation_notes},
        )
    )
    db.commit()
    db.refresh(line)
    return _serialize_statement_line(
        line,
        batch_number=line.statement_import.import_batch_number,
        bank_name=line.bank_account.account_name if line.bank_account else "",
        cand_lookup={},
    )


def get_bank_reconciliation_statement(
    db: Session,
    *,
    bank_account_id: uuid.UUID,
    as_of_date: date | None = None,
    match_status: str | None = None,
) -> BankReconciliationStatementResponse:
    eff_as_of = as_of_date or date.today()
    banks = list_bank_accounts_overview(db)
    bank_ov = next((b for b in banks if b.id == bank_account_id), None)
    bank_obj = db.scalar(select(BankAccount).where(BankAccount.id == bank_account_id))
    if bank_ov is None or bank_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found.")

    book = get_bank_book(db, bank_account_id=bank_account_id, from_date=eff_as_of.replace(month=1, day=1), to_date=eff_as_of)
    # Book closing balance as of eff_as_of across full history (start from opening_balance + all txns <= eff_as_of)
    all_txns_to_date = db.scalars(
        select(BankTransaction).where(
            BankTransaction.bank_account_id == bank_account_id,
            BankTransaction.transaction_date <= eff_as_of,
        )
    ).all()
    book_bal = _q2(bank_obj.opening_balance)
    for t in all_txns_to_date:
        is_in = t.transaction_type == "DEPOSIT" or t.transfer_direction == "IN"
        book_bal = _q2(book_bal + _q2(t.amount) if is_in else book_bal - _q2(t.amount))

    unmatched_pool = _build_reconciliation_pool(db, bank_account=bank_obj, as_of_date=eff_as_of)
    unrec_book_dep = _q2(
        sum((c.available_amount for c in unmatched_pool if c.direction == "INFLOW" and c.is_posted_in_book), _ZERO)
    )
    unrec_book_wd = _q2(
        sum((c.available_amount for c in unmatched_pool if c.direction == "OUTFLOW" and c.is_posted_in_book), _ZERO)
    )

    imports = db.scalars(
        select(BankStatementImport)
        .where(BankStatementImport.bank_account_id == bank_account_id)
        .order_by(BankStatementImport.created_at.desc())
    ).all()
    imp_summaries = [
        BankStatementImportSummary(
            id=i.id,
            import_batch_number=i.import_batch_number,
            bank_account_id=i.bank_account_id,
            bank_account_name=bank_ov.account_name,
            file_name=i.file_name,
            file_format=i.file_format,
            statement_from_date=i.statement_from_date,
            statement_to_date=i.statement_to_date,
            opening_balance=i.opening_balance,
            closing_balance=i.closing_balance,
            total_rows=i.total_rows,
            imported_rows=i.imported_rows,
            duplicate_rows=i.duplicate_rows,
            imported_by_name=i.imported_by_user.full_name if i.imported_by_user else "",
            created_at=i.created_at,
        )
        for i in imports
    ]

    stmt_lines = db.scalars(
        select(BankStatementLine)
        .where(
            BankStatementLine.bank_account_id == bank_account_id,
            BankStatementLine.transaction_date <= eff_as_of,
        )
        .order_by(BankStatementLine.transaction_date.desc(), BankStatementLine.line_number.desc())
    ).all()

    all_matches = [m for ln in stmt_lines for m in ln.matches if m.is_active]
    meta = _lookup_erp_match_metadata(db, all_matches)

    unmatched_stmt_cr = _ZERO
    unmatched_stmt_dr = _ZERO
    m_cnt = 0
    p_cnt = 0
    u_cnt = 0
    i_cnt = 0
    serialized_lines: list[BankStatementLineResponse] = []

    mstat_filter = match_status.strip().upper() if match_status and match_status.strip() else None
    latest_stmt_bal: Decimal | None = None
    for ln in stmt_lines:
        if latest_stmt_bal is None and ln.statement_balance is not None:
            latest_stmt_bal = _q2(ln.statement_balance)
        rem_cr = _q2(ln.credit_amount - min(ln.credit_amount, ln.matched_amount)) if ln.credit_amount > _ZERO else _ZERO
        rem_dr = _q2(ln.debit_amount - min(ln.debit_amount, ln.matched_amount)) if ln.debit_amount > _ZERO else _ZERO
        if ln.match_status in {"UNMATCHED", "PARTIAL"}:
            unmatched_stmt_cr = _q2(unmatched_stmt_cr + rem_cr)
            unmatched_stmt_dr = _q2(unmatched_stmt_dr + rem_dr)
        if ln.match_status == "MATCHED":
            m_cnt += 1
        elif ln.match_status == "PARTIAL":
            p_cnt += 1
        elif ln.match_status == "UNMATCHED":
            u_cnt += 1
        elif ln.match_status == "IGNORED":
            i_cnt += 1

        if mstat_filter and ln.match_status != mstat_filter:
            continue
        serialized_lines.append(
            _serialize_statement_line(
                ln,
                batch_number=ln.statement_import.import_batch_number,
                bank_name=bank_ov.account_name,
                cand_lookup=meta,
            )
        )

    stmt_close = latest_stmt_bal if latest_stmt_bal is not None else (imp_summaries[0].closing_balance if imp_summaries else None)
    derived_bank_bal = _q2(book_bal - unrec_book_dep + unrec_book_wd + unmatched_stmt_cr - unmatched_stmt_dr)
    diff_against_stmt = _q2(derived_bank_bal - stmt_close) if stmt_close is not None else None

    return BankReconciliationStatementResponse(
        bank_account=bank_ov,
        as_of_date=eff_as_of,
        book_closing_balance=book_bal,
        statement_closing_balance=stmt_close,
        unreconciled_book_deposits=unrec_book_dep,
        unreconciled_book_withdrawals=unrec_book_wd,
        unmatched_statement_credits=unmatched_stmt_cr,
        unmatched_statement_debits=unmatched_stmt_dr,
        derived_reconciled_balance=derived_bank_bal,
        difference_against_statement=diff_against_stmt,
        matched_line_count=m_cnt,
        partial_line_count=p_cnt,
        unmatched_line_count=u_cnt,
        ignored_line_count=i_cnt,
        imports=imp_summaries,
        lines=serialized_lines,
        unmatched_erp_entries=unmatched_pool,
    )


def list_line_candidates(
    db: Session,
    *,
    statement_line_id: uuid.UUID,
) -> list[ReconciliationCandidateItem]:
    line = db.scalar(select(BankStatementLine).where(BankStatementLine.id == statement_line_id))
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank statement line not found.")
    bank = db.scalar(select(BankAccount).where(BankAccount.id == line.bank_account_id))
    assert bank is not None
    pool = _build_reconciliation_pool(db, bank_account=bank)
    direction = "INFLOW" if line.credit_amount > _ZERO else "OUTFLOW"
    line_amt = _q2(line.credit_amount if line.credit_amount > _ZERO else line.debit_amount)
    scored: list[ReconciliationCandidateItem] = []
    for c in pool:
        if c.direction != direction:
            continue
        sc = _score_candidate(
            tx_date=line.transaction_date,
            direction=direction,
            amount=line_amt,
            ref_or_utr=line.upi_utr or line.reference_number,
            description=line.description,
            cand=c,
        )
        scored.append(c.model_copy(update={"score": sc}))
    scored.sort(key=lambda x: (x.score, x.transaction_date), reverse=True)
    return scored


# ---------------------------------------------------------------------------
# Daily Closing
# ---------------------------------------------------------------------------


def _serialize_daily_closing(c: DailyCashClosing) -> DailyClosingResponse:
    return DailyClosingResponse(
        id=c.id,
        closing_date=c.closing_date,
        status=c.status,
        opening_cash_balance=_q2(c.opening_cash_balance),
        cash_receipts_total=_q2(c.cash_receipts_total),
        cash_payments_total=_q2(c.cash_payments_total),
        expected_closing_cash=_q2(c.expected_closing_cash),
        actual_cash_counted=_q2(c.actual_cash_counted),
        cash_difference=_q2(c.cash_difference),
        denomination_breakdown=c.denomination_breakdown,
        upi_collected_total=_q2(c.upi_collected_total),
        upi_pending_total=_q2(c.upi_pending_total),
        upi_settled_total=_q2(c.upi_settled_total),
        bank_deposits_total=_q2(c.bank_deposits_total),
        bank_withdrawals_total=_q2(c.bank_withdrawals_total),
        adjustment_journal_number=c.adjustment_journal.entry_number if c.adjustment_journal else None,
        notes=c.notes,
        reopen_reason=c.reopen_reason,
        closed_by_name=c.closed_by_user.full_name if c.closed_by_user else "",
        closed_at=c.closed_at,
        reopened_by_name=c.reopened_by_user.full_name if c.reopened_by_user else None,
        reopened_at=c.reopened_at,
    )


def get_daily_closing_preview(
    db: Session,
    *,
    closing_date: date | None = None,
) -> DailyClosingPreviewResponse:
    eff_date = closing_date or date.today()
    cb = get_cash_book(db, from_date=eff_date, to_date=eff_date)
    upi = get_upi_register(db, from_date=eff_date, to_date=eff_date)
    bb = get_bank_book(db, from_date=eff_date, to_date=eff_date)

    existing = db.scalar(
        select(DailyCashClosing).where(
            DailyCashClosing.closing_date == eff_date,
            DailyCashClosing.status == "CLOSED",
        )
    )
    return DailyClosingPreviewResponse(
        closing_date=eff_date,
        is_already_closed=existing is not None,
        existing_closing=_serialize_daily_closing(existing) if existing else None,
        opening_cash_balance=cb.opening_cash_balance,
        cash_receipts_total=cb.total_cash_receipts,
        cash_payments_total=cb.total_cash_payments,
        expected_closing_cash=cb.closing_cash_balance,
        upi_collected_total=upi.summary.total_collections_all,
        upi_pending_total=upi.summary.pending_verification_collections,
        upi_settled_total=upi.summary.confirmed_collections,
        upi_refunds_total=upi.summary.upi_refunds,
        bank_deposits_total=bb.total_deposits,
        bank_withdrawals_total=bb.total_withdrawals,
        cash_entries_count=len(cb.entries),
        upi_entries_count=len(upi.items),
        bank_entries_count=len(bb.entries),
    )


def list_daily_closings(db: Session, *, limit: int = 30) -> list[DailyClosingResponse]:
    rows = db.scalars(
        select(DailyCashClosing).order_by(DailyCashClosing.closing_date.desc(), DailyCashClosing.created_at.desc()).limit(limit)
    ).all()
    return [_serialize_daily_closing(r) for r in rows]


def create_daily_closing(
    db: Session,
    *,
    payload: DailyClosingCreateRequest,
    current_user: User,
) -> DailyClosingResponse:
    eff_date = payload.closing_date or date.today()
    validate_open_posting_date(db, eff_date)

    existing = db.scalar(
        select(DailyCashClosing)
        .where(DailyCashClosing.closing_date == eff_date, DailyCashClosing.status == "CLOSED")
        .with_for_update(of=DailyCashClosing)
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Daily closing for {eff_date.isoformat()} is already CLOSED. Reopen it before submitting a new closing.",
        )

    preview = get_daily_closing_preview(db, closing_date=eff_date)
    counted = _q2(payload.actual_cash_counted)
    diff = _q2(counted - preview.expected_closing_cash)

    adj_je: JournalEntry | None = None
    if payload.post_variance_adjustment and diff != _ZERO:
        if not _has_perm(db, current_user, "cash_bank", "approve_closing"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permission 'cash_bank:approve_closing' is required to post cash variance adjustment journals.",
            )
        cash_acc = AccountingRepository.get_account_by_code(db, "1010")
        var_acc = AccountingRepository.get_account_by_code(db, "5320")
        if cash_acc is None or var_acc is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="GL Accounts 1010 or 5320 missing.")
        abs_diff = abs(diff)
        lines = (
            [
                JournalLineInput(account_id=cash_acc.id, debit_amount=abs_diff, description="Physical cash excess overage adjustment"),
                JournalLineInput(account_id=var_acc.id, credit_amount=abs_diff, description="Cash excess overage adjustment"),
            ]
            if diff > _ZERO
            else [
                JournalLineInput(account_id=var_acc.id, debit_amount=abs_diff, description="Physical cash shortage adjustment"),
                JournalLineInput(account_id=cash_acc.id, credit_amount=abs_diff, description="Cash shortage adjustment"),
            ]
        )
        adj_je = create_journal_internal(
            db,
            entry_date=eff_date,
            description=f"Daily Cash Closing Variance Adjustment ({eff_date.isoformat()})",
            source_type="CASH_ADJUSTMENT",
            source_id=None,
            reference_number=f"CLOSE-{eff_date.strftime('%Y%m%d')}",
            lines=lines,
            user_id=current_user.id,
            post_immediately=True,
        )

    now = datetime.now(timezone.utc)
    rec = DailyCashClosing(
        closing_date=eff_date,
        status="CLOSED",
        opening_cash_balance=preview.opening_cash_balance,
        cash_receipts_total=preview.cash_receipts_total,
        cash_payments_total=preview.cash_payments_total,
        expected_closing_cash=preview.expected_closing_cash,
        actual_cash_counted=counted,
        cash_difference=diff,
        denomination_breakdown=payload.denomination_breakdown,
        upi_collected_total=preview.upi_collected_total,
        upi_pending_total=preview.upi_pending_total,
        upi_settled_total=preview.upi_settled_total,
        bank_deposits_total=preview.bank_deposits_total,
        bank_withdrawals_total=preview.bank_withdrawals_total,
        adjustment_journal_id=adj_je.id if adj_je else None,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        closed_by_user_id=current_user.id,
        closed_at=now,
    )
    db.add(rec)
    db.flush()
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="DAILY_CASH_CLOSED",
            entity_type="daily_cash_closings",
            entity_id=rec.id,
            after_data={
                "closing_date": eff_date.isoformat(),
                "expected": str(rec.expected_closing_cash),
                "counted": str(rec.actual_cash_counted),
                "difference": str(rec.cash_difference),
                "adjustment_je": adj_je.entry_number if adj_je else None,
            },
        )
    )
    db.commit()
    db.refresh(rec)
    return _serialize_daily_closing(rec)


def reopen_daily_closing(
    db: Session,
    *,
    closing_id: uuid.UUID,
    payload: DailyClosingReopenRequest,
    current_user: User,
) -> DailyClosingResponse:
    if not _has_perm(db, current_user, "cash_bank", "approve_closing"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'cash_bank:approve_closing' is required to reopen closed cash days.",
        )
    rec = db.scalar(
        select(DailyCashClosing).where(DailyCashClosing.id == closing_id).with_for_update(of=DailyCashClosing)
    )
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Daily closing record not found.")
    if rec.status != "CLOSED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only CLOSED daily records can be reopened.")

    rec.status = "REOPENED"
    rec.reopen_reason = payload.reason.strip()
    rec.reopened_by_user_id = current_user.id
    rec.reopened_at = datetime.now(timezone.utc)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="DAILY_CASH_REOPENED",
            entity_type="daily_cash_closings",
            entity_id=rec.id,
            after_data={"closing_date": rec.closing_date.isoformat(), "reason": rec.reopen_reason},
        )
    )
    db.commit()
    db.refresh(rec)
    return _serialize_daily_closing(rec)


# ---------------------------------------------------------------------------
# Payment Summary (Date-wise & Monthly across Cash, UPI, Bank, Receipts, Bills, Expenses, Refunds)
# ---------------------------------------------------------------------------


def get_payment_summary(
    db: Session,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
) -> PaymentSummaryResponse:
    eff_from, eff_to = _default_window(from_date, to_date)

    # Load active posted transactions within date window
    recs = db.scalars(
        select(CustomerReceipt).where(
            CustomerReceipt.settlement_status == "CONFIRMED",
            CustomerReceipt.receipt_date >= eff_from,
            CustomerReceipt.receipt_date <= eff_to,
        )
    ).all()
    spays = db.scalars(
        select(SupplierPayment).where(
            SupplierPayment.status == "POSTED",
            SupplierPayment.payment_date >= eff_from,
            SupplierPayment.payment_date <= eff_to,
        )
    ).all()
    epays = db.scalars(
        select(ExpensePayment).where(
            ExpensePayment.status == "POSTED",
            ExpensePayment.payment_date >= eff_from,
            ExpensePayment.payment_date <= eff_to,
        )
    ).all()
    crefs = db.scalars(
        select(CustomerRefund).where(
            CustomerRefund.status == "POSTED",
            CustomerRefund.payment_mode.in_(("CASH", "UPI", "BANK")),
            CustomerRefund.refund_date >= eff_from,
            CustomerRefund.refund_date <= eff_to,
        )
    ).all()
    transfers = db.scalars(
        select(BankTransaction).where(
            BankTransaction.transaction_type == "TRANSFER",
            BankTransaction.transaction_date >= eff_from,
            BankTransaction.transaction_date <= eff_to,
        )
    ).all()

    modes = ("CASH", "UPI", "BANK", "CHEQUE", "OTHER")
    mode_acc: dict[str, dict] = {
        m: {"rec": _ZERO, "spay": _ZERO, "exp": _ZERO, "ref": _ZERO, "cnt": 0} for m in modes
    }
    daily: dict[date, dict] = defaultdict(
        lambda: {
            "cash_in": _ZERO, "cash_out": _ZERO, "upi_in": _ZERO, "upi_out": _ZERO,
            "bank_in": _ZERO, "bank_out": _ZERO, "rec": _ZERO, "spay": _ZERO,
            "exp": _ZERO, "ref": _ZERO, "trf": _ZERO,
        }
    )
    monthly: dict[str, dict] = defaultdict(
        lambda: {
            "cash_net": _ZERO, "upi_net": _ZERO, "bank_net": _ZERO,
            "rec": _ZERO, "spay": _ZERO, "exp": _ZERO, "ref": _ZERO, "trf": _ZERO,
        }
    )

    def _mkey(d: date) -> str:
        return d.strftime("%Y-%m")

    def _bucket_mode(pm: str) -> str:
        pm_up = (pm or "OTHER").upper()
        return pm_up if pm_up in mode_acc else "OTHER"

    tot_rec = tot_spay = tot_exp = tot_ref = tot_trf = _ZERO

    for r in recs:
        # Exclude internal return-credit transfer receipts created by FUTURE_ADVANCE_CREDIT
        if (r.notes or "").startswith("Converted from Sales Return"):
            continue
        amt = _q2(r.total_amount)
        m = _bucket_mode(r.payment_mode)
        mode_acc[m]["rec"] = _q2(mode_acc[m]["rec"] + amt)
        mode_acc[m]["cnt"] += 1
        tot_rec = _q2(tot_rec + amt)
        d = r.receipt_date
        mk = _mkey(d)
        daily[d]["rec"] = _q2(daily[d]["rec"] + amt)
        monthly[mk]["rec"] = _q2(monthly[mk]["rec"] + amt)
        if m == "CASH":
            daily[d]["cash_in"] = _q2(daily[d]["cash_in"] + amt)
            monthly[mk]["cash_net"] = _q2(monthly[mk]["cash_net"] + amt)
        elif m == "UPI":
            daily[d]["upi_in"] = _q2(daily[d]["upi_in"] + amt)
            monthly[mk]["upi_net"] = _q2(monthly[mk]["upi_net"] + amt)
        else:
            daily[d]["bank_in"] = _q2(daily[d]["bank_in"] + amt)
            monthly[mk]["bank_net"] = _q2(monthly[mk]["bank_net"] + amt)

    for s in spays:
        amt = _q2(s.total_amount)
        m = _bucket_mode(s.payment_mode)
        mode_acc[m]["spay"] = _q2(mode_acc[m]["spay"] + amt)
        mode_acc[m]["cnt"] += 1
        tot_spay = _q2(tot_spay + amt)
        d = s.payment_date
        mk = _mkey(d)
        daily[d]["spay"] = _q2(daily[d]["spay"] + amt)
        monthly[mk]["spay"] = _q2(monthly[mk]["spay"] + amt)
        if m == "CASH":
            daily[d]["cash_out"] = _q2(daily[d]["cash_out"] + amt)
            monthly[mk]["cash_net"] = _q2(monthly[mk]["cash_net"] - amt)
        elif m == "UPI":
            daily[d]["upi_out"] = _q2(daily[d]["upi_out"] + amt)
            monthly[mk]["upi_net"] = _q2(monthly[mk]["upi_net"] - amt)
        else:
            daily[d]["bank_out"] = _q2(daily[d]["bank_out"] + amt)
            monthly[mk]["bank_net"] = _q2(monthly[mk]["bank_net"] - amt)

    for ep in epays:
        amt = _q2(ep.amount)
        m = _bucket_mode(ep.payment_mode)
        mode_acc[m]["exp"] = _q2(mode_acc[m]["exp"] + amt)
        mode_acc[m]["cnt"] += 1
        tot_exp = _q2(tot_exp + amt)
        d = ep.payment_date
        mk = _mkey(d)
        daily[d]["exp"] = _q2(daily[d]["exp"] + amt)
        monthly[mk]["exp"] = _q2(monthly[mk]["exp"] + amt)
        if m == "CASH":
            daily[d]["cash_out"] = _q2(daily[d]["cash_out"] + amt)
            monthly[mk]["cash_net"] = _q2(monthly[mk]["cash_net"] - amt)
        elif m == "UPI":
            daily[d]["upi_out"] = _q2(daily[d]["upi_out"] + amt)
            monthly[mk]["upi_net"] = _q2(monthly[mk]["upi_net"] - amt)
        else:
            daily[d]["bank_out"] = _q2(daily[d]["bank_out"] + amt)
            monthly[mk]["bank_net"] = _q2(monthly[mk]["bank_net"] - amt)

    for rf in crefs:
        amt = _q2(rf.amount)
        m = _bucket_mode(rf.payment_mode)
        mode_acc[m]["ref"] = _q2(mode_acc[m]["ref"] + amt)
        mode_acc[m]["cnt"] += 1
        tot_ref = _q2(tot_ref + amt)
        d = rf.refund_date
        mk = _mkey(d)
        daily[d]["ref"] = _q2(daily[d]["ref"] + amt)
        monthly[mk]["ref"] = _q2(monthly[mk]["ref"] + amt)
        if m == "CASH":
            daily[d]["cash_out"] = _q2(daily[d]["cash_out"] + amt)
            monthly[mk]["cash_net"] = _q2(monthly[mk]["cash_net"] - amt)
        elif m == "UPI":
            daily[d]["upi_out"] = _q2(daily[d]["upi_out"] + amt)
            monthly[mk]["upi_net"] = _q2(monthly[mk]["upi_net"] - amt)
        else:
            daily[d]["bank_out"] = _q2(daily[d]["bank_out"] + amt)
            monthly[mk]["bank_net"] = _q2(monthly[mk]["bank_net"] - amt)

    # Count unique transfer pairs once (OUT leg) so transfer volume is never double-counted
    seen_pairs: set[uuid.UUID] = set()
    for tr in transfers:
        if tr.transfer_direction == "IN" and tr.paired_transaction_id in seen_pairs:
            continue
        if tr.transfer_direction == "IN" and tr.paired_transaction_id is not None:
            continue
        seen_pairs.add(tr.id)
        amt = _q2(tr.amount)
        tot_trf = _q2(tot_trf + amt)
        d = tr.transaction_date
        mk = _mkey(d)
        daily[d]["trf"] = _q2(daily[d]["trf"] + amt)
        monthly[mk]["trf"] = _q2(monthly[mk]["trf"] + amt)

    by_mode = [
        PaymentModeSummaryRow(
            payment_mode=m,
            receipts=mode_acc[m]["rec"],
            supplier_payments=mode_acc[m]["spay"],
            expenses=mode_acc[m]["exp"],
            refunds=mode_acc[m]["ref"],
            net_flow=_q2(mode_acc[m]["rec"] - mode_acc[m]["spay"] - mode_acc[m]["exp"] - mode_acc[m]["ref"]),
            tx_count=mode_acc[m]["cnt"],
        )
        for m in modes
    ]

    by_category = [
        PaymentCategorySummaryRow(
            category="Customer Receipts",
            cash_amount=mode_acc["CASH"]["rec"],
            upi_amount=mode_acc["UPI"]["rec"],
            bank_amount=mode_acc["BANK"]["rec"],
            cheque_other_amount=_q2(mode_acc["CHEQUE"]["rec"] + mode_acc["OTHER"]["rec"]),
            total_amount=tot_rec,
            tx_count=len(recs),
        ),
        PaymentCategorySummaryRow(
            category="Supplier Payments",
            cash_amount=mode_acc["CASH"]["spay"],
            upi_amount=mode_acc["UPI"]["spay"],
            bank_amount=mode_acc["BANK"]["spay"],
            cheque_other_amount=_q2(mode_acc["CHEQUE"]["spay"] + mode_acc["OTHER"]["spay"]),
            total_amount=tot_spay,
            tx_count=len(spays),
        ),
        PaymentCategorySummaryRow(
            category="Operating Expenses",
            cash_amount=mode_acc["CASH"]["exp"],
            upi_amount=mode_acc["UPI"]["exp"],
            bank_amount=mode_acc["BANK"]["exp"],
            cheque_other_amount=_q2(mode_acc["CHEQUE"]["exp"] + mode_acc["OTHER"]["exp"]),
            total_amount=tot_exp,
            tx_count=len(epays),
        ),
        PaymentCategorySummaryRow(
            category="Customer Refunds",
            cash_amount=mode_acc["CASH"]["ref"],
            upi_amount=mode_acc["UPI"]["ref"],
            bank_amount=mode_acc["BANK"]["ref"],
            cheque_other_amount=_q2(mode_acc["CHEQUE"]["ref"] + mode_acc["OTHER"]["ref"]),
            total_amount=tot_ref,
            tx_count=len(crefs),
        ),
        PaymentCategorySummaryRow(
            category="Bank Account Transfers (Neutral)",
            cash_amount=_ZERO,
            upi_amount=_ZERO,
            bank_amount=tot_trf,
            cheque_other_amount=_ZERO,
            total_amount=tot_trf,
            tx_count=len(seen_pairs),
        ),
    ]

    daily_series = [
        DailyPaymentSummaryBucket(
            summary_date=d,
            cash_in=v["cash_in"],
            cash_out=v["cash_out"],
            upi_in=v["upi_in"],
            upi_out=v["upi_out"],
            bank_in=v["bank_in"],
            bank_out=v["bank_out"],
            customer_receipts=v["rec"],
            supplier_payments=v["spay"],
            expenses=v["exp"],
            refunds=v["ref"],
            bank_transfers=v["trf"],
            net_cash_upi_bank=_q2((v["cash_in"] + v["upi_in"] + v["bank_in"]) - (v["cash_out"] + v["upi_out"] + v["bank_out"])),
        )
        for d, v in sorted(daily.items(), reverse=True)
    ]

    monthly_series = []
    for mk, v in sorted(monthly.items()):
        yr, mo = map(int, mk.split("-"))
        lbl = date(yr, mo, 1).strftime("%b %Y")
        monthly_series.append(
            MonthlyPaymentSummaryBucket(
                month_key=mk,
                label=lbl,
                cash_net=v["cash_net"],
                upi_net=v["upi_net"],
                bank_net=v["bank_net"],
                customer_receipts=v["rec"],
                supplier_payments=v["spay"],
                expenses=v["exp"],
                refunds=v["ref"],
                bank_transfers=v["trf"],
            )
        )

    cash_net = _q2(mode_acc["CASH"]["rec"] - mode_acc["CASH"]["spay"] - mode_acc["CASH"]["exp"] - mode_acc["CASH"]["ref"])
    upi_net = _q2(mode_acc["UPI"]["rec"] - mode_acc["UPI"]["spay"] - mode_acc["UPI"]["exp"] - mode_acc["UPI"]["ref"])
    bank_net = _q2(
        (mode_acc["BANK"]["rec"] + mode_acc["CHEQUE"]["rec"] + mode_acc["OTHER"]["rec"])
        - (mode_acc["BANK"]["spay"] + mode_acc["CHEQUE"]["spay"] + mode_acc["OTHER"]["spay"])
        - (mode_acc["BANK"]["exp"] + mode_acc["CHEQUE"]["exp"] + mode_acc["OTHER"]["exp"])
        - (mode_acc["BANK"]["ref"] + mode_acc["CHEQUE"]["ref"] + mode_acc["OTHER"]["ref"])
    )

    return PaymentSummaryResponse(
        from_date=eff_from,
        to_date=eff_to,
        total_customer_receipts=tot_rec,
        total_supplier_payments=tot_spay,
        total_expenses=tot_exp,
        total_refunds=tot_ref,
        total_bank_transfers=tot_trf,
        total_cash_net=cash_net,
        total_upi_net=upi_net,
        total_bank_net=bank_net,
        by_mode=by_mode,
        by_category=by_category,
        daily_series=daily_series,
        monthly_series=monthly_series,
    )
