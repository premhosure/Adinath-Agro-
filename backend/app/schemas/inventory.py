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


class OpeningStockInput(BaseModel):
    """Optional governed opening stock captured during initial product creation."""

    model_config = ConfigDict(extra="forbid")

    quantity: Decimal = Field(gt=Decimal("0"))
    effective_date: date | None = None
    unit_cost: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    reference: str | None = Field(default=None, max_length=64)
    batch_number: str | None = Field(default=None, max_length=64)
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_opening_fields(self) -> "OpeningStockInput":
        self.reference = _clean_optional_str(self.reference)
        self.batch_number = _clean_optional_str(self.batch_number)
        return self


class ProductCreate(ProductBase):
    """Payload to create a new product with optional governed opening stock."""

    model_config = ConfigDict(extra="forbid")

    opening_stock: OpeningStockInput | None = None

    @model_validator(mode="after")
    def validate_opening_stock_rules(self) -> "ProductCreate":
        if self.opening_stock is None:
            return self
        if self.item_type == "service":
            raise ValueError("Service items cannot carry opening stock.")
        if self.track_batch and not self.opening_stock.batch_number:
            raise ValueError("Batch number is required for opening stock of a batch-tracked product.")
        if self.track_expiry:
            if self.opening_stock.expiry_date is None:
                raise ValueError("Expiry date is required for opening stock of an expiry-tracked product.")
            eff_date = self.opening_stock.effective_date or date.today()
            if self.opening_stock.expiry_date <= eff_date:
                raise ValueError("Opening stock expiry date must be after the effective date.")
        return self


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


class CatalogImportSourceRow(BaseModel):
    """Raw catalog row extracted from a PDF, CSV, or Excel price list."""

    source_serial_no: int = Field(ge=1)
    requested_sku: str | None = Field(default=None, max_length=64)
    original_description: str = Field(min_length=1, max_length=200)
    hsn_sac: str = Field(default="", max_length=16)
    gst_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100"))
    historical_qty: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    original_unit: str = Field(default="NOS", min_length=1, max_length=32)
    rate_incl_tax: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    rate_excl_tax: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    source_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    handwritten_selling_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    suggested_category: str | None = Field(default=None, max_length=120)
    is_tax_inclusive: bool = True
    validation_errors: list[str] = Field(default_factory=list)


class CatalogImportPreviewRequest(BaseModel):
    """Request payload for previewing catalog master import."""

    source: Literal["pdf_catalog_110", "custom"] = "pdf_catalog_110"
    source_document: str | None = Field(default=None, max_length=255)
    rows: list[CatalogImportSourceRow] | None = None


class CatalogImportCommitRequest(BaseModel):
    """Request payload for explicitly confirmed catalog master import commit."""

    source: Literal["pdf_catalog_110", "custom"] = "pdf_catalog_110"
    source_document: str | None = Field(default=None, max_length=255)
    rows: list[CatalogImportSourceRow] | None = None
    confirmed: bool = False
    include_review_rows: bool = True
    selected_serial_nos: list[int] | None = None


class CatalogImportPreviewRowResponse(BaseModel):
    """Detailed preview row comparing raw PDF extract against target Product master."""

    source_serial_no: int
    original_description: str
    hsn_sac: str
    gst_rate: Decimal
    historical_qty: Decimal
    original_unit: str
    rate_incl_tax: Decimal
    rate_excl_tax: Decimal
    source_amount: Decimal
    handwritten_selling_price: Decimal | None
    selling_price_blank: bool
    target_sku: str
    target_name: str
    target_category_name: str
    target_uom: str
    is_tax_inclusive: bool
    target_purchase_price: Decimal
    target_selling_price: Decimal | None
    opening_stock_qty: Decimal
    action: Literal["CREATE", "DUPLICATE", "SKIP_EXISTING", "INVALID"]
    review_required: bool
    review_reasons: list[str]
    invalid_reasons: list[str] = Field(default_factory=list)
    duplicate_of_serial_no: int | None = None
    duplicate_of_sku: str | None = None
    matched_existing_product_id: uuid.UUID | None = None
    matched_existing_sku: str | None = None
    matched_existing_name: str | None = None
    all_source_serial_nos: list[int]


