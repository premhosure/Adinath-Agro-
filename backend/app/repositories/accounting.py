"""Accounting repository encapsulation for accounts, journals, bank, and petty cash."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import (
    Account,
    BankAccount,
    JournalEntry,
    JournalEntryLine,
    PettyCashFund,
)
from app.repositories import generate_next_code


class AccountingRepository:
    """Data-access layer for Chart of Accounts, Journal Entries, Bank, and Petty Cash."""

    @staticmethod
    def get_account_by_code(db: Session, code: str) -> Account | None:
        return db.scalar(select(Account).where(Account.code == code.strip().upper()))

    @staticmethod
    def get_account_by_id(db: Session, account_id: uuid.UUID) -> Account | None:
        return db.scalar(select(Account).where(Account.id == account_id))

    @staticmethod
    def next_journal_number(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="JE",
            table_model=JournalEntry,
            column_attr=JournalEntry.entry_number,
            padding=5,
        )

    @staticmethod
    def get_journal_for_update(db: Session, entry_id: uuid.UUID) -> JournalEntry | None:
        return db.scalar(
            select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update(of=JournalEntry)
        )

    @staticmethod
    def get_account_totals(db: Session) -> dict[uuid.UUID, tuple]:
        rows = db.execute(
            select(
                JournalEntryLine.account_id,
                func.coalesce(func.sum(JournalEntryLine.debit_amount), 0),
                func.coalesce(func.sum(JournalEntryLine.credit_amount), 0),
            )
            .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
            .where(JournalEntry.status.in_(("POSTED", "REVERSED")))
            .group_by(JournalEntryLine.account_id)
        ).all()
        return {row[0]: (row[1], row[2]) for row in rows}

    @staticmethod
    def get_bank_account_for_update(db: Session, bank_id: uuid.UUID) -> BankAccount | None:
        return db.scalar(
            select(BankAccount).where(BankAccount.id == bank_id).with_for_update(of=BankAccount)
        )

    @staticmethod
    def get_petty_cash_fund_for_update(db: Session, fund_id: uuid.UUID) -> PettyCashFund | None:
        return db.scalar(
            select(PettyCashFund).where(PettyCashFund.id == fund_id).with_for_update(of=PettyCashFund)
        )
