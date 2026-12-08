"""Pydantic schemas for single-store product categories, UOM conversions, and inventory items."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _validate_uom_pair(
    *,
    role_label: str,
    uom_name: str | None,
    factor: Decimal | None,
    base_uom: str,
) -> tuple[str | None, Decimal | None]:
    cleaned_uom = _clean_optional_str(uom_name)
    cleaned_base = base_uom.strip().lower()

    if cleaned_uom is None:
        if factor is not None:
            raise ValueError(
                f"{role_label}_uom is required when {role_label}_uom_factor is provided."
            )
        return None, None

    if cleaned_uom.lower() == cleaned_base:
        if factor is not None and factor != Decimal("1"):
            raise ValueError(
                f"{role_label}_uom_factor must equal 1 when {role_label}_uom matches base_uom."
            )
        return cleaned_uom, Decimal("1.000000")

    if factor is None or factor <= Decimal("0"):
        raise ValueError(
            f"{role_label}_uom_factor (> 0) is required when {role_label}_uom differs from base_uom."
        )
    return cleaned_uom, factor


class ProductCategoryCreate(BaseModel):
    """Create a product category."""

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_name(self) -> "ProductCategoryCreate":
        if not self.name.strip():
            raise ValueError("Category name cannot be blank.")
        return self


class ProductCategoryUpdate(BaseModel):
    """Update an existing product category."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_name(self) -> "ProductCategoryUpdate":
        if self.name is not None and not self.name.strip():
            raise ValueError("Category name cannot be blank.")
        return self


class ProductCategoryResponse(BaseModel):
    """Serialized product category."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    is_active: bool
    product_count: int = 0
    created_at: datetime
    updated_at: datetime


class ProductUomConversionResponse(BaseModel):
    """Product-specific UOM conversion factor to base inventory unit."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    uom_name: str
    factor_to_base: Decimal
    is_purchase_unit: bool
    is_sales_unit: bool
    is_active: bool


class ProductBase(BaseModel):
    """Shared validated product attributes."""

    sku: str = Field(min_length=1, max_length=64)
    barcode: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: uuid.UUID | None = None
    item_type: Literal["goods", "service"] = "goods"
    base_uom: str = Field(default="pcs", min_length=1, max_length=32)
    purchase_uom: str | None = Field(default=None, max_length=32)
    purchase_uom_factor: Decimal | None = Field(default=None, gt=Decimal("0"))
    sales_uom: str | None = Field(default=None, max_length=32)
    sales_uom_factor: Decimal | None = Field(default=None, gt=Decimal("0"))
    default_purchase_uom: str | None = Field(default=None, max_length=32)
    default_sales_uom: str | None = Field(default=None, max_length=32)
    track_batch: bool = False
    track_expiry: bool = False
    near_expiry_alert_days: int = Field(default=30, ge=0, le=3650)
    hsn_sac_code: str | None = Field(default=None, max_length=16)
    gst_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    cess_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    is_tax_inclusive: bool = False
    default_purchase_price: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    default_sale_price: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    mrp: Decimal | None = Field(default=None, ge=Decimal("0"))
    min_stock_level: Decimal = Field(default=Decimal("0.000"), ge=Decimal("0"))
    max_stock_level: Decimal | None = Field(default=None, ge=Decimal("0"))
    reorder_qty: Decimal = Field(default=Decimal("0.000"), ge=Decimal("0"))
    is_active: bool = True

    @model_validator(mode="after")
    def validate_product_rules(self) -> "ProductBase":
        """Enforce normalized strings, stock limits, batch/expiry dependency, and UOM conversions."""
        if not self.sku.strip():
            raise ValueError("SKU cannot be blank.")
        if not self.name.strip():
            raise ValueError("Product name cannot be blank.")
        if not self.base_uom.strip():
            raise ValueError("Base unit cannot be blank.")

        if (
            self.max_stock_level is not None
            and self.max_stock_level < self.min_stock_level
        ):
            raise ValueError("max_stock_level cannot be less than min_stock_level.")

        if self.track_expiry and not self.track_batch:
            raise ValueError("track_batch must be enabled when track_expiry is enabled.")

        p_uom, p_factor = _validate_uom_pair(
            role_label="purchase",
            uom_name=self.purchase_uom,
            factor=self.purchase_uom_factor,
            base_uom=self.base_uom,
        )
        s_uom, s_factor = _validate_uom_pair(
            role_label="sales",
            uom_name=self.sales_uom,
            factor=self.sales_uom_factor,
            base_uom=self.base_uom,
        )
        if p_uom and s_uom and p_uom.lower() == s_uom.lower() and p_factor != s_factor:
            raise ValueError(
                "Purchase and sales conversion factors must match when using the same unit name."
            )
        self.purchase_uom = p_uom
        self.purchase_uom_factor = p_factor
        self.sales_uom = s_uom
        self.sales_uom_factor = s_factor

        base_clean = self.base_uom.strip()
        allowed_purchase = {base_clean.lower()}
        if p_uom:
            allowed_purchase.add(p_uom.lower())
        def_p = _clean_optional_str(self.default_purchase_uom)
        if def_p and def_p.lower() not in allowed_purchase:
            raise ValueError("default_purchase_uom must match base_uom or purchase_uom.")
        self.default_purchase_uom = def_p or p_uom or base_clean

        allowed_sales = {base_clean.lower()}
        if s_uom:
            allowed_sales.add(s_uom.lower())
        def_s = _clean_optional_str(self.default_sales_uom)
        if def_s and def_s.lower() not in allowed_sales:
            raise ValueError("default_sales_uom must match base_uom or sales_uom.")
        self.default_sales_uom = def_s or s_uom or base_clean
        return self


