"""Accounting API routes for Chart of Accounts, Journals, Bank, and Petty Cash."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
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
    JournalListResponse,
    JournalReverseRequest,
    PettyCashFundCreate,
    PettyCashFundResponse,
    PettyCashTransactionCreate,
    PettyCashTransactionResponse,
)
from app.services.accounting import (
    create_account,
    create_bank_account,
    create_bank_transaction,
    create_manual_journal,
    create_petty_cash_fund,
    create_petty_cash_transaction,
    delete_draft_journal,
    get_journal,
    list_accounts,
    list_bank_accounts,
    list_bank_transactions,
    list_journals,
    list_petty_cash_funds,
    list_petty_cash_transactions,
    post_draft_journal,
    reverse_posted_journal,
    update_account,
)

router = APIRouter(prefix="/accounting", tags=["accounting"])


@router.get(
    "/accounts",
    response_model=list[AccountResponse],
    summary="List Chart of Accounts with balances",
)
def read_accounts(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
    is_active: bool | None = Query(default=None),
) -> list[AccountResponse]:
    return list_accounts(db, is_active=is_active)


@router.post(
    "/accounts",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Chart of Accounts entry",
)
def add_account(
    payload: AccountCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> AccountResponse:
    return create_account(db, payload=payload, current_user=current_user)


@router.patch(
    "/accounts/{account_id}",
    response_model=AccountResponse,
    summary="Update non-system Chart of Accounts entry",
)
def edit_account(
    account_id: uuid.UUID,
    payload: AccountUpdate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> AccountResponse:
    return update_account(db, account_id=account_id, payload=payload, current_user=current_user)


@router.get(
    "/journals",
    response_model=JournalListResponse,
    summary="List double-entry journal entries",
)
def read_journals(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
    source_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> JournalListResponse:
    return list_journals(
        db,
        source_type=source_type,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/journals/{entry_id}",
    response_model=JournalEntryResponse,
    summary="Get journal entry detail",
)
def read_journal_detail(
    entry_id: uuid.UUID,
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> JournalEntryResponse:
    return get_journal(db, entry_id)


@router.post(
    "/journals",
    response_model=JournalEntryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create balanced manual journal entry",
)
def add_journal(
    payload: JournalEntryCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> JournalEntryResponse:
    return create_manual_journal(db, payload=payload, current_user=current_user)


@router.post(
    "/journals/{entry_id}/post",
    response_model=JournalEntryResponse,
    summary="Post draft journal entry",
)
def post_journal(
    entry_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> JournalEntryResponse:
    return post_draft_journal(db, entry_id=entry_id, current_user=current_user)


@router.delete(
    "/journals/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete draft journal (rejects immutable posted journals)",
)
def remove_journal(
    entry_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    delete_draft_journal(db, entry_id=entry_id, current_user=current_user)


@router.post(
    "/journals/{entry_id}/reverse",
    response_model=JournalEntryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reverse an immutable posted journal entry",
)
def reverse_journal(
    entry_id: uuid.UUID,
    payload: JournalReverseRequest,
    current_user: Annotated[User, Depends(require_permission("accounting", "reverse"))],
    db: Annotated[Session, Depends(get_db)],
) -> JournalEntryResponse:
    return reverse_posted_journal(db, entry_id=entry_id, payload=payload, current_user=current_user)


@router.get("/bank-accounts", response_model=list[BankAccountResponse], summary="List bank accounts")
def read_bank_accounts(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[BankAccountResponse]:
    return list_bank_accounts(db)


@router.post(
    "/bank-accounts",
    response_model=BankAccountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create bank account",
)
def add_bank_account(
    payload: BankAccountCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankAccountResponse:
    return create_bank_account(db, payload=payload, current_user=current_user)


@router.get(
    "/bank-transactions",
    response_model=list[BankTransactionResponse],
    summary="List bank transactions",
)
def read_bank_transactions(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
    bank_account_id: uuid.UUID | None = Query(default=None),
) -> list[BankTransactionResponse]:
    return list_bank_transactions(db, bank_account_id=bank_account_id)


@router.post(
    "/bank-accounts/{bank_account_id}/transactions",
    response_model=BankTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record bank transaction and post GL journal",
)
def add_bank_transaction(
    bank_account_id: uuid.UUID,
    payload: BankTransactionCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BankTransactionResponse:
    return create_bank_transaction(
        db,
        bank_account_id=bank_account_id,
        payload=payload,
        current_user=current_user,
    )


@router.get("/petty-cash-funds", response_model=list[PettyCashFundResponse], summary="List petty cash funds")
def read_petty_cash_funds(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[PettyCashFundResponse]:
    return list_petty_cash_funds(db)


@router.post(
    "/petty-cash-funds",
    response_model=PettyCashFundResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create petty cash fund",
)
def add_petty_cash_fund(
    payload: PettyCashFundCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> PettyCashFundResponse:
    return create_petty_cash_fund(db, payload=payload, current_user=current_user)


@router.get(
    "/petty-cash-transactions",
    response_model=list[PettyCashTransactionResponse],
    summary="List petty cash transactions",
)
def read_petty_cash_transactions(
    _user: Annotated[User, Depends(require_permission("accounting", "view"))],
    db: Annotated[Session, Depends(get_db)],
    fund_id: uuid.UUID | None = Query(default=None),
) -> list[PettyCashTransactionResponse]:
    return list_petty_cash_transactions(db, fund_id=fund_id)


@router.post(
    "/petty-cash-funds/{fund_id}/transactions",
    response_model=PettyCashTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record petty cash transaction and post GL journal",
)
def add_petty_cash_transaction(
    fund_id: uuid.UUID,
    payload: PettyCashTransactionCreate,
    current_user: Annotated[User, Depends(require_permission("accounting", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> PettyCashTransactionResponse:
    return create_petty_cash_transaction(
        db,
        fund_id=fund_id,
        payload=payload,
        current_user=current_user,
    )
