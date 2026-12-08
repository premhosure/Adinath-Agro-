"""Repository layer for expense categories, operating expenses, and payments."""

from datetime import date
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.expense import Expense, ExpenseCategory, ExpenseItem, ExpensePayment
from app.services.governance import next_governed_document_number


class ExpenseRepository:
    """Data-access helpers for operating expenses and categories."""

    @staticmethod
    def get_category(db: Session, category_id: uuid.UUID) -> ExpenseCategory | None:
        return db.scalar(select(ExpenseCategory).where(ExpenseCategory.id == category_id))

    @staticmethod
    def get_category_for_update(db: Session, category_id: uuid.UUID) -> ExpenseCategory | None:
        return db.scalar(
            select(ExpenseCategory)
            .where(ExpenseCategory.id == category_id)
            .with_for_update(of=ExpenseCategory)
        )

    @staticmethod
    def count_category_references(db: Session, category_id: uuid.UUID) -> int:
        header_refs = int(
            db.scalar(select(func.count(Expense.id)).where(Expense.category_id == category_id)) or 0
        )
        line_refs = int(
            db.scalar(select(func.count(ExpenseItem.id)).where(ExpenseItem.category_id == category_id)) or 0
        )
        return header_refs + line_refs

    @staticmethod
    def get_expense(db: Session, expense_id: uuid.UUID) -> Expense | None:
        return db.scalar(select(Expense).where(Expense.id == expense_id))

    @staticmethod
    def get_expense_for_update(db: Session, expense_id: uuid.UUID) -> Expense | None:
        return db.scalar(
            select(Expense).where(Expense.id == expense_id).with_for_update(of=Expense)
        )

    @staticmethod
    def next_expense_number(db: Session, expense_date: date) -> str:
        return next_governed_document_number(
            db,
            document_type="EXPENSE",
            default_prefix="EXP",
            entry_date=expense_date,
            table_model=Expense,
            column_attr=Expense.expense_number,
            padding=4,
        )

    @staticmethod
    def next_payment_number(db: Session, payment_date: date) -> str:
        return next_governed_document_number(
            db,
            document_type="EXPENSE_PAYMENT",
            default_prefix="EPAY",
            entry_date=payment_date,
            table_model=ExpensePayment,
            column_attr=ExpensePayment.payment_number,
            padding=4,
        )
