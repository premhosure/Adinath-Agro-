"""Balance Sheet report service reusing Chart of Accounts, General Ledger, Insights FYs, and Subledgers."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.accounting import Account, BankAccount, JournalEntry, JournalEntryLine, PettyCashFund
from app.models.governance import FiscalYear
from app.models.inventory import InventoryBalance
from app.schemas.balance_sheet import (
    BalanceSheetAccountLine,
    BalanceSheetGroup,
    BalanceSheetReconciliationItem,
    BalanceSheetResponse,
    BalanceSheetSection,
)
from app.services.cash_bank import get_cash_book
from app.services.insights import _indian_fy_for_date, list_selectable_fiscal_years
from app.services.ledger import get_customer_ledger_overview, get_supplier_ledger_overview

_ZERO = Decimal("0.00")

_ASSET_GROUP_SPECS: tuple[tuple[str, str], ...] = (
    ("CASH", "Cash and Cash Equivalents"),
    ("BANK", "Bank Balances"),
    ("RECEIVABLE", "Accounts Receivable"),
    ("INVENTORY", "Inventory"),
    ("FIXED_ASSETS", "Fixed Assets"),
    ("OTHER_ASSETS", "Other Assets"),
)

_LIABILITY_GROUP_SPECS: tuple[tuple[str, str], ...] = (
    ("PAYABLE", "Accounts Payable"),
    ("ADVANCES_AND_OTHER_LIABILITIES", "Supplier Advances and Other Liabilities"),
    ("GST_LIABILITIES", "GST Liabilities"),
    ("OUTSTANDING_EXPENSES", "Outstanding Expenses"),
    ("OTHER_PAYABLES", "Other Payables"),
)

_EQUITY_GROUP_SPECS: tuple[tuple[str, str], ...] = (
    ("OWNER_CAPITAL", "Owner Capital"),
    ("RETAINED_EARNINGS", "Retained Earnings"),
    ("CURRENT_YEAR_PROFIT_LOSS", "Current Year Profit/Loss"),
    ("OWNER_DRAWINGS", "Owner Drawings"),
)


def _q2(val: Decimal | int | float | None) -> Decimal:
    if val is None:
        return _ZERO
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _classify_asset(acc: Account, bank_gl_ids: set[uuid.UUID], petty_gl_ids: set[uuid.UUID]) -> str:
    code = (acc.code or "").strip()
    name = (acc.name or "").strip().lower()
    if acc.id in petty_gl_ids or code.startswith("101") or code.startswith("103") or ("cash" in name and "bank" not in name):
        return "CASH"
    if acc.id in bank_gl_ids or code.startswith("102") or "bank" in name:
        return "BANK"
    if code.startswith("110") or "receivable" in name:
        return "RECEIVABLE"
    if code.startswith("120") or "inventory" in name or "stock" in name:
        return "INVENTORY"
    if code.isdigit() and 1500 <= int(code) <= 1799:
        return "FIXED_ASSETS"
    if any(tok in name for tok in ("fixed asset", "machinery", "equipment", "furniture", "vehicle", "building", "land", "computer", "depreciation")):
        return "FIXED_ASSETS"
    return "OTHER_ASSETS"


def _classify_liability(acc: Account) -> str:
    code = (acc.code or "").strip()
    name = (acc.name or "").strip().lower()
    if code.startswith("210") or ("accounts payable" in name):
        return "PAYABLE"
    if code in {"2150", "2200", "2210"} or any(tok in name for tok in ("advance", "grni", "goods received not invoiced", "return credit")):
        return "ADVANCES_AND_OTHER_LIABILITIES"
    if code.startswith("23") or any(tok in name for tok in ("gst", "cgst", "sgst", "igst", "cess", "tax payable")):
        return "GST_LIABILITIES"
    if code.startswith("212") or any(tok in name for tok in ("expense", "salary", "rent", "wages", "accrued")):
        return "OUTSTANDING_EXPENSES"
    return "OTHER_PAYABLES"


def _classify_equity(acc: Account) -> str:
    code = (acc.code or "").strip()
    name = (acc.name or "").strip().lower()
    if code.startswith("33") or acc.normal_balance == "DEBIT" or any(tok in name for tok in ("drawing", "withdraw")):
        return "OWNER_DRAWINGS"
    if code.startswith("32") or "retained" in name:
        return "RETAINED_EARNINGS"
    return "OWNER_CAPITAL"


def _resolve_balance_sheet_window(
    db: Session,
    *,
    as_of_date: date | None,
    fiscal_year_id: uuid.UUID | None,
    fy_code: str | None,
) -> tuple[date, uuid.UUID | None, str, date, date]:
    options = list_selectable_fiscal_years(db)
    today = date.today()
    selected_fy = None

    if fiscal_year_id is not None:
        selected_fy = next((o for o in options if o.id == str(fiscal_year_id)), None)
        if selected_fy is None:
            db_fy = db.scalar(select(FiscalYear).where(FiscalYear.id == fiscal_year_id))
            if db_fy is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected financial year not found.")
            eff_as_of = as_of_date or (min(today, db_fy.end_date) if db_fy.start_date <= today <= db_fy.end_date else db_fy.end_date)
            return eff_as_of, db_fy.id, db_fy.name, db_fy.start_date, db_fy.end_date
    elif fy_code and fy_code.strip():
        target = fy_code.strip().lower()
        selected_fy = next((o for o in options if o.code.lower() == target), None)
        if selected_fy is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Financial year '{fy_code}' not found.")

    if selected_fy is not None:
        if as_of_date is not None:
            eff_as_of = as_of_date
        elif selected_fy.start_date <= today <= selected_fy.end_date:
            eff_as_of = today
        else:
            eff_as_of = selected_fy.end_date
        fy_uuid = uuid.UUID(selected_fy.id) if selected_fy.id else None
        return eff_as_of, fy_uuid, selected_fy.label, selected_fy.start_date, selected_fy.end_date

    eff_as_of = as_of_date or today
    matching = next((o for o in options if o.start_date <= eff_as_of <= o.end_date), None)
    if matching is not None:
        fy_uuid = uuid.UUID(matching.id) if matching.id else None
        return eff_as_of, fy_uuid, matching.label, matching.start_date, matching.end_date

    code, fy_s, fy_e = _indian_fy_for_date(eff_as_of)
    return eff_as_of, None, f"FY {code} (Apr {fy_s.year} - Mar {fy_e.year})", fy_s, fy_e


def build_balance_sheet_report(
    db: Session,
    *,
    as_of_date: date | None = None,
    fiscal_year_id: uuid.UUID | None = None,
    fy_code: str | None = None,
) -> BalanceSheetResponse:
    """Compute Balance Sheet strictly from posted GL + COA up to as_of_date with subledger checks."""
    selectable_fys = list_selectable_fiscal_years(db)
    eff_as_of, resolved_fy_id, fy_label, fy_start, fy_end = _resolve_balance_sheet_window(
        db,
        as_of_date=as_of_date,
        fiscal_year_id=fiscal_year_id,
        fy_code=fy_code,
    )

    accounts = list(db.scalars(select(Account).order_by(Account.code.asc())).all())
    bank_gl_ids = {
        row[0]
        for row in db.execute(select(BankAccount.gl_account_id).where(BankAccount.is_active.is_(True))).all()
    }
    petty_gl_ids = {
        row[0]
        for row in db.execute(select(PettyCashFund.gl_account_id).where(PettyCashFund.is_active.is_(True))).all()
    }

    # 1. Cumulative GL debit/credit per account up to eff_as_of (POSTED + REVERSED reversal pairs; DRAFT excluded).
    gl_cum_rows = db.execute(
        select(
            JournalEntryLine.account_id,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date <= eff_as_of,
        )
        .group_by(JournalEntryLine.account_id)
    ).all()
    cum_totals = {acc_id: (_q2(dr), _q2(cr)) for acc_id, dr, cr in gl_cum_rows}

    # 2. Split temporary REVENUE/EXPENSE into Current FY [fy_start, eff_as_of] vs Prior Unclosed (< fy_start).
    temp_period_rows = db.execute(
        select(
            Account.id,
            Account.account_type,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            Account.account_type.in_(("REVENUE", "EXPENSE")),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date >= fy_start,
            JournalEntry.entry_date <= eff_as_of,
        )
        .group_by(Account.id, Account.account_type)
    ).all()

    temp_prior_rows = db.execute(
        select(
            Account.id,
            Account.account_type,
            func.coalesce(func.sum(JournalEntryLine.debit_amount), _ZERO),
            func.coalesce(func.sum(JournalEntryLine.credit_amount), _ZERO),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .where(
            Account.account_type.in_(("REVENUE", "EXPENSE")),
            JournalEntry.status.in_(("POSTED", "REVERSED")),
            JournalEntry.entry_date < fy_start,
        )
        .group_by(Account.id, Account.account_type)
    ).all()

    cur_rev_dr, cur_rev_cr = _ZERO, _ZERO
    cur_exp_dr, cur_exp_cr = _ZERO, _ZERO
    for _acc_id, acc_type, dr_raw, cr_raw in temp_period_rows:
        dr, cr = _q2(dr_raw), _q2(cr_raw)
        if acc_type == "REVENUE":
            cur_rev_dr = _q2(cur_rev_dr + dr)
            cur_rev_cr = _q2(cur_rev_cr + cr)
        else:
            cur_exp_dr = _q2(cur_exp_dr + dr)
            cur_exp_cr = _q2(cur_exp_cr + cr)
    current_year_profit_loss = _q2((cur_rev_cr - cur_rev_dr) - (cur_exp_dr - cur_exp_cr))

    prior_rev_net = _ZERO
    prior_exp_net = _ZERO
    for _acc_id, acc_type, dr_raw, cr_raw in temp_prior_rows:
        dr, cr = _q2(dr_raw), _q2(cr_raw)
        if acc_type == "REVENUE":
            prior_rev_net = _q2(prior_rev_net + (cr - dr))
        else:
            prior_exp_net = _q2(prior_exp_net + (dr - cr))
    prior_unclosed_earnings = _q2(prior_rev_net - prior_exp_net)

    # Check if YEAR_END_CLOSE already posted inside [fy_start, eff_as_of] so UI notes why current_year_profit_loss == 0
    year_close_je = db.scalar(
        select(JournalEntry).where(
            JournalEntry.status == "POSTED",
            JournalEntry.source_type == "YEAR_END_CLOSE",
            JournalEntry.entry_date >= fy_start,
            JournalEntry.entry_date <= eff_as_of,
        ).limit(1)
    )

    asset_buckets: dict[str, list[BalanceSheetAccountLine]] = {k: [] for k, _ in _ASSET_GROUP_SPECS}
    liab_buckets: dict[str, list[BalanceSheetAccountLine]] = {k: [] for k, _ in _LIABILITY_GROUP_SPECS}
    eq_buckets: dict[str, list[BalanceSheetAccountLine]] = {k: [] for k, _ in _EQUITY_GROUP_SPECS}

    for acc in accounts:
        dr, cr = cum_totals.get(acc.id, (_ZERO, _ZERO))
        if acc.account_type == "ASSET":
            bal = _q2(dr - cr)
            gkey = _classify_asset(acc, bank_gl_ids, petty_gl_ids)
            asset_buckets[gkey].append(
                BalanceSheetAccountLine(
                    account_id=acc.id,
                    account_code=acc.code,
                    account_name=acc.name,
                    account_type=acc.account_type,
                    normal_balance=acc.normal_balance,
                    debit_total=dr,
                    credit_total=cr,
                    balance=bal,
                )
            )
        elif acc.account_type == "LIABILITY":
            bal = _q2(cr - dr)
            gkey = _classify_liability(acc)
            liab_buckets[gkey].append(
                BalanceSheetAccountLine(
                    account_id=acc.id,
                    account_code=acc.code,
                    account_name=acc.name,
                    account_type=acc.account_type,
                    normal_balance=acc.normal_balance,
                    debit_total=dr,
                    credit_total=cr,
                    balance=bal,
                )
            )
        elif acc.account_type == "EQUITY":
            bal = _q2(cr - dr)
            gkey = _classify_equity(acc)
            note = None
            if gkey == "RETAINED_EARNINGS" and year_close_je is not None:
                note = f"Includes Year-End Close transfer ({year_close_je.entry_number})"
            eq_buckets[gkey].append(
                BalanceSheetAccountLine(
                    account_id=acc.id,
                    account_code=acc.code,
                    account_name=acc.name,
                    account_type=acc.account_type,
                    normal_balance=acc.normal_balance,
                    debit_total=dr,
                    credit_total=cr,
                    balance=bal,
                    note=note,
                )
            )

    if prior_unclosed_earnings != _ZERO:
        eq_buckets["RETAINED_EARNINGS"].append(
            BalanceSheetAccountLine(
                account_id=None,
                account_code="PRIOR-PL",
                account_name="Prior-Year Unclosed Earnings (Pre-FY Start)",
                account_type="EQUITY",
                normal_balance="CREDIT",
                debit_total=_ZERO if prior_unclosed_earnings >= _ZERO else abs(prior_unclosed_earnings),
                credit_total=prior_unclosed_earnings if prior_unclosed_earnings >= _ZERO else _ZERO,
                balance=prior_unclosed_earnings,
                note=f"Net unclosed Revenue - Expense dated strictly before {fy_start.isoformat()}",
            )
        )

    eq_buckets["CURRENT_YEAR_PROFIT_LOSS"].append(
        BalanceSheetAccountLine(
            account_id=None,
            account_code="CUR-PL",
            account_name="Current Year Profit / (Loss)",
            account_type="EQUITY",
            normal_balance="CREDIT",
            debit_total=_q2(cur_rev_dr + cur_exp_dr),
            credit_total=_q2(cur_rev_cr + cur_exp_cr),
            balance=current_year_profit_loss,
            note=(
                f"Closed into Retained Earnings via {year_close_je.entry_number}"
                if year_close_je is not None and current_year_profit_loss == _ZERO
                else f"Posted Revenue - Expenses for {fy_start.isoformat()} to {eff_as_of.isoformat()}"
            ),
        )
    )

    def _build_section(section_key: str, title: str, specs: tuple[tuple[str, str], ...], buckets: dict[str, list[BalanceSheetAccountLine]]) -> BalanceSheetSection:
        groups: list[BalanceSheetGroup] = []
        sec_total = _ZERO
        for gkey, glabel in specs:
            lines = buckets[gkey]
            g_tot = _q2(sum((l.balance for l in lines), _ZERO))
            sec_total = _q2(sec_total + g_tot)
            groups.append(
                BalanceSheetGroup(
                    key=gkey,
                    label=glabel,
                    total=g_tot,
                    accounts=lines,
                )
            )
        return BalanceSheetSection(
            section_key=section_key,
            title=title,
            total=sec_total,
            groups=groups,
        )

    assets_sec = _build_section("ASSETS", "Assets", _ASSET_GROUP_SPECS, asset_buckets)
    liab_sec = _build_section("LIABILITIES", "Liabilities", _LIABILITY_GROUP_SPECS, liab_buckets)
    equity_sec = _build_section("EQUITY", "Owner's Equity", _EQUITY_GROUP_SPECS, eq_buckets)

    total_assets = assets_sec.total
    total_liabilities = liab_sec.total
    total_equity = equity_sec.total
    total_l_plus_e = _q2(total_liabilities + total_equity)
    balance_diff = _q2(total_assets - total_l_plus_e)

    # 3. Trial Balance Total Verification
    tb_debit = _q2(sum((dr for dr, _cr in cum_totals.values()), _ZERO))
    tb_credit = _q2(sum((cr for _dr, cr in cum_totals.values()), _ZERO))
    tb_diff = _q2(tb_debit - tb_credit)
    tb_balanced = tb_diff == _ZERO
    is_balanced = balance_diff == _ZERO and tb_balanced

    excluded_drafts = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.status == "DRAFT",
                JournalEntry.entry_date <= eff_as_of,
            )
        )
        or 0
    )

    # 4. Ledger Reconciliations (AR, AP, Inventory, Cash/Bank) + Discrepancy Warnings
    reconciliations: list[BalanceSheetReconciliationItem] = []
    discrepancies: list[str] = []

    if not tb_balanced:
        discrepancies.append(
            f"Trial Balance mismatch as of {eff_as_of.isoformat()}: Total Debit (Rs. {tb_debit}) != Total Credit (Rs. {tb_credit}), difference Rs. {tb_diff}."
        )
    if balance_diff != _ZERO:
        discrepancies.append(
            f"Balance Sheet equation variance detected: Total Assets (Rs. {total_assets}) != Liabilities + Equity (Rs. {total_l_plus_e}), difference Rs. {balance_diff}."
        )

    cust_ov = get_customer_ledger_overview(db, as_of_date=eff_as_of, page=1, page_size=1)
    ar_ctrl = next((c for c in cust_ov.reconciliation if c.account_code == "1100"), None)
    if ar_ctrl is not None:
        st = "MATCHED" if ar_ctrl.is_reconciled else "DISCREPANCY"
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="ACCOUNTS_RECEIVABLE",
                label="Accounts Receivable (GL 1100 vs Customer Ledger)",
                gl_balance=ar_ctrl.gl_net_balance,
                subledger_balance=ar_ctrl.subledger_balance,
                variance=ar_ctrl.variance,
                status=st,
                note=ar_ctrl.note,
            )
        )
        if not ar_ctrl.is_reconciled:
            discrepancies.append(
                f"Accounts Receivable (1100) variance: GL Rs. {ar_ctrl.gl_net_balance} vs Customer Ledger Rs. {ar_ctrl.subledger_balance} (diff Rs. {ar_ctrl.variance})."
            )

    sup_ov = get_supplier_ledger_overview(db, as_of_date=eff_as_of, page=1, page_size=1)
    ap_ctrl = next((s for s in sup_ov.reconciliation if s.account_code == "2100"), None)
    if ap_ctrl is not None:
        st = "MATCHED" if ap_ctrl.is_reconciled else "DISCREPANCY"
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="ACCOUNTS_PAYABLE",
                label="Accounts Payable (GL 2100 vs Supplier Ledger)",
                gl_balance=ap_ctrl.gl_net_balance,
                subledger_balance=ap_ctrl.subledger_balance,
                variance=ap_ctrl.variance,
                status=st,
                note=ap_ctrl.note,
            )
        )
        if not ap_ctrl.is_reconciled:
            discrepancies.append(
                f"Accounts Payable (2100) variance: GL Rs. {ap_ctrl.gl_net_balance} vs Supplier Ledger Rs. {ap_ctrl.subledger_balance} (diff Rs. {ap_ctrl.variance})."
            )

    # Inventory 1200 GL vs InventoryBalance
    inv_gl_acc = next((a for a in accounts if a.code == "1200"), None)
    inv_gl_val = _q2(cum_totals[inv_gl_acc.id][0] - cum_totals[inv_gl_acc.id][1]) if inv_gl_acc and inv_gl_acc.id in cum_totals else _ZERO
    today = date.today()
    if eff_as_of >= today:
        inv_sub_val = _q2(db.scalar(select(func.coalesce(func.sum(InventoryBalance.total_inventory_value), _ZERO))))
        inv_var = _q2(inv_gl_val - inv_sub_val)
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="INVENTORY",
                label="Inventory (GL 1200 vs WAC Stock Valuation)",
                gl_balance=inv_gl_val,
                subledger_balance=inv_sub_val,
                variance=inv_var,
                status="MATCHED" if inv_var == _ZERO else "DISCREPANCY",
                note="Live weighted average inventory asset vs GL 1200",
            )
        )
        if inv_var != _ZERO:
            discrepancies.append(
                f"Inventory (1200) variance: GL Rs. {inv_gl_val} vs Stock WAC Valuation Rs. {inv_sub_val} (diff Rs. {inv_var})."
            )
    else:
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="INVENTORY",
                label="Inventory (GL 1200 Historical Balance)",
                gl_balance=inv_gl_val,
                subledger_balance=None,
                variance=_ZERO,
                status="HISTORICAL_INFO",
                note="Historical as-of date uses GL 1200 point-in-time inventory ledger balance",
            )
        )

    # Cash Book (GL 1010) point-in-time check + Bank Control (GL bank accounts) vs Bank Accounts subledger
    cash_gl_acc = next((a for a in accounts if a.code == "1010"), None)
    cash_gl_val = _q2(cum_totals[cash_gl_acc.id][0] - cum_totals[cash_gl_acc.id][1]) if cash_gl_acc and cash_gl_acc.id in cum_totals else _ZERO
    cash_book = get_cash_book(db, from_date=eff_as_of, to_date=eff_as_of)
    cash_var = _q2(cash_gl_val - cash_book.closing_cash_balance)
    reconciliations.append(
        BalanceSheetReconciliationItem(
            key="CASH_IN_HAND",
            label="Cash in Hand (GL 1010 vs Cash Book Closing)",
            gl_balance=cash_gl_val,
            subledger_balance=cash_book.closing_cash_balance,
            variance=cash_var,
            status="MATCHED" if cash_var == _ZERO else "DISCREPANCY",
            note="Point-in-time Cash Book balance vs GL 1010",
        )
    )
    if cash_var != _ZERO:
        discrepancies.append(
            f"Cash in Hand (1010) variance: GL Rs. {cash_gl_val} vs Cash Book Rs. {cash_book.closing_cash_balance} (diff Rs. {cash_var})."
        )

    bank_ctrl_acc = next((a for a in accounts if a.code == "1020"), None)
    linked_bank_gl_ids = set(bank_gl_ids)
    if bank_ctrl_acc is not None:
        linked_bank_gl_ids.add(bank_ctrl_acc.id)
    bank_gl_val = _q2(
        sum(
            (cum_totals.get(gid, (_ZERO, _ZERO))[0] - cum_totals.get(gid, (_ZERO, _ZERO))[1] for gid in linked_bank_gl_ids),
            _ZERO,
        )
    )
    if eff_as_of >= today:
        bank_sub_val = _q2(
            db.scalar(
                select(func.coalesce(func.sum(BankAccount.current_balance), _ZERO)).where(
                    BankAccount.is_active.is_(True)
                )
            )
        )
        bank_var = _q2(bank_gl_val - bank_sub_val)
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="BANK_BALANCES",
                label="Bank Balances (Bank GL vs Active Bank Book)",
                gl_balance=bank_gl_val,
                subledger_balance=bank_sub_val,
                variance=bank_var,
                status="MATCHED" if bank_var == _ZERO else "DISCREPANCY",
                note="Bank GL accounts (incl. 1020) vs active BankAccount book balances",
            )
        )
        if bank_var != _ZERO:
            discrepancies.append(
                f"Bank balance variance: Bank GL Rs. {bank_gl_val} vs Bank Accounts subledger Rs. {bank_sub_val} (diff Rs. {bank_var})."
            )
    else:
        reconciliations.append(
            BalanceSheetReconciliationItem(
                key="BANK_BALANCES",
                label="Bank Balances (Bank GL Historical Balance)",
                gl_balance=bank_gl_val,
                subledger_balance=None,
                variance=_ZERO,
                status="HISTORICAL_INFO",
                note="Historical as-of date uses GL point-in-time bank control balance",
            )
        )

    if total_assets == _ZERO and total_l_plus_e == _ZERO and tb_debit == _ZERO:
        discrepancies.append("No posted general ledger transactions exist on or before the selected as-of date.")

    return BalanceSheetResponse(
        as_of_date=eff_as_of,
        fiscal_year_id=resolved_fy_id,
        fiscal_year_label=fy_label,
        fiscal_year_start=fy_start,
        fiscal_year_end=fy_end,
        selectable_fiscal_years=selectable_fys,
        assets=assets_sec,
        liabilities=liab_sec,
        equity=equity_sec,
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        total_equity=total_equity,
        total_liabilities_and_equity=total_l_plus_e,
        balance_difference=balance_diff,
        is_balanced=is_balanced,
        trial_balance_debit=tb_debit,
        trial_balance_credit=tb_credit,
        trial_balance_difference=tb_diff,
        trial_balance_balanced=tb_balanced,
        current_year_profit_loss=current_year_profit_loss,
        excluded_draft_journal_count=excluded_drafts,
        discrepancies=discrepancies,
        reconciliations=reconciliations,
    )
