"""Customer & Supplier Ledger, Statement, Ageing, GL Control Reconciliation, and Statement Data Services."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.billing import (
    Customer,
    CustomerReceipt,
    CustomerRefund,
    ReceiptAllocation,
    SalesInvoice,
    SalesReturn,
)
from app.models.purchasing import (
    GoodsReceiptNote,
    PurchaseReturn,
    Supplier,
    SupplierBill,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.schemas.ledger import (
    AgeingBreakdown,
    ControlAccountReconciliation,
    CustomerAdvanceItem,
    CustomerLedgerOverviewResponse,
    CustomerLedgerRow,
    CustomerLedgerSummary,
    CustomerOpenInvoiceItem,
    CustomerStatementResponse,
    LedgerStatementLine,
    SupplierAdvanceItem,
    SupplierLedgerOverviewResponse,
    SupplierLedgerRow,
    SupplierLedgerSummary,
    SupplierOpenBillItem,
    SupplierStatementResponse,
    SupplierUnbilledGrnItem,
)

_ZERO = Decimal("0.00")


def _q2(val: Decimal | int | float | None) -> Decimal:
    if val is None:
        return _ZERO
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _balance_label(amount: Decimal, positive_label: str, negative_label: str) -> str:
    if amount > _ZERO:
        return positive_label
    if amount < _ZERO:
        return negative_label
    return "NIL"


def _ageing_bucket(as_of_date: date, due_or_doc_date: date) -> tuple[int, str]:
    days_overdue = max(0, (as_of_date - due_or_doc_date).days)
    if days_overdue <= 0:
        return 0, "CURRENT"
    if days_overdue <= 30:
        return days_overdue, "DAYS_1_30"
    if days_overdue <= 60:
        return days_overdue, "DAYS_31_60"
    if days_overdue <= 90:
        return days_overdue, "DAYS_61_90"
    return days_overdue, "DAYS_90_PLUS"


def _add_to_ageing(buckets: dict[str, Decimal], amount: Decimal, bucket_key: str) -> None:
    if amount <= _ZERO:
        return
    buckets[bucket_key] = _q2(buckets[bucket_key] + amount)


def _finalize_ageing(buckets: dict[str, Decimal]) -> AgeingBreakdown:
    overdue = _q2(
        buckets["DAYS_1_30"] + buckets["DAYS_31_60"] + buckets["DAYS_61_90"] + buckets["DAYS_90_PLUS"]
    )
    return AgeingBreakdown(
        current_not_due=_q2(buckets["CURRENT"]),
        days_1_30=_q2(buckets["DAYS_1_30"]),
        days_31_60=_q2(buckets["DAYS_31_60"]),
        days_61_90=_q2(buckets["DAYS_61_90"]),
        days_90_plus=_q2(buckets["DAYS_90_PLUS"]),
        overdue_total=overdue,
    )


def _empty_ageing_dict() -> dict[str, Decimal]:
    return {
        "CURRENT": _ZERO,
        "DAYS_1_30": _ZERO,
        "DAYS_31_60": _ZERO,
        "DAYS_61_90": _ZERO,
        "DAYS_90_PLUS": _ZERO,
    }


def _get_gl_account_activity(
    db: Session,
    *,
    codes: list[str],
    as_of_date: date,
) -> dict[str, tuple[Account, Decimal, Decimal]]:
    """Aggregate immutable posted (POSTED + REVERSED reversal pairs) GL debits/credits up to as_of_date."""
    accounts = {
        a.code: a for a in db.scalars(select(Account).where(Account.code.in_(codes))).all()
    }
    rows = db.execute(
        select(
            Account.code,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            Account.code.in_(codes),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date <= as_of_date,
        )
        .group_by(Account.code)
    ).all()
    totals_map = {code: (_q2(dr), _q2(cr)) for code, dr, cr in rows}
    out: dict[str, tuple[Account, Decimal, Decimal]] = {}
    for code, acc in accounts.items():
        dr, cr = totals_map.get(code, (_ZERO, _ZERO))
        out[code] = (acc, dr, cr)
    return out


# ---------------------------------------------------------------------------
# Customer Ledger Computation (Point-in-Time Accurate up to as_of_date)
# ---------------------------------------------------------------------------


def _compute_customer_snapshots(
    db: Session,
    *,
    as_of_date: date,
    customer_id: uuid.UUID | None = None,
) -> tuple[
    dict[uuid.UUID, CustomerLedgerRow],
    dict[uuid.UUID, list[CustomerOpenInvoiceItem]],
    dict[uuid.UUID, list[CustomerAdvanceItem]],
]:
    cust_stmt = select(Customer).order_by(Customer.name.asc())
    if customer_id is not None:
        cust_stmt = cust_stmt.where(Customer.id == customer_id)
    customers = list(db.scalars(cust_stmt).all())
    if not customers:
        return {}, {}, {}

    cust_ids = [c.id for c in customers]

    # Active posted invoices <= as_of_date (excludes DRAFT, CANCELLED, REVERSED)
    inv_rows = list(
        db.scalars(
            select(SalesInvoice)
            .where(
                SalesInvoice.customer_id.in_(cust_ids),
                SalesInvoice.financial_status == "POSTED",
                SalesInvoice.invoice_date <= as_of_date,
            )
            .order_by(SalesInvoice.invoice_date.asc(), SalesInvoice.created_at.asc())
        ).all()
    )

    # All receipts <= as_of_date
    rec_rows = list(
        db.scalars(
            select(CustomerReceipt)
            .where(
                CustomerReceipt.customer_id.in_(cust_ids),
                CustomerReceipt.receipt_date <= as_of_date,
            )
            .order_by(CustomerReceipt.receipt_date.asc(), CustomerReceipt.created_at.asc())
        ).all()
    )

    # Map ADVANCE_ALLOCATION journal dates for point-in-time allocation tracking
    alloc_ids = [a.id for r in rec_rows for a in r.allocations if a.is_confirmed]
    adv_alloc_dates: dict[uuid.UUID, date] = {}
    if alloc_ids:
        je_rows = db.execute(
            select(JournalEntry.source_id, JournalEntry.entry_date).where(
                JournalEntry.source_type == "ADVANCE_ALLOCATION",
                JournalEntry.source_id.in_(alloc_ids),
                JournalEntry.status.in_(("POSTED", "REVERSED")),
            )
        ).all()
        for src_id, e_date in je_rows:
            if src_id is not None:
                adv_alloc_dates[src_id] = e_date

    # Posted sales returns <= as_of_date (excludes DRAFT & REVERSED)
    ret_rows = list(
        db.scalars(
            select(SalesReturn)
            .where(
                SalesReturn.customer_id.in_(cust_ids),
                SalesReturn.status == "POSTED",
                SalesReturn.return_date <= as_of_date,
            )
            .order_by(SalesReturn.return_date.asc(), SalesReturn.created_at.asc())
        ).all()
    )

    # Posted customer refunds / credit-to-invoice settlements <= as_of_date (excludes REVERSED)
    ref_rows = list(
        db.scalars(
            select(CustomerRefund)
            .where(
                CustomerRefund.customer_id.in_(cust_ids),
                CustomerRefund.status == "POSTED",
                CustomerRefund.refund_date <= as_of_date,
            )
            .order_by(CustomerRefund.refund_date.asc(), CustomerRefund.created_at.asc())
        ).all()
    )

    # Accumulate allocations per invoice and per receipt <= as_of_date
    inv_paid_map: dict[uuid.UUID, Decimal] = {}
    rec_alloc_map: dict[uuid.UUID, Decimal] = {}
    for rec in rec_rows:
        if rec.settlement_status != "CONFIRMED":
            continue
        for alloc in rec.allocations:
            if not alloc.is_confirmed:
                continue
            eff_alloc_date = adv_alloc_dates.get(alloc.id, rec.receipt_date)
            if eff_alloc_date <= as_of_date:
                amt = _q2(alloc.allocated_amount)
                inv_paid_map[alloc.invoice_id] = _q2(inv_paid_map.get(alloc.invoice_id, _ZERO) + amt)
                rec_alloc_map[rec.id] = _q2(rec_alloc_map.get(rec.id, _ZERO) + amt)

    inv_credit_map: dict[uuid.UUID, Decimal] = {}
    ret_settled_map: dict[uuid.UUID, Decimal] = {}
    adv_credit_by_cust: dict[uuid.UUID, Decimal] = {}
    pending_offline_by_cust: dict[uuid.UUID, Decimal] = {}
    confirmed_receipts_by_cust: dict[uuid.UUID, Decimal] = {}
    refunded_cash_by_cust: dict[uuid.UUID, Decimal] = {}
    last_date_by_cust: dict[uuid.UUID, date] = {}

    def _bump_date(cid: uuid.UUID, d: date) -> None:
        prev = last_date_by_cust.get(cid)
        if prev is None or d > prev:
            last_date_by_cust[cid] = d

    fut_adv_receipt_ids = {
        rf.customer_receipt_id
        for rf in ref_rows
        if rf.settlement_type == "FUTURE_ADVANCE_CREDIT" and rf.customer_receipt_id is not None
    }
    for rec in rec_rows:
        _bump_date(rec.customer_id, rec.receipt_date)
        if rec.settlement_status == "CONFIRMED":
            if rec.id not in fut_adv_receipt_ids:
                confirmed_receipts_by_cust[rec.customer_id] = _q2(
                    confirmed_receipts_by_cust.get(rec.customer_id, _ZERO) + _q2(rec.total_amount)
                )
        else:
            pending_offline_by_cust[rec.customer_id] = _q2(
                pending_offline_by_cust.get(rec.customer_id, _ZERO) + _q2(rec.total_amount)
            )

    for rf in ref_rows:
        _bump_date(rf.customer_id, rf.refund_date)
        amt = _q2(rf.amount)
        ret_settled_map[rf.sales_return_id] = _q2(ret_settled_map.get(rf.sales_return_id, _ZERO) + amt)
        if rf.settlement_type == "CREDIT_TO_INVOICE" and rf.invoice_id is not None:
            inv_credit_map[rf.invoice_id] = _q2(inv_credit_map.get(rf.invoice_id, _ZERO) + amt)
        elif rf.settlement_type in {"CASH_REFUND", "BANK_REFUND", "UPI_REFUND"}:
            refunded_cash_by_cust[rf.customer_id] = _q2(refunded_cash_by_cust.get(rf.customer_id, _ZERO) + amt)

    # Group open invoices & compute ageing per customer
    invoiced_by_cust: dict[uuid.UUID, Decimal] = {}
    receivable_by_cust: dict[uuid.UUID, Decimal] = {}
    open_invoices_map: dict[uuid.UUID, list[CustomerOpenInvoiceItem]] = {cid: [] for cid in cust_ids}
    ageing_map: dict[uuid.UUID, dict[str, Decimal]] = {cid: _empty_ageing_dict() for cid in cust_ids}

    for inv in inv_rows:
        _bump_date(inv.customer_id, inv.invoice_date)
        gt = _q2(inv.grand_total)
        invoiced_by_cust[inv.customer_id] = _q2(invoiced_by_cust.get(inv.customer_id, _ZERO) + gt)
        rcvd = _q2(inv_paid_map.get(inv.id, _ZERO))
        cn_app = _q2(inv_credit_map.get(inv.id, _ZERO))
        outst = _q2(max(_ZERO, gt - rcvd - cn_app))
        if outst > _ZERO:
            receivable_by_cust[inv.customer_id] = _q2(receivable_by_cust.get(inv.customer_id, _ZERO) + outst)
            due = inv.due_date or inv.invoice_date
            days_over, bkey = _ageing_bucket(as_of_date, due)
            _add_to_ageing(ageing_map[inv.customer_id], outst, bkey)
            p_stat = "PARTIAL" if (rcvd + cn_app) > _ZERO else "UNPAID"
            open_invoices_map[inv.customer_id].append(
                CustomerOpenInvoiceItem(
                    invoice_id=inv.id,
                    invoice_number=inv.invoice_number,
                    invoice_date=inv.invoice_date,
                    due_date=inv.due_date,
                    payment_status=p_stat,
                    delivery_status=inv.delivery_status,
                    grand_total=gt,
                    amount_received=rcvd,
                    credit_note_applied=cn_app,
                    outstanding_amount=outst,
                    days_overdue=days_over,
                    ageing_bucket=bkey,
                )
            )

    advances_by_cust: dict[uuid.UUID, Decimal] = {}
    open_advances_map: dict[uuid.UUID, list[CustomerAdvanceItem]] = {cid: [] for cid in cust_ids}
    for rec in rec_rows:
        if rec.settlement_status != "CONFIRMED":
            continue
        alloc_amt = _q2(rec_alloc_map.get(rec.id, _ZERO))
        unalloc = _q2(max(_ZERO, _q2(rec.total_amount) - alloc_amt))
        if unalloc > _ZERO:
            advances_by_cust[rec.customer_id] = _q2(advances_by_cust.get(rec.customer_id, _ZERO) + unalloc)
            open_advances_map[rec.customer_id].append(
                CustomerAdvanceItem(
                    receipt_id=rec.id,
                    receipt_number=rec.receipt_number,
                    receipt_date=rec.receipt_date,
                    payment_mode=rec.payment_mode,
                    reference_number=rec.reference_number,
                    settlement_status=rec.settlement_status,
                    total_amount=_q2(rec.total_amount),
                    allocated_amount=alloc_amt,
                    unallocated_amount=unalloc,
                )
            )
    returns_total_by_cust: dict[uuid.UUID, Decimal] = {}
    unsettled_ret_by_cust: dict[uuid.UUID, Decimal] = {}
    for sr in ret_rows:
        _bump_date(sr.customer_id, sr.return_date)
        tot_ret = _q2(sr.total_return_amount)
        returns_total_by_cust[sr.customer_id] = _q2(returns_total_by_cust.get(sr.customer_id, _ZERO) + tot_ret)
        settled_ret = _q2(ret_settled_map.get(sr.id, _ZERO))
        unsettled = _q2(max(_ZERO, tot_ret - settled_ret))
        unsettled_ret_by_cust[sr.customer_id] = _q2(unsettled_ret_by_cust.get(sr.customer_id, _ZERO) + unsettled)

    rows_out: dict[uuid.UUID, CustomerLedgerRow] = {}
    for c in customers:
        invoiced = _q2(invoiced_by_cust.get(c.id, _ZERO))
        receipts = _q2(confirmed_receipts_by_cust.get(c.id, _ZERO))
        ret_tot = _q2(returns_total_by_cust.get(c.id, _ZERO))
        ref_cash = _q2(refunded_cash_by_cust.get(c.id, _ZERO))
        receivable = _q2(receivable_by_cust.get(c.id, _ZERO))
        advance = _q2(advances_by_cust.get(c.id, _ZERO))
        unsettled_ret = _q2(unsettled_ret_by_cust.get(c.id, _ZERO))
        pend_off = _q2(pending_offline_by_cust.get(c.id, _ZERO))
        net_bal = _q2(receivable - advance - unsettled_ret)
        cred_lim = _q2(c.credit_limit)
        util_pct = _q2((receivable / cred_lim) * Decimal("100")) if cred_lim > _ZERO else _ZERO
        over_lim = cred_lim > _ZERO and receivable > cred_lim

        rows_out[c.id] = CustomerLedgerRow(
            customer_id=c.id,
            customer_code=c.customer_code,
            name=c.name,
            phone=c.phone,
            business_name=c.business_name,
            gstin=c.gstin,
            state_code=c.state_code,
            customer_category=c.customer_category,
            credit_limit=cred_lim,
            payment_terms=c.payment_terms,
            is_active=c.is_active,
            total_invoiced=invoiced,
            total_receipts=receipts,
            total_returns_credited=ret_tot,
            total_refunded=ref_cash,
            outstanding_receivable=receivable,
            unallocated_advance=advance,
            unsettled_return_credit=unsettled_ret,
            pending_offline_receipts=pend_off,
            net_balance=net_bal,
            net_balance_type=_balance_label(net_bal, "DR", "CR"),
            credit_utilized_pct=util_pct,
            is_over_credit_limit=over_lim,
            open_invoice_count=len(open_invoices_map[c.id]),
            last_transaction_date=last_date_by_cust.get(c.id),
            ageing=_finalize_ageing(ageing_map[c.id]),
        )

    return rows_out, open_invoices_map, open_advances_map


def get_customer_ledger_overview(
    db: Session,
    *,
    as_of_date: date | None = None,
    search: str | None = None,
    category: str | None = None,
    status_filter: str = "all",
    balance_filter: str = "all",
    sort_by: str = "net_balance",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 25,
) -> CustomerLedgerOverviewResponse:
    eff_as_of = as_of_date or date.today()
    rows_map, _, _ = _compute_customer_snapshots(db, as_of_date=eff_as_of)
    all_rows = list(rows_map.values())

    # Global subledger totals (prior to search/page filtering) for exact GL control reconciliation
    tot_invoiced = _q2(sum((r.total_invoiced for r in all_rows), _ZERO))
    tot_receipts = _q2(sum((r.total_receipts for r in all_rows), _ZERO))
    tot_receivable = _q2(sum((r.outstanding_receivable for r in all_rows), _ZERO))
    tot_advances = _q2(sum((r.unallocated_advance for r in all_rows), _ZERO))
    tot_ret_credits = _q2(sum((r.unsettled_return_credit for r in all_rows), _ZERO))
    tot_pend_off = _q2(sum((r.pending_offline_receipts for r in all_rows), _ZERO))
    tot_overdue = _q2(sum((r.ageing.overdue_total for r in all_rows), _ZERO))
    net_position = _q2(tot_receivable - tot_advances - tot_ret_credits)
    active_with_bal = sum(1 for r in all_rows if r.net_balance != _ZERO or r.outstanding_receivable > _ZERO)

    gl_map = _get_gl_account_activity(db, codes=["1100", "2200", "2210"], as_of_date=eff_as_of)
    reconciliation: list[ControlAccountReconciliation] = []
    for code, sub_val, normal_is_debit, note in (
        ("1100", tot_receivable, True, "Posted Invoices minus Confirmed Receipts & Invoice Credits"),
        ("2200", tot_advances, False, "Unallocated Confirmed Customer Receipts & Advance Credits"),
        ("2210", tot_ret_credits, False, "Unsettled Posted Sales Return Credit Notes"),
    ):
        acc, dr, cr = gl_map.get(code, (None, _ZERO, _ZERO))
        gl_net = _q2(dr - cr) if normal_is_debit else _q2(cr - dr)
        var = _q2(gl_net - sub_val)
        reconciliation.append(
            ControlAccountReconciliation(
                account_code=code,
                account_name=acc.name if acc else code,
                gl_total_debit=dr,
                gl_total_credit=cr,
                gl_net_balance=gl_net,
                subledger_balance=sub_val,
                variance=var,
                is_reconciled=var == _ZERO,
                note=note,
            )
        )

    # Filter & Sort rows for table presentation
    filtered = all_rows
    if search and search.strip():
        q_low = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if q_low in r.name.lower()
            or q_low in r.customer_code.lower()
            or (r.phone and q_low in r.phone.lower())
            or (r.business_name and q_low in r.business_name.lower())
            or (r.gstin and q_low in r.gstin.lower())
        ]
    if category and category.strip().lower() != "all":
        cat_u = category.strip().upper()
        filtered = [r for r in filtered if r.customer_category == cat_u]
    if status_filter == "active":
        filtered = [r for r in filtered if r.is_active]
    elif status_filter == "inactive":
        filtered = [r for r in filtered if not r.is_active]

    if balance_filter == "receivable":
        filtered = [r for r in filtered if r.outstanding_receivable > _ZERO]
    elif balance_filter == "advance":
        filtered = [r for r in filtered if r.unallocated_advance > _ZERO or r.net_balance < _ZERO]
    elif balance_filter == "overdue":
        filtered = [r for r in filtered if r.ageing.overdue_total > _ZERO]
    elif balance_filter == "over_limit":
        filtered = [r for r in filtered if r.is_over_credit_limit]

    reverse_sort = sort_dir.strip().lower() != "asc"
    sort_keys = {
        "name": lambda r: r.name.lower(),
        "outstanding": lambda r: r.outstanding_receivable,
        "advance": lambda r: r.unallocated_advance,
        "overdue": lambda r: r.ageing.overdue_total,
        "credit_limit": lambda r: r.credit_limit,
        "net_balance": lambda r: r.net_balance,
        "last_transaction_date": lambda r: r.last_transaction_date or date.min,
    }
    key_fn = sort_keys.get(sort_by, sort_keys["net_balance"])
    filtered.sort(key=lambda r: (key_fn(r), r.name.lower()), reverse=reverse_sort)

    total_count = len(filtered)
    start_idx = (page - 1) * page_size
    paged = filtered[start_idx : start_idx + page_size]

    return CustomerLedgerOverviewResponse(
        as_of_date=eff_as_of,
        to_date=eff_as_of,
        summary=CustomerLedgerSummary(
            total_customers=len(all_rows),
            active_customers_with_balance=active_with_bal,
            total_invoiced=tot_invoiced,
            total_receipts=tot_receipts,
            total_receivable=tot_receivable,
            total_unallocated_advances=tot_advances,
            total_unsettled_return_credits=tot_ret_credits,
            pending_offline_receipts=tot_pend_off,
            overdue_receivable=tot_overdue,
            net_customer_position=net_position,
        ),
        reconciliation=reconciliation,
        items=paged,
        total=total_count,
        page=page,
        page_size=page_size,
    )


def get_customer_statement(
    db: Session,
    *,
    customer_id: uuid.UUID,
    from_date: date | None = None,
    to_date: date | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> CustomerStatementResponse:
    eff_to = to_date or date.today()
    eff_from = from_date or date(eff_to.year if eff_to.month >= 4 else eff_to.year - 1, 4, 1)
    if eff_from > eff_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )

    rows_map, open_inv_map, adv_map = _compute_customer_snapshots(
        db, as_of_date=eff_to, customer_id=customer_id
    )
    if customer_id not in rows_map:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    cust_row = rows_map[customer_id]

    # Gather chronological ledger events up to eff_to (only posted active events for balances)
    events: list[tuple[date, int, object, dict[str, object]]] = []

    inv_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    invoices = list(
        db.scalars(
            select(SalesInvoice).where(
                SalesInvoice.customer_id == customer_id,
                SalesInvoice.financial_status.in_(inv_statuses),
                SalesInvoice.invoice_date <= eff_to,
            )
        ).all()
    )
    for inv in invoices:
        if inv.reversal_of_invoice_id is not None and not include_reversed:
            continue
        is_rev = inv.financial_status == "REVERSED"
        gt = _q2(inv.grand_total)
        events.append(
            (
                inv.invoice_date,
                1,
                inv.created_at,
                {
                    "id": inv.id,
                    "type": "INVOICE",
                    "doc": inv.invoice_number,
                    "ref": inv.payment_status,
                    "desc": (
                        f"Sales Invoice ({inv.delivery_status.replace('_', ' ').title()})"
                        + (" [REVERSED — Excluded]" if is_rev else "")
                    ),
                    "status": inv.financial_status,
                    "je": inv.journal_entry.entry_number if inv.journal_entry else None,
                    "debit": _ZERO if is_rev else gt,
                    "credit": _ZERO,
                    "affects": not is_rev,
                },
            )
        )

    receipts = list(
        db.scalars(
            select(CustomerReceipt).where(
                CustomerReceipt.customer_id == customer_id,
                CustomerReceipt.receipt_date <= eff_to,
            )
        ).all()
    )
    alloc_je_map: dict[uuid.UUID, tuple[date, str]] = {}
    alloc_ids = [a.id for r in receipts for a in r.allocations if a.is_confirmed]
    if alloc_ids:
        for src_id, e_date, e_no in db.execute(
            select(JournalEntry.source_id, JournalEntry.entry_date, JournalEntry.entry_number).where(
                JournalEntry.source_type == "ADVANCE_ALLOCATION",
                JournalEntry.source_id.in_(alloc_ids),
                JournalEntry.status.in_(("POSTED", "REVERSED")),
            )
        ).all():
            if src_id is not None:
                alloc_je_map[src_id] = (e_date, e_no)

    ref_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    refunds = list(
        db.scalars(
            select(CustomerRefund).where(
                CustomerRefund.customer_id == customer_id,
                CustomerRefund.status.in_(ref_statuses),
                CustomerRefund.refund_date <= eff_to,
            )
        ).all()
    )
    fut_adv_receipt_ids = {
        rf.customer_receipt_id
        for rf in refunds
        if rf.status == "POSTED" and rf.settlement_type == "FUTURE_ADVANCE_CREDIT" and rf.customer_receipt_id is not None
    }

    for rec in receipts:
        is_confirmed = rec.settlement_status == "CONFIRMED"
        is_return_transfer = rec.id in fut_adv_receipt_ids
        events.append(
            (
                rec.receipt_date,
                2,
                rec.created_at,
                {
                    "id": rec.id,
                    "type": "RECEIPT",
                    "doc": rec.receipt_number,
                    "ref": rec.reference_number or rec.payment_mode,
                    "desc": (
                        f"Return credit moved to Customer Advance ({rec.reference_number or ''})"
                        if is_return_transfer
                        else f"Customer Receipt via {rec.payment_mode}"
                        + (" (Pending Verification — Excluded)" if not is_confirmed else "")
                    ),
                    "status": rec.settlement_status,
                    "je": rec.journal_entry.entry_number if rec.journal_entry else None,
                    "debit": _ZERO,
                    "credit": _q2(rec.total_amount) if (is_confirmed and not is_return_transfer) else _ZERO,
                    "affects": is_confirmed and not is_return_transfer,
                },
            )
        )
        for alloc in rec.allocations:
            if not alloc.is_confirmed or alloc.id not in alloc_je_map:
                continue
            alloc_d, je_no = alloc_je_map[alloc.id]
            if alloc_d <= eff_to:
                inv_no = alloc.invoice.invoice_number if alloc.invoice else ""
                events.append(
                    (
                        alloc_d,
                        3,
                        alloc.created_at,
                        {
                            "id": alloc.id,
                            "type": "ADVANCE_ALLOCATION",
                            "doc": f"{rec.receipt_number}->{inv_no}",
                            "ref": inv_no,
                            "desc": f"Advance {rec.receipt_number} applied (₹{_q2(alloc.allocated_amount):,.2f}) to {inv_no}",
                            "status": "POSTED",
                            "je": je_no,
                            "debit": _ZERO,
                            "credit": _ZERO,
                            "affects": False,
                        },
                    )
                )

    ret_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    returns = list(
        db.scalars(
            select(SalesReturn).where(
                SalesReturn.customer_id == customer_id,
                SalesReturn.status.in_(ret_statuses),
                SalesReturn.return_date <= eff_to,
            )
        ).all()
    )
    for sr in returns:
        is_rev = sr.status == "REVERSED"
        events.append(
            (
                sr.return_date,
                4,
                sr.created_at,
                {
                    "id": sr.id,
                    "type": "SALES_RETURN",
                    "doc": sr.credit_note_number or sr.return_number,
                    "ref": sr.original_invoice_number,
                    "desc": (
                        f"Sales Return & Credit Note against {sr.original_invoice_number}: {sr.reason[:80]}"
                        + (" [REVERSED — Excluded]" if is_rev else "")
                    ),
                    "status": sr.status,
                    "je": sr.return_journal_entry.entry_number if sr.return_journal_entry else None,
                    "debit": _ZERO,
                    "credit": _ZERO if is_rev else _q2(sr.total_return_amount),
                    "affects": not is_rev,
                },
            )
        )

    for rf in refunds:
        is_rev = rf.status == "REVERSED"
        is_cash_or_bank = rf.settlement_type in {"CASH_REFUND", "BANK_REFUND", "UPI_REFUND"}
        events.append(
            (
                rf.refund_date,
                5,
                rf.created_at,
                {
                    "id": rf.id,
                    "type": "REFUND",
                    "doc": rf.refund_number,
                    "ref": rf.reference_number or rf.settlement_type,
                    "desc": (
                        f"{rf.settlement_type.replace('_', ' ').title()} settlement ({rf.sales_return.return_number if rf.sales_return else ''})"
                        if is_cash_or_bank
                        else f"Credit Note {rf.sales_return.credit_note_number or ''} applied ₹{_q2(rf.amount):,.2f} ({rf.settlement_type.replace('_', ' ').title()})"
                    )
                    + (" [REVERSED — Excluded]" if is_rev else ""),
                    "status": rf.status,
                    "je": rf.journal_entry.entry_number if rf.journal_entry else None,
                    "debit": _q2(rf.amount) if (not is_rev and is_cash_or_bank) else _ZERO,
                    "credit": _ZERO,
                    "affects": not is_rev and is_cash_or_bank,
                },
            )
        )

    events.sort(key=lambda e: (e[0], e[1], e[2]))

    opening_bal = _ZERO
    period_debit = _ZERO
    period_credit = _ZERO
    statement_lines: list[LedgerStatementLine] = []
    running = _ZERO
    tx_filter = transaction_type.strip().upper() if transaction_type and transaction_type.strip().lower() != "all" else None

    for ev_date, _, _, ev in events:
        dr = Decimal(str(ev["debit"]))
        cr = Decimal(str(ev["credit"]))
        if ev_date < eff_from:
            opening_bal = _q2(opening_bal + dr - cr)
            running = opening_bal
            continue
        if tx_filter and ev["type"] != tx_filter:
            running = _q2(running + dr - cr)
            continue
        running = _q2(running + dr - cr)
        period_debit = _q2(period_debit + dr)
        period_credit = _q2(period_credit + cr)
        statement_lines.append(
            LedgerStatementLine(
                entry_id=ev["id"],  # type: ignore[arg-type]
                entry_date=ev_date,
                transaction_type=str(ev["type"]),
                document_number=str(ev["doc"]),
                reference_number=ev["ref"],  # type: ignore[arg-type]
                description=str(ev["desc"]),
                status=str(ev["status"]),
                journal_entry_number=ev["je"],  # type: ignore[arg-type]
                debit_amount=_q2(dr),
                credit_amount=_q2(cr),
                running_balance=running,
                balance_type=_balance_label(running, "DR", "CR"),
                affects_balance=bool(ev["affects"]),
            )
        )

    closing_bal = _q2(opening_bal + period_debit - period_credit) if tx_filter is None else cust_row.net_balance

    return CustomerStatementResponse(
        customer=cust_row,
        from_date=eff_from,
        to_date=eff_to,
        opening_balance=opening_bal,
        opening_balance_type=_balance_label(opening_bal, "DR", "CR"),
        total_debit=period_debit,
        total_credit=period_credit,
        closing_balance=closing_bal,
        closing_balance_type=_balance_label(closing_bal, "DR", "CR"),
        entries=statement_lines,
        open_invoices=open_inv_map[customer_id],
        available_advances=adv_map[customer_id],
        ageing=cust_row.ageing,
    )


# ---------------------------------------------------------------------------
# Supplier Ledger Computation (AP 2100, Supplier Advances 1150, Unbilled GRNI 2150)
# ---------------------------------------------------------------------------


def _compute_supplier_snapshots(
    db: Session,
    *,
    as_of_date: date,
    supplier_id: uuid.UUID | None = None,
) -> tuple[
    dict[uuid.UUID, SupplierLedgerRow],
    dict[uuid.UUID, list[SupplierOpenBillItem]],
    dict[uuid.UUID, list[SupplierAdvanceItem]],
    dict[uuid.UUID, list[SupplierUnbilledGrnItem]],
]:
    sup_stmt = select(Supplier).order_by(Supplier.name.asc())
    if supplier_id is not None:
        sup_stmt = sup_stmt.where(Supplier.id == supplier_id)
    suppliers = list(db.scalars(sup_stmt).all())
    if not suppliers:
        return {}, {}, {}, {}

    sup_ids = [s.id for s in suppliers]

    grns = list(
        db.scalars(
            select(GoodsReceiptNote)
            .where(
                GoodsReceiptNote.supplier_id.in_(sup_ids),
                GoodsReceiptNote.status == "POSTED",
                GoodsReceiptNote.receipt_date <= as_of_date,
            )
            .order_by(GoodsReceiptNote.receipt_date.asc(), GoodsReceiptNote.created_at.asc())
        ).all()
    )

    bills = list(
        db.scalars(
            select(SupplierBill)
            .where(
                SupplierBill.supplier_id.in_(sup_ids),
                SupplierBill.status == "POSTED",
                SupplierBill.bill_date <= as_of_date,
            )
            .order_by(SupplierBill.bill_date.asc(), SupplierBill.created_at.asc())
        ).all()
    )

    payments = list(
        db.scalars(
            select(SupplierPayment)
            .where(
                SupplierPayment.supplier_id.in_(sup_ids),
                SupplierPayment.status == "POSTED",
                SupplierPayment.payment_date <= as_of_date,
            )
            .order_by(SupplierPayment.payment_date.asc(), SupplierPayment.created_at.asc())
        ).all()
    )

    returns = list(
        db.scalars(
            select(PurchaseReturn)
            .where(
                PurchaseReturn.supplier_id.in_(sup_ids),
                PurchaseReturn.status == "POSTED",
                PurchaseReturn.return_date <= as_of_date,
            )
            .order_by(PurchaseReturn.return_date.asc(), PurchaseReturn.created_at.asc())
        ).all()
    )

    bill_paid_map: dict[uuid.UUID, Decimal] = {}
    pay_alloc_map: dict[uuid.UUID, Decimal] = {}
    for pay in payments:
        for alloc in pay.allocations:
            if not alloc.is_active:
                continue
            eff_alloc_date = alloc.journal_entry.entry_date if alloc.journal_entry else pay.payment_date
            if eff_alloc_date <= as_of_date:
                amt = _q2(alloc.allocated_amount)
                bill_paid_map[alloc.bill_id] = _q2(bill_paid_map.get(alloc.bill_id, _ZERO) + amt)
                pay_alloc_map[pay.id] = _q2(pay_alloc_map.get(pay.id, _ZERO) + amt)

    bill_dn_map: dict[uuid.UUID, Decimal] = {}
    grn_ret_map: dict[uuid.UUID, Decimal] = {}
    adv_credit_by_sup: dict[uuid.UUID, Decimal] = {}
    dn_tot_by_sup: dict[uuid.UUID, Decimal] = {}
    last_date_by_sup: dict[uuid.UUID, date] = {}

    def _bump_date(sid: uuid.UUID, d: date) -> None:
        prev = last_date_by_sup.get(sid)
        if prev is None or d > prev:
            last_date_by_sup[sid] = d

    for pr in returns:
        _bump_date(pr.supplier_id, pr.return_date)
        dn_tot_by_sup[pr.supplier_id] = _q2(dn_tot_by_sup.get(pr.supplier_id, _ZERO) + _q2(pr.total_return_amount))
        if pr.supplier_bill_id is not None and pr.applied_to_bill_amount > _ZERO:
            bill_dn_map[pr.supplier_bill_id] = _q2(
                bill_dn_map.get(pr.supplier_bill_id, _ZERO) + _q2(pr.applied_to_bill_amount)
            )
        if pr.grn_id is not None and pr.grni_reduced_amount > _ZERO:
            grn_ret_map[pr.grn_id] = _q2(grn_ret_map.get(pr.grn_id, _ZERO) + _q2(pr.grni_reduced_amount))
        if pr.advance_credit_amount > _ZERO:
            adv_credit_by_sup[pr.supplier_id] = _q2(
                adv_credit_by_sup.get(pr.supplier_id, _ZERO) + _q2(pr.advance_credit_amount)
            )

    # Active bill items mapped per grn_item_id as of as_of_date to calculate exact unbilled GRNI per supplier
    billed_grni_by_grn: dict[uuid.UUID, Decimal] = {}
    for bill in bills:
        _bump_date(bill.supplier_id, bill.bill_date)
        if bill.grn_id is not None:
            billed_grni_by_grn[bill.grn_id] = _q2(
                billed_grni_by_grn.get(bill.grn_id, _ZERO) + _q2(bill.grni_cleared_amount)
            )

    grn_tot_by_sup: dict[uuid.UUID, Decimal] = {}
    unbilled_grni_by_sup: dict[uuid.UUID, Decimal] = {}
    unbilled_grns_map: dict[uuid.UUID, list[SupplierUnbilledGrnItem]] = {sid: [] for sid in sup_ids}
    for grn in grns:
        _bump_date(grn.supplier_id, grn.receipt_date)
        tot_g = _q2(grn.total_received_value)
        grn_tot_by_sup[grn.supplier_id] = _q2(grn_tot_by_sup.get(grn.supplier_id, _ZERO) + tot_g)
        cleared = _q2(billed_grni_by_grn.get(grn.id, _ZERO) + grn_ret_map.get(grn.id, _ZERO))
        rem_grni = _q2(max(_ZERO, tot_g - cleared))
        if rem_grni > _ZERO:
            unbilled_grni_by_sup[grn.supplier_id] = _q2(unbilled_grni_by_sup.get(grn.supplier_id, _ZERO) + rem_grni)
            unbilled_grns_map[grn.supplier_id].append(
                SupplierUnbilledGrnItem(
                    grn_id=grn.id,
                    grn_number=grn.grn_number,
                    po_number=grn.purchase_order.po_number if grn.purchase_order else "",
                    receipt_date=grn.receipt_date,
                    supplier_invoice_no=grn.supplier_invoice_no,
                    total_received_value=tot_g,
                    unbilled_grni_value=rem_grni,
                )
            )

    billed_by_sup: dict[uuid.UUID, Decimal] = {}
    payable_by_sup: dict[uuid.UUID, Decimal] = {}
    open_bills_map: dict[uuid.UUID, list[SupplierOpenBillItem]] = {sid: [] for sid in sup_ids}
    ageing_map: dict[uuid.UUID, dict[str, Decimal]] = {sid: _empty_ageing_dict() for sid in sup_ids}

    for bill in bills:
        gt = _q2(bill.grand_total)
        billed_by_sup[bill.supplier_id] = _q2(billed_by_sup.get(bill.supplier_id, _ZERO) + gt)
        paid = _q2(bill_paid_map.get(bill.id, _ZERO))
        dn = _q2(bill_dn_map.get(bill.id, _ZERO))
        outst = _q2(max(_ZERO, gt - paid - dn))
        if outst > _ZERO:
            payable_by_sup[bill.supplier_id] = _q2(payable_by_sup.get(bill.supplier_id, _ZERO) + outst)
            due = bill.due_date or bill.bill_date
            days_over, bkey = _ageing_bucket(as_of_date, due)
            _add_to_ageing(ageing_map[bill.supplier_id], outst, bkey)
            p_stat = "PARTIAL" if (paid + dn) > _ZERO else "UNPAID"
            open_bills_map[bill.supplier_id].append(
                SupplierOpenBillItem(
                    bill_id=bill.id,
                    bill_number=bill.bill_number,
                    supplier_invoice_number=bill.supplier_invoice_number,
                    bill_date=bill.bill_date,
                    due_date=bill.due_date,
                    payment_status=p_stat,
                    grand_total=gt,
                    amount_paid=paid,
                    debit_note_applied=dn,
                    outstanding_amount=outst,
                    days_overdue=days_over,
                    ageing_bucket=bkey,
                )
            )

    paid_by_sup: dict[uuid.UUID, Decimal] = {}
    advances_by_sup: dict[uuid.UUID, Decimal] = {}
    open_adv_map: dict[uuid.UUID, list[SupplierAdvanceItem]] = {sid: [] for sid in sup_ids}
    for pay in payments:
        _bump_date(pay.supplier_id, pay.payment_date)
        paid_by_sup[pay.supplier_id] = _q2(paid_by_sup.get(pay.supplier_id, _ZERO) + _q2(pay.total_amount))
        alloc_amt = _q2(pay_alloc_map.get(pay.id, _ZERO))
        unalloc = _q2(max(_ZERO, _q2(pay.total_amount) - alloc_amt))
        if unalloc > _ZERO:
            advances_by_sup[pay.supplier_id] = _q2(advances_by_sup.get(pay.supplier_id, _ZERO) + unalloc)
            open_adv_map[pay.supplier_id].append(
                SupplierAdvanceItem(
                    payment_id=pay.id,
                    payment_number=pay.payment_number,
                    payment_date=pay.payment_date,
                    payment_mode=pay.payment_mode,
                    reference_number=pay.reference_number,
                    total_amount=_q2(pay.total_amount),
                    allocated_amount=alloc_amt,
                    unallocated_amount=unalloc,
                )
            )

    for sid, adv_c in adv_credit_by_sup.items():
        advances_by_sup[sid] = _q2(advances_by_sup.get(sid, _ZERO) + adv_c)

    rows_out: dict[uuid.UUID, SupplierLedgerRow] = {}
    for s in suppliers:
        payable = _q2(payable_by_sup.get(s.id, _ZERO))
        unbilled = _q2(unbilled_grni_by_sup.get(s.id, _ZERO))
        advance = _q2(advances_by_sup.get(s.id, _ZERO))
        net_bal = _q2(payable - advance)

        rows_out[s.id] = SupplierLedgerRow(
            supplier_id=s.id,
            supplier_code=s.supplier_code,
            name=s.name,
            contact_person=s.contact_person,
            phone=s.phone,
            business_name=s.business_name,
            gstin=s.gstin,
            state_code=s.state_code,
            credit_limit=_q2(s.credit_limit),
            payment_terms=s.payment_terms,
            is_active=s.is_active,
            total_grn_value=_q2(grn_tot_by_sup.get(s.id, _ZERO)),
            total_billed=_q2(billed_by_sup.get(s.id, _ZERO)),
            total_paid=_q2(paid_by_sup.get(s.id, _ZERO)),
            total_debit_notes=_q2(dn_tot_by_sup.get(s.id, _ZERO)),
            outstanding_payable=payable,
            unbilled_grni=unbilled,
            unallocated_advance=advance,
            net_balance=net_bal,
            net_balance_type=_balance_label(net_bal, "CR", "DR"),
            open_bill_count=len(open_bills_map[s.id]),
            last_transaction_date=last_date_by_sup.get(s.id),
            ageing=_finalize_ageing(ageing_map[s.id]),
        )

    return rows_out, open_bills_map, open_adv_map, unbilled_grns_map


def get_supplier_ledger_overview(
    db: Session,
    *,
    as_of_date: date | None = None,
    search: str | None = None,
    status_filter: str = "all",
    balance_filter: str = "all",
    sort_by: str = "net_balance",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 25,
) -> SupplierLedgerOverviewResponse:
    eff_as_of = as_of_date or date.today()
    rows_map, _, _, _ = _compute_supplier_snapshots(db, as_of_date=eff_as_of)
    all_rows = list(rows_map.values())

    tot_grn = _q2(sum((r.total_grn_value for r in all_rows), _ZERO))
    tot_billed = _q2(sum((r.total_billed for r in all_rows), _ZERO))
    tot_paid = _q2(sum((r.total_paid for r in all_rows), _ZERO))
    tot_payable = _q2(sum((r.outstanding_payable for r in all_rows), _ZERO))
    tot_grni = _q2(sum((r.unbilled_grni for r in all_rows), _ZERO))
    tot_adv = _q2(sum((r.unallocated_advance for r in all_rows), _ZERO))
    tot_overdue = _q2(sum((r.ageing.overdue_total for r in all_rows), _ZERO))
    net_position = _q2(tot_payable - tot_adv)
    active_with_bal = sum(
        1 for r in all_rows if r.net_balance != _ZERO or r.outstanding_payable > _ZERO or r.unbilled_grni > _ZERO
    )

    gl_map = _get_gl_account_activity(db, codes=["2100", "1150", "2150"], as_of_date=eff_as_of)
    reconciliation: list[ControlAccountReconciliation] = []
    for code, sub_val, normal_is_debit, note in (
        ("2100", tot_payable, False, "Posted Supplier Bills minus Payments & Bill Debit Notes"),
        ("1150", tot_adv, True, "Unallocated Supplier Advance Payments & Recoverable Return Credits"),
        ("2150", tot_grni, False, "Posted Goods Receipts (GRN) awaiting Vendor Bill Conversion"),
    ):
        acc, dr, cr = gl_map.get(code, (None, _ZERO, _ZERO))
        gl_net = _q2(dr - cr) if normal_is_debit else _q2(cr - dr)
        var = _q2(gl_net - sub_val)
        reconciliation.append(
            ControlAccountReconciliation(
                account_code=code,
                account_name=acc.name if acc else code,
                gl_total_debit=dr,
                gl_total_credit=cr,
                gl_net_balance=gl_net,
                subledger_balance=sub_val,
                variance=var,
                is_reconciled=var == _ZERO,
                note=note,
            )
        )

    filtered = all_rows
    if search and search.strip():
        q_low = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if q_low in r.name.lower()
            or q_low in r.supplier_code.lower()
            or (r.phone and q_low in r.phone.lower())
            or (r.contact_person and q_low in r.contact_person.lower())
            or (r.business_name and q_low in r.business_name.lower())
            or (r.gstin and q_low in r.gstin.lower())
        ]
    if status_filter == "active":
        filtered = [r for r in filtered if r.is_active]
    elif status_filter == "inactive":
        filtered = [r for r in filtered if not r.is_active]

    if balance_filter == "payable":
        filtered = [r for r in filtered if r.outstanding_payable > _ZERO]
    elif balance_filter == "advance":
        filtered = [r for r in filtered if r.unallocated_advance > _ZERO or r.net_balance < _ZERO]
    elif balance_filter == "overdue":
        filtered = [r for r in filtered if r.ageing.overdue_total > _ZERO]
    elif balance_filter == "grni":
        filtered = [r for r in filtered if r.unbilled_grni > _ZERO]

    reverse_sort = sort_dir.strip().lower() != "asc"
    sort_keys = {
        "name": lambda r: r.name.lower(),
        "payable": lambda r: r.outstanding_payable,
        "grni": lambda r: r.unbilled_grni,
        "advance": lambda r: r.unallocated_advance,
        "overdue": lambda r: r.ageing.overdue_total,
        "net_balance": lambda r: r.net_balance,
        "last_transaction_date": lambda r: r.last_transaction_date or date.min,
    }
    key_fn = sort_keys.get(sort_by, sort_keys["net_balance"])
    filtered.sort(key=lambda r: (key_fn(r), r.name.lower()), reverse=reverse_sort)

    total_count = len(filtered)
    start_idx = (page - 1) * page_size
    paged = filtered[start_idx : start_idx + page_size]

    return SupplierLedgerOverviewResponse(
        as_of_date=eff_as_of,
        to_date=eff_as_of,
        summary=SupplierLedgerSummary(
            total_suppliers=len(all_rows),
            active_suppliers_with_balance=active_with_bal,
            total_grn_value=tot_grn,
            total_billed=tot_billed,
            total_paid=tot_paid,
            total_payable=tot_payable,
            total_unbilled_grni=tot_grni,
            total_supplier_advances=tot_adv,
            overdue_payable=tot_overdue,
            net_supplier_position=net_position,
        ),
        reconciliation=reconciliation,
        items=paged,
        total=total_count,
        page=page,
        page_size=page_size,
    )


def get_supplier_statement(
    db: Session,
    *,
    supplier_id: uuid.UUID,
    from_date: date | None = None,
    to_date: date | None = None,
    transaction_type: str | None = None,
    include_reversed: bool = False,
) -> SupplierStatementResponse:
    eff_to = to_date or date.today()
    eff_from = from_date or date(eff_to.year if eff_to.month >= 4 else eff_to.year - 1, 4, 1)
    if eff_from > eff_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )

    rows_map, open_bills_map, adv_map, grni_map = _compute_supplier_snapshots(
        db, as_of_date=eff_to, supplier_id=supplier_id
    )
    if supplier_id not in rows_map:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found.")
    sup_row = rows_map[supplier_id]

    events: list[tuple[date, int, object, dict[str, object]]] = []

    grns = list(
        db.scalars(
            select(GoodsReceiptNote).where(
                GoodsReceiptNote.supplier_id == supplier_id,
                GoodsReceiptNote.status == "POSTED",
                GoodsReceiptNote.receipt_date <= eff_to,
            )
        ).all()
    )
    for grn in grns:
        events.append(
            (
                grn.receipt_date,
                0,
                grn.created_at,
                {
                    "id": grn.id,
                    "type": "GRN",
                    "doc": grn.grn_number,
                    "ref": grn.supplier_invoice_no or (grn.purchase_order.po_number if grn.purchase_order else None),
                    "desc": f"Goods Receipt Note against {grn.purchase_order.po_number if grn.purchase_order else 'PO'} (GRNI ₹{_q2(grn.total_received_value):,.2f})",
                    "status": grn.status,
                    "je": grn.journal_entry.entry_number if grn.journal_entry else None,
                    "debit": _ZERO,
                    "credit": _ZERO,  # Memo until converted to formal Supplier Bill in AP (2100)
                    "affects": False,
                },
            )
        )

    bill_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    bills = list(
        db.scalars(
            select(SupplierBill).where(
                SupplierBill.supplier_id == supplier_id,
                SupplierBill.status.in_(bill_statuses),
                SupplierBill.bill_date <= eff_to,
            )
        ).all()
    )
    for bill in bills:
        if bill.reversal_of_bill_id is not None and not include_reversed:
            continue
        is_rev = bill.status == "REVERSED"
        gt = _q2(bill.grand_total)
        events.append(
            (
                bill.bill_date,
                1,
                bill.created_at,
                {
                    "id": bill.id,
                    "type": "SUPPLIER_BILL",
                    "doc": bill.bill_number,
                    "ref": bill.supplier_invoice_number or (bill.grn.grn_number if bill.grn else None),
                    "desc": (
                        f"Supplier Bill ({bill.payment_status})"
                        + (f" clearing {bill.grn.grn_number}" if bill.grn else "")
                        + (" [REVERSED — Excluded]" if is_rev else "")
                    ),
                    "status": bill.status,
                    "je": bill.journal_entry.entry_number if bill.journal_entry else None,
                    "debit": _ZERO,
                    "credit": _ZERO if is_rev else gt,
                    "affects": not is_rev,
                },
            )
        )

    pay_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    payments = list(
        db.scalars(
            select(SupplierPayment).where(
                SupplierPayment.supplier_id == supplier_id,
                SupplierPayment.status.in_(pay_statuses),
                SupplierPayment.payment_date <= eff_to,
            )
        ).all()
    )
    for pay in payments:
        is_rev = pay.status == "REVERSED"
        events.append(
            (
                pay.payment_date,
                2,
                pay.created_at,
                {
                    "id": pay.id,
                    "type": "SUPPLIER_PAYMENT",
                    "doc": pay.payment_number,
                    "ref": pay.reference_number or pay.payment_mode,
                    "desc": (
                        f"Supplier Payment via {pay.payment_mode}"
                        + (" [REVERSED — Excluded]" if is_rev else "")
                    ),
                    "status": pay.status,
                    "je": pay.journal_entry.entry_number if pay.journal_entry else None,
                    "debit": _ZERO if is_rev else _q2(pay.total_amount),
                    "credit": _ZERO,
                    "affects": not is_rev,
                },
            )
        )
        if not is_rev:
            for alloc in pay.allocations:
                if not alloc.is_active or alloc.journal_entry is None:
                    continue
                if alloc.journal_entry.entry_date <= eff_to:
                    bill_no = alloc.bill.bill_number if alloc.bill else ""
                    events.append(
                        (
                            alloc.journal_entry.entry_date,
                            3,
                            alloc.created_at,
                            {
                                "id": alloc.id,
                                "type": "SUPPLIER_ADVANCE_ALLOCATION",
                                "doc": f"{pay.payment_number}->{bill_no}",
                                "ref": bill_no,
                                "desc": f"Supplier advance {pay.payment_number} applied (₹{_q2(alloc.allocated_amount):,.2f}) to {bill_no}",
                                "status": "POSTED",
                                "je": alloc.journal_entry.entry_number,
                                "debit": _ZERO,
                                "credit": _ZERO,
                                "affects": False,
                            },
                        )
                    )

    ret_statuses = ("POSTED", "REVERSED") if include_reversed else ("POSTED",)
    returns = list(
        db.scalars(
            select(PurchaseReturn).where(
                PurchaseReturn.supplier_id == supplier_id,
                PurchaseReturn.status.in_(ret_statuses),
                PurchaseReturn.return_date <= eff_to,
            )
        ).all()
    )
    for pr in returns:
        is_rev = pr.status == "REVERSED"
        ap_eff = _q2(pr.applied_to_bill_amount + pr.advance_credit_amount)
        events.append(
            (
                pr.return_date,
                4,
                pr.created_at,
                {
                    "id": pr.id,
                    "type": "PURCHASE_RETURN",
                    "doc": pr.debit_note_number or pr.return_number,
                    "ref": (pr.supplier_bill.bill_number if pr.supplier_bill else (pr.grn.grn_number if pr.grn else None)),
                    "desc": (
                        f"Purchase Return / Debit Note: {pr.reason[:80]}"
                        + (f" (GRNI reduced ₹{_q2(pr.grni_reduced_amount):,.2f})" if pr.grni_reduced_amount > _ZERO else "")
                        + (" [REVERSED — Excluded]" if is_rev else "")
                    ),
                    "status": pr.status,
                    "je": pr.journal_entry.entry_number if pr.journal_entry else None,
                    "debit": _ZERO if is_rev else ap_eff,
                    "credit": _ZERO,
                    "affects": not is_rev and ap_eff > _ZERO,
                },
            )
        )

    events.sort(key=lambda e: (e[0], e[1], e[2]))

    opening_bal = _ZERO
    period_debit = _ZERO
    period_credit = _ZERO
    statement_lines: list[LedgerStatementLine] = []
    running = _ZERO
    tx_filter = transaction_type.strip().upper() if transaction_type and transaction_type.strip().lower() != "all" else None

    for ev_date, _, _, ev in events:
        dr = Decimal(str(ev["debit"]))
        cr = Decimal(str(ev["credit"]))
        # Supplier Normal Balance = CREDIT (Credit increases Payable, Debit reduces Payable/creates Advance)
        if ev_date < eff_from:
            opening_bal = _q2(opening_bal + cr - dr)
            running = opening_bal
            continue
        if tx_filter and ev["type"] != tx_filter:
            running = _q2(running + cr - dr)
            continue
        running = _q2(running + cr - dr)
        period_debit = _q2(period_debit + dr)
        period_credit = _q2(period_credit + cr)
        statement_lines.append(
            LedgerStatementLine(
                entry_id=ev["id"],  # type: ignore[arg-type]
                entry_date=ev_date,
                transaction_type=str(ev["type"]),
                document_number=str(ev["doc"]),
                reference_number=ev["ref"],  # type: ignore[arg-type]
                description=str(ev["desc"]),
                status=str(ev["status"]),
                journal_entry_number=ev["je"],  # type: ignore[arg-type]
                debit_amount=_q2(dr),
                credit_amount=_q2(cr),
                running_balance=running,
                balance_type=_balance_label(running, "CR", "DR"),
                affects_balance=bool(ev["affects"]),
            )
        )

    closing_bal = _q2(opening_bal + period_credit - period_debit) if tx_filter is None else sup_row.net_balance

    return SupplierStatementResponse(
        supplier=sup_row,
        from_date=eff_from,
        to_date=eff_to,
        opening_balance=opening_bal,
        opening_balance_type=_balance_label(opening_bal, "CR", "DR"),
        total_debit=period_debit,
        total_credit=period_credit,
        closing_balance=closing_bal,
        closing_balance_type=_balance_label(closing_bal, "CR", "DR"),
        entries=statement_lines,
        open_bills=open_bills_map[supplier_id],
        available_advances=adv_map[supplier_id],
        unbilled_grns=grni_map[supplier_id],
        ageing=sup_row.ageing,
    )
