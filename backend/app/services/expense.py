"""Operating expense services: categories, drafts, GST/ITC calculation, posting, payments, and reversals."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds import seed_standard_accounts_and_expense_categories
from app.models.accounting import Account, BankTransaction, JournalEntry
from app.models.auth import User
from app.models.expense import Expense, ExpenseCategory, ExpenseItem, ExpensePayment
from app.models.governance import AuditLog
from app.repositories.accounting import AccountingRepository
from app.repositories.billing import BillingRepository
from app.repositories.expense import ExpenseRepository
from app.schemas.accounting import JournalLineInput
from app.schemas.billing import ShopSettingsResponse
from app.schemas.expense import (
    ExpenseCategoryCreate,
    ExpenseCategoryResponse,
    ExpenseCategoryUpdate,
    ExpenseCreate,
    ExpenseDetailResponse,
    ExpenseItemInput,
    ExpenseItemResponse,
    ExpenseListResponse,
    ExpensePaymentCreate,
    ExpensePaymentResponse,
    ExpensePostRequest,
    ExpensePrintResponse,
    ExpenseResponse,
    ExpenseReverseRequest,
    ExpenseUpdate,
    InitialExpensePaymentInput,
)
from app.services.accounting import (
    create_journal_internal,
    post_expense_payment_journal,
    post_expense_recognition_journal,
)
from app.services.auth import get_user_permissions, get_user_roles
from app.services.billing import amount_to_indian_words
from app.services.governance import validate_open_posting_date
from app.services.idempotency import mark_idempotency_completed, reserve_idempotency_key
from app.services.settings_validation import validate_transaction_posting_config

_ZERO_Q2 = Decimal("0.00")
_ZERO_Q3 = Decimal("0.000")
_HUNDRED = Decimal("100")


def _q2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _has_permission(db: Session, user: User, module: str, action: str) -> bool:
    roles = set(get_user_roles(db, user.id))
    if "owner" in roles or "admin" in roles:
        return True
    return f"{module.strip().lower()}:{action.strip().lower()}" in get_user_permissions(db, user.id)


def _serialize_category(cat: ExpenseCategory) -> ExpenseCategoryResponse:
    return ExpenseCategoryResponse(
        id=cat.id,
        code=cat.code,
        name=cat.name,
        description=cat.description,
        account_id=cat.account_id,
        account_code=cat.account.code if cat.account else "",
        account_name=cat.account.name if cat.account else "",
        default_gst_rate=_q2(cat.default_gst_rate),
        default_itc_eligible=bool(cat.default_itc_eligible),
        is_system=bool(cat.is_system),
        is_active=bool(cat.is_active),
        created_at=cat.created_at,
        updated_at=cat.updated_at,
    )


def _serialize_payment(p: ExpensePayment) -> ExpensePaymentResponse:
    return ExpensePaymentResponse(
        id=p.id,
        payment_number=p.payment_number,
        expense_id=p.expense_id,
        expense_number=p.expense.expense_number if p.expense else "",
        paid_to=p.expense.paid_to if p.expense else "",
        payment_date=p.payment_date,
        payment_mode=p.payment_mode,
        bank_account_id=p.bank_account_id,
        bank_account_name=p.bank_account.account_name if p.bank_account else None,
        reference_number=p.reference_number,
        amount=_q2(p.amount),
        status=p.status,
        journal_entry_id=p.journal_entry_id,
        journal_entry_number=p.journal_entry.entry_number if p.journal_entry else None,
        notes=p.notes,
        created_at=p.created_at,
    )


def _serialize_expense(exp: Expense, *, include_attachment_data: bool = False) -> ExpenseResponse:
    base_kwargs = dict(
        id=exp.id,
        expense_number=exp.expense_number,
        expense_date=exp.expense_date,
        category_id=exp.category_id,
        category_name=exp.category.name if exp.category else "",
        account_code=exp.category.account.code if exp.category and exp.category.account else "",
        account_name=exp.category.account.name if exp.category and exp.category.account else "",
        paid_to=exp.paid_to,
        description=exp.description,
        reference_number=exp.reference_number,
        attachment_name=exp.attachment_name,
        attachment_mime=exp.attachment_mime,
        has_attachment=bool(exp.attachment_data),
        status=exp.status,
        approval_status=exp.approval_status,
        payment_status=exp.payment_status,
        supply_type=exp.supply_type,
        is_itc_eligible=bool(exp.is_itc_eligible),
        subtotal_amount=_q2(exp.subtotal_amount),
        discount_total=_q2(exp.discount_total),
        taxable_amount=_q2(exp.taxable_amount),
        gst_amount=_q2(exp.gst_amount),
        cgst_amount=_q2(exp.cgst_amount),
        sgst_amount=_q2(exp.sgst_amount),
        igst_amount=_q2(exp.igst_amount),
        itc_eligible_gst_amount=_q2(exp.itc_eligible_gst_amount),
        non_itc_gst_amount=_q2(exp.non_itc_gst_amount),
        total_amount=_q2(exp.total_amount),
        paid_amount=_q2(exp.paid_amount),
        outstanding_amount=_q2(exp.outstanding_amount),
        notes=exp.notes,
        journal_entry_id=exp.journal_entry_id,
        journal_entry_number=exp.journal_entry.entry_number if exp.journal_entry else None,
        reversal_of_expense_id=exp.reversal_of_expense_id,
        reversed_by_expense_id=exp.reversed_by_expense_id,
        reversal_reason=exp.reversal_reason,
        approved_at=exp.approved_at,
        posted_at=exp.posted_at,
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        items=[
            ExpenseItemResponse(
                id=it.id,
                line_number=it.line_number,
                category_id=it.category_id,
                category_name=it.category.name if it.category else "",
                account_code=it.category.account.code if it.category and it.category.account else "",
                description=it.description,
                quantity=_q3(it.quantity),
                unit_price=_q4(it.unit_price),
                discount_type=it.discount_type,
                discount_value=_q2(it.discount_value),
                discount_amount=_q2(it.discount_amount),
                taxable_amount=_q2(it.taxable_amount),
                gst_rate=_q2(it.gst_rate),
                is_itc_eligible=bool(it.is_itc_eligible),
                cgst_amount=_q2(it.cgst_amount),
                sgst_amount=_q2(it.sgst_amount),
                igst_amount=_q2(it.igst_amount),
                gst_amount=_q2(it.gst_amount),
                total_amount=_q2(it.total_amount),
            )
            for it in exp.items
        ],
        payments=[_serialize_payment(p) for p in (exp.payments or [])],
    )
    if include_attachment_data:
        return ExpenseDetailResponse(**base_kwargs, attachment_data=exp.attachment_data)
    return ExpenseResponse(**base_kwargs)


# ---------------------------------------------------------------------------
# Expense Categories CRUD
# ---------------------------------------------------------------------------


def list_expense_categories(
    db: Session,
    *,
    is_active: bool | None = None,
) -> list[ExpenseCategoryResponse]:
    if db.scalar(select(ExpenseCategory.id).limit(1)) is None:
        seed_standard_accounts_and_expense_categories(db)
        db.commit()

    stmt = select(ExpenseCategory).order_by(ExpenseCategory.is_active.desc(), ExpenseCategory.name.asc())
    if is_active is not None:
        stmt = stmt.where(ExpenseCategory.is_active.is_(is_active))
    rows = list(db.scalars(stmt).all())
    return [_serialize_category(r) for r in rows]


def _validate_expense_ledger_account(db: Session, account_id: uuid.UUID) -> Account:
    acc = AccountingRepository.get_account_by_id(db, account_id)
    if acc is None or not acc.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linked general ledger account not found or inactive.",
        )
    if acc.account_type != "EXPENSE":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Category ledger account '{acc.code} - {acc.name}' must have account_type='EXPENSE'.",
        )
    return acc


def create_expense_category(
    db: Session,
    *,
    payload: ExpenseCategoryCreate,
    current_user: User,
) -> ExpenseCategoryResponse:
    _validate_expense_ledger_account(db, payload.account_id)
    raw_code = payload.code.strip().upper() if payload.code and payload.code.strip() else None
    if raw_code is None:
        slug = re.sub(r"[^A-Z0-9]+", "", payload.name.upper())[:8] or "CUSTOM"
        raw_code = f"ECAT-{slug}-{uuid.uuid4().hex[:4].upper()}"

    cat = ExpenseCategory(
        code=raw_code,
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description and payload.description.strip() else None,
        account_id=payload.account_id,
        default_gst_rate=_q2(payload.default_gst_rate),
        default_itc_eligible=bool(payload.default_itc_eligible),
        is_system=False,
        is_active=True,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(cat)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An expense category with this name or code already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_CATEGORY_CREATED",
            entity_type="expense_categories",
            entity_id=cat.id,
            after_data={"code": cat.code, "name": cat.name, "account_id": str(cat.account_id)},
        )
    )
    db.commit()
    db.refresh(cat)
    return _serialize_category(cat)


def update_expense_category(
    db: Session,
    *,
    category_id: uuid.UUID,
    payload: ExpenseCategoryUpdate,
    current_user: User,
) -> ExpenseCategoryResponse:
    cat = ExpenseRepository.get_category_for_update(db, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense category not found.")

    before = {"name": cat.name, "account_id": str(cat.account_id), "is_active": cat.is_active}
    updates = payload.model_dump(exclude_unset=True)
    if "account_id" in updates and updates["account_id"] is not None:
        _validate_expense_ledger_account(db, updates["account_id"])
    for key, val in updates.items():
        if key == "default_gst_rate" and val is not None:
            val = _q2(val)
        elif key == "description":
            val = val.strip() if isinstance(val, str) and val.strip() else None
        elif isinstance(val, str):
            val = val.strip()
        setattr(cat, key, val)

    cat.updated_by_user_id = current_user.id
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another expense category already uses this name.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_CATEGORY_UPDATED",
            entity_type="expense_categories",
            entity_id=cat.id,
            before_data=before,
            after_data={"name": cat.name, "account_id": str(cat.account_id), "is_active": cat.is_active},
        )
    )
    db.commit()
    db.refresh(cat)
    return _serialize_category(cat)


def delete_expense_category(
    db: Session,
    *,
    category_id: uuid.UUID,
    current_user: User,
) -> None:
    cat = ExpenseRepository.get_category_for_update(db, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense category not found.")
    if cat.is_system:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Built-in system expense categories cannot be deleted. Deactivate instead.",
        )
    ref_count = ExpenseRepository.count_category_references(db, category_id)
    if ref_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Expense category is referenced by historical expenses. Deactivate it instead.",
        )

    code = cat.code
    name = cat.name
    db.delete(cat)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_CATEGORY_DELETED",
            entity_type="expense_categories",
            entity_id=category_id,
            before_data={"code": code, "name": name},
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# Expense Calculation, Creation, Editing, Approval, Posting, Reversal
# ---------------------------------------------------------------------------


def _build_expense_lines(
    db: Session,
    *,
    header_category_id: uuid.UUID,
    supply_type: str,
    header_is_itc_eligible: bool,
    items_in: list[ExpenseItemInput],
) -> tuple[list[dict[str, object]], dict[str, Decimal]]:
    cat_ids = list({header_category_id} | {it.category_id or header_category_id for it in items_in})
    cats_map = {
        c.id: c
        for c in db.scalars(select(ExpenseCategory).where(ExpenseCategory.id.in_(cat_ids))).all()
    }
    if len(cats_map) != len(cat_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more referenced expense categories were not found.",
        )
    for cat in cats_map.values():
        if not cat.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Expense category '{cat.name}' is inactive.",
            )

    staged: list[dict[str, object]] = []
    subtotal = _ZERO_Q2
    discount_total = _ZERO_Q2
    taxable_total = _ZERO_Q2
    cgst_total = _ZERO_Q2
    sgst_total = _ZERO_Q2
    igst_total = _ZERO_Q2
    itc_gst_total = _ZERO_Q2
    non_itc_gst_total = _ZERO_Q2

    for idx, line_in in enumerate(items_in, start=1):
        cat_id = line_in.category_id or header_category_id
        cat = cats_map[cat_id]
        qty = _q3(line_in.quantity)
        unit_price = _q4(line_in.unit_price)
        gross = _q2(qty * unit_price)

        if line_in.discount_type == "PERCENT":
            if line_in.discount_value > _HUNDRED:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Percentage discount cannot exceed 100%.",
                )
            disc_amt = _q2((gross * _q2(line_in.discount_value)) / _HUNDRED)
        else:
            disc_amt = _q2(line_in.discount_value)
            if disc_amt > gross:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Discount (Rs. {disc_amt}) exceeds gross line amount (Rs. {gross}) on line {idx}.",
                )

        taxable = _q2(gross - disc_amt)
        gst_rate = _q2(line_in.gst_rate)
        gst_amt = _q2((taxable * gst_rate) / _HUNDRED)
        if supply_type == "INTRA_STATE":
            cgst_amt = _q2(gst_amt / Decimal("2"))
            sgst_amt = _q2(gst_amt - cgst_amt)
            igst_amt = _ZERO_Q2
        else:
            cgst_amt = _ZERO_Q2
            sgst_amt = _ZERO_Q2
            igst_amt = gst_amt

        line_total = _q2(taxable + gst_amt)
        line_itc = (
            bool(line_in.is_itc_eligible)
            if line_in.is_itc_eligible is not None
            else bool(header_is_itc_eligible)
        )

        subtotal = _q2(subtotal + gross)
        discount_total = _q2(discount_total + disc_amt)
        taxable_total = _q2(taxable_total + taxable)
        cgst_total = _q2(cgst_total + cgst_amt)
        sgst_total = _q2(sgst_total + sgst_amt)
        igst_total = _q2(igst_total + igst_amt)
        if line_itc:
            itc_gst_total = _q2(itc_gst_total + gst_amt)
        else:
            non_itc_gst_total = _q2(non_itc_gst_total + gst_amt)

        staged.append(
            {
                "line_number": idx,
                "category": cat,
                "description": line_in.description.strip(),
                "quantity": qty,
                "unit_price": unit_price,
                "discount_type": line_in.discount_type,
                "discount_value": _q2(line_in.discount_value),
                "discount_amount": disc_amt,
                "taxable_amount": taxable,
                "gst_rate": gst_rate,
                "is_itc_eligible": line_itc,
                "cgst_amount": cgst_amt,
                "sgst_amount": sgst_amt,
                "igst_amount": igst_amt,
                "gst_amount": gst_amt,
                "total_amount": line_total,
            }
        )

    gst_total = _q2(cgst_total + sgst_total + igst_total)
    total_amount = _q2(taxable_total + gst_total)
    if total_amount <= _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Expense voucher total amount must be greater than zero.",
        )

    return staged, {
        "subtotal_amount": subtotal,
        "discount_total": discount_total,
        "taxable_amount": taxable_total,
        "gst_amount": gst_total,
        "cgst_amount": cgst_total,
        "sgst_amount": sgst_total,
        "igst_amount": igst_total,
        "itc_eligible_gst_amount": itc_gst_total,
        "non_itc_gst_amount": non_itc_gst_total,
        "total_amount": total_amount,
    }


def _post_expense_internal(
    db: Session,
    *,
    exp: Expense,
    current_user: User,
) -> None:
    if not _has_permission(db, current_user, "expenses", "post"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'expenses:post' is required to post expenses.",
        )
    if exp.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense {exp.expense_number} is already '{exp.status}' and cannot be re-posted.",
        )
    if exp.approval_status == "REJECTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rejected expense vouchers cannot be posted.",
        )
    validate_open_posting_date(db, exp.expense_date)

    account_debits: list[tuple[uuid.UUID, Decimal, str]] = []
    cgst_itc = _ZERO_Q2
    sgst_itc = _ZERO_Q2
    igst_itc = _ZERO_Q2

    for item in exp.items:
        acc_id = item.category.account_id
        if item.category is None or item.category.account is None or not item.category.account.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Cannot post expense: expense category maps to a missing or inactive GL account.",
            )
        if item.is_itc_eligible and item.gst_amount > _ZERO_Q2:
            account_debits.append(
                (acc_id, item.taxable_amount, f"{exp.expense_number}: {item.description}")
            )
            cgst_itc = _q2(cgst_itc + item.cgst_amount)
            sgst_itc = _q2(sgst_itc + item.sgst_amount)
            igst_itc = _q2(igst_itc + item.igst_amount)
        else:
            account_debits.append(
                (
                    acc_id,
                    item.total_amount,
                    f"{exp.expense_number}: {item.description} (incl. non-ITC GST)",
                )
            )

    validate_transaction_posting_config(
        db,
        operation="expense posting",
        required_account_codes=("2120", "1310", "1320", "1330")
        if (cgst_itc + sgst_itc + igst_itc) > _ZERO_Q2
        else ("2120",),
    )

    je = post_expense_recognition_journal(
        db,
        expense_id=exp.id,
        expense_number=exp.expense_number,
        expense_date=exp.expense_date,
        paid_to=exp.paid_to,
        total_amount=exp.total_amount,
        account_debits=account_debits,
        cgst_itc=cgst_itc,
        sgst_itc=sgst_itc,
        igst_itc=igst_itc,
        user_id=current_user.id,
    )
    if je is not None:
        exp.journal_entry_id = je.id

    now = datetime.now(timezone.utc)
    exp.status = "POSTED"
    exp.posted_at = now
    exp.posted_by_user_id = current_user.id
    exp.outstanding_amount = _q2(exp.total_amount - exp.paid_amount)
    exp.payment_status = (
        "PAID"
        if exp.outstanding_amount == _ZERO_Q2
        else ("PARTIAL" if exp.paid_amount > _ZERO_Q2 else "UNPAID")
    )
    exp.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_POSTED",
            entity_type="expenses",
            entity_id=exp.id,
            after_data={
                "expense_number": exp.expense_number,
                "paid_to": exp.paid_to,
                "total_amount": str(exp.total_amount),
                "itc_eligible_gst_amount": str(exp.itc_eligible_gst_amount),
            },
        )
    )


def _record_expense_payment_internal(
    db: Session,
    *,
    exp: Expense,
    payment_date: date,
    payment_mode: str,
    amount: Decimal,
    bank_account_id: uuid.UUID | None,
    reference_number: str | None,
    notes: str | None,
    effective_idem: str | None,
    current_user: User,
) -> ExpensePayment:
    if not _has_permission(db, current_user, "expenses", "pay"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'expenses:pay' is required to record expense payments.",
        )
    if exp.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Payments require a POSTED expense (status='{exp.status}').",
        )
    if payment_date < exp.expense_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Payment date cannot be earlier than expense date.",
        )
    validate_open_posting_date(db, payment_date)
    validate_transaction_posting_config(
        db,
        operation="expense payment",
        payment_mode=payment_mode,
        bank_account_id=bank_account_id,
        required_account_codes=("2120",),
    )

    amt = _q2(amount)
    if amt <= _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Payment amount must be positive.",
        )
    if amt > _q2(exp.outstanding_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Payment amount (Rs. {amt}) exceeds expense outstanding balance "
                f"(Rs. {exp.outstanding_amount})."
            ),
        )

    clean_ref = reference_number.strip() if reference_number and reference_number.strip() else None
    if clean_ref is not None:
        dup_ref = db.scalar(
            select(ExpensePayment.id).where(
                ExpensePayment.expense_id == exp.id,
                ExpensePayment.status == "POSTED",
                func.lower(ExpensePayment.reference_number) == clean_ref.lower(),
            )
        )
        if dup_ref is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Duplicate payment reference '{clean_ref}' is already recorded "
                    f"for expense {exp.expense_number}."
                ),
            )

    bank_acc = None
    if payment_mode != "CASH" and bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, bank_account_id)
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected bank account not found or inactive.",
            )

    payment_number = ExpenseRepository.next_payment_number(db, payment_date)
    pay = ExpensePayment(
        payment_number=payment_number,
        expense_id=exp.id,
        payment_date=payment_date,
        payment_mode=payment_mode,
        bank_account_id=bank_acc.id if bank_acc else None,
        reference_number=clean_ref,
        amount=amt,
        status="POSTED",
        notes=notes.strip() if notes and notes.strip() else None,
        idempotency_key=effective_idem,
        paid_by_user_id=current_user.id,
    )
    db.add(pay)
    db.flush()

    je = post_expense_payment_journal(
        db,
        payment_id=pay.id,
        payment_number=pay.payment_number,
        expense_number=exp.expense_number,
        payment_date=payment_date,
        payment_mode=payment_mode,
        amount=amt,
        paid_to=exp.paid_to,
        bank_gl_account_id=bank_acc.gl_account_id if bank_acc else None,
        user_id=current_user.id,
    )
    if je is not None:
        pay.journal_entry_id = je.id

    if bank_acc is not None:
        bank_acc.current_balance = _q2(bank_acc.current_balance - amt)
        pay_ctrl_acc = AccountingRepository.get_account_by_code(db, "2120")
        db.add(
            BankTransaction(
                bank_account_id=bank_acc.id,
                transaction_date=payment_date,
                transaction_type="WITHDRAWAL",
                amount=amt,
                counter_account_id=pay_ctrl_acc.id,  # type: ignore[union-attr]
                reference_number=pay.reference_number or pay.payment_number,
                description=f"Expense payment {pay.payment_number} to {exp.paid_to}",
                journal_entry_id=pay.journal_entry_id,
                created_by_user_id=current_user.id,
            )
        )

    exp.paid_amount = _q2(exp.paid_amount + amt)
    exp.outstanding_amount = _q2(exp.total_amount - exp.paid_amount)
    exp.payment_status = "PAID" if exp.outstanding_amount == _ZERO_Q2 else "PARTIAL"
    exp.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_PAYMENT_POSTED",
            entity_type="expense_payments",
            entity_id=pay.id,
            after_data={
                "payment_number": pay.payment_number,
                "expense_number": exp.expense_number,
                "payment_mode": payment_mode,
                "amount": str(amt),
                "outstanding_after": str(exp.outstanding_amount),
            },
        )
    )
    return pay


def create_expense(
    db: Session,
    *,
    payload: ExpenseCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> ExpenseDetailResponse:
    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type="EXPENSE_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("expense_id"):
            existing = ExpenseRepository.get_expense(db, uuid.UUID(cached_ref["expense_id"]))
            if existing is not None:
                return _serialize_expense(existing, include_attachment_data=True)  # type: ignore[return-value]
        existing_exp = db.scalar(select(Expense).where(Expense.idempotency_key == effective_idem))
        if existing_exp is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another expense voucher.",
            )
    else:
        idem_rec = None

    expense_date = payload.expense_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, expense_date)

    staged, totals = _build_expense_lines(
        db,
        header_category_id=payload.category_id,
        supply_type=payload.supply_type,
        header_is_itc_eligible=payload.is_itc_eligible,
        items_in=payload.items,
    )
    expense_number = ExpenseRepository.next_expense_number(db, expense_date)

    exp = Expense(
        expense_number=expense_number,
        expense_date=expense_date,
        category_id=payload.category_id,
        paid_to=payload.paid_to.strip(),
        description=payload.description.strip(),
        reference_number=payload.reference_number.strip() if payload.reference_number and payload.reference_number.strip() else None,
        attachment_name=payload.attachment_name.strip() if payload.attachment_name and payload.attachment_name.strip() else None,
        attachment_mime=payload.attachment_mime.strip() if payload.attachment_mime and payload.attachment_mime.strip() else None,
        attachment_data=payload.attachment_data,
        status="DRAFT",
        approval_status="NOT_REQUIRED",
        payment_status="UNPAID",
        supply_type=payload.supply_type,
        is_itc_eligible=bool(payload.is_itc_eligible),
        subtotal_amount=totals["subtotal_amount"],
        discount_total=totals["discount_total"],
        taxable_amount=totals["taxable_amount"],
        gst_amount=totals["gst_amount"],
        cgst_amount=totals["cgst_amount"],
        sgst_amount=totals["sgst_amount"],
        igst_amount=totals["igst_amount"],
        itc_eligible_gst_amount=totals["itc_eligible_gst_amount"],
        non_itc_gst_amount=totals["non_itc_gst_amount"],
        total_amount=totals["total_amount"],
        paid_amount=_ZERO_Q2,
        outstanding_amount=totals["total_amount"],
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        idempotency_key=effective_idem,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(exp)
    db.flush()

    for line in staged:
        cat: ExpenseCategory = line["category"]  # type: ignore[assignment]
        db.add(
            ExpenseItem(
                expense_id=exp.id,
                line_number=line["line_number"],  # type: ignore[arg-type]
                category_id=cat.id,
                description=line["description"],  # type: ignore[arg-type]
                quantity=line["quantity"],  # type: ignore[arg-type]
                unit_price=line["unit_price"],  # type: ignore[arg-type]
                discount_type=line["discount_type"],  # type: ignore[arg-type]
                discount_value=line["discount_value"],  # type: ignore[arg-type]
                discount_amount=line["discount_amount"],  # type: ignore[arg-type]
                taxable_amount=line["taxable_amount"],  # type: ignore[arg-type]
                gst_rate=line["gst_rate"],  # type: ignore[arg-type]
                is_itc_eligible=line["is_itc_eligible"],  # type: ignore[arg-type]
                cgst_amount=line["cgst_amount"],  # type: ignore[arg-type]
                sgst_amount=line["sgst_amount"],  # type: ignore[arg-type]
                igst_amount=line["igst_amount"],  # type: ignore[arg-type]
                gst_amount=line["gst_amount"],  # type: ignore[arg-type]
                total_amount=line["total_amount"],  # type: ignore[arg-type]
            )
        )
    db.flush()
    db.refresh(exp)

    if payload.post_immediately:
        _post_expense_internal(db, exp=exp, current_user=current_user)
        if payload.initial_payment is not None:
            init_pay: InitialExpensePaymentInput = payload.initial_payment
            _record_expense_payment_internal(
                db,
                exp=exp,
                payment_date=init_pay.payment_date or exp.expense_date,
                payment_mode=init_pay.payment_mode,
                amount=init_pay.amount,
                bank_account_id=init_pay.bank_account_id,
                reference_number=init_pay.reference_number,
                notes=init_pay.notes,
                effective_idem=f"{effective_idem}-initpay" if effective_idem else None,
                current_user=current_user,
            )
        db.flush()
    else:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="EXPENSE_DRAFT_CREATED",
                entity_type="expenses",
                entity_id=exp.id,
                after_data={
                    "expense_number": exp.expense_number,
                    "paid_to": exp.paid_to,
                    "total_amount": str(exp.total_amount),
                },
            )
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"expense_id": str(exp.id), "expense_number": exp.expense_number},
        )
    db.commit()
    db.refresh(exp)
    return _serialize_expense(exp, include_attachment_data=True)  # type: ignore[return-value]


def update_draft_expense(
    db: Session,
    *,
    expense_id: uuid.UUID,
    payload: ExpenseUpdate,
    current_user: User,
) -> ExpenseDetailResponse:
    exp = ExpenseRepository.get_expense_for_update(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    if exp.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Posted/Reversed expenses are immutable (status='{exp.status}'). "
                "Use controlled reversal and replacement instead."
            ),
        )

    before = {
        "expense_date": exp.expense_date.isoformat(),
        "paid_to": exp.paid_to,
        "total_amount": str(exp.total_amount),
    }

    if payload.expense_date is not None:
        validate_open_posting_date(db, payload.expense_date)
        exp.expense_date = payload.expense_date
    if payload.category_id is not None:
        exp.category_id = payload.category_id
    if payload.paid_to is not None:
        exp.paid_to = payload.paid_to.strip()
    if payload.description is not None:
        exp.description = payload.description.strip()
    if payload.reference_number is not None:
        exp.reference_number = payload.reference_number.strip() or None
    if payload.attachment_name is not None:
        exp.attachment_name = payload.attachment_name.strip() or None
    if payload.attachment_mime is not None:
        exp.attachment_mime = payload.attachment_mime.strip() or None
    if payload.attachment_data is not None:
        exp.attachment_data = payload.attachment_data or None
    if payload.supply_type is not None:
        exp.supply_type = payload.supply_type
    if payload.is_itc_eligible is not None:
        exp.is_itc_eligible = bool(payload.is_itc_eligible)
    if payload.notes is not None:
        exp.notes = payload.notes.strip() or None

    if payload.items is not None or payload.category_id is not None or payload.supply_type is not None or payload.is_itc_eligible is not None:
        eff_items = payload.items or [
            ExpenseItemInput(
                category_id=it.category_id,
                description=it.description,
                quantity=it.quantity,
                unit_price=it.unit_price,
                discount_type=it.discount_type,  # type: ignore[arg-type]
                discount_value=it.discount_value,
                gst_rate=it.gst_rate,
                is_itc_eligible=it.is_itc_eligible,
            )
            for it in exp.items
        ]
        staged, totals = _build_expense_lines(
            db,
            header_category_id=exp.category_id,
            supply_type=exp.supply_type,
            header_is_itc_eligible=exp.is_itc_eligible,
            items_in=eff_items,
        )
        for existing_item in list(exp.items):
            db.delete(existing_item)
        db.flush()

        for line in staged:
            cat: ExpenseCategory = line["category"]  # type: ignore[assignment]
            db.add(
                ExpenseItem(
                    expense_id=exp.id,
                    line_number=line["line_number"],  # type: ignore[arg-type]
                    category_id=cat.id,
                    description=line["description"],  # type: ignore[arg-type]
                    quantity=line["quantity"],  # type: ignore[arg-type]
                    unit_price=line["unit_price"],  # type: ignore[arg-type]
                    discount_type=line["discount_type"],  # type: ignore[arg-type]
                    discount_value=line["discount_value"],  # type: ignore[arg-type]
                    discount_amount=line["discount_amount"],  # type: ignore[arg-type]
                    taxable_amount=line["taxable_amount"],  # type: ignore[arg-type]
                    gst_rate=line["gst_rate"],  # type: ignore[arg-type]
                    is_itc_eligible=line["is_itc_eligible"],  # type: ignore[arg-type]
                    cgst_amount=line["cgst_amount"],  # type: ignore[arg-type]
                    sgst_amount=line["sgst_amount"],  # type: ignore[arg-type]
                    igst_amount=line["igst_amount"],  # type: ignore[arg-type]
                    gst_amount=line["gst_amount"],  # type: ignore[arg-type]
                    total_amount=line["total_amount"],  # type: ignore[arg-type]
                )
            )
        exp.subtotal_amount = totals["subtotal_amount"]
        exp.discount_total = totals["discount_total"]
        exp.taxable_amount = totals["taxable_amount"]
        exp.gst_amount = totals["gst_amount"]
        exp.cgst_amount = totals["cgst_amount"]
        exp.sgst_amount = totals["sgst_amount"]
        exp.igst_amount = totals["igst_amount"]
        exp.itc_eligible_gst_amount = totals["itc_eligible_gst_amount"]
        exp.non_itc_gst_amount = totals["non_itc_gst_amount"]
        exp.total_amount = totals["total_amount"]
        exp.outstanding_amount = totals["total_amount"]

    exp.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_DRAFT_UPDATED",
            entity_type="expenses",
            entity_id=exp.id,
            before_data=before,
            after_data={
                "expense_date": exp.expense_date.isoformat(),
                "paid_to": exp.paid_to,
                "total_amount": str(exp.total_amount),
            },
        )
    )
    db.commit()
    db.refresh(exp)
    return _serialize_expense(exp, include_attachment_data=True)  # type: ignore[return-value]


def delete_draft_expense(
    db: Session,
    *,
    expense_id: uuid.UUID,
    current_user: User,
) -> None:
    """Allow discarding unposted draft expenses while strictly blocking posted/reversed deletion."""
    exp = ExpenseRepository.get_expense_for_update(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    if exp.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Posted or reversed expenses cannot be deleted (status='{exp.status}'). "
                "Use controlled reversal instead."
            ),
        )
    if exp.payments:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Expenses with recorded payments cannot be deleted.",
        )
    if exp.reversal_of_expense_id is not None:
        orig_exp = ExpenseRepository.get_expense_for_update(db, exp.reversal_of_expense_id)
        if orig_exp is not None and orig_exp.reversed_by_expense_id == exp.id:
            orig_exp.reversed_by_expense_id = None

    before = {
        "expense_number": exp.expense_number,
        "paid_to": exp.paid_to,
        "total_amount": str(exp.total_amount),
    }
    for item in list(exp.items):
        db.delete(item)
    db.flush()
    db.delete(exp)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_DRAFT_DELETED",
            entity_type="expenses",
            entity_id=expense_id,
            before_data=before,
        )
    )
    db.commit()


def approve_expense(
    db: Session,
    *,
    expense_id: uuid.UUID,
    current_user: User,
) -> ExpenseResponse:
    if not _has_permission(db, current_user, "expenses", "approve"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'expenses:approve' is required to approve expenses.",
        )
    exp = ExpenseRepository.get_expense_for_update(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    if exp.status == "REVERSED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reversed expenses cannot be approved.",
        )
    exp.approval_status = "APPROVED"
    exp.approved_at = datetime.now(timezone.utc)
    exp.approved_by_user_id = current_user.id
    exp.updated_by_user_id = current_user.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_APPROVED",
            entity_type="expenses",
            entity_id=exp.id,
            after_data={"expense_number": exp.expense_number},
        )
    )
    db.commit()
    db.refresh(exp)
    return _serialize_expense(exp)


def post_expense(
    db: Session,
    *,
    expense_id: uuid.UUID,
    payload: ExpensePostRequest,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> ExpenseResponse:
    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type=f"EXPENSE_POST_{expense_id}",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("expense_id"):
            existing = ExpenseRepository.get_expense(db, expense_id)
            if existing is not None:
                return _serialize_expense(existing)
    else:
        idem_rec = None

    exp = ExpenseRepository.get_expense_for_update(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")

    _post_expense_internal(db, exp=exp, current_user=current_user)
    if payload.initial_payment is not None:
        init_pay = payload.initial_payment
        _record_expense_payment_internal(
            db,
            exp=exp,
            payment_date=init_pay.payment_date or exp.expense_date,
            payment_mode=init_pay.payment_mode,
            amount=init_pay.amount,
            bank_account_id=init_pay.bank_account_id,
            reference_number=init_pay.reference_number,
            notes=init_pay.notes,
            effective_idem=f"{effective_idem}-initpay" if effective_idem else None,
            current_user=current_user,
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"expense_id": str(exp.id), "expense_number": exp.expense_number},
        )
    db.commit()
    db.refresh(exp)
    return _serialize_expense(exp)


def create_expense_payment(
    db: Session,
    *,
    payload: ExpensePaymentCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> ExpensePaymentResponse:
    effective_idem = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else (header_idempotency_key.strip() if header_idempotency_key and header_idempotency_key.strip() else None)
    )
    if effective_idem:
        idem_rec, cached_ref = reserve_idempotency_key(
            db,
            user_id=current_user.id,
            idempotency_key=effective_idem,
            operation_type="EXPENSE_PAYMENT_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("payment_id"):
            existing = db.scalar(
                select(ExpensePayment).where(ExpensePayment.id == uuid.UUID(cached_ref["payment_id"]))
            )
            if existing is not None:
                return _serialize_payment(existing)
        existing_pay = db.scalar(
            select(ExpensePayment).where(ExpensePayment.idempotency_key == effective_idem)
        )
        if existing_pay is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another expense payment.",
            )
    else:
        idem_rec = None

    exp = ExpenseRepository.get_expense_for_update(db, payload.expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")

    pay = _record_expense_payment_internal(
        db,
        exp=exp,
        payment_date=payload.payment_date or datetime.now(timezone.utc).date(),
        payment_mode=payload.payment_mode,
        amount=payload.amount,
        bank_account_id=payload.bank_account_id,
        reference_number=payload.reference_number,
        notes=payload.notes,
        effective_idem=effective_idem,
        current_user=current_user,
    )
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"payment_id": str(pay.id), "payment_number": pay.payment_number},
        )
    db.commit()
    db.refresh(pay)
    return _serialize_payment(pay)


def reverse_expense_payment(
    db: Session,
    *,
    payment_id: uuid.UUID,
    reason: str,
    current_user: User,
) -> ExpensePaymentResponse:
    if not _has_permission(db, current_user, "expenses", "reverse"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'expenses:reverse' is required to reverse expense payments.",
        )

    pay = db.scalar(
        select(ExpensePayment).where(ExpensePayment.id == payment_id).with_for_update(of=ExpensePayment)
    )
    if pay is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense payment not found.")
    if pay.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Expense payment has already been reversed.",
        )

    exp = ExpenseRepository.get_expense_for_update(db, pay.expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parent expense missing.")
    rev_date = datetime.now(timezone.utc).date()
    validate_open_posting_date(db, rev_date)

    if pay.journal_entry_id is not None:
        orig_je = AccountingRepository.get_journal_for_update(db, pay.journal_entry_id)
        if orig_je is not None and orig_je.status == "POSTED":
            rev_je = create_journal_internal(
                db,
                entry_date=rev_date,
                description=f"Reversal of expense payment {pay.payment_number}: {reason.strip()}",
                source_type="REVERSAL",
                source_id=orig_je.id,
                reference_number=pay.payment_number,
                lines=[
                    JournalLineInput(
                        account_id=ln.account_id,
                        description=f"Reversal of {pay.payment_number}",
                        debit_amount=ln.credit_amount,
                        credit_amount=ln.debit_amount,
                    )
                    for ln in orig_je.lines
                ],
                user_id=current_user.id,
                post_immediately=True,
                reversal_of_entry_id=orig_je.id,
            )
            orig_je.status = "REVERSED"
            orig_je.reversed_by_entry_id = rev_je.id

    if pay.bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, pay.bank_account_id)
        if bank_acc is not None:
            bank_acc.current_balance = _q2(bank_acc.current_balance + pay.amount)

    pay.status = "REVERSED"
    exp.paid_amount = _q2(max(_ZERO_Q2, exp.paid_amount - pay.amount))
    exp.outstanding_amount = _q2(exp.total_amount - exp.paid_amount)
    exp.payment_status = "PARTIAL" if exp.paid_amount > _ZERO_Q2 else "UNPAID"
    exp.updated_by_user_id = current_user.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_PAYMENT_REVERSED",
            entity_type="expense_payments",
            entity_id=pay.id,
            after_data={"payment_number": pay.payment_number, "reason": reason.strip()},
        )
    )
    db.commit()
    db.refresh(pay)
    return _serialize_payment(pay)


def reverse_expense(
    db: Session,
    *,
    expense_id: uuid.UUID,
    payload: ExpenseReverseRequest,
    current_user: User,
) -> ExpenseResponse:
    if not _has_permission(db, current_user, "expenses", "reverse"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'expenses:reverse' is required to reverse posted expenses.",
        )

    exp = ExpenseRepository.get_expense_for_update(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    if exp.status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only POSTED expenses can be reversed (status='{exp.status}').",
        )
    if exp.paid_amount > _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reverse associated expense payments before reversing the posted expense.",
        )

    rev_date = payload.reversal_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, rev_date)

    if exp.journal_entry_id is not None:
        orig_je = AccountingRepository.get_journal_for_update(db, exp.journal_entry_id)
        if orig_je is not None and orig_je.status == "POSTED":
            rev_je = create_journal_internal(
                db,
                entry_date=rev_date,
                description=f"Reversal of expense {exp.expense_number}: {payload.reason.strip()}",
                source_type="REVERSAL",
                source_id=orig_je.id,
                reference_number=exp.expense_number,
                lines=[
                    JournalLineInput(
                        account_id=ln.account_id,
                        description=f"Reversal of {exp.expense_number}",
                        debit_amount=ln.credit_amount,
                        credit_amount=ln.debit_amount,
                    )
                    for ln in orig_je.lines
                ],
                user_id=current_user.id,
                post_immediately=True,
                reversal_of_entry_id=orig_je.id,
            )
            orig_je.status = "REVERSED"
            orig_je.reversed_by_entry_id = rev_je.id

    exp.status = "REVERSED"
    exp.payment_status = "REVERSED"
    exp.outstanding_amount = _ZERO_Q2
    exp.reversal_reason = payload.reason.strip()
    exp.updated_by_user_id = current_user.id

    if payload.create_replacement_draft:
        repl_number = ExpenseRepository.next_expense_number(db, rev_date)
        repl = Expense(
            expense_number=repl_number,
            expense_date=rev_date,
            category_id=exp.category_id,
            paid_to=exp.paid_to,
            description=exp.description,
            reference_number=exp.reference_number,
            attachment_name=exp.attachment_name,
            attachment_mime=exp.attachment_mime,
            attachment_data=exp.attachment_data,
            status="DRAFT",
            approval_status="NOT_REQUIRED",
            payment_status="UNPAID",
            supply_type=exp.supply_type,
            is_itc_eligible=exp.is_itc_eligible,
            subtotal_amount=exp.subtotal_amount,
            discount_total=exp.discount_total,
            taxable_amount=exp.taxable_amount,
            gst_amount=exp.gst_amount,
            cgst_amount=exp.cgst_amount,
            sgst_amount=exp.sgst_amount,
            igst_amount=exp.igst_amount,
            itc_eligible_gst_amount=exp.itc_eligible_gst_amount,
            non_itc_gst_amount=exp.non_itc_gst_amount,
            total_amount=exp.total_amount,
            paid_amount=_ZERO_Q2,
            outstanding_amount=exp.total_amount,
            notes=exp.notes,
            reversal_of_expense_id=exp.id,
            created_by_user_id=current_user.id,
            updated_by_user_id=current_user.id,
        )
        db.add(repl)
        db.flush()
        for orig_it in exp.items:
            db.add(
                ExpenseItem(
                    expense_id=repl.id,
                    line_number=orig_it.line_number,
                    category_id=orig_it.category_id,
                    description=orig_it.description,
                    quantity=orig_it.quantity,
                    unit_price=orig_it.unit_price,
                    discount_type=orig_it.discount_type,
                    discount_value=orig_it.discount_value,
                    discount_amount=orig_it.discount_amount,
                    taxable_amount=orig_it.taxable_amount,
                    gst_rate=orig_it.gst_rate,
                    is_itc_eligible=orig_it.is_itc_eligible,
                    cgst_amount=orig_it.cgst_amount,
                    sgst_amount=orig_it.sgst_amount,
                    igst_amount=orig_it.igst_amount,
                    gst_amount=orig_it.gst_amount,
                    total_amount=orig_it.total_amount,
                )
            )
        exp.reversed_by_expense_id = repl.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="EXPENSE_REVERSED",
            entity_type="expenses",
            entity_id=exp.id,
            after_data={
                "expense_number": exp.expense_number,
                "reason": payload.reason.strip(),
                "replacement_expense_id": str(exp.reversed_by_expense_id)
                if exp.reversed_by_expense_id
                else None,
            },
        )
    )
    db.commit()
    db.refresh(exp)
    return _serialize_expense(exp)


def list_expenses(
    db: Session,
    *,
    q: str | None = None,
    category_id: uuid.UUID | None = None,
    paid_to: str | None = None,
    payment_mode: str | None = None,
    payment_status: str | None = None,
    status_filter: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> ExpenseListResponse:
    stmt = select(Expense)
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Expense.expense_number.ilike(term),
                Expense.paid_to.ilike(term),
                Expense.description.ilike(term),
                Expense.reference_number.ilike(term),
            )
        )
    if category_id is not None:
        stmt = stmt.where(Expense.category_id == category_id)
    if paid_to and paid_to.strip():
        stmt = stmt.where(Expense.paid_to.ilike(f"%{paid_to.strip()}%"))
    if payment_mode and payment_mode.strip():
        mode_clean = payment_mode.strip().upper()
        stmt = stmt.where(
            Expense.id.in_(
                select(ExpensePayment.expense_id).where(
                    ExpensePayment.payment_mode == mode_clean,
                    ExpensePayment.status == "POSTED",
                )
            )
        )
    if payment_status and payment_status.strip():
        stmt = stmt.where(Expense.payment_status == payment_status.strip().upper())
    if status_filter and status_filter.strip():
        stmt = stmt.where(Expense.status == status_filter.strip().upper())
    if from_date is not None:
        stmt = stmt.where(Expense.expense_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(Expense.expense_date <= to_date)

    sub = stmt.subquery()
    total = int(db.scalar(select(func.count()).select_from(sub)) or 0)
    sum_row = db.execute(
        select(
            func.coalesce(func.sum(sub.c.total_amount), _ZERO_Q2),
            func.coalesce(func.sum(sub.c.paid_amount), _ZERO_Q2),
            func.coalesce(func.sum(sub.c.outstanding_amount), _ZERO_Q2),
        ).where(sub.c.status != "REVERSED")
    ).one()

    rows = list(
        db.scalars(
            stmt.order_by(Expense.expense_date.desc(), Expense.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return ExpenseListResponse(
        items=[_serialize_expense(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        summary_total_amount=_q2(sum_row[0]),
        summary_paid_amount=_q2(sum_row[1]),
        summary_outstanding_amount=_q2(sum_row[2]),
    )


def get_expense(db: Session, *, expense_id: uuid.UUID) -> ExpenseDetailResponse:
    exp = ExpenseRepository.get_expense(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    return _serialize_expense(exp, include_attachment_data=True)  # type: ignore[return-value]


def get_expense_print_data(db: Session, *, expense_id: uuid.UUID) -> ExpensePrintResponse:
    exp = ExpenseRepository.get_expense(db, expense_id)
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    shop = BillingRepository.get_shop_settings(db)
    db.commit()
    return ExpensePrintResponse(
        shop=ShopSettingsResponse.model_validate(shop),
        expense=_serialize_expense(exp),
        amount_in_words=amount_to_indian_words(_q2(exp.total_amount)),
    )
