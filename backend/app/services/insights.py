"""Shared Business Insights analytics service backed by PostgreSQL journals and ERP tables."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.billing import (
    CustomerReceipt,
    SalesInvoice,
    SalesInvoiceItem,
    SalesReturn,
    SalesReturnItem,
)
from app.models.expense import Expense, ExpenseCategory, ExpensePayment
from app.models.governance import FiscalYear
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    ProductCategory,
)
from app.schemas.insights import (
    BatchExpiryMetric,
    BusinessInsightsOverviewResponse,
    CategorySalesMetric,
    CategoryValuationMetric,
    CustomerSalesMetric,
    ExpenseAnalysisResponse,
    ExpenseCategoryMetric,
    FiscalYearFilterOption,
    InsightsFilterMeta,
    InventoryValuationResponse,
    MonthlyExpenseMetric,
    MonthlyTrendMetric,
    PaymentMethodBreakdown,
    PeriodComparisonMetric,
    PeriodSummarySnapshot,
    PnLLineItem,
    ProductSalesMetric,
    ProductValuationMetric,
    ProfitLossSummary,
    SalesAnalysisResponse,
    SalesPeriodBucket,
    TrendsComparisonResponse,
)

_ZERO = Decimal("0.00")
_ZERO_QTY = Decimal("0.000")
_HUNDRED = Decimal("100")


def _q2(value: Decimal | int | float | None) -> Decimal:
    if value is None:
        return _ZERO
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(value: Decimal | int | float | None) -> Decimal:
    if value is None:
        return _ZERO_QTY
    return Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(value: Decimal | int | float | None) -> Decimal:
    if value is None:
        return Decimal("0.0000")
    return Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _pct(part: Decimal, whole: Decimal) -> Decimal:
    if whole == _ZERO:
        return _ZERO
    return _q2((part / whole) * _HUNDRED)


def _pct_change(current: Decimal, previous: Decimal) -> Decimal | None:
    if previous == _ZERO:
        return None
    return _q2(((current - previous) / abs(previous)) * _HUNDRED)


def _indian_fy_for_date(d: date) -> tuple[str, date, date]:
    """Return Indian Financial Year (Apr 1 - Mar 31) code and bounds containing date `d`."""
    start_year = d.year if d.month >= 4 else d.year - 1
    end_year = start_year + 1
    code = f"{start_year}-{str(end_year)[-2:]}"
    return code, date(start_year, 4, 1), date(end_year, 3, 31)


def list_selectable_fiscal_years(db: Session) -> list[FiscalYearFilterOption]:
    """Return DB fiscal years first, augmented with standard Indian FY ranges covering data."""
    options: list[FiscalYearFilterOption] = []
    seen_ranges: set[tuple[date, date]] = set()

    db_fys = list(db.scalars(select(FiscalYear).order_by(FiscalYear.start_date.desc())).all())
    for fy in db_fys:
        seen_ranges.add((fy.start_date, fy.end_date))
        options.append(
            FiscalYearFilterOption(
                id=str(fy.id),
                code=fy.name,
                label=f"{fy.name} ({fy.start_date.strftime('%b %Y')} – {fy.end_date.strftime('%b %Y')})",
                start_date=fy.start_date,
                end_date=fy.end_date,
                source="fiscal_year",
            )
        )

    today = date.today()
    cur_start_year = today.year if today.month >= 4 else today.year - 1
    years_needed = {cur_start_year, cur_start_year - 1}
    for model_col in (
        SalesInvoice.invoice_date,
        SalesReturn.return_date,
        Expense.expense_date,
        JournalEntry.entry_date,
    ):
        min_d, max_d = db.execute(select(func.min(model_col), func.max(model_col))).one()
        for edge in (min_d, max_d):
            if edge is not None:
                years_needed.add(edge.year if edge.month >= 4 else edge.year - 1)

    for start_y in sorted(years_needed, reverse=True):
        s_date = date(start_y, 4, 1)
        e_date = date(start_y + 1, 3, 31)
        if (s_date, e_date) in seen_ranges:
            continue
        code = f"{start_y}-{str(start_y + 1)[-2:]}"
        options.append(
            FiscalYearFilterOption(
                id=None,
                code=code,
                label=f"FY {code} (Apr {start_y} – Mar {start_y + 1})",
                start_date=s_date,
                end_date=e_date,
                source="calendar_fy",
            )
        )

    options.sort(key=lambda o: o.start_date, reverse=True)
    return options


def resolve_insights_date_window(
    db: Session,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> tuple[InsightsFilterMeta, date, date, bool]:
    """Resolve effective filter dates, active FY option, and whether selection is an FY period."""
    available_fys = list_selectable_fiscal_years(db)
    today = date.today()

    selected_fy: FiscalYearFilterOption | None = None
    if fiscal_year_id is not None:
        fy_row = db.scalar(select(FiscalYear).where(FiscalYear.id == fiscal_year_id))
        if fy_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected financial year was not found.",
            )
        selected_fy = next(
            (opt for opt in available_fys if opt.id == str(fy_row.id)),
            FiscalYearFilterOption(
                id=str(fy_row.id),
                code=fy_row.name,
                label=fy_row.name,
                start_date=fy_row.start_date,
                end_date=fy_row.end_date,
                source="fiscal_year",
            ),
        )
    elif fy_code and fy_code.strip().upper() != "CUSTOM":
        clean_code = fy_code.strip()
        selected_fy = next(
            (opt for opt in available_fys if opt.code.lower() == clean_code.lower()),
            None,
        )
        if selected_fy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Financial year '{clean_code}' was not found.",
            )

    is_fy_scope = False
    if from_date is not None and to_date is not None:
        eff_from, eff_to = from_date, to_date
        if selected_fy is not None and (eff_from, eff_to) == (
            selected_fy.start_date,
            selected_fy.end_date,
        ):
            is_fy_scope = True
        else:
            matching_fy = next(
                (opt for opt in available_fys if (opt.start_date, opt.end_date) == (eff_from, eff_to)),
                None,
            )
            if matching_fy is not None:
                selected_fy = matching_fy
                is_fy_scope = True
    elif from_date is not None:
        eff_from = from_date
        eff_to = max(today, from_date)
    elif to_date is not None:
        eff_to = to_date
        _, fy_start, _ = _indian_fy_for_date(to_date)
        eff_from = min(fy_start, to_date)
    elif selected_fy is not None:
        eff_from = selected_fy.start_date
        eff_to = selected_fy.end_date
        is_fy_scope = True
    else:
        cur_code, cur_s, cur_e = _indian_fy_for_date(today)
        open_db = next(
            (
                opt
                for opt in available_fys
                if opt.source == "fiscal_year" and opt.start_date <= today <= opt.end_date
            ),
            None,
        )
        selected_fy = open_db or next(
            (opt for opt in available_fys if opt.code == cur_code),
            FiscalYearFilterOption(
                id=None,
                code=cur_code,
                label=f"FY {cur_code}",
                start_date=cur_s,
                end_date=cur_e,
                source="calendar_fy",
            ),
        )
        eff_from = selected_fy.start_date
        eff_to = selected_fy.end_date
        is_fy_scope = True

    if eff_from > eff_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )

    period_days = (eff_to - eff_from).days + 1
    meta = InsightsFilterMeta(
        from_date=eff_from,
        to_date=eff_to,
        fiscal_year_id=uuid.UUID(selected_fy.id) if selected_fy and selected_fy.id else None,
        fiscal_year_code=selected_fy.code if is_fy_scope and selected_fy else "CUSTOM",
        fiscal_year_label=(
            selected_fy.label
            if is_fy_scope and selected_fy
            else f"Custom Range ({eff_from.isoformat()} to {eff_to.isoformat()})"
        ),
        period_days=period_days,
        available_fiscal_years=available_fys,
    )
    return meta, eff_from, eff_to, is_fy_scope


def compute_profit_and_loss(
    db: Session,
    *,
    start_date: date,
    end_date: date,
) -> ProfitLossSummary:
    """Single authoritative accrual Profit & Loss builder shared by P&L, Trends, and Exports."""
    # 1. Posted sales invoices (accrual revenue excl. GST; excludes DRAFT and REVERSED; never counts delivery)
    inv_rev_raw, inv_gst_raw = db.execute(
        select(
            func.coalesce(
                func.sum(SalesInvoice.taxable_after_discount + SalesInvoice.round_off_amount),
                _ZERO,
            ),
            func.coalesce(func.sum(SalesInvoice.tax_total), _ZERO),
        ).where(
            SalesInvoice.financial_status == "POSTED",
            SalesInvoice.invoice_date >= start_date,
            SalesInvoice.invoice_date <= end_date,
        )
    ).one()
    invoice_gross_revenue = _q2(inv_rev_raw)
    invoice_output_gst = _q2(inv_gst_raw)

    # 2. Posted journal entries (POSTED + REVERSED so reversal pairs net to 0 cleanly; DRAFT excluded).
    # Exclude SALES_INVOICE AR/Revenue journals and YEAR_END_CLOSE entries (and their reversals)
    # so invoice revenue is aggregated directly above and closing a fiscal year never zeros historical P&L.
    excluded_je_ids = select(JournalEntry.id).where(
        JournalEntry.source_type.in_(("SALES_INVOICE", "YEAR_END_CLOSE"))
    )
    gl_rows = db.execute(
        select(
            Account.code,
            Account.name,
            Account.account_type,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= start_date,
            JournalEntry.entry_date <= end_date,
            JournalEntry.source_type.notin_(("SALES_INVOICE", "YEAR_END_CLOSE")),
            (JournalEntry.reversal_of_entry_id.is_(None))
            | (~JournalEntry.reversal_of_entry_id.in_(excluded_je_ids)),
        )
        .group_by(Account.code, Account.name, Account.account_type)
        .order_by(Account.code.asc())
    ).all()

    gl_sales_manual = _ZERO
    sales_returns_total = _ZERO
    cogs_total = _ZERO
    operating_expenses_total = _ZERO
    input_gst_itc = _ZERO
    ledger_rows: list[PnLLineItem] = []

    if invoice_gross_revenue != _ZERO:
        ledger_rows.append(
            PnLLineItem(
                section="REVENUE",
                account_code="4100",
                label="Sales Revenue (Posted Tax Invoices, excl. GST)",
                amount=invoice_gross_revenue,
            )
        )

    for code, name, acc_type, deb_raw, cred_raw in gl_rows:
        debit = _q2(deb_raw)
        credit = _q2(cred_raw)
        if code == "4110":
            net_ret = _q2(debit - credit)
            sales_returns_total = _q2(sales_returns_total + net_ret)
            if net_ret != _ZERO:
                ledger_rows.append(
                    PnLLineItem(
                        section="RETURNS",
                        account_code=code,
                        label=name,
                        amount=net_ret,
                    )
                )
        elif acc_type == "REVENUE":
            net_rev = _q2(credit - debit)
            gl_sales_manual = _q2(gl_sales_manual + net_rev)
            if net_rev != _ZERO:
                ledger_rows.append(
                    PnLLineItem(
                        section="REVENUE",
                        account_code=code,
                        label=f"{name} (GL Journal Adjustments)",
                        amount=net_rev,
                    )
                )
        elif code == "5100":
            net_cogs = _q2(debit - credit)
            cogs_total = _q2(cogs_total + net_cogs)
            if net_cogs != _ZERO:
                ledger_rows.append(
                    PnLLineItem(
                        section="COGS",
                        account_code=code,
                        label=name,
                        amount=net_cogs,
                    )
                )
        elif acc_type == "EXPENSE":
            net_exp = _q2(debit - credit)
            operating_expenses_total = _q2(operating_expenses_total + net_exp)
            if net_exp != _ZERO:
                ledger_rows.append(
                    PnLLineItem(
                        section="OPERATING_EXPENSE",
                        account_code=code,
                        label=name,
                        amount=net_exp,
                    )
                )
        elif code in {"1310", "1320", "1330"}:
            input_gst_itc = _q2(input_gst_itc + (debit - credit))

    ret_gst_raw = db.scalar(
        select(func.coalesce(func.sum(SalesReturn.cgst_total + SalesReturn.sgst_total + SalesReturn.igst_total), _ZERO))
        .where(
            SalesReturn.status == "POSTED",
            SalesReturn.return_date >= start_date,
            SalesReturn.return_date <= end_date,
        )
    )
    net_output_gst = _q2(invoice_output_gst - _q2(ret_gst_raw))

    gross_sales_revenue = _q2(invoice_gross_revenue + gl_sales_manual)
    net_revenue = _q2(gross_sales_revenue - sales_returns_total)
    gross_profit = _q2(net_revenue - cogs_total)
    net_profit = _q2(gross_profit - operating_expenses_total)

    draft_inv = int(
        db.scalar(
            select(func.count(SalesInvoice.id)).where(
                SalesInvoice.financial_status == "DRAFT",
                SalesInvoice.invoice_date >= start_date,
                SalesInvoice.invoice_date <= end_date,
            )
        )
        or 0
    )
    draft_sr = int(
        db.scalar(
            select(func.count(SalesReturn.id)).where(
                SalesReturn.status == "DRAFT",
                SalesReturn.return_date >= start_date,
                SalesReturn.return_date <= end_date,
            )
        )
        or 0
    )
    draft_exp = int(
        db.scalar(
            select(func.count(Expense.id)).where(
                Expense.status == "DRAFT",
                Expense.expense_date >= start_date,
                Expense.expense_date <= end_date,
            )
        )
        or 0
    )
    draft_je = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.status == "DRAFT",
                JournalEntry.entry_date >= start_date,
                JournalEntry.entry_date <= end_date,
            )
        )
        or 0
    )
    rev_inv = int(
        db.scalar(
            select(func.count(SalesInvoice.id)).where(
                SalesInvoice.financial_status == "REVERSED",
                SalesInvoice.reversal_of_invoice_id.is_(None),
                SalesInvoice.invoice_date >= start_date,
                SalesInvoice.invoice_date <= end_date,
            )
        )
        or 0
    )
    rev_sr = int(
        db.scalar(
            select(func.count(SalesReturn.id)).where(
                SalesReturn.status == "REVERSED",
                SalesReturn.return_date >= start_date,
                SalesReturn.return_date <= end_date,
            )
        )
        or 0
    )
    rev_exp = int(
        db.scalar(
            select(func.count(Expense.id)).where(
                Expense.status == "REVERSED",
                Expense.expense_date >= start_date,
                Expense.expense_date <= end_date,
            )
        )
        or 0
    )

    return ProfitLossSummary(
        gross_sales_revenue=gross_sales_revenue,
        sales_returns=sales_returns_total,
        net_revenue=net_revenue,
        cost_of_goods_sold=cogs_total,
        gross_profit=gross_profit,
        gross_margin_pct=_pct(gross_profit, net_revenue),
        operating_expenses=operating_expenses_total,
        net_profit=net_profit,
        net_margin_pct=_pct(net_profit, net_revenue),
        output_gst_collected=net_output_gst,
        input_gst_itc=input_gst_itc,
        excluded_draft_count=draft_inv + draft_sr + draft_exp + draft_je,
        excluded_reversed_count=rev_inv + rev_sr + rev_exp,
        ledger_rows=ledger_rows,
    )


def compute_sales_analysis(
    db: Session,
    *,
    start_date: date,
    end_date: date,
) -> SalesAnalysisResponse:
    """Compute Daily/Weekly/Monthly sales, product/category/customer breakdowns, returns, and receipts."""
    invoices = list(
        db.scalars(
            select(SalesInvoice)
            .where(
                SalesInvoice.financial_status == "POSTED",
                SalesInvoice.invoice_date >= start_date,
                SalesInvoice.invoice_date <= end_date,
            )
            .order_by(SalesInvoice.invoice_date.asc(), SalesInvoice.created_at.asc())
        ).all()
    )
    returns = list(
        db.scalars(
            select(SalesReturn)
            .where(
                SalesReturn.status == "POSTED",
                SalesReturn.return_date >= start_date,
                SalesReturn.return_date <= end_date,
            )
            .order_by(SalesReturn.return_date.asc())
        ).all()
    )
    receipts = list(
        db.scalars(
            select(CustomerReceipt).where(
                CustomerReceipt.settlement_status == "CONFIRMED",
                CustomerReceipt.receipt_date >= start_date,
                CustomerReceipt.receipt_date <= end_date,
            )
        ).all()
    )

    gross_sales_rev = _ZERO
    total_gst = _ZERO
    gross_inv_total = _ZERO
    ret_taxable_total = _ZERO
    ret_gross_total = _ZERO

    daily_map: dict[date, dict[str, object]] = {}
    weekly_map: dict[date, dict[str, object]] = {}
    monthly_map: dict[tuple[int, int], dict[str, object]] = {}
    customer_map: dict[uuid.UUID, dict[str, object]] = {}
    product_map: dict[uuid.UUID, dict[str, object]] = {}
    category_map: dict[str, dict[str, object]] = {}

    def _ensure_bucket(
        store: dict,
        key,
        *,
        label: str,
        p_start: date,
    ) -> dict[str, object]:
        if key not in store:
            store[key] = {
                "label": label,
                "period_start": p_start,
                "invoice_count": 0,
                "gross_revenue": _ZERO,
                "return_value": _ZERO,
            }
        return store[key]

    for inv in invoices:
        inv_rev = _q2(inv.taxable_after_discount + inv.round_off_amount)
        gross_sales_rev = _q2(gross_sales_rev + inv_rev)
        total_gst = _q2(total_gst + _q2(inv.tax_total))
        gross_inv_total = _q2(gross_inv_total + _q2(inv.grand_total))

        d = inv.invoice_date
        b_day = _ensure_bucket(daily_map, d, label=d.strftime("%d %b %Y"), p_start=d)
        b_day["invoice_count"] = int(b_day["invoice_count"]) + 1
        b_day["gross_revenue"] = _q2(b_day["gross_revenue"] + inv_rev)  # type: ignore[operator]

        wk_start = d - timedelta(days=d.weekday())
        b_wk = _ensure_bucket(weekly_map, wk_start, label=f"Wk {wk_start.strftime('%d %b')}", p_start=wk_start)
        b_wk["invoice_count"] = int(b_wk["invoice_count"]) + 1
        b_wk["gross_revenue"] = _q2(b_wk["gross_revenue"] + inv_rev)  # type: ignore[operator]

        m_key = (d.year, d.month)
        m_start = date(d.year, d.month, 1)
        b_mo = _ensure_bucket(monthly_map, m_key, label=m_start.strftime("%b %Y"), p_start=m_start)
        b_mo["invoice_count"] = int(b_mo["invoice_count"]) + 1
        b_mo["gross_revenue"] = _q2(b_mo["gross_revenue"] + inv_rev)  # type: ignore[operator]

        c_rec = customer_map.get(inv.customer_id)
        if c_rec is None:
            c_rec = {
                "customer_id": inv.customer_id,
                "customer_name": inv.customer_name_snapshot,
                "invoice_count": 0,
                "taxable_revenue": _ZERO,
                "gross_total": _ZERO,
                "amount_received": _ZERO,
                "outstanding_amount": _ZERO,
            }
            customer_map[inv.customer_id] = c_rec
        c_rec["invoice_count"] = int(c_rec["invoice_count"]) + 1
        c_rec["taxable_revenue"] = _q2(c_rec["taxable_revenue"] + inv_rev)  # type: ignore[operator]
        c_rec["gross_total"] = _q2(c_rec["gross_total"] + _q2(inv.grand_total))  # type: ignore[operator]
        c_rec["amount_received"] = _q2(c_rec["amount_received"] + _q2(inv.amount_received))  # type: ignore[operator]
        c_rec["outstanding_amount"] = _q2(c_rec["outstanding_amount"] + _q2(inv.outstanding_amount))  # type: ignore[operator]

        for line in inv.items:
            prod = line.product
            cat_name = prod.category.name if prod and prod.category else "Uncategorized"
            p_rec = product_map.get(line.product_id)
            if p_rec is None:
                p_rec = {
                    "product_id": line.product_id,
                    "sku": line.product_sku_snapshot,
                    "name": line.product_name_snapshot,
                    "category_name": cat_name,
                    "uom": line.base_uom_snapshot,
                    "qty_sold": _ZERO_QTY,
                    "taxable_revenue": _ZERO,
                    "gst_amount": _ZERO,
                    "total_amount": _ZERO,
                    "return_qty": _ZERO_QTY,
                    "return_value": _ZERO,
                }
                product_map[line.product_id] = p_rec
            p_rec["qty_sold"] = _q3(p_rec["qty_sold"] + _q3(line.base_quantity))  # type: ignore[operator]
            p_rec["taxable_revenue"] = _q2(p_rec["taxable_revenue"] + _q2(line.taxable_amount))  # type: ignore[operator]
            p_rec["gst_amount"] = _q2(p_rec["gst_amount"] + _q2(line.tax_amount))  # type: ignore[operator]
            p_rec["total_amount"] = _q2(p_rec["total_amount"] + _q2(line.line_total))  # type: ignore[operator]

            cat_rec = category_map.get(cat_name)
            if cat_rec is None:
                cat_rec = {
                    "category_name": cat_name,
                    "invoice_line_count": 0,
                    "qty_sold": _ZERO_QTY,
                    "taxable_revenue": _ZERO,
                    "gst_amount": _ZERO,
                    "total_amount": _ZERO,
                }
                category_map[cat_name] = cat_rec
            cat_rec["invoice_line_count"] = int(cat_rec["invoice_line_count"]) + 1
            cat_rec["qty_sold"] = _q3(cat_rec["qty_sold"] + _q3(line.base_quantity))  # type: ignore[operator]
            cat_rec["taxable_revenue"] = _q2(cat_rec["taxable_revenue"] + _q2(line.taxable_amount))  # type: ignore[operator]
            cat_rec["gst_amount"] = _q2(cat_rec["gst_amount"] + _q2(line.tax_amount))  # type: ignore[operator]
            cat_rec["total_amount"] = _q2(cat_rec["total_amount"] + _q2(line.line_total))  # type: ignore[operator]

    for sr in returns:
        ret_taxable = _q2(sr.subtotal_taxable + sr.round_off_amount)
        ret_taxable_total = _q2(ret_taxable_total + ret_taxable)
        ret_gross_total = _q2(ret_gross_total + _q2(sr.total_return_amount))

        rd = sr.return_date
        b_day = _ensure_bucket(daily_map, rd, label=rd.strftime("%d %b %Y"), p_start=rd)
        b_day["return_value"] = _q2(b_day["return_value"] + ret_taxable)  # type: ignore[operator]

        wk_start = rd - timedelta(days=rd.weekday())
        b_wk = _ensure_bucket(weekly_map, wk_start, label=f"Wk {wk_start.strftime('%d %b')}", p_start=wk_start)
        b_wk["return_value"] = _q2(b_wk["return_value"] + ret_taxable)  # type: ignore[operator]

        m_key = (rd.year, rd.month)
        m_start = date(rd.year, rd.month, 1)
        b_mo = _ensure_bucket(monthly_map, m_key, label=m_start.strftime("%b %Y"), p_start=m_start)
        b_mo["return_value"] = _q2(b_mo["return_value"] + ret_taxable)  # type: ignore[operator]

        for r_item in sr.items:
            p_rec = product_map.get(r_item.product_id)
            if p_rec is None:
                prod = r_item.product
                cat_name = prod.category.name if prod and prod.category else "Uncategorized"
                p_rec = {
                    "product_id": r_item.product_id,
                    "sku": r_item.product_sku_snapshot,
                    "name": r_item.product_name_snapshot,
                    "category_name": cat_name,
                    "uom": r_item.base_uom_snapshot,
                    "qty_sold": _ZERO_QTY,
                    "taxable_revenue": _ZERO,
                    "gst_amount": _ZERO,
                    "total_amount": _ZERO,
                    "return_qty": _ZERO_QTY,
                    "return_value": _ZERO,
                }
                product_map[r_item.product_id] = p_rec
            p_rec["return_qty"] = _q3(p_rec["return_qty"] + _q3(r_item.return_base_qty))  # type: ignore[operator]
            p_rec["return_value"] = _q2(p_rec["return_value"] + _q2(r_item.taxable_amount))  # type: ignore[operator]

    def _serialize_buckets(store: dict) -> list[SalesPeriodBucket]:
        items: list[SalesPeriodBucket] = []
        for k in sorted(store.keys()):
            row = store[k]
            gross_r = _q2(row["gross_revenue"])
            ret_r = _q2(row["return_value"])
            items.append(
                SalesPeriodBucket(
                    bucket_key=str(k),
                    label=str(row["label"]),
                    period_start=row["period_start"],
                    invoice_count=int(row["invoice_count"]),
                    gross_revenue=gross_r,
                    return_value=ret_r,
                    net_revenue=_q2(gross_r - ret_r),
                )
            )
        return items

    product_list = [
        ProductSalesMetric(
            product_id=row["product_id"],
            sku=str(row["sku"]),
            name=str(row["name"]),
            category_name=str(row["category_name"]),
            uom=str(row["uom"]),
            qty_sold=_q3(row["qty_sold"]),
            taxable_revenue=_q2(row["taxable_revenue"]),
            gst_amount=_q2(row["gst_amount"]),
            total_amount=_q2(row["total_amount"]),
            return_qty=_q3(row["return_qty"]),
            return_value=_q2(row["return_value"]),
            net_revenue=_q2(row["taxable_revenue"] - row["return_value"]),  # type: ignore[operator]
        )
        for row in product_map.values()
    ]
    product_list.sort(key=lambda r: (r.taxable_revenue, r.qty_sold, r.name), reverse=True)

    total_cat_rev = _q2(sum((r["taxable_revenue"] for r in category_map.values()), _ZERO))  # type: ignore[arg-type]
    category_list = [
        CategorySalesMetric(
            category_name=str(row["category_name"]),
            invoice_line_count=int(row["invoice_line_count"]),
            qty_sold=_q3(row["qty_sold"]),
            taxable_revenue=_q2(row["taxable_revenue"]),
            gst_amount=_q2(row["gst_amount"]),
            total_amount=_q2(row["total_amount"]),
            share_pct=_pct(_q2(row["taxable_revenue"]), total_cat_rev),
        )
        for row in category_map.values()
    ]
    category_list.sort(key=lambda r: (r.taxable_revenue, r.category_name), reverse=True)

    customer_list = [
        CustomerSalesMetric(
            customer_id=row["customer_id"],
            customer_name=str(row["customer_name"]),
            invoice_count=int(row["invoice_count"]),
            taxable_revenue=_q2(row["taxable_revenue"]),
            gross_total=_q2(row["gross_total"]),
            amount_received=_q2(row["amount_received"]),
            outstanding_amount=_q2(row["outstanding_amount"]),
        )
        for row in customer_map.values()
    ]
    customer_list.sort(key=lambda r: (r.taxable_revenue, r.customer_name), reverse=True)

    pay_mode_totals: dict[str, tuple[int, Decimal]] = {}
    total_collections = _ZERO
    for rec in receipts:
        cnt, amt = pay_mode_totals.get(rec.payment_mode, (0, _ZERO))
        pay_amt = _q2(rec.total_amount)
        pay_mode_totals[rec.payment_mode] = (cnt + 1, _q2(amt + pay_amt))
        total_collections = _q2(total_collections + pay_amt)

    pay_breakdown = [
        PaymentMethodBreakdown(
            payment_mode=mode,
            transaction_count=cnt,
            total_amount=amt,
            share_pct=_pct(amt, total_collections),
        )
        for mode, (cnt, amt) in pay_mode_totals.items()
    ]
    pay_breakdown.sort(key=lambda r: r.total_amount, reverse=True)

    return SalesAnalysisResponse(
        posted_invoice_count=len(invoices),
        gross_sales_revenue=gross_sales_rev,
        total_gst_collected=total_gst,
        gross_invoice_total=gross_inv_total,
        sales_return_count=len(returns),
        sales_return_taxable_value=ret_taxable_total,
        sales_return_gross_value=ret_gross_total,
        net_sales_revenue=_q2(gross_sales_rev - ret_taxable_total),
        total_collections=total_collections,
        daily_sales=_serialize_buckets(daily_map),
        weekly_sales=_serialize_buckets(weekly_map),
        monthly_sales=_serialize_buckets(monthly_map),
        sales_by_product=product_list,
        top_selling_products=product_list[:10],
        sales_by_category=category_list,
        sales_by_customer=customer_list,
        payment_method_breakdown=pay_breakdown,
    )


def compute_expense_analysis(
    db: Session,
    *,
    start_date: date,
    end_date: date,
    gl_operating_expenses: Decimal | None = None,
) -> ExpenseAnalysisResponse:
    """Aggregate posted expenses by category, monthly trends, payment mode, and paid/outstanding split."""
    if gl_operating_expenses is None:
        gl_operating_expenses = compute_profit_and_loss(
            db, start_date=start_date, end_date=end_date
        ).operating_expenses

    expenses = list(
        db.scalars(
            select(Expense)
            .where(
                Expense.status == "POSTED",
                Expense.expense_date >= start_date,
                Expense.expense_date <= end_date,
            )
            .order_by(Expense.expense_date.asc(), Expense.created_at.asc())
        ).all()
    )
    excluded_cnt = int(
        db.scalar(
            select(func.count(Expense.id)).where(
                Expense.status.in_(("DRAFT", "REVERSED")),
                Expense.expense_date >= start_date,
                Expense.expense_date <= end_date,
            )
        )
        or 0
    )

    total_voucher_amt = _ZERO
    paid_amt = _ZERO
    outstanding_amt = _ZERO
    itc_gst = _ZERO
    non_itc_gst = _ZERO

    cat_map: dict[uuid.UUID, dict[str, object]] = {}
    month_map: dict[tuple[int, int], dict[str, object]] = {}

    for exp in expenses:
        tot = _q2(exp.total_amount)
        pd = _q2(exp.paid_amount)
        out = _q2(exp.outstanding_amount)
        total_voucher_amt = _q2(total_voucher_amt + tot)
        paid_amt = _q2(paid_amt + pd)
        outstanding_amt = _q2(outstanding_amt + out)
        itc_gst = _q2(itc_gst + _q2(exp.itc_eligible_gst_amount))
        non_itc_gst = _q2(non_itc_gst + _q2(exp.non_itc_gst_amount))

        cat = exp.category
        c_rec = cat_map.get(exp.category_id)
        if c_rec is None:
            c_rec = {
                "category_id": exp.category_id,
                "category_name": cat.name if cat else "General",
                "account_code": cat.account.code if cat and cat.account else "5200",
                "expense_count": 0,
                "taxable_amount": _ZERO,
                "gst_amount": _ZERO,
                "total_amount": _ZERO,
                "paid_amount": _ZERO,
                "outstanding_amount": _ZERO,
            }
            cat_map[exp.category_id] = c_rec
        c_rec["expense_count"] = int(c_rec["expense_count"]) + 1
        c_rec["taxable_amount"] = _q2(c_rec["taxable_amount"] + _q2(exp.taxable_amount))  # type: ignore[operator]
        c_rec["gst_amount"] = _q2(c_rec["gst_amount"] + _q2(exp.gst_amount))  # type: ignore[operator]
        c_rec["total_amount"] = _q2(c_rec["total_amount"] + tot)  # type: ignore[operator]
        c_rec["paid_amount"] = _q2(c_rec["paid_amount"] + pd)  # type: ignore[operator]
        c_rec["outstanding_amount"] = _q2(c_rec["outstanding_amount"] + out)  # type: ignore[operator]

        m_key = (exp.expense_date.year, exp.expense_date.month)
        m_start = date(exp.expense_date.year, exp.expense_date.month, 1)
        m_rec = month_map.get(m_key)
        if m_rec is None:
            m_rec = {
                "month_key": f"{m_key[0]:04d}-{m_key[1]:02d}",
                "label": m_start.strftime("%b %Y"),
                "expense_count": 0,
                "total_amount": _ZERO,
                "paid_amount": _ZERO,
                "outstanding_amount": _ZERO,
            }
            month_map[m_key] = m_rec
        m_rec["expense_count"] = int(m_rec["expense_count"]) + 1
        m_rec["total_amount"] = _q2(m_rec["total_amount"] + tot)  # type: ignore[operator]
        m_rec["paid_amount"] = _q2(m_rec["paid_amount"] + pd)  # type: ignore[operator]
        m_rec["outstanding_amount"] = _q2(m_rec["outstanding_amount"] + out)  # type: ignore[operator]

    category_list = [
        ExpenseCategoryMetric(
            category_id=row["category_id"],
            category_name=str(row["category_name"]),
            account_code=str(row["account_code"]),
            expense_count=int(row["expense_count"]),
            taxable_amount=_q2(row["taxable_amount"]),
            gst_amount=_q2(row["gst_amount"]),
            total_amount=_q2(row["total_amount"]),
            paid_amount=_q2(row["paid_amount"]),
            outstanding_amount=_q2(row["outstanding_amount"]),
            share_pct=_pct(_q2(row["total_amount"]), total_voucher_amt),
        )
        for row in cat_map.values()
    ]
    category_list.sort(key=lambda r: (r.total_amount, r.category_name), reverse=True)

    monthly_list = [
        MonthlyExpenseMetric(**month_map[k]) for k in sorted(month_map.keys())
    ]

    payments = list(
        db.scalars(
            select(ExpensePayment)
            .join(Expense, Expense.id == ExpensePayment.expense_id)
            .where(
                ExpensePayment.status == "POSTED",
                Expense.status == "POSTED",
                ExpensePayment.payment_date >= start_date,
                ExpensePayment.payment_date <= end_date,
            )
        ).all()
    )
    pay_mode_map: dict[str, tuple[int, Decimal]] = {}
    total_paid_txns = _ZERO
    for p in payments:
        cnt, amt = pay_mode_map.get(p.payment_mode, (0, _ZERO))
        p_amt = _q2(p.amount)
        pay_mode_map[p.payment_mode] = (cnt + 1, _q2(amt + p_amt))
        total_paid_txns = _q2(total_paid_txns + p_amt)

    pay_breakdown = [
        PaymentMethodBreakdown(
            payment_mode=mode,
            transaction_count=cnt,
            total_amount=amt,
            share_pct=_pct(amt, total_paid_txns),
        )
        for mode, (cnt, amt) in pay_mode_map.items()
    ]
    pay_breakdown.sort(key=lambda r: r.total_amount, reverse=True)

    return ExpenseAnalysisResponse(
        posted_expense_count=len(expenses),
        gl_operating_expenses=_q2(gl_operating_expenses),
        total_expenses=total_voucher_amt,
        paid_amount=paid_amt,
        outstanding_amount=outstanding_amt,
        itc_eligible_gst=itc_gst,
        non_itc_gst=non_itc_gst,
        excluded_draft_reversed_count=excluded_cnt,
        category_wise_expenses=category_list,
        top_expense_categories=category_list[:5],
        monthly_expense_trends=monthly_list,
        payment_method_breakdown=pay_breakdown,
    )


def compute_inventory_valuation(
    db: Session,
    *,
    expiry_days: int = 30,
) -> InventoryValuationResponse:
    """Compute product & category stock valuation strictly using Weighted Average Cost (WAC)."""
    rows = db.execute(
        select(Product, ProductCategory, InventoryBalance)
        .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .where(Product.is_active.is_(True), Product.item_type == "goods")
        .order_by(Product.name.asc())
    ).all()

    total_qty = _ZERO_QTY
    total_val = _ZERO
    total_quar = _ZERO_QTY
    total_dmg = _ZERO_QTY
    product_metrics: list[ProductValuationMetric] = []
    cat_agg: dict[str, dict[str, object]] = {}

    for prod, cat, bal in rows:
        qty = _q3(bal.quantity_on_hand if bal else _ZERO_QTY)
        quar = _q3(bal.quarantined_quantity if bal else _ZERO_QTY)
        dmg = _q3(bal.damaged_quantity if bal else _ZERO_QTY)
        wac = _q4(bal.weighted_avg_cost if bal else Decimal("0.0000"))
        val = _q2(bal.total_inventory_value if bal else _q2(qty * wac))
        is_low = qty <= _q3(prod.min_stock_level)
        cat_name = cat.name if cat else "Uncategorized"

        total_qty = _q3(total_qty + qty)
        total_val = _q2(total_val + val)
        total_quar = _q3(total_quar + quar)
        total_dmg = _q3(total_dmg + dmg)

        item_metric = ProductValuationMetric(
            product_id=prod.id,
            sku=prod.sku,
            name=prod.name,
            category_name=cat_name,
            base_uom=prod.base_uom,
            quantity_on_hand=qty,
            quarantined_quantity=quar,
            damaged_quantity=dmg,
            weighted_avg_cost=wac,
            stock_value=val,
            min_stock_level=_q3(prod.min_stock_level),
            is_low_stock=is_low,
        )
        product_metrics.append(item_metric)

        c_rec = cat_agg.get(cat_name)
        if c_rec is None:
            c_rec = {
                "category_name": cat_name,
                "product_count": 0,
                "total_qty": _ZERO_QTY,
                "total_value": _ZERO,
            }
            cat_agg[cat_name] = c_rec
        c_rec["product_count"] = int(c_rec["product_count"]) + 1
        c_rec["total_qty"] = _q3(c_rec["total_qty"] + qty)  # type: ignore[operator]
        c_rec["total_value"] = _q2(c_rec["total_value"] + val)  # type: ignore[operator]

    product_metrics.sort(key=lambda r: (r.stock_value, r.quantity_on_hand, r.name), reverse=True)
    low_stock_list = [p for p in product_metrics if p.is_low_stock]
    low_stock_list.sort(key=lambda r: (r.quantity_on_hand - r.min_stock_level, r.name))

    cat_metrics = [
        CategoryValuationMetric(
            category_name=str(r["category_name"]),
            product_count=int(r["product_count"]),
            total_qty=_q3(r["total_qty"]),
            total_value=_q2(r["total_value"]),
            share_pct=_pct(_q2(r["total_value"]), total_val),
        )
        for r in cat_agg.values()
    ]
    cat_metrics.sort(key=lambda r: (r.total_value, r.category_name), reverse=True)

    today = date.today()
    cutoff = today + timedelta(days=expiry_days)
    batch_rows = db.execute(
        select(ProductBatch, BatchInventoryBalance, Product)
        .join(BatchInventoryBalance, BatchInventoryBalance.batch_id == ProductBatch.id)
        .join(Product, Product.id == ProductBatch.product_id)
        .where(
            ProductBatch.is_active.is_(True),
            Product.is_active.is_(True),
            ProductBatch.expiry_date.is_not(None),
            ProductBatch.expiry_date <= cutoff,
            (BatchInventoryBalance.quantity_on_hand > 0)
            | (BatchInventoryBalance.quarantined_quantity > 0)
            | (BatchInventoryBalance.damaged_quantity > 0),
        )
        .order_by(ProductBatch.expiry_date.asc(), Product.name.asc())
    ).all()

    expiry_batches: list[BatchExpiryMetric] = []
    near_cnt = 0
    exp_cnt = 0
    for batch, bbal, prod in batch_rows:
        exp_date = batch.expiry_date
        if exp_date is None:
            continue
        days_rem = (exp_date - today).days
        status_lbl = "EXPIRED" if days_rem < 0 else "NEAR_EXPIRY"
        if status_lbl == "EXPIRED":
            exp_cnt += 1
        else:
            near_cnt += 1
        expiry_batches.append(
            BatchExpiryMetric(
                batch_id=batch.id,
                product_id=prod.id,
                sku=prod.sku,
                product_name=prod.name,
                batch_number=batch.batch_number,
                base_uom=prod.base_uom,
                expiry_date=exp_date,
                days_to_expiry=days_rem,
                expiry_status=status_lbl,
                quantity_on_hand=_q3(bbal.quantity_on_hand),
                quarantined_quantity=_q3(bbal.quarantined_quantity),
                damaged_quantity=_q3(bbal.damaged_quantity),
                weighted_avg_cost=_q4(bbal.weighted_avg_cost),
                stock_value=_q2(bbal.total_inventory_value),
            )
        )

    return InventoryValuationResponse(
        valuation_method="WEIGHTED_AVERAGE_COST",
        total_active_goods=len(product_metrics),
        total_stock_qty=total_qty,
        total_stock_value=total_val,
        total_quarantined_qty=total_quar,
        total_damaged_qty=total_dmg,
        low_stock_count=len(low_stock_list),
        near_expiry_batch_count=near_cnt,
        expired_batch_count=exp_cnt,
        product_valuation=product_metrics,
        category_valuation=cat_metrics,
        low_stock_products=low_stock_list,
        expiry_batches=expiry_batches,
    )


def _iter_month_windows(start_date: date, end_date: date) -> list[tuple[str, str, date, date]]:
    """Split [start_date, end_date] into clipped monthly windows."""
    cur_y, cur_m = start_date.year, start_date.month
    end_ym = (end_date.year, end_date.month)
    windows: list[tuple[str, str, date, date]] = []

    while (cur_y, cur_m) <= end_ym:
        last_dom = monthrange(cur_y, cur_m)[1]
        m_start = max(start_date, date(cur_y, cur_m, 1))
        m_end = min(end_date, date(cur_y, cur_m, last_dom))
        windows.append(
            (
                f"{cur_y:04d}-{cur_m:02d}",
                m_start.strftime("%b %Y"),
                m_start,
                m_end,
            )
        )
        if cur_m == 12:
            cur_y += 1
            cur_m = 1
        else:
            cur_m += 1
        if len(windows) >= 24:
            break
    return windows


def compute_trends_and_comparison(
    db: Session,
    *,
    meta: InsightsFilterMeta,
    start_date: date,
    end_date: date,
    is_fy_scope: bool,
    current_pnl: ProfitLossSummary | None = None,
) -> TrendsComparisonResponse:
    """Compute MoM Sales/Expense/Gross Profit series and Current vs Previous period comparison."""
    cur_pnl = current_pnl or compute_profit_and_loss(db, start_date=start_date, end_date=end_date)

    monthly_series: list[MonthlyTrendMetric] = []
    for m_key, label, m_start, m_end in _iter_month_windows(start_date, end_date):
        m_pnl = compute_profit_and_loss(db, start_date=m_start, end_date=m_end)
        monthly_series.append(
            MonthlyTrendMetric(
                month_key=m_key,
                label=label,
                gross_sales=m_pnl.gross_sales_revenue,
                sales_returns=m_pnl.sales_returns,
                net_revenue=m_pnl.net_revenue,
                cogs=m_pnl.cost_of_goods_sold,
                gross_profit=m_pnl.gross_profit,
                operating_expenses=m_pnl.operating_expenses,
                net_profit=m_pnl.net_profit,
            )
        )

    if is_fy_scope:
        prev_start = date(start_date.year - 1, start_date.month, start_date.day)
        prev_end = start_date - timedelta(days=1)
        prev_code, _, _ = _indian_fy_for_date(prev_start)
        prev_label = f"Previous FY ({prev_code})"
        cur_label = f"Current ({meta.fiscal_year_code})"
    else:
        span_days = (end_date - start_date).days + 1
        prev_end = start_date - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span_days - 1)
        prev_label = f"Previous {span_days}d ({prev_start.isoformat()} – {prev_end.isoformat()})"
        cur_label = f"Selected ({start_date.isoformat()} – {end_date.isoformat()})"

    prev_pnl = compute_profit_and_loss(db, start_date=prev_start, end_date=prev_end)

    comparison = PeriodComparisonMetric(
        current=PeriodSummarySnapshot(
            label=cur_label,
            from_date=start_date,
            to_date=end_date,
            gross_sales_revenue=cur_pnl.gross_sales_revenue,
            sales_returns=cur_pnl.sales_returns,
            net_revenue=cur_pnl.net_revenue,
            cost_of_goods_sold=cur_pnl.cost_of_goods_sold,
            gross_profit=cur_pnl.gross_profit,
            operating_expenses=cur_pnl.operating_expenses,
            net_profit=cur_pnl.net_profit,
        ),
        previous=PeriodSummarySnapshot(
            label=prev_label,
            from_date=prev_start,
            to_date=prev_end,
            gross_sales_revenue=prev_pnl.gross_sales_revenue,
            sales_returns=prev_pnl.sales_returns,
            net_revenue=prev_pnl.net_revenue,
            cost_of_goods_sold=prev_pnl.cost_of_goods_sold,
            gross_profit=prev_pnl.gross_profit,
            operating_expenses=prev_pnl.operating_expenses,
            net_profit=prev_pnl.net_profit,
        ),
        revenue_change_pct=_pct_change(cur_pnl.net_revenue, prev_pnl.net_revenue),
        expense_change_pct=_pct_change(cur_pnl.operating_expenses, prev_pnl.operating_expenses),
        gross_profit_change_pct=_pct_change(cur_pnl.gross_profit, prev_pnl.gross_profit),
        net_profit_change_pct=_pct_change(cur_pnl.net_profit, prev_pnl.net_profit),
    )
    return TrendsComparisonResponse(
        monthly_series=monthly_series,
        period_comparison=comparison,
    )


def get_business_insights_overview(
    db: Session,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
    expiry_days: int = 30,
) -> BusinessInsightsOverviewResponse:
    """Compute the full 5-tab Business Insights overview sharing P&L calculations cleanly."""
    meta, start_d, end_d, is_fy_scope = resolve_insights_date_window(
        db,
        from_date=from_date,
        to_date=to_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )
    pnl = compute_profit_and_loss(db, start_date=start_d, end_date=end_d)
    sales = compute_sales_analysis(db, start_date=start_d, end_date=end_d)
    expenses = compute_expense_analysis(
        db,
        start_date=start_d,
        end_date=end_d,
        gl_operating_expenses=pnl.operating_expenses,
    )
    inventory = compute_inventory_valuation(db, expiry_days=expiry_days)
    trends = compute_trends_and_comparison(
        db,
        meta=meta,
        start_date=start_d,
        end_date=end_d,
        is_fy_scope=is_fy_scope,
        current_pnl=pnl,
    )
    return BusinessInsightsOverviewResponse(
        filters=meta,
        profit_and_loss=pnl,
        sales_analysis=sales,
        expense_analysis=expenses,
        inventory_valuation=inventory,
        trends_comparison=trends,
    )