class CatalogImportSummaryResponse(BaseModel):
    """Aggregate preview metrics prior to explicit user confirmation."""

    source_document: str
    total_rows: int
    valid_count: int
    to_create_count: int
    duplicate_count: int
    matched_existing_count: int
    review_required_count: int
    missing_selling_price_count: int
    invalid_count: int = 0
    new_clean_count: int = 0
    new_review_required_count: int = 0
    duplicate_details: list[str] = Field(default_factory=list)
    opening_stock_policy: str


class CatalogImportPreviewResponse(BaseModel):
    """Full catalog preview payload."""

    summary: CatalogImportSummaryResponse
    rows: list[CatalogImportPreviewRowResponse]


class CatalogImportCommitRowResult(BaseModel):
    """Per-row execution outcome during catalog import commit."""

    source_serial_no: int
    target_sku: str
    product_name: str
    product_id: uuid.UUID | None = None
    status: Literal[
        "CREATED",
        "SKIPPED_DUPLICATE",
        "SKIPPED_EXISTING",
        "SKIPPED_REVIEW",
        "SKIPPED_UNSELECTED",
        "SKIPPED_INVALID",
        "FAILED",
    ]
    review_required: bool
    opening_stock_qty: Decimal
    message: str


class CatalogImportCommitResponse(BaseModel):
    """Summary and row outcomes returned after confirmed catalog import commit."""

    source_document: str
    total_rows: int
    created_count: int
    skipped_duplicate_count: int
    skipped_existing_count: int
    skipped_review_count: int
    skipped_invalid_count: int = 0
    failed_count: int
    review_required_created_count: int
    results: list[CatalogImportCommitRowResult]


class CatalogImportHistoryItemResponse(BaseModel):
    """Preserved historical bulk import batch record."""

    id: uuid.UUID
    import_batch_id: str | None = None
    source_document: str
    total_rows: int
    created_count: int
    skipped_duplicate_count: int
    skipped_existing_count: int
    skipped_review_count: int
    skipped_invalid_count: int = 0
    failed_count: int
    review_required_created_count: int
    opening_stock_policy: str
    imported_by_user_id: uuid.UUID
    imported_by_name: str
    created_at: datetime


class CatalogImportHistoryResponse(BaseModel):
    """Paginated bulk import history list."""

    items: list[CatalogImportHistoryItemResponse]
    total: int
    page: int
    page_size: int


class LowStockProductItem(BaseModel):
    """Product at or below configured minimum stock threshold."""

    product_id: uuid.UUID
    sku: str
    name: str
    category_id: uuid.UUID | None
    category_name: str | None
    base_uom: str
    quantity_on_hand: Decimal
    reserved_quantity: Decimal
    available_quantity: Decimal
    min_stock_level: Decimal
    max_stock_level: Decimal | None
    reorder_qty: Decimal
    shortage_qty: Decimal
    suggested_order_qty: Decimal
    default_purchase_price: Decimal
    weighted_avg_cost: Decimal
    preferred_supplier_id: uuid.UUID | None = None
    preferred_supplier_name: str | None = None
    stock_status: str


class LowStockListResponse(BaseModel):
    """Filtered, paginated low-stock items."""

    items: list[LowStockProductItem]
    total: int
    page: int
    page_size: int


class ExpiryBatchItemResponse(BaseModel):
    """Physical batch with expiry status and stock valuation metrics."""

    batch_id: uuid.UUID
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    category_name: str | None
    base_uom: str
    batch_number: str
    manufacture_date: date | None
    expiry_date: date | None
    days_to_expiry: int | None
    expiry_status: Literal["EXPIRED", "NEAR_EXPIRY", "VALID", "NO_EXPIRY"]
    quantity_on_hand: Decimal
    reserved_quantity: Decimal
    quarantined_quantity: Decimal
    damaged_quantity: Decimal
    weighted_avg_cost: Decimal
    stock_value: Decimal
    track_expiry: bool
    is_active: bool