class ProductCreate(ProductBase):
    """Payload to create a new product without fabricating opening stock."""

    model_config = ConfigDict(extra="forbid")


class ProductUpdate(BaseModel):
    """Payload to edit an existing product's details."""

    model_config = ConfigDict(extra="forbid")

    sku: str | None = Field(default=None, min_length=1, max_length=64)
    barcode: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: uuid.UUID | None = None
    item_type: Literal["goods", "service"] | None = None
    base_uom: str | None = Field(default=None, min_length=1, max_length=32)
    purchase_uom: str | None = Field(default=None, max_length=32)
    purchase_uom_factor: Decimal | None = Field(default=None, gt=Decimal("0"))
    sales_uom: str | None = Field(default=None, max_length=32)
    sales_uom_factor: Decimal | None = Field(default=None, gt=Decimal("0"))
    default_purchase_uom: str | None = Field(default=None, max_length=32)
    default_sales_uom: str | None = Field(default=None, max_length=32)
    price_change_reason: str | None = Field(default=None, max_length=255)
    track_batch: bool | None = None
    track_expiry: bool | None = None
    near_expiry_alert_days: int | None = Field(default=None, ge=0, le=3650)
    hsn_sac_code: str | None = Field(default=None, max_length=16)
    gst_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    cess_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    is_tax_inclusive: bool | None = None
    default_purchase_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    default_sale_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    mrp: Decimal | None = Field(default=None, ge=Decimal("0"))
    min_stock_level: Decimal | None = Field(default=None, ge=Decimal("0"))
    max_stock_level: Decimal | None = Field(default=None, ge=Decimal("0"))
    reorder_qty: Decimal | None = Field(default=None, ge=Decimal("0"))
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_partial_rules(self) -> "ProductUpdate":
        """Validate non-blank strings when provided on partial updates."""
        if self.sku is not None and not self.sku.strip():
            raise ValueError("SKU cannot be blank.")
        if self.name is not None and not self.name.strip():
            raise ValueError("Product name cannot be blank.")
        if self.base_uom is not None and not self.base_uom.strip():
            raise ValueError("Base unit cannot be blank.")
        if (
            self.min_stock_level is not None
            and self.max_stock_level is not None
            and self.max_stock_level < self.min_stock_level
        ):
            raise ValueError("max_stock_level cannot be less than min_stock_level.")
        if self.track_expiry is True and self.track_batch is False:
            raise ValueError("track_batch must be enabled when track_expiry is enabled.")
        return self


