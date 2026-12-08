"""Inventory repository encapsulation for locking balances, batches, and history."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    SellingPriceHistory,
    StockMovement,
)


class InventoryRepository:
    """Data-access methods for products, balances, batches, and immutable stock movements."""

    @staticmethod
    def get_product(db: Session, product_id: uuid.UUID) -> Product | None:
        return db.scalar(select(Product).where(Product.id == product_id))

    @staticmethod
    def get_product_for_update(db: Session, product_id: uuid.UUID) -> Product | None:
        return db.scalar(
            select(Product).where(Product.id == product_id).with_for_update(of=Product)
        )

    @staticmethod
    def lock_balances_for_products(
        db: Session,
        product_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, InventoryBalance]:
        """Lock product inventory balances in ascending product_id order to prevent deadlocks."""
        ordered_ids = sorted(set(product_ids), key=str)
        rows = db.scalars(
            select(InventoryBalance)
            .where(InventoryBalance.product_id.in_(ordered_ids))
            .order_by(InventoryBalance.product_id.asc())
            .with_for_update(of=InventoryBalance)
        ).all()
        return {row.product_id: row for row in rows}

    @staticmethod
    def list_product_batches(db: Session, product_id: uuid.UUID) -> list[ProductBatch]:
        return list(
            db.scalars(
                select(ProductBatch)
                .where(ProductBatch.product_id == product_id)
                .order_by(ProductBatch.expiry_date.asc().nulls_last(), ProductBatch.created_at.desc())
            ).all()
        )

    @staticmethod
    def list_stock_movements(
        db: Session,
        product_id: uuid.UUID,
        *,
        limit: int = 50,
    ) -> list[StockMovement]:
        return list(
            db.scalars(
                select(StockMovement)
                .where(StockMovement.product_id == product_id)
                .order_by(StockMovement.created_at.desc())
                .limit(limit)
            ).all()
        )

    @staticmethod
    def list_selling_price_history(
        db: Session,
        product_id: uuid.UUID,
        *,
        limit: int = 50,
    ) -> list[SellingPriceHistory]:
        return list(
            db.scalars(
                select(SellingPriceHistory)
                .where(SellingPriceHistory.product_id == product_id)
                .order_by(SellingPriceHistory.created_at.desc())
                .limit(limit)
            ).all()
        )