class ExpiryManagementResponse(BaseModel):
    """Batch-wise expiry summary counters and paginated rows."""

    within_days: int
    expired_batches_count: int
    near_expiry_batches_count: int
    valid_batches_count: int
    expired_stock_value: Decimal
    near_expiry_stock_value: Decimal
    items: list[ExpiryBatchItemResponse]
    total: int
    page: int
    page_size: int


class InventoryDashboardResponse(BaseModel):
    """Inventory command center KPIs and preview alerts."""

    total_active_products: int
    total_active_goods: int
    total_inactive_products: int
    total_inventory_valuation: Decimal
    total_stock_units: Decimal
    low_stock_count: int
    out_of_stock_count: int
    near_expiry_count: int
    expired_count: int
    pending_adjustments_count: int
    expiry_alert_days: int
    low_stock_preview: list[LowStockProductItem]
    expiring_batches_preview: list[ExpiryBatchItemResponse]


class StockHistoryItemResponse(BaseModel):
    """Immutable global stock ledger entry with before/after running balance."""

    id: uuid.UUID
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    batch_id: uuid.UUID | None
    batch_number: str | None
    movement_type: str
    entered_qty: Decimal
    entered_uom: str
    uom_factor: Decimal
    previous_balance: Decimal
    quantity_delta: Decimal
    resulting_balance: Decimal
    unit_cost: Decimal
    total_cost: Decimal
    wac_after: Decimal
    balance_value_after: Decimal
    reference_type: str
    reference_id: uuid.UUID
    reference_number: str
    notes: str | None
    created_by_user_id: uuid.UUID
    created_by_name: str
    created_at: datetime


class StockHistoryListResponse(BaseModel):
    """Paginated global stock history list."""

    items: list[StockHistoryItemResponse]
    total: int
    page: int
    page_size: int


class StockAdjustmentCreate(BaseModel):
    """Create a pending two-person stock adjustment request."""

    model_config = ConfigDict(extra="forbid")

    product_id: uuid.UUID
    adjustment_type: Literal["ADJUSTMENT_IN", "ADJUSTMENT_OUT"]
    entered_qty: Decimal = Field(gt=Decimal("0"))
    entered_uom: str | None = Field(default=None, max_length=32)
    unit_cost: Decimal | None = Field(default=None, ge=Decimal("0"))
    effective_date: date | None = None
    batch_id: uuid.UUID | None = None
    new_batch_number: str | None = Field(default=None, max_length=64)
    new_expiry_date: date | None = None
    reason: str = Field(min_length=3, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class StockAdjustmentReviewRequest(BaseModel):
    """Approval, rejection, or cancellation note payload."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)


class StockAdjustmentResponse(BaseModel):
    """Serialized stock adjustment voucher with two-person audit metadata."""

    id: uuid.UUID
    adjustment_number: str
    product_id: uuid.UUID
    product_sku: str
    product_name: str
    base_uom: str
    batch_id: uuid.UUID | None
    batch_number: str | None
    new_batch_number: str | None
    new_expiry_date: date | None
    adjustment_type: Literal["ADJUSTMENT_IN", "ADJUSTMENT_OUT"]
    entered_qty: Decimal
    entered_uom: str
    uom_factor: Decimal
    base_quantity: Decimal
    unit_cost: Decimal
    effective_date: date
    reason: str
    notes: str | None
    status: Literal["PENDING_APPROVAL", "APPROVED", "REJECTED", "CANCELLED"]
    approval_request_id: uuid.UUID | None
    requested_by_user_id: uuid.UUID
    requested_by_name: str
    reviewed_by_user_id: uuid.UUID | None
    reviewed_by_name: str | None
    review_note: str | None
    reviewed_at: datetime | None
    journal_entry_id: uuid.UUID | None
    journal_entry_number: str | None
    created_at: datetime


class StockAdjustmentListResponse(BaseModel):
    """Paginated stock adjustments list."""

    items: list[StockAdjustmentResponse]
    total: int
    page: int
    page_size: int