class ProductStatusUpdate(BaseModel):
    """Toggle a product's active status without deleting history."""

    is_active: bool


class ProductResponse(BaseModel):
    """Product record merged with category metadata, UOM conversions, and current stock balance."""

    id: uuid.UUID
    sku: str
    barcode: str | None
    name: str
    description: str | None = None
    category_id: uuid.UUID | None
    category_name: str | None
    item_type: str
    base_uom: str
    purchase_uom: str | None = None
    purchase_uom_factor: Decimal | None = None
    sales_uom: str | None = None
    sales_uom_factor: Decimal | None = None
    default_purchase_uom: str | None = None
    default_sales_uom: str | None = None
    uom_conversions: list[ProductUomConversionResponse] = []
    track_batch: bool
    track_expiry: bool
    near_expiry_alert_days: int
    hsn_sac_code: str | None
    gst_rate: Decimal
    cess_rate: Decimal
    is_tax_inclusive: bool
    default_purchase_price: Decimal
    default_sale_price: Decimal
    mrp: Decimal | None
    min_stock_level: Decimal
    max_stock_level: Decimal | None
    reorder_qty: Decimal
    is_active: bool
    quantity_on_hand: Decimal
    reserved_quantity: Decimal
    quarantined_quantity: Decimal = Decimal("0.000")
    damaged_quantity: Decimal = Decimal("0.000")
    weighted_avg_cost: Decimal
    total_inventory_value: Decimal
    stock_status: Literal["in_stock", "low_stock", "out_of_stock", "service"]
    created_at: datetime
    updated_at: datetime


class ProductListResponse(BaseModel):
    """Paginated list of products."""

    items: list[ProductResponse]
    total: int
    page: int
    page_size: int


class ProductBatchResponse(BaseModel):
    """Batch metadata paired with physical batch inventory balance."""

    id: uuid.UUID
    product_id: uuid.UUID
    batch_number: str
    manufacture_date: date | None
    expiry_date: date | None
    is_active: bool
    quantity_on_hand: Decimal
    reserved_quantity: Decimal
    quarantined_quantity: Decimal = Decimal("0.000")
    damaged_quantity: Decimal = Decimal("0.000")
    weighted_avg_cost: Decimal
    total_inventory_value: Decimal
    created_at: datetime


class StockMovementResponse(BaseModel):
    """Immutable inventory ledger record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    batch_id: uuid.UUID | None
    batch_number: str | None = None
    movement_type: str
    entered_qty: Decimal
    entered_uom: str
    uom_factor: Decimal
    quantity_delta: Decimal
    unit_cost: Decimal
    total_cost: Decimal
    balance_qty_after: Decimal
    wac_after: Decimal
    balance_value_after: Decimal
    reference_type: str
    reference_id: uuid.UUID
    reference_number: str
    notes: str | None
    created_at: datetime


class SellingPriceHistoryResponse(BaseModel):
    """Recorded catalog selling price or MRP change."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    old_selling_price: Decimal
    new_selling_price: Decimal
    old_mrp: Decimal | None
    new_mrp: Decimal | None
    reason: str | None
    changed_by_user_id: uuid.UUID
    created_at: datetime


class SupplierPriceHistoryItemResponse(BaseModel):
    """Supplier-specific historical purchase rate entry."""

    id: uuid.UUID
    supplier_id: uuid.UUID
    supplier_name: str
    uom_name: str
    purchase_price: Decimal
    source_type: str
    source_id: uuid.UUID | None
    created_at: datetime


class ProductPriceHistoryResponse(BaseModel):
    """Combined selling and supplier purchase price history for a product."""

    selling_history: list[SellingPriceHistoryResponse]
    supplier_history: list[SupplierPriceHistoryItemResponse]
