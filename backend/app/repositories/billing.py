"""Billing repository encapsulation for customers, invoices, deliveries, and receipts."""

from decimal import Decimal
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.billing import (
    Customer,
    CustomerReceipt,
    SalesDelivery,
    SalesInvoice,
    ShopSettings,
)
from app.models.inventory import BatchInventoryBalance, ProductBatch
from app.repositories import generate_next_code


class BillingRepository:
    """Data-access layer for ShopSettings, Customers, Invoices, Deliveries, and Receipts."""

    @staticmethod
    def get_shop_settings(db: Session, *, for_update: bool = False) -> ShopSettings:
        stmt = select(ShopSettings).limit(1)
        if for_update:
            stmt = stmt.with_for_update(of=ShopSettings)
        row = db.scalar(stmt)
        if row is None:
            row = ShopSettings()
            db.add(row)
            db.flush()
        return row

    @staticmethod
    def next_customer_code(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="CUST",
            table_model=Customer,
            column_attr=Customer.customer_code,
            padding=4,
        )

    @staticmethod
    def next_invoice_number(db: Session) -> str:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('seq_sales_invoice'))"))
        settings = BillingRepository.get_shop_settings(db, for_update=True)
        prefix = (settings.invoice_prefix or "INV").strip().upper()
        existing = list(
            db.scalars(
                select(SalesInvoice.invoice_number).where(
                    SalesInvoice.invoice_number.like(f"{prefix}-%")
                )
            ).all()
        )
        max_num = max(0, int(settings.next_invoice_number or 1) - 1)
        prefix_tok = f"{prefix}-"
        for code in existing:
            if isinstance(code, str) and code.startswith(prefix_tok):
                tail = code[len(prefix_tok) :]
                if tail.isdigit():
                    max_num = max(max_num, int(tail))
        next_num = max_num + 1
        settings.next_invoice_number = next_num + 1
        return f"{prefix}-{next_num:04d}"

    @staticmethod
    def next_delivery_number(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="DEL",
            table_model=SalesDelivery,
            column_attr=SalesDelivery.delivery_number,
            padding=4,
        )

    @staticmethod
    def next_receipt_number(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="REC",
            table_model=CustomerReceipt,
            column_attr=CustomerReceipt.receipt_number,
            padding=4,
        )

    @staticmethod
    def get_customer(db: Session, customer_id: uuid.UUID) -> Customer | None:
        return db.scalar(select(Customer).where(Customer.id == customer_id))

    @staticmethod
    def get_customer_outstanding(db: Session, customer_id: uuid.UUID) -> Decimal:
        val = db.scalar(
            select(func.coalesce(func.sum(SalesInvoice.outstanding_amount), Decimal("0.00"))).where(
                SalesInvoice.customer_id == customer_id,
                SalesInvoice.financial_status == "POSTED",
            )
        )
        return Decimal(val or "0.00")

    @staticmethod
    def get_invoice(db: Session, invoice_id: uuid.UUID) -> SalesInvoice | None:
        return db.scalar(select(SalesInvoice).where(SalesInvoice.id == invoice_id))

    @staticmethod
    def get_invoice_for_update(db: Session, invoice_id: uuid.UUID) -> SalesInvoice | None:
        return db.scalar(
            select(SalesInvoice)
            .where(SalesInvoice.id == invoice_id)
            .with_for_update(of=SalesInvoice)
        )

    @staticmethod
    def get_receipt_for_update(db: Session, receipt_id: uuid.UUID) -> CustomerReceipt | None:
        return db.scalar(
            select(CustomerReceipt)
            .where(CustomerReceipt.id == receipt_id)
            .with_for_update(of=CustomerReceipt)
        )

    @staticmethod
    def lock_batches_fefo(
        db: Session,
        product_id: uuid.UUID,
    ) -> list[tuple[ProductBatch, BatchInventoryBalance]]:
        """Lock all active physical batches for a product ordered strictly by FEFO."""
        rows = db.execute(
            select(ProductBatch, BatchInventoryBalance)
            .join(BatchInventoryBalance, BatchInventoryBalance.batch_id == ProductBatch.id)
            .where(
                ProductBatch.product_id == product_id,
                ProductBatch.is_active.is_(True),
                (BatchInventoryBalance.quantity_on_hand - BatchInventoryBalance.reserved_quantity) > 0,
            )
            .order_by(
                ProductBatch.expiry_date.asc().nulls_last(),
                ProductBatch.created_at.asc(),
                ProductBatch.id.asc(),
            )
            .with_for_update(of=BatchInventoryBalance)
        ).all()
        return [(batch, bal) for batch, bal in rows]
