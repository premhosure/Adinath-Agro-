"""Repository layer for sales returns, credit notes, and customer refunds."""

from datetime import date
from decimal import Decimal
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.billing import (
    CustomerRefund,
    SalesDelivery,
    SalesDeliveryItem,
    SalesInvoice,
    SalesReturn,
    SalesReturnItem,
)
from app.services.governance import next_governed_document_number


class SalesReturnRepository:
    """Data-access layer for sales_returns, sales_return_items, and customer_refunds."""

    @staticmethod
    def next_return_number(db: Session, return_date: date) -> str:
        return next_governed_document_number(
            db,
            document_type="SALES_RETURN",
            default_prefix="SR",
            entry_date=return_date,
            table_model=SalesReturn,
            column_attr=SalesReturn.return_number,
            padding=4,
        )

    @staticmethod
    def next_credit_note_number(db: Session, return_date: date) -> str:
        return next_governed_document_number(
            db,
            document_type="CREDIT_NOTE",
            default_prefix="CN",
            entry_date=return_date,
            table_model=SalesReturn,
            column_attr=SalesReturn.credit_note_number,
            padding=4,
        )

    @staticmethod
    def next_refund_number(db: Session, refund_date: date) -> str:
        return next_governed_document_number(
            db,
            document_type="CUSTOMER_REFUND",
            default_prefix="RF",
            entry_date=refund_date,
            table_model=CustomerRefund,
            column_attr=CustomerRefund.refund_number,
            padding=4,
        )

    @staticmethod
    def get_return(db: Session, return_id: uuid.UUID) -> SalesReturn | None:
        return db.scalar(select(SalesReturn).where(SalesReturn.id == return_id))

    @staticmethod
    def get_return_for_update(db: Session, return_id: uuid.UUID) -> SalesReturn | None:
        return db.scalar(
            select(SalesReturn).where(SalesReturn.id == return_id).with_for_update(of=SalesReturn)
        )

    @staticmethod
    def get_posted_returned_base_qty_by_item(
        db: Session,
        invoice_id: uuid.UUID,
        *,
        exclude_return_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, Decimal]:
        stmt = (
            select(
                SalesReturnItem.invoice_item_id,
                func.coalesce(func.sum(SalesReturnItem.return_base_qty), Decimal("0.000")),
            )
            .join(SalesReturn, SalesReturn.id == SalesReturnItem.sales_return_id)
            .where(
                SalesReturn.invoice_id == invoice_id,
                SalesReturn.status == "POSTED",
            )
        )
        if exclude_return_id is not None:
            stmt = stmt.where(SalesReturn.id != exclude_return_id)
        rows = db.execute(stmt.group_by(SalesReturnItem.invoice_item_id)).all()
        return {row[0]: Decimal(row[1] or "0.000") for row in rows}

    @staticmethod
    def get_posted_returned_base_qty_by_item_batch(
        db: Session,
        invoice_id: uuid.UUID,
        *,
        exclude_return_id: uuid.UUID | None = None,
    ) -> dict[tuple[uuid.UUID, uuid.UUID | None], Decimal]:
        stmt = (
            select(
                SalesReturnItem.invoice_item_id,
                SalesReturnItem.batch_id,
                func.coalesce(func.sum(SalesReturnItem.return_base_qty), Decimal("0.000")),
            )
            .join(SalesReturn, SalesReturn.id == SalesReturnItem.sales_return_id)
            .where(
                SalesReturn.invoice_id == invoice_id,
                SalesReturn.status == "POSTED",
            )
        )
        if exclude_return_id is not None:
            stmt = stmt.where(SalesReturn.id != exclude_return_id)
        rows = db.execute(
            stmt.group_by(SalesReturnItem.invoice_item_id, SalesReturnItem.batch_id)
        ).all()
        return {(row[0], row[1]): Decimal(row[2] or "0.000") for row in rows}

    @staticmethod
    def get_delivered_batches_by_item(
        db: Session, invoice_id: uuid.UUID
    ) -> dict[uuid.UUID, list[dict[str, object]]]:
        rows = db.execute(
            select(
                SalesDeliveryItem.invoice_item_id,
                SalesDeliveryItem.batch_id,
                SalesDeliveryItem.batch_number,
                SalesDeliveryItem.expiry_date,
                func.coalesce(func.sum(SalesDeliveryItem.delivered_base_qty), Decimal("0.000")),
                func.coalesce(func.sum(SalesDeliveryItem.cogs_value), Decimal("0.00")),
            )
            .join(SalesDelivery, SalesDelivery.id == SalesDeliveryItem.delivery_id)
            .where(SalesDelivery.invoice_id == invoice_id, SalesDelivery.status == "POSTED")
            .group_by(
                SalesDeliveryItem.invoice_item_id,
                SalesDeliveryItem.batch_id,
                SalesDeliveryItem.batch_number,
                SalesDeliveryItem.expiry_date,
            )
        ).all()

        result: dict[uuid.UUID, list[dict[str, object]]] = {}
        for inv_item_id, batch_id, batch_num, exp_date, del_qty, cogs_val in rows:
            qty_dec = Decimal(del_qty or "0.000")
            cogs_dec = Decimal(cogs_val or "0.00")
            avg_cost = (cogs_dec / qty_dec) if qty_dec > 0 else Decimal("0.0000")
            result.setdefault(inv_item_id, []).append(
                {
                    "batch_id": batch_id,
                    "batch_number": batch_num,
                    "expiry_date": exp_date,
                    "delivered_base_qty": qty_dec,
                    "wac_unit_cost": avg_cost,
                }
            )
        return result

    @staticmethod
    def get_invoice_for_update(db: Session, invoice_id: uuid.UUID) -> SalesInvoice | None:
        return db.scalar(
            select(SalesInvoice).where(SalesInvoice.id == invoice_id).with_for_update(of=SalesInvoice)
        )
