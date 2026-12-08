"""Purchasing repository encapsulation for suppliers, POs, and GRNs."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.purchasing import (
    GoodsReceiptNote,
    PurchaseOrder,
    Supplier,
    SupplierPriceHistory,
    SupplierProduct,
)
from app.repositories import generate_next_code


class PurchasingRepository:
    """Data-access layer for suppliers, supplier products, POs, and GRNs."""

    @staticmethod
    def next_supplier_code(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="SUP",
            table_model=Supplier,
            column_attr=Supplier.supplier_code,
            padding=4,
        )

    @staticmethod
    def next_po_number(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="PO",
            table_model=PurchaseOrder,
            column_attr=PurchaseOrder.po_number,
            padding=4,
        )

    @staticmethod
    def next_grn_number(db: Session) -> str:
        return generate_next_code(
            db,
            prefix="GRN",
            table_model=GoodsReceiptNote,
            column_attr=GoodsReceiptNote.grn_number,
            padding=4,
        )

    @staticmethod
    def get_supplier(db: Session, supplier_id: uuid.UUID) -> Supplier | None:
        return db.scalar(select(Supplier).where(Supplier.id == supplier_id))

    @staticmethod
    def get_po_for_update(db: Session, po_id: uuid.UUID) -> PurchaseOrder | None:
        return db.scalar(
            select(PurchaseOrder)
            .where(PurchaseOrder.id == po_id)
            .with_for_update(of=PurchaseOrder)
        )

    @staticmethod
    def list_supplier_products_for_product(
        db: Session,
        product_id: uuid.UUID,
    ) -> list[SupplierProduct]:
        return list(
            db.scalars(
                select(SupplierProduct)
                .where(SupplierProduct.product_id == product_id)
                .order_by(SupplierProduct.is_preferred.desc(), SupplierProduct.created_at.desc())
            ).all()
        )

    @staticmethod
    def list_supplier_price_history(
        db: Session,
        *,
        product_id: uuid.UUID | None = None,
        supplier_id: uuid.UUID | None = None,
        limit: int = 50,
    ) -> list[SupplierPriceHistory]:
        stmt = select(SupplierPriceHistory).order_by(SupplierPriceHistory.created_at.desc())
        if product_id is not None:
            stmt = stmt.where(SupplierPriceHistory.product_id == product_id)
        if supplier_id is not None:
            stmt = stmt.where(SupplierPriceHistory.supplier_id == supplier_id)
        return list(db.scalars(stmt.limit(limit)).all())
