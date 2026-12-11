"""Double-entry accounting, journal reversal, bank, and petty cash services."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.accounting import (
    Account,
    BankAccount,
    BankTransaction,
    JournalEntry,
    JournalEntryLine,
    PettyCashFund,
    PettyCashTransaction,
)
from app.models.auth import User
from app.models.governance import AuditLog
from app.repositories.accounting import AccountingRepository
from app.services.governance import validate_open_posting_date
from app.schemas.accounting import (
    AccountCreate,
    AccountResponse,
    AccountUpdate,
    BankAccountCreate,
    BankAccountResponse,
    BankTransactionCreate,
    BankTransactionResponse,
    JournalEntryCreate,
    JournalEntryResponse,
    JournalLineInput,
    JournalLineResponse,
    JournalListResponse,
    JournalReverseRequest,
    PettyCashFundCreate,
    PettyCashFundResponse,
    PettyCashTransactionCreate,
    PettyCashTransactionResponse,
)

_ZERO = Decimal("0.00")


def _q2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def serialize_journal(entry: JournalEntry) -> JournalEntryResponse:
    """Serialize a journal header and its debit/credit legs."""
    return JournalEntryResponse(
        id=entry.id,
        entry_number=entry.entry_number,
        entry_date=entry.entry_date,
        status=entry.status,
        source_type=entry.source_type,
        source_id=entry.source_id,
        reference_number=entry.reference_number,
        description=entry.description,
        total_debit=entry.total_debit,
        total_credit=entry.total_credit,
        reversal_of_entry_id=entry.reversal_of_entry_id,
        reversed_by_entry_id=entry.reversed_by_entry_id,
        posted_at=entry.posted_at,
        created_at=entry.created_at,
        lines=[
            JournalLineResponse(
                id=line.id,
                line_number=line.line_number,
                account_id=line.account_id,
                account_code=line.account.code if line.account else "",
                account_name=line.account.name if line.account else "",
                description=line.description,
                debit_amount=line.debit_amount,
                credit_amount=line.credit_amount,
            )
            for line in entry.lines
        ],
    )


def create_journal_internal(
    db: Session,
    *,
    entry_date: date,
    description: str,
    source_type: str,
    source_id: uuid.UUID | None,
    reference_number: str | None,
    lines: list[JournalLineInput],
    user_id: uuid.UUID,
    post_immediately: bool = True,
    reversal_of_entry_id: uuid.UUID | None = None,
    enforce_open_period: bool = True,
) -> JournalEntry:
    """Create and validate a balanced double-entry journal inside an active transaction."""
    if len(lines) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A double-entry journal requires at least two lines.",
        )

    total_debit = _q2(sum((line.debit_amount for line in lines), _ZERO))
    total_credit = _q2(sum((line.credit_amount for line in lines), _ZERO))
    if total_debit <= _ZERO or total_debit != total_credit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unbalanced journal entry rejected (debit={total_debit}, credit={total_credit}).",
        )

    account_ids = list({line.account_id for line in lines})
    found_accounts = {
        acc.id: acc
        for acc in db.scalars(select(Account).where(Account.id.in_(account_ids))).all()
    }
    for acc_id in account_ids:
        acc = found_accounts.get(acc_id)
        if acc is None or not acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Journal references a missing or inactive ledger account.",
            )

    if post_immediately and enforce_open_period:
        validate_open_posting_date(db, entry_date)
    now = datetime.now(timezone.utc)
    entry_number = AccountingRepository.next_journal_number(db)
    entry = JournalEntry(
        entry_number=entry_number,
        entry_date=entry_date,
        status="POSTED" if post_immediately else "DRAFT",
        source_type=source_type,
        source_id=source_id,
        reference_number=reference_number.strip() if reference_number else None,
        description=description.strip(),
        total_debit=total_debit,
        total_credit=total_credit,
        reversal_of_entry_id=reversal_of_entry_id,
        posted_at=now if post_immediately else None,
        posted_by_user_id=user_id if post_immediately else None,
        created_by_user_id=user_id,
    )
    db.add(entry)
    db.flush()

    for idx, line in enumerate(lines, start=1):
        db.add(
            JournalEntryLine(
                journal_entry_id=entry.id,
                line_number=idx,
                account_id=line.account_id,
                description=line.description.strip() if line.description else None,
                debit_amount=_q2(line.debit_amount),
                credit_amount=_q2(line.credit_amount),
            )
        )
    db.flush()
    db.refresh(entry)
    return entry


def post_grn_journal(
    db: Session,
    *,
    grn_id: uuid.UUID,
    grn_number: str,
    receipt_date: date,
    total_value: Decimal,
    supplier_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Post Inventory (Debit) vs Goods Received Not Invoiced GRNI (Credit) for a GRN."""
    amount = _q2(total_value)
    if amount <= _ZERO:
        return None

    inv_acc = AccountingRepository.get_account_by_code(db, "1200")
    grni_acc = AccountingRepository.get_account_by_code(db, "2150")
    if inv_acc is None or grni_acc is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Required system accounts 1200 (Inventory) and 2150 (GRNI) are missing.",
        )

    return create_journal_internal(
        db,
        entry_date=receipt_date,
        description=f"Goods Receipt {grn_number} from {supplier_name}",
        source_type="GRN",
        source_id=grn_id,
        reference_number=grn_number,
        lines=[
            JournalLineInput(
                account_id=inv_acc.id,
                description=f"Inventory received via {grn_number}",
                debit_amount=amount,
            ),
            JournalLineInput(
                account_id=grni_acc.id,
                description=f"GRNI accrual for {grn_number} ({supplier_name})",
                credit_amount=amount,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_delivery_cogs_journal(
    db: Session,
    *,
    delivery_id: uuid.UUID,
    delivery_number: str,
    delivery_date: date,
    total_cogs_value: Decimal,
    customer_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Post Cost of Goods Sold (Debit) vs Inventory (Credit) on physical sales delivery."""
    amount = _q2(total_cogs_value)
    if amount <= _ZERO:
        return None

    cogs_acc = AccountingRepository.get_account_by_code(db, "5100")
    inv_acc = AccountingRepository.get_account_by_code(db, "1200")
    if cogs_acc is None or inv_acc is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Required system accounts 5100 (COGS) and 1200 (Inventory) are missing.",
        )

    return create_journal_internal(
        db,
        entry_date=delivery_date,
        description=f"COGS recognition for Sales Delivery {delivery_number} ({customer_name})",
        source_type="SALES_DELIVERY",
        source_id=delivery_id,
        reference_number=delivery_number,
        lines=[
            JournalLineInput(
                account_id=cogs_acc.id,
                description=f"COGS for {delivery_number}",
                debit_amount=amount,
            ),
            JournalLineInput(
                account_id=inv_acc.id,
                description=f"Inventory issued via {delivery_number}",
                credit_amount=amount,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_opening_stock_journal(
    db: Session,
    *,
    movement_id: uuid.UUID,
    product_sku: str,
    product_name: str,
    effective_date: date,
    total_value: Decimal,
    reference_number: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Post Inventory (Debit) vs Owner Capital / Opening Balance Equity (Credit) for initial stock."""
    amount = _q2(total_value)
    if amount <= _ZERO:
        return None

    accounts = _require_accounts_by_code(db, ["1200", "3100"])
    return create_journal_internal(
        db,
        entry_date=effective_date,
        description=f"Opening Stock {reference_number} for {product_sku} ({product_name})",
        source_type="OPENING_STOCK",
        source_id=movement_id,
        reference_number=reference_number,
        lines=[
            JournalLineInput(
                account_id=accounts["1200"].id,
                description=f"Opening stock asset {product_sku}",
                debit_amount=amount,
            ),
            JournalLineInput(
                account_id=accounts["3100"].id,
                description=f"Opening stock equity offset {product_sku}",
                credit_amount=amount,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_stock_adjustment_journal(
    db: Session,
    *,
    adjustment_id: uuid.UUID,
    adjustment_number: str,
    adjustment_type: str,
    effective_date: date,
    total_value: Decimal,
    product_sku: str,
    reason: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Post balanced Inventory vs Inventory Write-Off & Spoilage (5190) journal on adjustment approval."""
    amount = _q2(total_value)
    if amount <= _ZERO:
        return None

    accounts = _require_accounts_by_code(db, ["1200", "5190"])
    if adjustment_type == "ADJUSTMENT_IN":
        debit_acc = accounts["1200"]
        credit_acc = accounts["5190"]
        d_desc = f"Stock increase {adjustment_number} ({product_sku})"
        c_desc = f"Adjustment gain/recovery {adjustment_number}: {reason[:80]}"
    else:
        debit_acc = accounts["5190"]
        credit_acc = accounts["1200"]
        d_desc = f"Stock write-off/reduction {adjustment_number}: {reason[:80]}"
        c_desc = f"Inventory reduced via {adjustment_number} ({product_sku})"

    return create_journal_internal(
        db,
        entry_date=effective_date,
        description=f"Stock Adjustment {adjustment_number} ({product_sku})",
        source_type="STOCK_ADJUSTMENT",
        source_id=adjustment_id,
        reference_number=adjustment_number,
        lines=[
            JournalLineInput(account_id=debit_acc.id, description=d_desc, debit_amount=amount),
            JournalLineInput(account_id=credit_acc.id, description=c_desc, credit_amount=amount),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_customer_receipt_journal(
    db: Session,
    *,
    receipt_id: uuid.UUID,
    receipt_number: str,
    receipt_date: date,
    payment_mode: str,
    total_amount: Decimal,
    allocated_amount: Decimal,
    unallocated_amount: Decimal,
    customer_name: str,
    user_id: uuid.UUID,
    bank_gl_account_id: uuid.UUID | None = None,
) -> JournalEntry | None:
    """Debit Cash/Bank; Credit Accounts Receivable (allocated) and Customer Advances (unallocated)."""
    total = _q2(total_amount)
    alloc = _q2(allocated_amount)
    unalloc = _q2(unallocated_amount)
    if total <= _ZERO:
        return None

    cash_acc = AccountingRepository.get_account_by_code(db, "1010")
    bank_acc = AccountingRepository.get_account_by_code(db, "1020")
    ar_acc = AccountingRepository.get_account_by_code(db, "1100")
    adv_acc = AccountingRepository.get_account_by_code(db, "2200")
    if cash_acc is None or bank_acc is None or ar_acc is None or adv_acc is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Required system accounts (1010/1020, 1100 AR, 2200 Customer Advances) are missing.",
        )
    debit_acc_id = cash_acc.id if payment_mode == "CASH" else (bank_gl_account_id or bank_acc.id)

    lines: list[JournalLineInput] = [
        JournalLineInput(
            account_id=debit_acc_id,
            description=f"{payment_mode} receipt {receipt_number} from {customer_name}",
            debit_amount=total,
        )
    ]
    if alloc > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=ar_acc.id,
                description=f"Receivable settled via {receipt_number}",
                credit_amount=alloc,
            )
        )
    if unalloc > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=adv_acc.id,
                description=f"Unallocated advance on {receipt_number}",
                credit_amount=unalloc,
            )
        )

    return create_journal_internal(
        db,
        entry_date=receipt_date,
        description=f"Customer Receipt {receipt_number} ({customer_name})",
        source_type="CUSTOMER_RECEIPT",
        source_id=receipt_id,
        reference_number=receipt_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_advance_allocation_journal(
    db: Session,
    *,
    allocation_id: uuid.UUID,
    receipt_number: str,
    invoice_number: str,
    entry_date: date,
    allocated_amount: Decimal,
    customer_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Customer Advances; Credit Accounts Receivable when applying a customer advance."""
    amount = _q2(allocated_amount)
    if amount <= _ZERO:
        return None

    adv_acc = AccountingRepository.get_account_by_code(db, "2200")
    ar_acc = AccountingRepository.get_account_by_code(db, "1100")
    if adv_acc is None or ar_acc is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Required system accounts 2200 (Customer Advances) and 1100 (AR) are missing.",
        )

    return create_journal_internal(
        db,
        entry_date=entry_date,
        description=f"Applied advance {receipt_number} to {invoice_number} ({customer_name})",
        source_type="ADVANCE_ALLOCATION",
        source_id=allocation_id,
        reference_number=f"{receipt_number}->{invoice_number}",
        lines=[
            JournalLineInput(
                account_id=adv_acc.id,
                description=f"Advance applied from {receipt_number}",
                debit_amount=amount,
            ),
            JournalLineInput(
                account_id=ar_acc.id,
                description=f"Invoice {invoice_number} settled by advance",
                credit_amount=amount,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_sales_invoice_journal(
    db: Session,
    *,
    invoice_id: uuid.UUID,
    invoice_number: str,
    invoice_date: date,
    customer_name: str,
    taxable_after_discount: Decimal,
    round_off_amount: Decimal,
    cgst_total: Decimal,
    sgst_total: Decimal,
    igst_total: Decimal,
    grand_total: Decimal,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Accounts Receivable (1100); Credit Sales Revenue (4100) and Output GST (2310/2320/2330)."""
    total = _q2(grand_total)
    if total <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["1100", "4100", "2310", "2320", "2330"])
    lines: list[JournalLineInput] = [
        JournalLineInput(
            account_id=accs["1100"].id,
            description=f"Receivable on {invoice_number} ({customer_name})",
            debit_amount=total,
        )
    ]
    rev_net = _q2(taxable_after_discount + round_off_amount)
    if rev_net > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["4100"].id,
                description=f"Sales revenue on {invoice_number}",
                credit_amount=rev_net,
            )
        )
    elif rev_net < _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["4100"].id,
                description=f"Sales rounding adjustment on {invoice_number}",
                debit_amount=abs(rev_net),
            )
        )
    if _q2(cgst_total) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2310"].id,
                description=f"Output CGST on {invoice_number}",
                credit_amount=_q2(cgst_total),
            )
        )
    if _q2(sgst_total) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2320"].id,
                description=f"Output SGST on {invoice_number}",
                credit_amount=_q2(sgst_total),
            )
        )
    if _q2(igst_total) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2330"].id,
                description=f"Output IGST on {invoice_number}",
                credit_amount=_q2(igst_total),
            )
        )

    return create_journal_internal(
        db,
        entry_date=invoice_date,
        description=f"Sales Invoice {invoice_number} ({customer_name})",
        source_type="SALES_INVOICE",
        source_id=invoice_id,
        reference_number=invoice_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_supplier_bill_journal(
    db: Session,
    *,
    bill_id: uuid.UUID,
    bill_number: str,
    bill_date: date,
    supplier_name: str,
    grni_cleared_amount: Decimal,
    subtotal_taxable: Decimal,
    round_off_amount: Decimal,
    cgst_total: Decimal,
    sgst_total: Decimal,
    igst_total: Decimal,
    is_itc_eligible: bool,
    grand_total: Decimal,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit GRNI (2150), Input GST (1310/1320/1330), & variance (5100); Credit Accounts Payable (2100)."""
    total = _q2(grand_total)
    if total <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2150", "1310", "1320", "1330", "5100", "2100"])
    lines: list[JournalLineInput] = []
    grni = _q2(grni_cleared_amount)
    if grni > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2150"].id,
                description=f"Clear GRNI accrual on {bill_number} ({supplier_name})",
                debit_amount=grni,
            )
        )

    cgst = _q2(cgst_total)
    sgst = _q2(sgst_total)
    igst = _q2(igst_total)
    ineligible_gst = _ZERO
    if is_itc_eligible:
        if cgst > _ZERO:
            lines.append(JournalLineInput(account_id=accs["1310"].id, description=f"Input CGST ITC ({bill_number})", debit_amount=cgst))
        if sgst > _ZERO:
            lines.append(JournalLineInput(account_id=accs["1320"].id, description=f"Input SGST ITC ({bill_number})", debit_amount=sgst))
        if igst > _ZERO:
            lines.append(JournalLineInput(account_id=accs["1330"].id, description=f"Input IGST ITC ({bill_number})", debit_amount=igst))
    else:
        ineligible_gst = _q2(cgst + sgst + igst)

    variance = _q2(_q2(subtotal_taxable + round_off_amount + ineligible_gst) - grni)
    if variance > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["5100"].id,
                description=f"Bill charge / rate variance on {bill_number}",
                debit_amount=variance,
            )
        )
    elif variance < _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["5100"].id,
                description=f"Bill discount / favorable variance on {bill_number}",
                credit_amount=abs(variance),
            )
        )

    lines.append(
        JournalLineInput(
            account_id=accs["2100"].id,
            description=f"Accounts Payable for {bill_number} ({supplier_name})",
            credit_amount=total,
        )
    )

    return create_journal_internal(
        db,
        entry_date=bill_date,
        description=f"Supplier Bill {bill_number} ({supplier_name})",
        source_type="SUPPLIER_BILL",
        source_id=bill_id,
        reference_number=bill_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_supplier_payment_journal(
    db: Session,
    *,
    payment_id: uuid.UUID,
    payment_number: str,
    payment_date: date,
    payment_mode: str,
    total_amount: Decimal,
    allocated_amount: Decimal,
    unallocated_amount: Decimal,
    supplier_name: str,
    bank_gl_account_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Accounts Payable (2100) and Supplier Advances (1150); Credit Cash (1010) / Bank (1020)."""
    total = _q2(total_amount)
    alloc = _q2(allocated_amount)
    unalloc = _q2(unallocated_amount)
    if total <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2100", "1150", "1010", "1020"])
    credit_acc_id = accs["1010"].id if payment_mode == "CASH" else (bank_gl_account_id or accs["1020"].id)

    lines: list[JournalLineInput] = []
    if alloc > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2100"].id,
                description=f"Supplier payable settled via {payment_number} ({supplier_name})",
                debit_amount=alloc,
            )
        )
    if unalloc > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["1150"].id,
                description=f"Supplier advance paid via {payment_number} ({supplier_name})",
                debit_amount=unalloc,
            )
        )
    lines.append(
        JournalLineInput(
            account_id=credit_acc_id,
            description=f"{payment_mode} payment {payment_number} to {supplier_name}",
            credit_amount=total,
        )
    )

    return create_journal_internal(
        db,
        entry_date=payment_date,
        description=f"Supplier Payment {payment_number} ({supplier_name})",
        source_type="SUPPLIER_PAYMENT",
        source_id=payment_id,
        reference_number=payment_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_supplier_advance_allocation_journal(
    db: Session,
    *,
    allocation_id: uuid.UUID,
    payment_number: str,
    bill_number: str,
    entry_date: date,
    allocated_amount: Decimal,
    supplier_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Accounts Payable (2100); Credit Supplier Advances (1150) when applying a supplier advance."""
    amount = _q2(allocated_amount)
    if amount <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2100", "1150"])
    return create_journal_internal(
        db,
        entry_date=entry_date,
        description=f"Applied supplier advance {payment_number} to {bill_number} ({supplier_name})",
        source_type="SUPPLIER_ADVANCE_ALLOCATION",
        source_id=allocation_id,
        reference_number=f"{payment_number}->{bill_number}",
        lines=[
            JournalLineInput(
                account_id=accs["2100"].id,
                description=f"Settle {bill_number} with advance {payment_number}",
                debit_amount=amount,
            ),
            JournalLineInput(
                account_id=accs["1150"].id,
                description=f"Advance applied from {payment_number}",
                credit_amount=amount,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_purchase_return_journal(
    db: Session,
    *,
    purchase_return_id: uuid.UUID,
    return_number: str,
    debit_note_number: str,
    return_date: date,
    applied_to_bill_amount: Decimal,
    grni_reduced_amount: Decimal,
    advance_credit_amount: Decimal,
    inventory_reduced_value: Decimal,
    cgst_total: Decimal,
    sgst_total: Decimal,
    igst_total: Decimal,
    supplier_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit AP/GRNI/Advances; Credit Inventory (1200) & Input GST ITC (1310/1320/1330), balancing variance to 5100."""
    tot_dr_target = _q2(applied_to_bill_amount + grni_reduced_amount + advance_credit_amount)
    inv_val = _q2(inventory_reduced_value)
    cgst = _q2(cgst_total)
    sgst = _q2(sgst_total)
    igst = _q2(igst_total)
    tot_cr_excl_var = _q2(inv_val + cgst + sgst + igst)
    if tot_dr_target <= _ZERO and tot_cr_excl_var <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2100", "2150", "1150", "1200", "1310", "1320", "1330", "5100"])
    lines: list[JournalLineInput] = []

    if _q2(applied_to_bill_amount) > _ZERO:
        lines.append(JournalLineInput(account_id=accs["2100"].id, description=f"Payable reduced by {debit_note_number}", debit_amount=_q2(applied_to_bill_amount)))
    if _q2(grni_reduced_amount) > _ZERO:
        lines.append(JournalLineInput(account_id=accs["2150"].id, description=f"GRNI reduced by {debit_note_number}", debit_amount=_q2(grni_reduced_amount)))
    if _q2(advance_credit_amount) > _ZERO:
        lines.append(JournalLineInput(account_id=accs["1150"].id, description=f"Recoverable debit credit from {debit_note_number}", debit_amount=_q2(advance_credit_amount)))

    if inv_val > _ZERO:
        lines.append(JournalLineInput(account_id=accs["1200"].id, description=f"Inventory returned on {debit_note_number}", credit_amount=inv_val))
    if cgst > _ZERO:
        lines.append(JournalLineInput(account_id=accs["1310"].id, description=f"Input CGST reversed on {debit_note_number}", credit_amount=cgst))
    if sgst > _ZERO:
        lines.append(JournalLineInput(account_id=accs["1320"].id, description=f"Input SGST reversed on {debit_note_number}", credit_amount=sgst))
    if igst > _ZERO:
        lines.append(JournalLineInput(account_id=accs["1330"].id, description=f"Input IGST reversed on {debit_note_number}", credit_amount=igst))

    variance = _q2(tot_cr_excl_var - tot_dr_target)
    if variance > _ZERO:
        lines.append(JournalLineInput(account_id=accs["5100"].id, description=f"Purchase return cost variance ({debit_note_number})", debit_amount=variance))
    elif variance < _ZERO:
        lines.append(JournalLineInput(account_id=accs["5100"].id, description=f"Purchase return credit variance ({debit_note_number})", credit_amount=abs(variance)))

    return create_journal_internal(
        db,
        entry_date=return_date,
        description=f"Purchase Return & Debit Note {debit_note_number} ({supplier_name})",
        source_type="PURCHASE_RETURN",
        source_id=purchase_return_id,
        reference_number=debit_note_number or return_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def _require_accounts_by_code(db: Session, codes: list[str]) -> dict[str, Account]:
    """Fetch required system ledger accounts or raise a descriptive 500 error."""
    found = {
        acc.code: acc
        for acc in db.scalars(select(Account).where(Account.code.in_(codes))).all()
    }
    missing = [code for code in codes if code not in found]
    if missing:
        from app.db.seeds import seed_standard_accounts_and_expense_categories

        seed_standard_accounts_and_expense_categories(db)
        found = {
            acc.code: acc
            for acc in db.scalars(select(Account).where(Account.code.in_(codes))).all()
        }
        missing = [code for code in codes if code not in found]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Required chart-of-accounts codes missing: {', '.join(missing)}.",
        )
    return found


def post_sales_return_recognition_journal(
    db: Session,
    *,
    sales_return_id: uuid.UUID,
    return_number: str,
    credit_note_number: str,
    return_date: date,
    subtotal_taxable: Decimal,
    round_off_amount: Decimal,
    cgst_total: Decimal,
    sgst_total: Decimal,
    igst_total: Decimal,
    total_return_amount: Decimal,
    customer_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Sales Returns (4110) & Output GST (2310/2320/2330); Credit Sales Return Credit Payable (2210)."""
    total = _q2(total_return_amount)
    if total <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["4110", "2310", "2320", "2330", "2210"])
    cgst = _q2(cgst_total)
    sgst = _q2(sgst_total)
    igst = _q2(igst_total)
    taxable_net = _q2(subtotal_taxable + round_off_amount)

    lines: list[JournalLineInput] = []
    if taxable_net > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["4110"].id,
                description=f"Sales return revenue reduction ({credit_note_number})",
                debit_amount=taxable_net,
            )
        )
    elif taxable_net < _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["4110"].id,
                description=f"Sales return rounding credit ({credit_note_number})",
                credit_amount=abs(taxable_net),
            )
        )

    if cgst > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2310"].id,
                description=f"Output CGST adjustment ({credit_note_number})",
                debit_amount=cgst,
            )
        )
    if sgst > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2320"].id,
                description=f"Output SGST adjustment ({credit_note_number})",
                debit_amount=sgst,
            )
        )
    if igst > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["2330"].id,
                description=f"Output IGST adjustment ({credit_note_number})",
                debit_amount=igst,
            )
        )

    lines.append(
        JournalLineInput(
            account_id=accs["2210"].id,
            description=f"Customer return credit payable ({customer_name} - {credit_note_number})",
            credit_amount=total,
        )
    )

    return create_journal_internal(
        db,
        entry_date=return_date,
        description=f"Sales Return & Credit Note {credit_note_number} ({customer_name})",
        source_type="SALES_RETURN",
        source_id=sales_return_id,
        reference_number=credit_note_number or return_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_sales_return_cogs_journal(
    db: Session,
    *,
    sales_return_id: uuid.UUID,
    return_number: str,
    return_date: date,
    restocked_inventory_value: Decimal,
    writeoff_inventory_value: Decimal,
    customer_name: str,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Restore resalable Inventory (1200) and record Damaged/Disposed write-off (5190) against COGS (5100)."""
    restock = _q2(restocked_inventory_value)
    writeoff = _q2(writeoff_inventory_value)
    total_cogs_reversal = _q2(restock + writeoff)
    if total_cogs_reversal <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["1200", "5190", "5100"])
    lines: list[JournalLineInput] = []
    if restock > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["1200"].id,
                description=f"Resalable inventory restored on {return_number}",
                debit_amount=restock,
            )
        )
    if writeoff > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["5190"].id,
                description=f"Damaged/disposed return write-off on {return_number}",
                debit_amount=writeoff,
            )
        )
    lines.append(
        JournalLineInput(
            account_id=accs["5100"].id,
            description=f"COGS reversal on sales return {return_number} ({customer_name})",
            credit_amount=total_cogs_reversal,
        )
    )

    return create_journal_internal(
        db,
        entry_date=return_date,
        description=f"Inventory Restoration / COGS Reversal for {return_number} ({customer_name})",
        source_type="SALES_RETURN_COGS",
        source_id=sales_return_id,
        reference_number=return_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_customer_refund_journal(
    db: Session,
    *,
    refund_id: uuid.UUID,
    refund_number: str,
    return_number: str,
    refund_date: date,
    settlement_type: str,
    amount: Decimal,
    customer_name: str,
    bank_gl_account_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Clear Sales Return Credit Payable (2210) against Cash (1010), Bank (1020), AR (1100), or Advances (2200)."""
    amt = _q2(amount)
    if amt <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2210", "1010", "1020", "1100", "2200"])
    if settlement_type == "CASH_REFUND":
        credit_account_id = accs["1010"].id
        credit_desc = f"Cash refund paid for {return_number}"
    elif settlement_type in {"BANK_REFUND", "UPI_REFUND"}:
        credit_account_id = bank_gl_account_id or accs["1020"].id
        credit_desc = f"{settlement_type.replace('_', ' ').title()} paid for {return_number}"
    elif settlement_type == "CREDIT_TO_INVOICE":
        credit_account_id = accs["1100"].id
        credit_desc = f"Customer AR balance reduced via {return_number}"
    else:
        credit_account_id = accs["2200"].id
        credit_desc = f"Customer advance credit issued from {return_number}"

    return create_journal_internal(
        db,
        entry_date=refund_date,
        description=f"Return Settlement {refund_number} for {return_number} ({customer_name})",
        source_type="CUSTOMER_REFUND",
        source_id=refund_id,
        reference_number=refund_number,
        lines=[
            JournalLineInput(
                account_id=accs["2210"].id,
                description=f"Settle return credit {return_number}",
                debit_amount=amt,
            ),
            JournalLineInput(
                account_id=credit_account_id,
                description=credit_desc,
                credit_amount=amt,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def post_expense_recognition_journal(
    db: Session,
    *,
    expense_id: uuid.UUID,
    expense_number: str,
    expense_date: date,
    paid_to: str,
    total_amount: Decimal,
    account_debits: list[tuple[uuid.UUID, Decimal, str]],
    cgst_itc: Decimal,
    sgst_itc: Decimal,
    igst_itc: Decimal,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit expense ledger account(s) + eligible Input GST ITC; Credit Expenses Payable (2120)."""
    total = _q2(total_amount)
    if total <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["1310", "1320", "1330", "2120"])
    grouped_debits: dict[uuid.UUID, tuple[Decimal, str]] = {}
    for acc_id, amt, label in account_debits:
        amt_q = _q2(amt)
        if amt_q <= _ZERO:
            continue
        prev_amt, prev_lbl = grouped_debits.get(acc_id, (_ZERO, label))
        grouped_debits[acc_id] = (_q2(prev_amt + amt_q), prev_lbl)

    lines: list[JournalLineInput] = [
        JournalLineInput(account_id=acc_id, description=lbl, debit_amount=amt_q)
        for acc_id, (amt_q, lbl) in grouped_debits.items()
    ]
    if _q2(cgst_itc) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["1310"].id,
                description=f"Eligible Input CGST ITC ({expense_number})",
                debit_amount=_q2(cgst_itc),
            )
        )
    if _q2(sgst_itc) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["1320"].id,
                description=f"Eligible Input SGST ITC ({expense_number})",
                debit_amount=_q2(sgst_itc),
            )
        )
    if _q2(igst_itc) > _ZERO:
        lines.append(
            JournalLineInput(
                account_id=accs["1330"].id,
                description=f"Eligible Input IGST ITC ({expense_number})",
                debit_amount=_q2(igst_itc),
            )
        )

    lines.append(
        JournalLineInput(
            account_id=accs["2120"].id,
            description=f"Expense payable for {expense_number} ({paid_to})",
            credit_amount=total,
        )
    )

    return create_journal_internal(
        db,
        entry_date=expense_date,
        description=f"Operating Expense {expense_number} - {paid_to}",
        source_type="EXPENSE",
        source_id=expense_id,
        reference_number=expense_number,
        lines=lines,
        user_id=user_id,
        post_immediately=True,
    )


def post_expense_payment_journal(
    db: Session,
    *,
    payment_id: uuid.UUID,
    payment_number: str,
    expense_number: str,
    payment_date: date,
    payment_mode: str,
    amount: Decimal,
    paid_to: str,
    bank_gl_account_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> JournalEntry | None:
    """Debit Expenses Payable (2120); Credit Cash in Hand (1010) or Bank Control (1020 / linked GL)."""
    amt = _q2(amount)
    if amt <= _ZERO:
        return None

    accs = _require_accounts_by_code(db, ["2120", "1010", "1020"])
    if payment_mode == "CASH":
        credit_account_id = accs["1010"].id
    else:
        credit_account_id = bank_gl_account_id or accs["1020"].id

    return create_journal_internal(
        db,
        entry_date=payment_date,
        description=f"Expense Payment {payment_number} for {expense_number} ({paid_to})",
        source_type="EXPENSE_PAYMENT",
        source_id=payment_id,
        reference_number=payment_number,
        lines=[
            JournalLineInput(
                account_id=accs["2120"].id,
                description=f"Settle payable on {expense_number}",
                debit_amount=amt,
            ),
            JournalLineInput(
                account_id=credit_account_id,
                description=f"{payment_mode} payment to {paid_to} ({payment_number})",
                credit_amount=amt,
            ),
        ],
        user_id=user_id,
        post_immediately=True,
    )


def list_accounts(db: Session, *, is_active: bool | None = None) -> list[AccountResponse]:
    """List Chart of Accounts with live posted debit, credit, and net balances."""
    stmt = select(Account).order_by(Account.code.asc())
    if is_active is not None:
        stmt = stmt.where(Account.is_active.is_(is_active))
    accounts = list(db.scalars(stmt).all())
    totals = AccountingRepository.get_account_totals(db)

    results: list[AccountResponse] = []
    for acc in accounts:
        debit_raw, credit_raw = totals.get(acc.id, (_ZERO, _ZERO))
        debit = _q2(debit_raw)
        credit = _q2(credit_raw)
        net = debit - credit if acc.normal_balance == "DEBIT" else credit - debit
        results.append(
            AccountResponse(
                id=acc.id,
                code=acc.code,
                name=acc.name,
                account_type=acc.account_type,
                normal_balance=acc.normal_balance,
                parent_account_id=acc.parent_account_id,
                is_system=acc.is_system,
                is_active=acc.is_active,
                description=acc.description,
                total_debit=debit,
                total_credit=credit,
                net_balance=net,
                created_at=acc.created_at,
            )
        )
    return results


def create_account(
    db: Session,
    *,
    payload: AccountCreate,
    current_user: User,
) -> AccountResponse:
    """Create a ledger account in Chart of Accounts."""
    default_normal = (
        "DEBIT" if payload.account_type in {"ASSET", "EXPENSE"} else "CREDIT"
    )
    acc = Account(
        code=payload.code,
        name=payload.name,
        account_type=payload.account_type,
        normal_balance=payload.normal_balance or default_normal,
        parent_account_id=payload.parent_account_id,
        description=payload.description.strip() if payload.description else None,
        is_system=False,
        is_active=True,
    )
    db.add(acc)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this code or name already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="ACCOUNT_CREATED",
            entity_type="accounts",
            entity_id=acc.id,
            after_data={"code": acc.code, "name": acc.name, "account_type": acc.account_type},
        )
    )
    db.commit()
    return [a for a in list_accounts(db) if a.id == acc.id][0]


def update_account(
    db: Session,
    *,
    account_id: uuid.UUID,
    payload: AccountUpdate,
    current_user: User,
) -> AccountResponse:
    """Update a ledger account (system accounts cannot be deactivated)."""
    acc = db.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if acc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    updates = payload.model_dump(exclude_unset=True)
    if acc.is_system and updates.get("is_active") is False:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Built-in system accounts cannot be deactivated.",
        )
    for k, v in updates.items():
        setattr(acc, k, v.strip() if isinstance(v, str) and v.strip() else v)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this name already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="ACCOUNT_UPDATED",
            entity_type="accounts",
            entity_id=acc.id,
            after_data={"code": acc.code, "name": acc.name, "is_active": acc.is_active},
        )
    )
    db.commit()
    return [a for a in list_accounts(db) if a.id == acc.id][0]


def list_journals(
    db: Session,
    *,
    source_type: str | None = None,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> JournalListResponse:
    """List paginated journal entries."""
    stmt = select(JournalEntry)
    if source_type:
        stmt = stmt.where(JournalEntry.source_type == source_type.strip().upper())
    if status_filter:
        stmt = stmt.where(JournalEntry.status == status_filter.strip().upper())

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    entries = db.scalars(
        stmt.order_by(JournalEntry.entry_date.desc(), JournalEntry.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return JournalListResponse(
        items=[serialize_journal(e) for e in entries],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_journal(db: Session, entry_id: uuid.UUID) -> JournalEntryResponse:
    entry = db.scalar(select(JournalEntry).where(JournalEntry.id == entry_id))
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal entry not found.")
    return serialize_journal(entry)


def create_manual_journal(
    db: Session,
    *,
    payload: JournalEntryCreate,
    current_user: User,
) -> JournalEntryResponse:
    """Create a manual double-entry journal entry (posted or draft)."""
    entry = create_journal_internal(
        db,
        entry_date=payload.entry_date,
        description=payload.description,
        source_type="MANUAL",
        source_id=None,
        reference_number=payload.reference_number,
        lines=payload.lines,
        user_id=current_user.id,
        post_immediately=payload.auto_post,
    )
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="JOURNAL_CREATED",
            entity_type="journal_entries",
            entity_id=entry.id,
            after_data={
                "entry_number": entry.entry_number,
                "status": entry.status,
                "total_debit": str(entry.total_debit),
            },
        )
    )
    db.commit()
    db.refresh(entry)
    return serialize_journal(entry)


def post_draft_journal(
    db: Session,
    *,
    entry_id: uuid.UUID,
    current_user: User,
) -> JournalEntryResponse:
    """Post an existing DRAFT journal entry (cannot modify once posted)."""
    entry = AccountingRepository.get_journal_for_update(db, entry_id)
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal entry not found.")
    if entry.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only DRAFT journals can be posted. Posted journals are immutable.",
        )
    if entry.total_debit <= _ZERO or entry.total_debit != entry.total_credit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unbalanced journal entry cannot be posted.",
        )

    validate_open_posting_date(db, entry.entry_date)
    entry.status = "POSTED"
    entry.posted_at = datetime.now(timezone.utc)
    entry.posted_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="JOURNAL_POSTED",
            entity_type="journal_entries",
            entity_id=entry.id,
            after_data={"entry_number": entry.entry_number},
        )
    )
    db.commit()
    db.refresh(entry)
    return serialize_journal(entry)


def update_or_delete_guard(entry: JournalEntry) -> None:
    """Enforce immutability on POSTED and REVERSED journal entries."""
    if entry.status in {"POSTED", "REVERSED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Posted journal entries are immutable and cannot be modified or deleted. Create a reversal instead.",
        )


def delete_draft_journal(
    db: Session,
    *,
    entry_id: uuid.UUID,
    current_user: User,
) -> None:
    """Delete a DRAFT journal or reject posted/reversed journals as immutable."""
    entry = AccountingRepository.get_journal_for_update(db, entry_id)
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal entry not found.")
    update_or_delete_guard(entry)

    entry_num = entry.entry_number
    for line in list(entry.lines):
        db.delete(line)
    db.flush()
    db.delete(entry)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="JOURNAL_DRAFT_DELETED",
            entity_type="journal_entries",
            entity_id=entry_id,
            before_data={"entry_number": entry_num},
        )
    )
    db.commit()


def reverse_journal_internal(
    db: Session,
    *,
    entry_id: uuid.UUID,
    reversal_date: date | None,
    reason: str,
    user_id: uuid.UUID,
) -> JournalEntry:
    """Create a symmetric REVERSAL journal entry and mark an immutable POSTED entry as REVERSED."""
    entry = AccountingRepository.get_journal_for_update(db, entry_id)
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal entry not found.")
    if entry.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only POSTED journal entries can be reversed.",
        )
    if entry.reversed_by_entry_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Journal entry has already been reversed.",
        )

    rev_lines = [
        JournalLineInput(
            account_id=line.account_id,
            description=f"Reversal of {entry.entry_number}: {line.description or ''}".strip(),
            debit_amount=line.credit_amount,
            credit_amount=line.debit_amount,
        )
        for line in entry.lines
    ]
    rev_date = reversal_date or date.today()
    reversal = create_journal_internal(
        db,
        entry_date=rev_date,
        description=f"Reversal of {entry.entry_number}: {reason.strip()}",
        source_type="REVERSAL",
        source_id=entry.id,
        reference_number=entry.entry_number,
        lines=rev_lines,
        user_id=user_id,
        post_immediately=True,
        reversal_of_entry_id=entry.id,
    )
    entry.status = "REVERSED"
    entry.reversed_by_entry_id = reversal.id
    db.add(
        AuditLog(
            user_id=user_id,
            action="JOURNAL_REVERSED",
            entity_type="journal_entries",
            entity_id=entry.id,
            after_data={
                "entry_number": entry.entry_number,
                "reversal_entry_number": reversal.entry_number,
                "reason": reason.strip(),
            },
        )
    )
    return reversal


def reverse_posted_journal(
    db: Session,
    *,
    entry_id: uuid.UUID,
    payload: JournalReverseRequest,
    current_user: User,
) -> JournalEntryResponse:
    """Reverse an immutable POSTED journal entry with an offsetting REVERSAL entry."""
    reversal = reverse_journal_internal(
        db,
        entry_id=entry_id,
        reversal_date=payload.reversal_date,
        reason=payload.reason,
        user_id=current_user.id,
    )
    db.commit()
    db.refresh(reversal)
    return serialize_journal(reversal)


def _serialize_bank_account(bank: BankAccount) -> BankAccountResponse:
    return BankAccountResponse(
        id=bank.id,
        account_name=bank.account_name,
        bank_name=bank.bank_name,
        account_type=bank.account_type,
        masked_account_number=bank.masked_account_number,
        ifsc_code=bank.ifsc_code,
        branch=bank.branch,
        upi_handle=bank.upi_handle,
        gl_account_id=bank.gl_account_id,
        gl_account_code=bank.gl_account.code if bank.gl_account else None,
        gl_account_name=bank.gl_account.name if bank.gl_account else None,
        opening_balance=bank.opening_balance,
        opening_balance_date=bank.opening_balance_date,
        current_balance=bank.current_balance,
        is_active=bank.is_active,
        created_at=bank.created_at,
    )


def list_bank_accounts(db: Session) -> list[BankAccountResponse]:
    rows = db.scalars(select(BankAccount).order_by(BankAccount.account_name.asc())).all()
    return [_serialize_bank_account(r) for r in rows]


def create_bank_account(
    db: Session,
    *,
    payload: BankAccountCreate,
    current_user: User,
) -> BankAccountResponse:
    gl_id = payload.gl_account_id
    if gl_id is None:
        bank_ctrl = AccountingRepository.get_account_by_code(db, "1020")
        if bank_ctrl is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Default GL account 1020 (Bank Control) not found.",
            )
        gl_id = bank_ctrl.id
    elif AccountingRepository.get_account_by_id(db, gl_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GL account not found.")

    eff_open_date = payload.opening_balance_date or date.today()
    bank = BankAccount(
        account_name=payload.account_name,
        bank_name=payload.bank_name,
        account_type=payload.account_type,
        masked_account_number=payload.masked_account_number,
        ifsc_code=payload.ifsc_code,
        branch=payload.branch,
        upi_handle=payload.upi_handle.strip() if payload.upi_handle and payload.upi_handle.strip() else None,
        gl_account_id=gl_id,
        opening_balance=payload.opening_balance,
        opening_balance_date=eff_open_date,
        current_balance=payload.opening_balance,
    )
    db.add(bank)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A bank account with this name already exists.",
        ) from exc

    if payload.opening_balance > _ZERO:
        equity_acc = AccountingRepository.get_account_by_code(db, "3100")
        if equity_acc is not None:
            create_journal_internal(
                db,
                entry_date=eff_open_date,
                description=f"Opening bank balance for {bank.account_name}",
                source_type="BANK",
                source_id=bank.id,
                reference_number=bank.masked_account_number,
                lines=[
                    JournalLineInput(account_id=gl_id, debit_amount=payload.opening_balance),
                    JournalLineInput(account_id=equity_acc.id, credit_amount=payload.opening_balance),
                ],
                user_id=current_user.id,
                post_immediately=True,
            )

    db.commit()
    db.refresh(bank)
    return _serialize_bank_account(bank)


def list_bank_transactions(
    db: Session,
    *,
    bank_account_id: uuid.UUID | None = None,
) -> list[BankTransactionResponse]:
    stmt = select(BankTransaction).order_by(
        BankTransaction.transaction_date.desc(), BankTransaction.created_at.desc()
    )
    if bank_account_id is not None:
        stmt = stmt.where(BankTransaction.bank_account_id == bank_account_id)
    rows = db.scalars(stmt.limit(100)).all()
    return [
        BankTransactionResponse(
            id=r.id,
            bank_account_id=r.bank_account_id,
            bank_account_name=r.bank_account.account_name if r.bank_account else "",
            transaction_date=r.transaction_date,
            transaction_type=r.transaction_type,
            transfer_direction=r.transfer_direction,
            paired_transaction_id=r.paired_transaction_id,
            amount=r.amount,
            counter_account_id=r.counter_account_id,
            counter_account_name=r.counter_account.name if r.counter_account else "",
            reference_number=r.reference_number,
            description=r.description,
            journal_entry_id=r.journal_entry_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


def create_bank_transaction(
    db: Session,
    *,
    bank_account_id: uuid.UUID,
    payload: BankTransactionCreate,
    current_user: User,
) -> BankTransactionResponse:
    """Record a bank deposit/withdrawal/fee/transfer and post balanced GL journal."""
    bank = AccountingRepository.get_bank_account_for_update(db, bank_account_id)
    if bank is None or not bank.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bank account not found or inactive.")
    counter = AccountingRepository.get_account_by_id(db, payload.counter_account_id)
    if counter is None or not counter.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Counter account not found.")

    amt = _q2(payload.amount)
    if payload.transaction_type == "DEPOSIT":
        direction = "IN"
    elif payload.transaction_type == "TRANSFER" and payload.transfer_direction == "IN":
        direction = "IN"
    else:
        direction = "OUT"

    is_inflow = direction == "IN"
    if not is_inflow and bank.current_balance - amt < _ZERO:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Insufficient bank account balance for withdrawal/fee.",
        )

    bank.current_balance = bank.current_balance + amt if is_inflow else bank.current_balance - amt

    lines = (
        [
            JournalLineInput(account_id=bank.gl_account_id, debit_amount=amt, description=payload.description),
            JournalLineInput(account_id=counter.id, credit_amount=amt, description=payload.description),
        ]
        if is_inflow
        else [
            JournalLineInput(account_id=counter.id, debit_amount=amt, description=payload.description),
            JournalLineInput(account_id=bank.gl_account_id, credit_amount=amt, description=payload.description),
        ]
    )

    txn = BankTransaction(
        bank_account_id=bank.id,
        transaction_date=payload.transaction_date,
        transaction_type=payload.transaction_type,
        transfer_direction=direction,
        amount=amt,
        counter_account_id=counter.id,
        reference_number=payload.reference_number.strip() if payload.reference_number else None,
        description=payload.description.strip(),
        created_by_user_id=current_user.id,
    )
    db.add(txn)
    db.flush()

    je = create_journal_internal(
        db,
        entry_date=payload.transaction_date,
        description=f"Bank {payload.transaction_type}: {payload.description.strip()}",
        source_type="BANK",
        source_id=txn.id,
        reference_number=payload.reference_number,
        lines=lines,
        user_id=current_user.id,
        post_immediately=True,
    )
    txn.journal_entry_id = je.id
    db.commit()
    db.refresh(txn)
    return [t for t in list_bank_transactions(db, bank_account_id=bank.id) if t.id == txn.id][0]


def list_petty_cash_funds(db: Session) -> list[PettyCashFundResponse]:
    rows = db.scalars(select(PettyCashFund).order_by(PettyCashFund.name.asc())).all()
    return [PettyCashFundResponse.model_validate(r) for r in rows]


def create_petty_cash_fund(
    db: Session,
    *,
    payload: PettyCashFundCreate,
    current_user: User,
) -> PettyCashFundResponse:
    gl_id = payload.gl_account_id
    if gl_id is None:
        pc_ctrl = AccountingRepository.get_account_by_code(db, "1030")
        if pc_ctrl is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Default GL account 1030 (Petty Cash) not found.",
            )
        gl_id = pc_ctrl.id
    elif AccountingRepository.get_account_by_id(db, gl_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GL account not found.")

    fund = PettyCashFund(
        name=payload.name,
        gl_account_id=gl_id,
        custodian_user_id=payload.custodian_user_id or current_user.id,
        float_limit=payload.float_limit,
        current_balance=_ZERO,
    )
    db.add(fund)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A petty cash fund with this name already exists.",
        ) from exc
    db.refresh(fund)
    return PettyCashFundResponse.model_validate(fund)


def list_petty_cash_transactions(
    db: Session,
    *,
    fund_id: uuid.UUID | None = None,
) -> list[PettyCashTransactionResponse]:
    stmt = select(PettyCashTransaction).order_by(
        PettyCashTransaction.transaction_date.desc(), PettyCashTransaction.created_at.desc()
    )
    if fund_id is not None:
        stmt = stmt.where(PettyCashTransaction.fund_id == fund_id)
    rows = db.scalars(stmt.limit(50)).all()
    return [
        PettyCashTransactionResponse(
            id=r.id,
            fund_id=r.fund_id,
            fund_name=r.fund.name if r.fund else "",
            transaction_date=r.transaction_date,
            transaction_type=r.transaction_type,
            amount=r.amount,
            counter_account_id=r.counter_account_id,
            counter_account_name=r.counter_account.name if r.counter_account else "",
            receipt_reference=r.receipt_reference,
            description=r.description,
            journal_entry_id=r.journal_entry_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


def create_petty_cash_transaction(
    db: Session,
    *,
    fund_id: uuid.UUID,
    payload: PettyCashTransactionCreate,
    current_user: User,
) -> PettyCashTransactionResponse:
    """Record petty cash replenishment or disbursement and post balanced GL journal."""
    fund = AccountingRepository.get_petty_cash_fund_for_update(db, fund_id)
    if fund is None or not fund.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Petty cash fund not found or inactive.")
    counter = AccountingRepository.get_account_by_id(db, payload.counter_account_id)
    if counter is None or not counter.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Counter account not found.")

    amt = _q2(payload.amount)
    is_replenish = payload.transaction_type == "REPLENISHMENT"
    if not is_replenish and fund.current_balance - amt < _ZERO:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Insufficient petty cash fund balance for disbursement.",
        )

    fund.current_balance = fund.current_balance + amt if is_replenish else fund.current_balance - amt

    lines = (
        [
            JournalLineInput(account_id=fund.gl_account_id, debit_amount=amt, description=payload.description),
            JournalLineInput(account_id=counter.id, credit_amount=amt, description=payload.description),
        ]
        if is_replenish
        else [
            JournalLineInput(account_id=counter.id, debit_amount=amt, description=payload.description),
            JournalLineInput(account_id=fund.gl_account_id, credit_amount=amt, description=payload.description),
        ]
    )

    txn = PettyCashTransaction(
        fund_id=fund.id,
        transaction_date=payload.transaction_date,
        transaction_type=payload.transaction_type,
        amount=amt,
        counter_account_id=counter.id,
        receipt_reference=payload.receipt_reference.strip() if payload.receipt_reference else None,
        description=payload.description.strip(),
        created_by_user_id=current_user.id,
    )
    db.add(txn)
    db.flush()

    je = create_journal_internal(
        db,
        entry_date=payload.transaction_date,
        description=f"Petty Cash {payload.transaction_type}: {payload.description.strip()}",
        source_type="PETTY_CASH",
        source_id=txn.id,
        reference_number=payload.receipt_reference,
        lines=lines,
        user_id=current_user.id,
        post_immediately=True,
    )
    txn.journal_entry_id = je.id
    db.commit()
    db.refresh(txn)
    return [t for t in list_petty_cash_transactions(db, fund_id=fund.id) if t.id == txn.id][0]
