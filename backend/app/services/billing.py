"""Billing services: ShopSettings, Customers, Invoices, Progressive FEFO Deliveries, and Receipts."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.accounting import BankAccount, BankTransaction
from app.models.auth import User
from app.models.billing import (
    Customer,
    CustomerReceipt,
    ReceiptAllocation,
    SalesDelivery,
    SalesDeliveryItem,
    SalesInvoice,
    SalesInvoiceItem,
    SalesReturn,
    ShopSettings,
)
from app.models.governance import AuditLog
from app.models.inventory import (
    BatchInventoryBalance,
    InventoryBalance,
    Product,
    ProductBatch,
    StockMovement,
)
from app.repositories.accounting import AccountingRepository
from app.repositories.billing import BillingRepository
from app.repositories.inventory import InventoryRepository
from app.schemas.billing import (
    BillingProductSearchItem,
    ConfirmReceiptSettlementRequest,
    CustomerCreate,
    CustomerHistoryResponse,
    CustomerListResponse,
    CustomerReceiptAllocateRequest,
    CustomerReceiptCreate,
    CustomerReceiptListResponse,
    CustomerReceiptResponse,
    CustomerResponse,
    CustomerUpdate,
    InvoiceItemInput,
    InvoicePrintResponse,
    ReceiptAllocationResponse,
    SalesDeliveryCreate,
    SalesDeliveryItemResponse,
    SalesDeliveryResponse,
    SalesInvoiceCreate,
    SalesInvoiceItemResponse,
    SalesInvoiceListResponse,
    SalesInvoicePostRequest,
    SalesInvoiceResponse,
    SalesInvoiceReverseRequest,
    SalesInvoiceUpdate,
    ShopSettingsResponse,
    ShopSettingsUpdate,
    SplitPaymentCreate,
)
from app.services.accounting import (
    post_advance_allocation_journal,
    post_customer_receipt_journal,
    post_delivery_cogs_journal,
    post_sales_invoice_journal,
    reverse_journal_internal,
)
from app.services.auth import get_user_permissions, get_user_roles
from app.services.governance import validate_open_posting_date
from app.services.idempotency import mark_idempotency_completed, reserve_idempotency_key
from app.services.settings_validation import (
    inspect_invoice_sequence_status,
    validate_shop_gst_pair,
    validate_transaction_posting_config,
)

_ZERO_Q2 = Decimal("0.00")
_ZERO_Q3 = Decimal("0.000")
_ZERO_Q4 = Decimal("0.0000")
_HUNDRED = Decimal("100")

_ONES = (
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
)
_TENS = (
    "",
    "",
    "Twenty",
    "Thirty",
    "Forty",
    "Fifty",
    "Sixty",
    "Seventy",
    "Eighty",
    "Ninety",
)


def _q2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _two_digit_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens = _TENS[n // 10]
    ones = _ONES[n % 10]
    return f"{tens} {ones}".strip()


def _integer_to_indian_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts: list[str] = []
    crores = n // 10_000_000
    n %= 10_000_000
    lakhs = n // 100_000
    n %= 100_000
    thousands = n // 1_000
    n %= 1_000
    hundreds = n // 100
    rem = n % 100

    if crores > 0:
        parts.append(f"{_integer_to_indian_words(crores)} Crore")
    if lakhs > 0:
        parts.append(f"{_two_digit_words(lakhs)} Lakh")
    if thousands > 0:
        parts.append(f"{_two_digit_words(thousands)} Thousand")
    if hundreds > 0:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rem > 0:
        parts.append(_two_digit_words(rem))
    return " ".join(part for part in parts if part).strip()


def amount_to_indian_words(amount: Decimal) -> str:
    """Convert a monetary Decimal amount into Indian Rupees & Paise words."""
    quantized = _q2(amount)
    if quantized < _ZERO_Q2:
        quantized = abs(quantized)
    rupees = int(quantized)
    paise = int(((quantized - Decimal(rupees)) * _HUNDRED).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    rupee_words = _integer_to_indian_words(rupees)
    if paise > 0:
        paise_words = _two_digit_words(paise)
        return f"Rupees {rupee_words} and {paise_words} Paise Only."
    return f"Rupees {rupee_words} Only."


def _has_permission(db: Session, user: User, module: str, action: str) -> bool:
    roles = set(get_user_roles(db, user.id))
    if "owner" in roles or "admin" in roles:
        return True
    perms = get_user_permissions(db, user.id)
    return f"{module.strip().lower()}:{action.strip().lower()}" in perms


def _resolve_sales_uom(
    product: Product,
    requested_uom: str | None,
) -> tuple[str, Decimal]:
    """Resolve entered sales UOM and conversion factor against the product's UOM config."""
    uom_clean = (
        requested_uom.strip()
        if requested_uom and requested_uom.strip()
        else (product.default_sales_uom or product.base_uom)
    )
    if uom_clean.lower() == product.base_uom.strip().lower():
        return product.base_uom, Decimal("1.000000")

    for conv in product.uom_conversions:
        if conv.is_active and conv.uom_name.strip().lower() == uom_clean.lower():
            return conv.uom_name, conv.factor_to_base

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            f"Sales unit '{uom_clean}' is not configured on product '{product.name}' "
            f"(base unit: {product.base_uom})."
        ),
    )


def _compute_uom_options(product: Product) -> tuple[str | None, Decimal | None, list[dict[str, object]]]:
    options: list[dict[str, object]] = [
        {
            "uom_name": product.base_uom,
            "factor_to_base": Decimal("1.000000"),
            "is_base": True,
        }
    ]
    sales_uom: str | None = product.default_sales_uom
    sales_uom_factor: Decimal | None = Decimal("1.000000") if (
        sales_uom is None or sales_uom.strip().lower() == product.base_uom.strip().lower()
    ) else None

    for conv in product.uom_conversions:
        if conv.is_active:
            options.append(
                {
                    "uom_name": conv.uom_name,
                    "factor_to_base": conv.factor_to_base,
                    "is_base": False,
                }
            )
            if sales_uom and conv.uom_name.strip().lower() == sales_uom.strip().lower():
                sales_uom_factor = conv.factor_to_base

    return sales_uom, sales_uom_factor, options


# ---------------------------------------------------------------------------
# Shop & Invoice Settings
# ---------------------------------------------------------------------------


def get_shop_settings(db: Session) -> ShopSettingsResponse:
    row = BillingRepository.get_shop_settings(db)
    db.commit()
    return ShopSettingsResponse.model_validate(row)


def update_shop_settings(
    db: Session,
    *,
    payload: ShopSettingsUpdate,
    current_user: User,
) -> ShopSettingsResponse:
    row = BillingRepository.get_shop_settings(db, for_update=True)
    changes = payload.model_dump(exclude_unset=True)
    before = {
        "shop_name": row.shop_name,
        "gstin": row.gstin,
        "state_code": row.state_code,
        "invoice_prefix": row.invoice_prefix,
        "next_invoice_number": row.next_invoice_number,
        "enable_round_off": row.enable_round_off,
    }
    normalized_changes: dict[str, object] = {}
    for key, val in changes.items():
        if isinstance(val, str):
            val = val.strip() if val.strip() else None
        if key == "invoice_prefix" and isinstance(val, str):
            val = val.upper()
        if key == "gstin" and isinstance(val, str):
            val = val.upper()
        if key == "currency_code":
            if val is None or str(val).upper() != "INR":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Store currency must be INR.",
                )
            val = "INR"
        if key in {
            "shop_name",
            "financial_year_label",
            "invoice_prefix",
            "next_invoice_number",
            "print_size",
            "print_format",
            "enable_round_off",
        } and val is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Field '{key}' cannot be cleared or null.",
            )
        normalized_changes[key] = val

    cand_gstin = normalized_changes["gstin"] if "gstin" in normalized_changes else row.gstin
    cand_state = normalized_changes["state_code"] if "state_code" in normalized_changes else row.state_code
    if "gstin" in normalized_changes or "state_code" in normalized_changes:
        try:
            norm_gstin, norm_state = validate_shop_gst_pair(cand_gstin, cand_state)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
    else:
        norm_gstin, norm_state = cand_gstin, cand_state

    if "invoice_prefix" in normalized_changes or "next_invoice_number" in normalized_changes:
        eff_prefix = str(normalized_changes.get("invoice_prefix", row.invoice_prefix) or "INV").strip().upper()
        eff_next = int(normalized_changes.get("next_invoice_number", row.next_invoice_number) or 1)
        max_seq, max_code, exact_dup = inspect_invoice_sequence_status(db, eff_prefix, eff_next)
        if exact_dup is not None or eff_next <= max_seq:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Next invoice number {eff_next} for prefix '{eff_prefix}' conflicts with existing invoice "
                    f"{exact_dup or max_code}. Set next number to at least {max_seq + 1} to prevent duplicates."
                ),
            )

    for key, val in normalized_changes.items():
        setattr(row, key, val)
    row.gstin = norm_gstin
    row.state_code = norm_state

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SHOP_SETTINGS_UPDATED",
            entity_type="shop_settings",
            entity_id=row.id,
            before_data=before,
            after_data={
                "shop_name": row.shop_name,
                "gstin": row.gstin,
                "state_code": row.state_code,
                "invoice_prefix": row.invoice_prefix,
                "next_invoice_number": row.next_invoice_number,
                "enable_round_off": row.enable_round_off,
            },
        )
    )
    db.commit()
    db.refresh(row)
    return ShopSettingsResponse.model_validate(row)


# ---------------------------------------------------------------------------
# Customer Management
# ---------------------------------------------------------------------------


def _serialize_customer(
    db: Session,
    customer: Customer,
    *,
    outstanding_map: dict[uuid.UUID, Decimal] | None = None,
    advance_map: dict[uuid.UUID, Decimal] | None = None,
) -> CustomerResponse:
    if outstanding_map is not None:
        outstanding = outstanding_map.get(customer.id, _ZERO_Q2)
    else:
        outstanding = BillingRepository.get_customer_outstanding(db, customer.id)

    if advance_map is not None:
        advance = advance_map.get(customer.id, _ZERO_Q2)
    else:
        advance_val = db.scalar(
            select(func.coalesce(func.sum(CustomerReceipt.unallocated_amount), _ZERO_Q2)).where(
                CustomerReceipt.customer_id == customer.id,
                CustomerReceipt.settlement_status == "CONFIRMED",
            )
        )
        advance = _q2(Decimal(advance_val or "0.00"))

    return CustomerResponse(
        id=customer.id,
        customer_code=customer.customer_code,
        name=customer.name,
        phone=customer.phone,
        email=customer.email,
        address=customer.address,
        business_name=customer.business_name,
        gstin=customer.gstin,
        state_code=customer.state_code,
        customer_category=customer.customer_category,
        credit_limit=_q2(customer.credit_limit),
        payment_terms=customer.payment_terms,
        is_active=customer.is_active,
        outstanding_balance=_q2(outstanding),
        unallocated_advance=advance,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
    )


def list_customers(
    db: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 25,
) -> CustomerListResponse:
    stmt = select(Customer)
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Customer.name.ilike(term),
                Customer.customer_code.ilike(term),
                Customer.phone.ilike(term),
                Customer.business_name.ilike(term),
                Customer.gstin.ilike(term),
            )
        )
    if category and category.strip():
        stmt = stmt.where(Customer.customer_category == category.strip().upper())
    if is_active is not None:
        stmt = stmt.where(Customer.is_active.is_(is_active))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(Customer.name.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    cust_ids = [c.id for c in rows]
    outstanding_map: dict[uuid.UUID, Decimal] = {}
    advance_map: dict[uuid.UUID, Decimal] = {}
    if cust_ids:
        out_rows = db.execute(
            select(
                SalesInvoice.customer_id,
                func.coalesce(func.sum(SalesInvoice.outstanding_amount), _ZERO_Q2),
            )
            .where(
                SalesInvoice.customer_id.in_(cust_ids),
                SalesInvoice.financial_status == "POSTED",
            )
            .group_by(SalesInvoice.customer_id)
        ).all()
        outstanding_map = {cid: _q2(val) for cid, val in out_rows}

        adv_rows = db.execute(
            select(
                CustomerReceipt.customer_id,
                func.coalesce(func.sum(CustomerReceipt.unallocated_amount), _ZERO_Q2),
            )
            .where(
                CustomerReceipt.customer_id.in_(cust_ids),
                CustomerReceipt.settlement_status == "CONFIRMED",
            )
            .group_by(CustomerReceipt.customer_id)
        ).all()
        advance_map = {cid: _q2(val) for cid, val in adv_rows}

    return CustomerListResponse(
        items=[
            _serialize_customer(db, row, outstanding_map=outstanding_map, advance_map=advance_map)
            for row in rows
        ],
        total=int(total),
        page=page,
        page_size=page_size,
    )


def get_customer(db: Session, *, customer_id: uuid.UUID) -> CustomerResponse:
    customer = BillingRepository.get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    return _serialize_customer(db, customer)


def create_customer(
    db: Session,
    *,
    payload: CustomerCreate,
    current_user: User,
) -> CustomerResponse:
    code = (
        payload.customer_code.strip().upper()
        if payload.customer_code and payload.customer_code.strip()
        else BillingRepository.next_customer_code(db)
    )
    customer = Customer(
        customer_code=code,
        name=payload.name.strip(),
        phone=payload.phone.strip() if payload.phone and payload.phone.strip() else None,
        email=str(payload.email).strip().lower() if payload.email else None,
        address=payload.address.strip() if payload.address and payload.address.strip() else None,
        business_name=(
            payload.business_name.strip()
            if payload.business_name and payload.business_name.strip()
            else None
        ),
        gstin=payload.gstin,
        state_code=payload.state_code,
        customer_category=payload.customer_category.strip().upper(),
        credit_limit=_q2(payload.credit_limit),
        payment_terms=(
            payload.payment_terms.strip()
            if payload.payment_terms and payload.payment_terms.strip()
            else None
        ),
        is_active=payload.is_active,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(customer)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with this customer code or GSTIN already exists.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_CREATED",
            entity_type="customers",
            entity_id=customer.id,
            after_data={
                "customer_code": customer.customer_code,
                "name": customer.name,
                "gstin": customer.gstin,
                "credit_limit": str(customer.credit_limit),
            },
        )
    )
    db.commit()
    db.refresh(customer)
    return _serialize_customer(db, customer)


def update_customer(
    db: Session,
    *,
    customer_id: uuid.UUID,
    payload: CustomerUpdate,
    current_user: User,
) -> CustomerResponse:
    customer = BillingRepository.get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")

    before = {
        "name": customer.name,
        "gstin": customer.gstin,
        "credit_limit": str(customer.credit_limit),
        "is_active": customer.is_active,
    }
    updates = payload.model_dump(exclude_unset=True)
    for key, val in updates.items():
        if key == "email":
            val = str(val).strip().lower() if val else None
        elif key == "credit_limit" and val is not None:
            val = _q2(val)
        elif key == "customer_category" and isinstance(val, str):
            val = val.strip().upper()
        elif isinstance(val, str):
            val = val.strip() if val.strip() else None
        setattr(customer, key, val)

    customer.updated_by_user_id = current_user.id
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another customer already uses this GSTIN.",
        ) from exc

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_UPDATED",
            entity_type="customers",
            entity_id=customer.id,
            before_data=before,
            after_data={
                "name": customer.name,
                "gstin": customer.gstin,
                "credit_limit": str(customer.credit_limit),
                "is_active": customer.is_active,
            },
        )
    )
    db.commit()
    db.refresh(customer)
    return _serialize_customer(db, customer)


def get_customer_history(db: Session, *, customer_id: uuid.UUID) -> CustomerHistoryResponse:
    cust_resp = get_customer(db, customer_id=customer_id)
    invoices = list(
        db.scalars(
            select(SalesInvoice)
            .where(SalesInvoice.customer_id == customer_id)
            .order_by(SalesInvoice.invoice_date.desc(), SalesInvoice.created_at.desc())
            .limit(100)
        ).all()
    )
    receipts = list(
        db.scalars(
            select(CustomerReceipt)
            .where(CustomerReceipt.customer_id == customer_id)
            .order_by(CustomerReceipt.receipt_date.desc(), CustomerReceipt.created_at.desc())
            .limit(100)
        ).all()
    )
    return CustomerHistoryResponse(
        customer=cust_resp,
        invoices=[serialize_invoice(inv) for inv in invoices],
        receipts=[serialize_receipt(rec) for rec in receipts],
    )


# ---------------------------------------------------------------------------
# Product Search for Billing
# ---------------------------------------------------------------------------


def search_billing_products(
    db: Session,
    *,
    q: str | None = None,
    limit: int = 30,
) -> list[BillingProductSearchItem]:
    stmt = (
        select(Product, InventoryBalance)
        .outerjoin(InventoryBalance, InventoryBalance.product_id == Product.id)
        .where(Product.is_active.is_(True))
    )
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(Product.name.ilike(term), Product.sku.ilike(term)))

    rows = db.execute(stmt.order_by(Product.name.asc()).limit(limit)).all()
    today = date.today()
    exp_prod_ids = [p.id for p, _ in rows if p.track_expiry]
    expired_map: dict[uuid.UUID, Decimal] = {}
    if exp_prod_ids:
        exp_rows = db.execute(
            select(ProductBatch.product_id, func.coalesce(func.sum(BatchInventoryBalance.quantity_on_hand), 0))
            .join(BatchInventoryBalance, BatchInventoryBalance.batch_id == ProductBatch.id)
            .where(
                ProductBatch.product_id.in_(exp_prod_ids),
                ProductBatch.expiry_date.is_not(None),
                ProductBatch.expiry_date <= today,
                BatchInventoryBalance.quantity_on_hand > 0,
            )
            .group_by(ProductBatch.product_id)
        ).all()
        for pid, eqty in exp_rows:
            expired_map[pid] = _q3(Decimal(str(eqty or 0)))

    results: list[BillingProductSearchItem] = []
    for product, inv_bal in rows:
        sales_uom, sales_uom_factor, uom_options = _compute_uom_options(product)
        on_hand = _q3(inv_bal.quantity_on_hand) if inv_bal else _ZERO_Q3
        exp_qty = expired_map.get(product.id, _ZERO_Q3)
        sellable_qty = _q3(max(_ZERO_Q3, on_hand - exp_qty))
        results.append(
            BillingProductSearchItem(
                id=product.id,
                sku=product.sku,
                name=product.name,
                hsn_sac_code=product.hsn_sac_code,
                base_uom=product.base_uom,
                default_sales_uom=product.default_sales_uom or product.base_uom,
                sales_uom=sales_uom,
                sales_uom_factor=sales_uom_factor,
                uom_options=uom_options,
                default_sale_price=_q4(product.default_sale_price),
                gst_rate=_q2(product.gst_rate),
                is_tax_inclusive=product.is_tax_inclusive,
                quantity_on_hand=on_hand,
                expired_quantity=exp_qty,
                sellable_quantity=sellable_qty,
                track_batch=product.track_batch,
                track_expiry=product.track_expiry,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Invoice Serialization & Line Computation
# ---------------------------------------------------------------------------


def serialize_invoice(inv: SalesInvoice) -> SalesInvoiceResponse:
    return SalesInvoiceResponse(
        id=inv.id,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        due_date=inv.due_date,
        customer_id=inv.customer_id,
        customer_name_snapshot=inv.customer_name_snapshot,
        customer_phone_snapshot=inv.customer_phone_snapshot,
        customer_gstin_snapshot=inv.customer_gstin_snapshot,
        customer_state_code_snapshot=inv.customer_state_code_snapshot,
        customer_address_snapshot=inv.customer_address_snapshot,
        store_state_code_snapshot=inv.store_state_code_snapshot,
        place_of_supply_state_code=inv.place_of_supply_state_code,
        supply_type=inv.supply_type,
        financial_status=inv.financial_status,
        payment_status=inv.payment_status,
        delivery_status=inv.delivery_status,
        subtotal_taxable=_q2(inv.subtotal_taxable),
        item_discount_total=_q2(inv.item_discount_total),
        invoice_discount_amount=_q2(inv.invoice_discount_amount),
        taxable_after_discount=_q2(inv.taxable_after_discount),
        cgst_total=_q2(inv.cgst_total),
        sgst_total=_q2(inv.sgst_total),
        igst_total=_q2(inv.igst_total),
        tax_total=_q2(inv.tax_total),
        round_off_amount=_q2(inv.round_off_amount),
        grand_total=_q2(inv.grand_total),
        amount_received=_q2(inv.amount_received),
        credit_note_applied=_q2(inv.credit_note_applied),
        outstanding_amount=_q2(inv.outstanding_amount),
        amount_in_words=inv.amount_in_words,
        override_credit_limit=inv.override_credit_limit,
        journal_entry_id=inv.journal_entry_id,
        reversal_of_invoice_id=inv.reversal_of_invoice_id,
        reversed_by_invoice_id=inv.reversed_by_invoice_id,
        reversal_reason=inv.reversal_reason,
        notes=inv.notes,
        posted_at=inv.posted_at,
        created_at=inv.created_at,
        items=[
            SalesInvoiceItemResponse(
                id=item.id,
                line_number=item.line_number,
                product_id=item.product_id,
                product_sku_snapshot=item.product_sku_snapshot,
                product_name_snapshot=item.product_name_snapshot,
                product_description_snapshot=item.product_description_snapshot,
                hsn_sac_code_snapshot=item.hsn_sac_code_snapshot,
                base_uom_snapshot=item.base_uom_snapshot,
                entered_uom=item.entered_uom,
                uom_factor=item.uom_factor,
                quantity=_q3(item.quantity),
                base_quantity=_q3(item.base_quantity),
                delivered_base_quantity=_q3(item.delivered_base_quantity),
                pending_base_quantity=_q3(item.base_quantity - item.delivered_base_quantity),
                catalog_unit_price=_q4(item.catalog_unit_price),
                unit_price=_q4(item.unit_price),
                discount_amount=_q2(item.discount_amount),
                invoice_discount_allocated=_q2(item.invoice_discount_allocated),
                gst_rate=_q2(item.gst_rate),
                is_tax_inclusive=item.is_tax_inclusive,
                taxable_amount=_q2(item.taxable_amount),
                cgst_rate=_q2(item.cgst_rate),
                cgst_amount=_q2(item.cgst_amount),
                sgst_rate=_q2(item.sgst_rate),
                sgst_amount=_q2(item.sgst_amount),
                igst_rate=_q2(item.igst_rate),
                igst_amount=_q2(item.igst_amount),
                tax_amount=_q2(item.tax_amount),
                line_total=_q2(item.line_total),
            )
            for item in inv.items
        ],
    )


def _build_invoice_lines(
    db: Session,
    *,
    items_in: list[InvoiceItemInput],
    invoice_discount_amount: Decimal,
    supply_type: str,
    apply_round_off: bool,
    current_user: User,
) -> tuple[list[dict[str, object]], dict[str, Decimal | str]]:
    """Compute line snapshots, permission checks, item & invoice discounts, GST breakup, and round-off."""
    product_ids = [item.product_id for item in items_in]
    products_map = {
        p.id: p
        for p in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    }
    if len(products_map) != len(set(product_ids)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more products were not found.")

    inv_disc_total_req = _q2(invoice_discount_amount)
    has_any_discount = inv_disc_total_req > _ZERO_Q2 or any(
        _q2(it.discount_amount) > _ZERO_Q2 for it in items_in
    )
    if has_any_discount and not _has_permission(db, current_user, "billing", "override_discount"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:override_discount' is required to apply discounts.",
        )

    staged: list[dict[str, object]] = []
    for idx, line_in in enumerate(items_in, start=1):
        product = products_map[line_in.product_id]
        if not product.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Product '{product.name}' is inactive and cannot be billed.",
            )

        entered_uom, uom_factor = _resolve_sales_uom(product, line_in.entered_uom)
        qty = _q3(line_in.quantity)
        base_qty = _q3(qty * uom_factor)
        if base_qty <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Quantity in base unit for '{product.name}' must be positive.",
            )

        catalog_price = _q4(Decimal(product.default_sale_price) * Decimal(uom_factor))
        entered_price = _q4(line_in.unit_price) if line_in.unit_price is not None else catalog_price
        if abs(entered_price - catalog_price) > Decimal("0.0001"):
            if not _has_permission(db, current_user, "billing", "override_price"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Permission 'billing:override_price' is required to edit selling prices.",
                )

        gross_line = _q2(entered_price * qty)
        item_disc = _q2(line_in.discount_amount)
        if item_disc > gross_line:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Discount (Rs. {item_disc}) exceeds line amount (Rs. {gross_line}) on '{product.name}'.",
            )

        net_line = _q2(gross_line - item_disc)
        gst_rate = _q2(line_in.gst_rate) if line_in.gst_rate is not None else _q2(product.gst_rate)
        is_inclusive = (
            bool(line_in.is_tax_inclusive)
            if line_in.is_tax_inclusive is not None
            else bool(product.is_tax_inclusive)
        )

        if is_inclusive and gst_rate > _ZERO_Q2:
            base_before_inv_disc = _q2(net_line / (Decimal("1") + (gst_rate / _HUNDRED)))
        else:
            base_before_inv_disc = net_line

        staged.append(
            {
                "line_number": idx,
                "product": product,
                "entered_uom": entered_uom,
                "uom_factor": uom_factor,
                "quantity": qty,
                "base_quantity": base_qty,
                "catalog_unit_price": catalog_price,
                "unit_price": entered_price,
                "discount_amount": item_disc,
                "gst_rate": gst_rate,
                "is_tax_inclusive": is_inclusive,
                "base_before_inv_disc": base_before_inv_disc,
            }
        )

    subtotal_before_inv_disc = _q2(sum((s["base_before_inv_disc"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    if inv_disc_total_req > subtotal_before_inv_disc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Invoice discount (Rs. {inv_disc_total_req}) cannot exceed "
                f"taxable subtotal (Rs. {subtotal_before_inv_disc})."
            ),
        )

    # Allocate invoice-level discount proportionally across lines, absorbing rounding penny on last positive line.
    allocated_inv_disc = _ZERO_Q2
    positive_indices = [i for i, s in enumerate(staged) if s["base_before_inv_disc"] > _ZERO_Q2]  # type: ignore[operator]
    last_pos_idx = positive_indices[-1] if positive_indices else -1
    for i, row in enumerate(staged):
        base_amt: Decimal = row["base_before_inv_disc"]  # type: ignore[assignment]
        if inv_disc_total_req == _ZERO_Q2 or base_amt == _ZERO_Q2 or subtotal_before_inv_disc == _ZERO_Q2:
            alloc = _ZERO_Q2
        elif i == last_pos_idx:
            alloc = _q2(inv_disc_total_req - allocated_inv_disc)
        else:
            alloc = _q2((base_amt / subtotal_before_inv_disc) * inv_disc_total_req)
            if allocated_inv_disc + alloc > inv_disc_total_req:
                alloc = _q2(inv_disc_total_req - allocated_inv_disc)
        allocated_inv_disc = _q2(allocated_inv_disc + alloc)
        row["invoice_discount_allocated"] = alloc

        taxable = _q2(base_amt - alloc)
        gst_rate = row["gst_rate"]  # type: ignore[assignment]
        if supply_type == "INTRA_STATE":
            half_rate = (gst_rate / Decimal("2")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            cgst_rate = half_rate
            sgst_rate = gst_rate - half_rate
            igst_rate = _ZERO_Q2
            cgst_amt = _q2(taxable * cgst_rate / _HUNDRED)
            sgst_amt = _q2(taxable * sgst_rate / _HUNDRED)
            igst_amt = _ZERO_Q2
            tax_amt = _q2(cgst_amt + sgst_amt)
        else:
            cgst_rate = _ZERO_Q2
            sgst_rate = _ZERO_Q2
            igst_rate = gst_rate
            cgst_amt = _ZERO_Q2
            sgst_amt = _ZERO_Q2
            igst_amt = _q2(taxable * igst_rate / _HUNDRED)
            tax_amt = igst_amt

        row["taxable_amount"] = taxable
        row["cgst_rate"] = cgst_rate
        row["cgst_amount"] = cgst_amt
        row["sgst_rate"] = sgst_rate
        row["sgst_amount"] = sgst_amt
        row["igst_rate"] = igst_rate
        row["igst_amount"] = igst_amt
        row["tax_amount"] = tax_amt
        row["line_total"] = _q2(taxable + tax_amt)

    item_disc_total = _q2(sum((s["discount_amount"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    taxable_after_discount = _q2(sum((s["taxable_amount"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    cgst_total = _q2(sum((s["cgst_amount"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    sgst_total = _q2(sum((s["sgst_amount"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    igst_total = _q2(sum((s["igst_amount"] for s in staged), _ZERO_Q2))  # type: ignore[arg-type]
    tax_total = _q2(cgst_total + sgst_total + igst_total)
    pre_round_total = _q2(taxable_after_discount + tax_total)

    if apply_round_off:
        grand_total = pre_round_total.quantize(Decimal("1"), rounding=ROUND_HALF_UP).quantize(Decimal("0.01"))
        round_off_amount = _q2(grand_total - pre_round_total)
    else:
        grand_total = pre_round_total
        round_off_amount = _ZERO_Q2

    totals: dict[str, Decimal | str] = {
        "subtotal_taxable": subtotal_before_inv_disc,
        "item_discount_total": item_disc_total,
        "invoice_discount_amount": inv_disc_total_req,
        "taxable_after_discount": taxable_after_discount,
        "cgst_total": cgst_total,
        "sgst_total": sgst_total,
        "igst_total": igst_total,
        "tax_total": tax_total,
        "round_off_amount": round_off_amount,
        "grand_total": grand_total,
        "amount_in_words": amount_to_indian_words(grand_total),
    }
    return staged, totals


def _determine_supply_type(
    shop: ShopSettings,
    customer: Customer,
    requested_pos: str | None,
) -> tuple[str | None, str | None, str]:
    store_state = shop.state_code or (shop.gstin[:2] if shop.gstin else None)
    pos_state = requested_pos or customer.state_code or (customer.gstin[:2] if customer.gstin else None) or store_state
    if store_state and pos_state and store_state != pos_state:
        return store_state, pos_state, "INTER_STATE"
    return store_state, pos_state, "INTRA_STATE"


def _parse_payment_terms_days(terms: str | None) -> int | None:
    if not terms:
        return None
    m = re.search(r"(\d+)\s*day", terms, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _apply_invoice_posting(
    db: Session,
    *,
    invoice: SalesInvoice,
    customer: Customer,
    override_credit_limit: bool,
    current_user: User,
) -> None:
    """Validate credit limit and post a DRAFT invoice without deducting physical stock."""
    if not _has_permission(db, current_user, "billing", "post"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:post' is required to post an invoice.",
        )

    validate_open_posting_date(db, invoice.invoice_date)
    validate_transaction_posting_config(
        db,
        operation="sales invoice posting",
        required_account_codes=("1100", "4100", "2310", "2320", "2330")
        if _q2(invoice.tax_total) > _ZERO_Q2
        else ("1100", "4100"),
        require_invoice_sequence=True,
    )

    existing_outstanding = BillingRepository.get_customer_outstanding(db, customer.id)
    projected = _q2(existing_outstanding + _q2(invoice.grand_total))
    credit_limit = _q2(customer.credit_limit)
    if credit_limit > _ZERO_Q2 and projected > credit_limit:
        if not override_credit_limit:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Customer credit limit exceeded (limit: Rs. {credit_limit}, "
                    f"existing + invoice: Rs. {projected}). Override required."
                ),
            )
        if not _has_permission(db, current_user, "billing", "override_credit"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permission 'billing:override_credit' is required to override customer credit limit.",
            )
        invoice.override_credit_limit = True

    now = datetime.now(timezone.utc)
    invoice.financial_status = "POSTED"
    invoice.payment_status = "UNPAID" if invoice.grand_total > _ZERO_Q2 else "PAID"
    invoice.delivery_status = "NOT_DELIVERED"
    invoice.amount_received = _ZERO_Q2
    invoice.outstanding_amount = _q2(invoice.grand_total)
    invoice.posted_at = now
    invoice.posted_by_user_id = current_user.id

    je = post_sales_invoice_journal(
        db,
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        invoice_date=invoice.invoice_date,
        customer_name=invoice.customer_name_snapshot,
        taxable_after_discount=invoice.taxable_after_discount,
        round_off_amount=invoice.round_off_amount,
        cgst_total=invoice.cgst_total,
        sgst_total=invoice.sgst_total,
        igst_total=invoice.igst_total,
        grand_total=invoice.grand_total,
        user_id=current_user.id,
    )
    if je is not None:
        invoice.journal_entry_id = je.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_INVOICE_POSTED",
            entity_type="sales_invoices",
            entity_id=invoice.id,
            after_data={
                "invoice_number": invoice.invoice_number,
                "customer_id": str(customer.id),
                "grand_total": str(invoice.grand_total),
                "override_credit_limit": invoice.override_credit_limit,
            },
        )
    )


# ---------------------------------------------------------------------------
# Invoice Register, Create, Update Draft, Post, Reverse, Print
# ---------------------------------------------------------------------------


def list_invoices(
    db: Session,
    *,
    q: str | None = None,
    customer_id: uuid.UUID | None = None,
    financial_status: str | None = None,
    payment_status: str | None = None,
    delivery_status: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = 1,
    page_size: int = 25,
) -> SalesInvoiceListResponse:
    stmt = select(SalesInvoice)
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                SalesInvoice.invoice_number.ilike(term),
                SalesInvoice.customer_name_snapshot.ilike(term),
                SalesInvoice.customer_phone_snapshot.ilike(term),
                SalesInvoice.customer_gstin_snapshot.ilike(term),
            )
        )
    if customer_id is not None:
        stmt = stmt.where(SalesInvoice.customer_id == customer_id)
    if financial_status and financial_status.strip():
        stmt = stmt.where(SalesInvoice.financial_status == financial_status.strip().upper())
    if payment_status and payment_status.strip():
        stmt = stmt.where(SalesInvoice.payment_status == payment_status.strip().upper())
    if delivery_status and delivery_status.strip():
        stmt = stmt.where(SalesInvoice.delivery_status == delivery_status.strip().upper())
    if from_date is not None:
        stmt = stmt.where(SalesInvoice.invoice_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(SalesInvoice.invoice_date <= to_date)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(SalesInvoice.invoice_date.desc(), SalesInvoice.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return SalesInvoiceListResponse(
        items=[serialize_invoice(row) for row in rows],
        total=int(total),
        page=page,
        page_size=page_size,
    )


def get_invoice(db: Session, *, invoice_id: uuid.UUID) -> SalesInvoiceResponse:
    inv = db.scalar(select(SalesInvoice).where(SalesInvoice.id == invoice_id))
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    return serialize_invoice(inv)


def create_invoice(
    db: Session,
    *,
    payload: SalesInvoiceCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SalesInvoiceResponse:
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
            operation_type="SALES_INVOICE_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("invoice_id"):
            return get_invoice(db, invoice_id=uuid.UUID(cached_ref["invoice_id"]))
        existing_inv = db.scalar(
            select(SalesInvoice).where(SalesInvoice.idempotency_key == effective_idem)
        )
        if existing_inv is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another invoice.",
            )
    else:
        idem_rec = None

    customer = BillingRepository.get_customer(db, payload.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    if not customer.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Customer '{customer.name}' is inactive.",
        )

    shop = BillingRepository.get_shop_settings(db, for_update=True)
    invoice_date = payload.invoice_date or datetime.now(timezone.utc).date()
    due_date = payload.due_date
    if due_date is None:
        term_days = _parse_payment_terms_days(customer.payment_terms)
        if term_days is not None:
            due_date = invoice_date + timedelta(days=term_days)
    if due_date is not None and due_date < invoice_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Due date cannot be before invoice date.",
        )

    store_state, pos_state, supply_type = _determine_supply_type(
        shop, customer, payload.place_of_supply_state_code
    )
    apply_round_off = (
        payload.apply_round_off if payload.apply_round_off is not None else shop.enable_round_off
    )

    staged_lines, totals = _build_invoice_lines(
        db,
        items_in=payload.items,
        invoice_discount_amount=payload.invoice_discount_amount,
        supply_type=supply_type,
        apply_round_off=apply_round_off,
        current_user=current_user,
    )

    invoice_number = BillingRepository.next_invoice_number(db)
    inv = SalesInvoice(
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        customer_id=customer.id,
        customer_name_snapshot=customer.business_name or customer.name,
        customer_phone_snapshot=customer.phone,
        customer_gstin_snapshot=customer.gstin,
        customer_state_code_snapshot=customer.state_code,
        customer_address_snapshot=customer.address,
        store_state_code_snapshot=store_state,
        place_of_supply_state_code=pos_state,
        supply_type=supply_type,
        financial_status="DRAFT",
        payment_status="UNPAID",
        delivery_status="NOT_DELIVERED",
        subtotal_taxable=totals["subtotal_taxable"],  # type: ignore[arg-type]
        item_discount_total=totals["item_discount_total"],  # type: ignore[arg-type]
        invoice_discount_amount=totals["invoice_discount_amount"],  # type: ignore[arg-type]
        taxable_after_discount=totals["taxable_after_discount"],  # type: ignore[arg-type]
        cgst_total=totals["cgst_total"],  # type: ignore[arg-type]
        sgst_total=totals["sgst_total"],  # type: ignore[arg-type]
        igst_total=totals["igst_total"],  # type: ignore[arg-type]
        tax_total=totals["tax_total"],  # type: ignore[arg-type]
        round_off_amount=totals["round_off_amount"],  # type: ignore[arg-type]
        grand_total=totals["grand_total"],  # type: ignore[arg-type]
        amount_received=_ZERO_Q2,
        outstanding_amount=_ZERO_Q2,
        amount_in_words=str(totals["amount_in_words"]),
        override_credit_limit=payload.override_credit_limit,
        idempotency_key=effective_idem,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(inv)
    db.flush()

    for rl in staged_lines:
        prod: Product = rl["product"]  # type: ignore[assignment]
        db.add(
            SalesInvoiceItem(
                invoice_id=inv.id,
                line_number=int(rl["line_number"]),  # type: ignore[arg-type]
                product_id=prod.id,
                product_sku_snapshot=prod.sku,
                product_name_snapshot=prod.name,
                product_description_snapshot=prod.description,
                hsn_sac_code_snapshot=prod.hsn_sac_code,
                base_uom_snapshot=prod.base_uom,
                entered_uom=str(rl["entered_uom"]),
                uom_factor=rl["uom_factor"],  # type: ignore[arg-type]
                quantity=rl["quantity"],  # type: ignore[arg-type]
                base_quantity=rl["base_quantity"],  # type: ignore[arg-type]
                delivered_base_quantity=_ZERO_Q3,
                catalog_unit_price=rl["catalog_unit_price"],  # type: ignore[arg-type]
                unit_price=rl["unit_price"],  # type: ignore[arg-type]
                discount_amount=rl["discount_amount"],  # type: ignore[arg-type]
                invoice_discount_allocated=rl["invoice_discount_allocated"],  # type: ignore[arg-type]
                gst_rate=rl["gst_rate"],  # type: ignore[arg-type]
                is_tax_inclusive=bool(rl["is_tax_inclusive"]),
                taxable_amount=rl["taxable_amount"],  # type: ignore[arg-type]
                cgst_rate=rl["cgst_rate"],  # type: ignore[arg-type]
                cgst_amount=rl["cgst_amount"],  # type: ignore[arg-type]
                sgst_rate=rl["sgst_rate"],  # type: ignore[arg-type]
                sgst_amount=rl["sgst_amount"],  # type: ignore[arg-type]
                igst_rate=rl["igst_rate"],  # type: ignore[arg-type]
                igst_amount=rl["igst_amount"],  # type: ignore[arg-type]
                tax_amount=rl["tax_amount"],  # type: ignore[arg-type]
                line_total=rl["line_total"],  # type: ignore[arg-type]
            )
        )
    db.flush()

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_INVOICE_CREATED",
            entity_type="sales_invoices",
            entity_id=inv.id,
            after_data={
                "invoice_number": inv.invoice_number,
                "customer_id": str(customer.id),
                "grand_total": str(inv.grand_total),
                "post_immediately": payload.post_immediately,
            },
        )
    )

    if payload.post_immediately:
        _apply_invoice_posting(
            db,
            invoice=inv,
            customer=customer,
            override_credit_limit=payload.override_credit_limit,
            current_user=current_user,
        )

    db.flush()
    db.refresh(inv)
    response = serialize_invoice(inv)
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"invoice_id": str(inv.id), "invoice_number": inv.invoice_number},
        )
    db.commit()
    return response


def update_draft_invoice(
    db: Session,
    *,
    invoice_id: uuid.UUID,
    payload: SalesInvoiceUpdate,
    current_user: User,
) -> SalesInvoiceResponse:
    inv = BillingRepository.get_invoice_for_update(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Posted or finalized invoices (status='{inv.financial_status}') cannot be edited directly.",
        )

    shop = BillingRepository.get_shop_settings(db)
    customer = BillingRepository.get_customer(db, inv.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")

    if payload.due_date is not None:
        if payload.due_date < inv.invoice_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Due date cannot be before invoice date.",
            )
        inv.due_date = payload.due_date
    if payload.notes is not None:
        inv.notes = payload.notes.strip() if payload.notes.strip() else None

    if payload.items is not None or payload.invoice_discount_amount is not None or payload.place_of_supply_state_code is not None or payload.apply_round_off is not None:
        store_state, pos_state, supply_type = _determine_supply_type(
            shop,
            customer,
            payload.place_of_supply_state_code or inv.place_of_supply_state_code,
        )
        inv.store_state_code_snapshot = store_state
        inv.place_of_supply_state_code = pos_state
        inv.supply_type = supply_type

        effective_items = payload.items or [
            InvoiceItemInput(
                product_id=it.product_id,
                entered_uom=it.entered_uom,
                quantity=it.quantity,
                unit_price=it.unit_price,
                discount_amount=it.discount_amount,
                gst_rate=it.gst_rate,
                is_tax_inclusive=it.is_tax_inclusive,
            )
            for it in inv.items
        ]
        effective_inv_disc = (
            payload.invoice_discount_amount
            if payload.invoice_discount_amount is not None
            else inv.invoice_discount_amount
        )
        apply_round_off = (
            payload.apply_round_off if payload.apply_round_off is not None else shop.enable_round_off
        )
        staged_lines, totals = _build_invoice_lines(
            db,
            items_in=effective_items,
            invoice_discount_amount=effective_inv_disc,
            supply_type=supply_type,
            apply_round_off=apply_round_off,
            current_user=current_user,
        )
        for existing_item in list(inv.items):
            db.delete(existing_item)
        db.flush()

        for rl in staged_lines:
            prod: Product = rl["product"]  # type: ignore[assignment]
            db.add(
                SalesInvoiceItem(
                    invoice_id=inv.id,
                    line_number=int(rl["line_number"]),  # type: ignore[arg-type]
                    product_id=prod.id,
                    product_sku_snapshot=prod.sku,
                    product_name_snapshot=prod.name,
                    product_description_snapshot=prod.description,
                    hsn_sac_code_snapshot=prod.hsn_sac_code,
                    base_uom_snapshot=prod.base_uom,
                    entered_uom=str(rl["entered_uom"]),
                    uom_factor=rl["uom_factor"],  # type: ignore[arg-type]
                    quantity=rl["quantity"],  # type: ignore[arg-type]
                    base_quantity=rl["base_quantity"],  # type: ignore[arg-type]
                    delivered_base_quantity=_ZERO_Q3,
                    catalog_unit_price=rl["catalog_unit_price"],  # type: ignore[arg-type]
                    unit_price=rl["unit_price"],  # type: ignore[arg-type]
                    discount_amount=rl["discount_amount"],  # type: ignore[arg-type]
                    invoice_discount_allocated=rl["invoice_discount_allocated"],  # type: ignore[arg-type]
                    gst_rate=rl["gst_rate"],  # type: ignore[arg-type]
                    is_tax_inclusive=bool(rl["is_tax_inclusive"]),
                    taxable_amount=rl["taxable_amount"],  # type: ignore[arg-type]
                    cgst_rate=rl["cgst_rate"],  # type: ignore[arg-type]
                    cgst_amount=rl["cgst_amount"],  # type: ignore[arg-type]
                    sgst_rate=rl["sgst_rate"],  # type: ignore[arg-type]
                    sgst_amount=rl["sgst_amount"],  # type: ignore[arg-type]
                    igst_rate=rl["igst_rate"],  # type: ignore[arg-type]
                    igst_amount=rl["igst_amount"],  # type: ignore[arg-type]
                    tax_amount=rl["tax_amount"],  # type: ignore[arg-type]
                    line_total=rl["line_total"],  # type: ignore[arg-type]
                )
            )
        inv.subtotal_taxable = totals["subtotal_taxable"]  # type: ignore[assignment]
        inv.item_discount_total = totals["item_discount_total"]  # type: ignore[assignment]
        inv.invoice_discount_amount = totals["invoice_discount_amount"]  # type: ignore[assignment]
        inv.taxable_after_discount = totals["taxable_after_discount"]  # type: ignore[assignment]
        inv.cgst_total = totals["cgst_total"]  # type: ignore[assignment]
        inv.sgst_total = totals["sgst_total"]  # type: ignore[assignment]
        inv.igst_total = totals["igst_total"]  # type: ignore[assignment]
        inv.tax_total = totals["tax_total"]  # type: ignore[assignment]
        inv.round_off_amount = totals["round_off_amount"]  # type: ignore[assignment]
        inv.grand_total = totals["grand_total"]  # type: ignore[assignment]
        inv.amount_in_words = str(totals["amount_in_words"])

    inv.updated_by_user_id = current_user.id
    db.commit()
    db.refresh(inv)
    return serialize_invoice(inv)


def post_invoice(
    db: Session,
    *,
    invoice_id: uuid.UUID,
    payload: SalesInvoicePostRequest,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SalesInvoiceResponse:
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
            operation_type=f"SALES_INVOICE_POST_{invoice_id}",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("invoice_id"):
            return get_invoice(db, invoice_id=uuid.UUID(cached_ref["invoice_id"]))
    else:
        idem_rec = None

    inv = BillingRepository.get_invoice_for_update(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status == "POSTED" and effective_idem:
        return serialize_invoice(inv)
    if inv.financial_status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only DRAFT invoices can be posted (current status='{inv.financial_status}').",
        )
    if not inv.items:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot post an invoice without items.",
        )

    customer = BillingRepository.get_customer(db, inv.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")

    _apply_invoice_posting(
        db,
        invoice=inv,
        customer=customer,
        override_credit_limit=payload.override_credit_limit,
        current_user=current_user,
    )
    inv.updated_by_user_id = current_user.id
    db.flush()
    db.refresh(inv)
    resp = serialize_invoice(inv)
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"invoice_id": str(inv.id), "invoice_number": inv.invoice_number},
        )
    db.commit()
    return resp


def delete_draft_invoice(
    db: Session,
    *,
    invoice_id: uuid.UUID,
    current_user: User,
) -> None:
    """Allow deleting unposted DRAFT invoices while enforcing immutability for POSTED/FINALIZED ones."""
    inv = BillingRepository.get_invoice_for_update(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Only DRAFT invoices can be deleted (status='{inv.financial_status}'). "
                "Use controlled reversal instead."
            ),
        )
    has_links = any(
        (
            db.scalar(select(SalesDelivery.id).where(SalesDelivery.invoice_id == inv.id).limit(1))
            is not None,
            db.scalar(select(ReceiptAllocation.id).where(ReceiptAllocation.invoice_id == inv.id).limit(1))
            is not None,
            db.scalar(select(SalesReturn.id).where(SalesReturn.invoice_id == inv.id).limit(1))
            is not None,
        )
    )
    if has_links:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invoices linked to deliveries, receipts, or returns cannot be deleted.",
        )

    before = {
        "invoice_number": inv.invoice_number,
        "customer_id": str(inv.customer_id),
        "grand_total": str(inv.grand_total),
    }
    for item in list(inv.items):
        db.delete(item)
    db.flush()
    db.delete(inv)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_INVOICE_DRAFT_DELETED",
            entity_type="sales_invoices",
            entity_id=invoice_id,
            before_data=before,
        )
    )
    db.commit()


def reverse_invoice(
    db: Session,
    *,
    invoice_id: uuid.UUID,
    payload: SalesInvoiceReverseRequest,
    current_user: User,
) -> SalesInvoiceResponse:
    if not _has_permission(db, current_user, "billing", "reverse"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:reverse' is required to reverse a posted invoice.",
        )

    inv = BillingRepository.get_invoice_for_update(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only POSTED invoices can be reversed (current status='{inv.financial_status}').",
        )
    if inv.amount_received > _ZERO_Q2:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reverse an invoice that has confirmed payments allocated.",
        )
    if any(item.delivered_base_quantity > _ZERO_Q3 for item in inv.items):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reverse an invoice that already has delivered stock.",
        )

    reversal_date = payload.reversal_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, reversal_date)
    rev_number = f"{inv.invoice_number}-REV"
    now = datetime.now(timezone.utc)
    rev_inv = SalesInvoice(
        invoice_number=rev_number,
        invoice_date=reversal_date,
        due_date=reversal_date,
        customer_id=inv.customer_id,
        customer_name_snapshot=inv.customer_name_snapshot,
        customer_phone_snapshot=inv.customer_phone_snapshot,
        customer_gstin_snapshot=inv.customer_gstin_snapshot,
        customer_state_code_snapshot=inv.customer_state_code_snapshot,
        customer_address_snapshot=inv.customer_address_snapshot,
        store_state_code_snapshot=inv.store_state_code_snapshot,
        place_of_supply_state_code=inv.place_of_supply_state_code,
        supply_type=inv.supply_type,
        financial_status="REVERSED",
        payment_status="REVERSED",
        delivery_status=inv.delivery_status,
        subtotal_taxable=inv.subtotal_taxable,
        item_discount_total=inv.item_discount_total,
        invoice_discount_amount=inv.invoice_discount_amount,
        taxable_after_discount=inv.taxable_after_discount,
        cgst_total=inv.cgst_total,
        sgst_total=inv.sgst_total,
        igst_total=inv.igst_total,
        tax_total=inv.tax_total,
        round_off_amount=inv.round_off_amount,
        grand_total=inv.grand_total,
        amount_received=_ZERO_Q2,
        outstanding_amount=_ZERO_Q2,
        amount_in_words=inv.amount_in_words,
        override_credit_limit=inv.override_credit_limit,
        reversal_of_invoice_id=inv.id,
        reversal_reason=payload.reason.strip(),
        notes=f"Reversal / Credit Note for {inv.invoice_number}: {payload.reason.strip()}",
        posted_at=now,
        posted_by_user_id=current_user.id,
        created_by_user_id=current_user.id,
        updated_by_user_id=current_user.id,
    )
    db.add(rev_inv)
    db.flush()

    for orig_item in inv.items:
        db.add(
            SalesInvoiceItem(
                invoice_id=rev_inv.id,
                line_number=orig_item.line_number,
                product_id=orig_item.product_id,
                product_sku_snapshot=orig_item.product_sku_snapshot,
                product_name_snapshot=orig_item.product_name_snapshot,
                product_description_snapshot=orig_item.product_description_snapshot,
                hsn_sac_code_snapshot=orig_item.hsn_sac_code_snapshot,
                base_uom_snapshot=orig_item.base_uom_snapshot,
                entered_uom=orig_item.entered_uom,
                uom_factor=orig_item.uom_factor,
                quantity=orig_item.quantity,
                base_quantity=orig_item.base_quantity,
                delivered_base_quantity=_ZERO_Q3,
                catalog_unit_price=orig_item.catalog_unit_price,
                unit_price=orig_item.unit_price,
                discount_amount=orig_item.discount_amount,
                invoice_discount_allocated=orig_item.invoice_discount_allocated,
                gst_rate=orig_item.gst_rate,
                is_tax_inclusive=orig_item.is_tax_inclusive,
                taxable_amount=orig_item.taxable_amount,
                cgst_rate=orig_item.cgst_rate,
                cgst_amount=orig_item.cgst_amount,
                sgst_rate=orig_item.sgst_rate,
                sgst_amount=orig_item.sgst_amount,
                igst_rate=orig_item.igst_rate,
                igst_amount=orig_item.igst_amount,
                tax_amount=orig_item.tax_amount,
                line_total=orig_item.line_total,
            )
        )

    inv.financial_status = "REVERSED"
    inv.payment_status = "REVERSED"
    inv.outstanding_amount = _ZERO_Q2
    inv.reversed_by_invoice_id = rev_inv.id
    inv.reversal_reason = payload.reason.strip()
    inv.updated_by_user_id = current_user.id

    if inv.journal_entry_id is not None:
        reverse_journal_internal(
            db,
            entry_id=inv.journal_entry_id,
            reversal_date=reversal_date,
            reason=payload.reason.strip(),
            user_id=current_user.id,
        )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_INVOICE_REVERSED",
            entity_type="sales_invoices",
            entity_id=inv.id,
            after_data={
                "invoice_number": inv.invoice_number,
                "reversal_invoice_number": rev_inv.invoice_number,
                "reason": payload.reason.strip(),
            },
        )
    )
    db.commit()
    db.refresh(inv)
    return serialize_invoice(inv)


# ---------------------------------------------------------------------------
# Progressive Deliveries & FEFO Batch Depletion
# ---------------------------------------------------------------------------


def serialize_delivery(delivery: SalesDelivery) -> SalesDeliveryResponse:
    return SalesDeliveryResponse(
        id=delivery.id,
        delivery_number=delivery.delivery_number,
        invoice_id=delivery.invoice_id,
        invoice_number=delivery.invoice.invoice_number if delivery.invoice else "",
        customer_id=delivery.customer_id,
        customer_name=delivery.customer.name if delivery.customer else "",
        delivery_date=delivery.delivery_date,
        status=delivery.status,
        journal_entry_id=delivery.journal_entry_id,
        journal_entry_number=(
            delivery.journal_entry.entry_number if delivery.journal_entry else None
        ),
        total_cogs_value=_q2(delivery.total_cogs_value),
        notes=delivery.notes,
        delivered_at=delivery.delivered_at,
        items=[
            SalesDeliveryItemResponse(
                id=item.id,
                invoice_item_id=item.invoice_item_id,
                product_id=item.product_id,
                product_sku=item.invoice_item.product_sku_snapshot if item.invoice_item else "",
                product_name=item.invoice_item.product_name_snapshot if item.invoice_item else "",
                base_uom=item.invoice_item.base_uom_snapshot if item.invoice_item else "",
                batch_id=item.batch_id,
                batch_number=item.batch_number,
                expiry_date=item.expiry_date,
                entered_uom=item.entered_uom,
                uom_factor=item.uom_factor,
                delivered_qty=_q3(item.delivered_qty),
                delivered_base_qty=_q3(item.delivered_base_qty),
                wac_unit_cost=_q4(item.wac_unit_cost),
                cogs_value=_q2(item.cogs_value),
            )
            for item in delivery.items
        ],
    )


def list_deliveries(
    db: Session,
    *,
    invoice_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
) -> list[SalesDeliveryResponse]:
    stmt = select(SalesDelivery)
    if invoice_id is not None:
        stmt = stmt.where(SalesDelivery.invoice_id == invoice_id)
    if customer_id is not None:
        stmt = stmt.where(SalesDelivery.customer_id == customer_id)
    rows = list(
        db.scalars(
            stmt.order_by(SalesDelivery.delivery_date.desc(), SalesDelivery.created_at.desc())
        ).all()
    )
    return [serialize_delivery(row) for row in rows]


def _issue_from_inventory_balance(
    *,
    db: Session,
    bal: InventoryBalance,
    issue_base_qty: Decimal,
    entered_uom: str,
    uom_factor: Decimal,
    product: Product,
    batch_obj: ProductBatch | None,
    delivery_id: uuid.UUID,
    delivery_number: str,
    now: datetime,
    current_user: User,
) -> tuple[Decimal, Decimal]:
    """Deduct inventory balance at WAC and append immutable SALE_ISSUE stock movement."""
    available = _q3(bal.quantity_on_hand - bal.reserved_quantity)
    if issue_base_qty > available:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Insufficient available stock for '{product.name}' "
                f"(requested={issue_base_qty} {product.base_uom}, available={available} {product.base_uom}). "
                "Negative stock is prohibited."
            ),
        )

    wac = _q4(bal.weighted_avg_cost)
    new_qty = _q3(bal.quantity_on_hand - issue_base_qty)
    if new_qty == _ZERO_Q3:
        cogs_value = _q2(bal.total_inventory_value)
        new_value = _ZERO_Q2
        new_wac = _ZERO_Q4
    else:
        cogs_value = _q2(issue_base_qty * wac)
        new_value = _q2(max(_ZERO_Q2, bal.total_inventory_value - cogs_value))
        new_wac = _q4(new_value / new_qty)

    bal.quantity_on_hand = new_qty
    bal.total_inventory_value = new_value
    bal.weighted_avg_cost = new_wac
    bal.version += 1
    bal.last_movement_at = now

    entered_qty_for_mov = _q3(issue_base_qty / uom_factor) if uom_factor > 0 else issue_base_qty
    eff_entered_uom = entered_uom
    eff_uom_factor = uom_factor
    if entered_qty_for_mov <= _ZERO_Q3:
        entered_qty_for_mov = issue_base_qty
        eff_entered_uom = product.base_uom
        eff_uom_factor = Decimal("1.000000")

    db.add(
        StockMovement(
            product_id=product.id,
            batch_id=batch_obj.id if batch_obj else None,
            movement_type="SALE_ISSUE",
            entered_qty=entered_qty_for_mov,
            entered_uom=eff_entered_uom,
            uom_factor=eff_uom_factor,
            quantity_delta=-issue_base_qty,
            unit_cost=wac,
            total_cost=cogs_value,
            balance_qty_after=new_qty,
            wac_after=new_wac,
            balance_value_after=new_value,
            reference_type="SALES_DELIVERY",
            reference_id=delivery_id,
            reference_number=delivery_number,
            created_by_user_id=current_user.id,
        )
    )
    return wac, cogs_value


def create_delivery(
    db: Session,
    *,
    payload: SalesDeliveryCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> SalesDeliveryResponse:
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
            operation_type="SALES_DELIVERY_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("delivery_id"):
            del_obj = db.scalar(select(SalesDelivery).where(SalesDelivery.id == uuid.UUID(cached_ref["delivery_id"])))
            if del_obj is not None:
                return serialize_delivery(del_obj)
        existing_del = db.scalar(
            select(SalesDelivery).where(SalesDelivery.idempotency_key == effective_idem)
        )
        if existing_del is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another delivery.",
            )
    else:
        idem_rec = None

    inv = BillingRepository.get_invoice_for_update(db, payload.invoice_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales invoice not found.")
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Deliveries require a POSTED invoice (current status='{inv.financial_status}').",
        )

    delivery_date = payload.delivery_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, delivery_date)
    inv_items_map = {item.id: item for item in inv.items}
    claims: dict[uuid.UUID, Decimal] = {}
    resolved_requests: list[dict[str, object]] = []
    involved_product_ids: list[uuid.UUID] = []

    for line in payload.items:
        inv_item = inv_items_map.get(line.invoice_item_id)
        if inv_item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more invoice lines do not belong to this invoice.",
            )
        product = inv_item.product
        involved_product_ids.append(product.id)

        if line.entered_uom and line.entered_uom.strip():
            entered_uom, factor = _resolve_sales_uom(product, line.entered_uom)
        else:
            entered_uom = inv_item.entered_uom
            factor = inv_item.uom_factor

        deliv_base_qty = _q3(line.delivered_qty * factor)
        if deliv_base_qty <= _ZERO_Q3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Delivered base quantity must be positive.",
            )

        claims[inv_item.id] = _q3(claims.get(inv_item.id, _ZERO_Q3) + deliv_base_qty)
        remaining = _q3(inv_item.base_quantity - inv_item.delivered_base_quantity)
        if claims[inv_item.id] > remaining:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Delivered quantity ({claims[inv_item.id]} {product.base_uom}) exceeds "
                    f"remaining undelivered invoice quantity ({remaining} {product.base_uom}) for '{product.name}'."
                ),
            )

        resolved_requests.append(
            {
                "inv_item": inv_item,
                "product": product,
                "entered_uom": entered_uom,
                "uom_factor": factor,
                "delivered_qty": _q3(line.delivered_qty),
                "delivered_base_qty": deliv_base_qty,
                "requested_batch_id": line.batch_id,
            }
        )

    locked_balances = InventoryRepository.lock_balances_for_products(db, involved_product_ids)
    delivery_number = BillingRepository.next_delivery_number(db)
    now = datetime.now(timezone.utc)

    delivery = SalesDelivery(
        delivery_number=delivery_number,
        invoice_id=inv.id,
        customer_id=inv.customer_id,
        delivery_date=delivery_date,
        status="POSTED",
        idempotency_key=effective_idem,
        total_cogs_value=_ZERO_Q2,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        delivered_at=now,
        delivered_by_user_id=current_user.id,
    )
    db.add(delivery)
    db.flush()

    total_cogs = _ZERO_Q2
    batch_cache: dict[uuid.UUID, list[tuple[ProductBatch, BatchInventoryBalance]]] = {}

    for req in resolved_requests:
        inv_item: SalesInvoiceItem = req["inv_item"]  # type: ignore[assignment]
        product: Product = req["product"]  # type: ignore[assignment]
        req_base_qty: Decimal = req["delivered_base_qty"]  # type: ignore[assignment]
        entered_uom = str(req["entered_uom"])
        uom_factor: Decimal = req["uom_factor"]  # type: ignore[assignment]
        requested_batch_id: uuid.UUID | None = req["requested_batch_id"]  # type: ignore[assignment]

        bal = locked_balances.get(product.id)
        if bal is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"No inventory stock available for '{product.name}'. Negative stock is prohibited.",
            )

        if product.track_batch:
            if product.id not in batch_cache:
                batch_cache[product.id] = BillingRepository.lock_batches_fefo(db, product.id)
            fefo_batches = batch_cache[product.id]

            if requested_batch_id is not None:
                matched = [(b, b_bal) for b, b_bal in fefo_batches if b.id == requested_batch_id]
                if not matched:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Requested batch is unavailable or has zero stock for '{product.name}'.",
                    )
                batch_obj, batch_bal = matched[0]
                if product.track_expiry and batch_obj.expiry_date is not None and batch_obj.expiry_date <= delivery_date:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=(
                            f"Batch '{batch_obj.batch_number}' for '{product.name}' expired on "
                            f"{batch_obj.expiry_date} and cannot be delivered."
                        ),
                    )
                selected_portions = [(batch_obj, batch_bal, req_base_qty)]
            else:
                selected_portions = []
                remaining_to_pick = req_base_qty
                saw_expired_only = False
                for batch_obj, batch_bal in fefo_batches:
                    if remaining_to_pick <= _ZERO_Q3:
                        break
                    avail_batch = _q3(batch_bal.quantity_on_hand - batch_bal.reserved_quantity)
                    if avail_batch <= _ZERO_Q3:
                        continue
                    if product.track_expiry and batch_obj.expiry_date is not None and batch_obj.expiry_date <= delivery_date:
                        saw_expired_only = True
                        continue
                    take = min(avail_batch, remaining_to_pick)
                    selected_portions.append((batch_obj, batch_bal, take))
                    remaining_to_pick = _q3(remaining_to_pick - take)

                if remaining_to_pick > _ZERO_Q3:
                    msg = (
                        f"Expired stock cannot be delivered for '{product.name}', leaving insufficient non-expired stock."
                        if saw_expired_only
                        else f"Insufficient batch stock available for '{product.name}'. Negative stock is prohibited."
                    )
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=msg,
                    )

            for batch_obj, batch_bal, take_base_qty in selected_portions:
                avail_batch = _q3(batch_bal.quantity_on_hand - batch_bal.reserved_quantity)
                if take_base_qty > avail_batch:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Insufficient stock in batch '{batch_obj.batch_number}' for '{product.name}'.",
                    )

                b_new_qty = _q3(batch_bal.quantity_on_hand - take_base_qty)
                if b_new_qty == _ZERO_Q3:
                    batch_bal.total_inventory_value = _ZERO_Q2
                    batch_bal.weighted_avg_cost = _ZERO_Q4
                else:
                    b_deduct_val = _q2(take_base_qty * batch_bal.weighted_avg_cost)
                    batch_bal.total_inventory_value = _q2(
                        max(_ZERO_Q2, batch_bal.total_inventory_value - b_deduct_val)
                    )
                    batch_bal.weighted_avg_cost = _q4(batch_bal.total_inventory_value / b_new_qty)
                batch_bal.quantity_on_hand = b_new_qty
                batch_bal.version += 1
                batch_bal.last_movement_at = now

                wac_unit, cogs_part = _issue_from_inventory_balance(
                    db=db,
                    bal=bal,
                    issue_base_qty=take_base_qty,
                    entered_uom=entered_uom,
                    uom_factor=uom_factor,
                    product=product,
                    batch_obj=batch_obj,
                    delivery_id=delivery.id,
                    delivery_number=delivery_number,
                    now=now,
                    current_user=current_user,
                )
                total_cogs = _q2(total_cogs + cogs_part)

                portion_entered = _q3(take_base_qty / uom_factor) if take_base_qty != req_base_qty else req["delivered_qty"]  # type: ignore[assignment]
                if portion_entered <= _ZERO_Q3:
                    portion_entered = take_base_qty
                    line_uom = product.base_uom
                    line_factor = Decimal("1.000000")
                else:
                    line_uom = entered_uom
                    line_factor = uom_factor

                db.add(
                    SalesDeliveryItem(
                        delivery_id=delivery.id,
                        invoice_item_id=inv_item.id,
                        product_id=product.id,
                        batch_id=batch_obj.id,
                        batch_number=batch_obj.batch_number,
                        expiry_date=batch_obj.expiry_date,
                        entered_uom=line_uom,
                        uom_factor=line_factor,
                        delivered_qty=portion_entered,
                        delivered_base_qty=take_base_qty,
                        wac_unit_cost=wac_unit,
                        cogs_value=cogs_part,
                    )
                )
        else:
            wac_unit, cogs_part = _issue_from_inventory_balance(
                db=db,
                bal=bal,
                issue_base_qty=req_base_qty,
                entered_uom=entered_uom,
                uom_factor=uom_factor,
                product=product,
                batch_obj=None,
                delivery_id=delivery.id,
                delivery_number=delivery_number,
                now=now,
                current_user=current_user,
            )
            total_cogs = _q2(total_cogs + cogs_part)
            db.add(
                SalesDeliveryItem(
                    delivery_id=delivery.id,
                    invoice_item_id=inv_item.id,
                    product_id=product.id,
                    batch_id=None,
                    batch_number=None,
                    expiry_date=None,
                    entered_uom=entered_uom,
                    uom_factor=uom_factor,
                    delivered_qty=req["delivered_qty"],  # type: ignore[arg-type]
                    delivered_base_qty=req_base_qty,
                    wac_unit_cost=wac_unit,
                    cogs_value=cogs_part,
                )
            )

        inv_item.delivered_base_quantity = _q3(inv_item.delivered_base_quantity + req_base_qty)

    # Recompute invoice delivery status independently from payment status.
    all_delivered = all(item.delivered_base_quantity >= item.base_quantity for item in inv.items)
    any_delivered = any(item.delivered_base_quantity > _ZERO_Q3 for item in inv.items)
    inv.delivery_status = (
        "DELIVERED"
        if all_delivered
        else ("PARTIALLY_DELIVERED" if any_delivered else "NOT_DELIVERED")
    )
    inv.updated_by_user_id = current_user.id

    delivery.total_cogs_value = total_cogs
    journal = post_delivery_cogs_journal(
        db,
        delivery_id=delivery.id,
        delivery_number=delivery.delivery_number,
        delivery_date=delivery_date,
        total_cogs_value=total_cogs,
        customer_name=inv.customer_name_snapshot,
        user_id=current_user.id,
    )
    if journal is not None:
        delivery.journal_entry_id = journal.id

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="SALES_DELIVERY_POSTED",
            entity_type="sales_deliveries",
            entity_id=delivery.id,
            after_data={
                "delivery_number": delivery.delivery_number,
                "invoice_number": inv.invoice_number,
                "delivery_status": inv.delivery_status,
                "total_cogs_value": str(total_cogs),
            },
        )
    )
    db.flush()
    db.refresh(delivery)
    resp = serialize_delivery(delivery)
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"delivery_id": str(delivery.id), "delivery_number": delivery.delivery_number},
        )
    db.commit()
    return resp


# ---------------------------------------------------------------------------
# Customer Receipts, Split Payments, Offline UPI Settlement, Advances
# ---------------------------------------------------------------------------


def serialize_receipt(rec: CustomerReceipt) -> CustomerReceiptResponse:
    return CustomerReceiptResponse(
        id=rec.id,
        receipt_number=rec.receipt_number,
        customer_id=rec.customer_id,
        customer_name=rec.customer.name if rec.customer else "",
        receipt_date=rec.receipt_date,
        payment_mode=rec.payment_mode,
        bank_account_id=rec.bank_account_id,
        bank_account_name=rec.bank_account.account_name if rec.bank_account else None,
        reference_number=rec.reference_number,
        settlement_status=rec.settlement_status,
        is_offline_entry=rec.is_offline_entry,
        total_amount=_q2(rec.total_amount),
        allocated_amount=_q2(rec.allocated_amount),
        unallocated_amount=_q2(rec.unallocated_amount),
        journal_entry_id=rec.journal_entry_id,
        journal_entry_number=rec.journal_entry.entry_number if rec.journal_entry else None,
        notes=rec.notes,
        confirmed_at=rec.confirmed_at,
        created_at=rec.created_at,
        allocations=[
            ReceiptAllocationResponse(
                id=a.id,
                invoice_id=a.invoice_id,
                invoice_number=a.invoice.invoice_number if a.invoice else "",
                allocated_amount=_q2(a.allocated_amount),
                is_confirmed=a.is_confirmed,
            )
            for a in rec.allocations
        ],
    )


def list_receipts(
    db: Session,
    *,
    customer_id: uuid.UUID | None = None,
    payment_mode: str | None = None,
    settlement_status: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> CustomerReceiptListResponse:
    stmt = select(CustomerReceipt)
    if customer_id is not None:
        stmt = stmt.where(CustomerReceipt.customer_id == customer_id)
    if payment_mode and payment_mode.strip():
        stmt = stmt.where(CustomerReceipt.payment_mode == payment_mode.strip().upper())
    if settlement_status and settlement_status.strip():
        stmt = stmt.where(CustomerReceipt.settlement_status == settlement_status.strip().upper())

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(CustomerReceipt.receipt_date.desc(), CustomerReceipt.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return CustomerReceiptListResponse(
        items=[serialize_receipt(r) for r in rows],
        total=int(total),
        page=page,
        page_size=page_size,
    )


def _resolve_receipt_settlement_mode(
    db: Session,
    *,
    payment_mode: str,
    is_offline_entry: bool | None,
    current_user: User,
) -> tuple[bool, str]:
    """Never treat offline UPI or Cheque entries as confirmed settlement without explicit authority."""
    if payment_mode in {"UPI", "CHEQUE"}:
        if is_offline_entry is False:
            if not _has_permission(db, current_user, "billing", "confirm_settlement"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Permission 'billing:confirm_settlement' is required for immediate {payment_mode} confirmation.",
                )
            return False, "CONFIRMED"
        return True, "PENDING_VERIFICATION"

    if is_offline_entry is True:
        return True, "PENDING_VERIFICATION"
    return False, "CONFIRMED"


def _apply_confirmed_allocation_to_invoice(
    inv: SalesInvoice,
    *,
    allocated: Decimal,
    user_id: uuid.UUID,
) -> None:
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invoice {inv.invoice_number} is in status '{inv.financial_status}' and cannot be settled.",
        )
    if allocated > _q2(inv.outstanding_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Allocated amount (Rs. {allocated}) exceeds outstanding balance "
                f"(Rs. {inv.outstanding_amount}) on invoice {inv.invoice_number}."
            ),
        )
    inv.amount_received = _q2(inv.amount_received + allocated)
    inv.outstanding_amount = _q2(inv.grand_total - inv.amount_received)
    if inv.outstanding_amount <= _ZERO_Q2:
        inv.outstanding_amount = _ZERO_Q2
        inv.payment_status = "PAID"
    elif inv.amount_received > _ZERO_Q2:
        inv.payment_status = "PARTIAL"
    else:
        inv.payment_status = "UNPAID"
    inv.updated_by_user_id = user_id


def _create_receipt_internal(
    db: Session,
    *,
    payload: CustomerReceiptCreate,
    current_user: User,
    effective_idem: str | None,
) -> CustomerReceiptResponse:
    customer = BillingRepository.get_customer(db, payload.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")

    offline_flag, settlement_status = _resolve_receipt_settlement_mode(
        db,
        payment_mode=payload.payment_mode,
        is_offline_entry=payload.is_offline_entry,
        current_user=current_user,
    )
    is_confirmed = settlement_status == "CONFIRMED"
    receipt_date = payload.receipt_date or datetime.now(timezone.utc).date()
    validate_open_posting_date(db, receipt_date)
    validate_transaction_posting_config(
        db,
        operation="customer receipt",
        payment_mode=payload.payment_mode,
        bank_account_id=payload.bank_account_id,
        required_account_codes=("1100", "2200"),
    )

    seen_invoices: set[uuid.UUID] = set()
    total_amt = _q2(payload.total_amount)
    alloc_total = _q2(sum((_q2(a.allocated_amount) for a in payload.allocations), _ZERO_Q2))
    if alloc_total > total_amt:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Sum of invoice allocations cannot exceed receipt total amount.",
        )

    locked_invoices: dict[uuid.UUID, SalesInvoice] = {}
    for alloc in payload.allocations:
        if alloc.invoice_id in seen_invoices:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Duplicate invoice ID in receipt allocations.",
            )
        seen_invoices.add(alloc.invoice_id)
        inv = BillingRepository.get_invoice_for_update(db, alloc.invoice_id)
        if inv is None or inv.customer_id != customer.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Allocated invoice not found for this customer.",
            )
        if inv.financial_status != "POSTED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invoice {inv.invoice_number} must be POSTED before receiving payment.",
            )
        alloc_amt = _q2(alloc.allocated_amount)
        if alloc_amt > _q2(inv.outstanding_amount):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Allocation (Rs. {alloc_amt}) exceeds outstanding amount "
                    f"(Rs. {inv.outstanding_amount}) on {inv.invoice_number}."
                ),
            )
        locked_invoices[inv.id] = inv

    receipt_number = BillingRepository.next_receipt_number(db)
    now = datetime.now(timezone.utc)
    unallocated_amt = _q2(total_amt - alloc_total)

    bank_acc: BankAccount | None = None
    if payload.payment_mode != "CASH" and payload.bank_account_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, payload.bank_account_id)
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected bank account not found or inactive.",
            )

    receipt = CustomerReceipt(
        receipt_number=receipt_number,
        customer_id=customer.id,
        receipt_date=receipt_date,
        payment_mode=payload.payment_mode,
        bank_account_id=bank_acc.id if bank_acc else None,
        reference_number=(
            payload.reference_number.strip()
            if payload.reference_number and payload.reference_number.strip()
            else None
        ),
        settlement_status=settlement_status,
        is_offline_entry=offline_flag,
        total_amount=total_amt,
        allocated_amount=alloc_total,
        unallocated_amount=unallocated_amt,
        idempotency_key=effective_idem,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        confirmed_at=now if is_confirmed else None,
        confirmed_by_user_id=current_user.id if is_confirmed else None,
        received_by_user_id=current_user.id,
    )
    db.add(receipt)
    db.flush()

    for alloc in payload.allocations:
        inv = locked_invoices[alloc.invoice_id]
        alloc_amt = _q2(alloc.allocated_amount)
        db.add(
            ReceiptAllocation(
                receipt_id=receipt.id,
                invoice_id=inv.id,
                allocated_amount=alloc_amt,
                is_confirmed=is_confirmed,
                allocated_by_user_id=current_user.id,
            )
        )
        if is_confirmed:
            _apply_confirmed_allocation_to_invoice(
                inv,
                allocated=alloc_amt,
                user_id=current_user.id,
            )

    if is_confirmed:
        journal = post_customer_receipt_journal(
            db,
            receipt_id=receipt.id,
            receipt_number=receipt.receipt_number,
            receipt_date=receipt.receipt_date,
            payment_mode=receipt.payment_mode,
            total_amount=receipt.total_amount,
            allocated_amount=receipt.allocated_amount,
            unallocated_amount=receipt.unallocated_amount,
            customer_name=customer.name,
            user_id=current_user.id,
            bank_gl_account_id=bank_acc.gl_account_id if bank_acc else None,
        )
        if journal is not None:
            receipt.journal_entry_id = journal.id
        if bank_acc is not None:
            bank_acc.current_balance = _q2(bank_acc.current_balance + total_amt)
            counter_acc = AccountingRepository.get_account_by_code(
                db, "1100" if alloc_total > _ZERO_Q2 else "2200"
            )
            db.add(
                BankTransaction(
                    bank_account_id=bank_acc.id,
                    transaction_date=receipt.receipt_date,
                    transaction_type="DEPOSIT",
                    transfer_direction="IN",
                    amount=total_amt,
                    counter_account_id=counter_acc.id,  # type: ignore[union-attr]
                    reference_number=receipt.reference_number or receipt.receipt_number,
                    description=f"{receipt.payment_mode} receipt {receipt.receipt_number} ({customer.name})",
                    journal_entry_id=receipt.journal_entry_id,
                    created_by_user_id=current_user.id,
                )
            )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_RECEIPT_CREATED",
            entity_type="customer_receipts",
            entity_id=receipt.id,
            after_data={
                "receipt_number": receipt.receipt_number,
                "payment_mode": receipt.payment_mode,
                "settlement_status": receipt.settlement_status,
                "total_amount": str(receipt.total_amount),
                "allocated_amount": str(receipt.allocated_amount),
                "unallocated_amount": str(receipt.unallocated_amount),
            },
        )
    )
    db.flush()
    db.refresh(receipt)
    return serialize_receipt(receipt)


def create_receipt(
    db: Session,
    *,
    payload: CustomerReceiptCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> CustomerReceiptResponse:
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
            operation_type="CUSTOMER_RECEIPT_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("receipt_id"):
            rec_obj = db.scalar(select(CustomerReceipt).where(CustomerReceipt.id == uuid.UUID(cached_ref["receipt_id"])))
            if rec_obj is not None:
                return serialize_receipt(rec_obj)
        existing_rec = db.scalar(
            select(CustomerReceipt).where(CustomerReceipt.idempotency_key == effective_idem)
        )
        if existing_rec is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key is already associated with another receipt.",
            )
    else:
        idem_rec = None

    resp = _create_receipt_internal(
        db,
        payload=payload,
        current_user=current_user,
        effective_idem=effective_idem,
    )
    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"receipt_id": str(resp.id), "receipt_number": resp.receipt_number},
        )
    db.commit()
    return resp


def record_split_payment(
    db: Session,
    *,
    payload: SplitPaymentCreate,
    current_user: User,
    header_idempotency_key: str | None = None,
) -> list[CustomerReceiptResponse]:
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
            operation_type="SPLIT_PAYMENT_CREATE",
            payload=payload.model_dump(mode="json"),
        )
        if cached_ref and cached_ref.get("receipt_ids"):
            recs = list(
                db.scalars(
                    select(CustomerReceipt).where(
                        CustomerReceipt.id.in_([uuid.UUID(rid) for rid in cached_ref["receipt_ids"]])
                    )
                ).all()
            )
            return [serialize_receipt(r) for r in recs]
    else:
        idem_rec = None

    inv = BillingRepository.get_invoice_for_update(db, payload.invoice_id)
    if inv is None or inv.customer_id != payload.customer_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found for the specified customer.",
        )
    if inv.financial_status != "POSTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invoice {inv.invoice_number} must be POSTED before receiving payments.",
        )

    split_total = _q2(sum((_q2(leg.amount) for leg in payload.legs), _ZERO_Q2))
    if split_total > _q2(inv.outstanding_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Total split payment (Rs. {split_total}) exceeds invoice outstanding balance "
                f"(Rs. {inv.outstanding_amount})."
            ),
        )

    created_receipts: list[CustomerReceiptResponse] = []
    for idx, leg in enumerate(payload.legs, start=1):
        leg_idem = f"{effective_idem}:leg-{idx}" if effective_idem else None
        leg_payload = CustomerReceiptCreate(
            customer_id=payload.customer_id,
            receipt_date=payload.receipt_date,
            payment_mode=leg.payment_mode,
            bank_account_id=leg.bank_account_id,
            reference_number=leg.reference_number,
            is_offline_entry=leg.is_offline_entry,
            total_amount=leg.amount,
            notes=leg.notes,
            allocations=[{"invoice_id": inv.id, "allocated_amount": leg.amount}],  # type: ignore[list-item]
        )
        created_receipts.append(
            _create_receipt_internal(
                db,
                payload=leg_payload,
                current_user=current_user,
                effective_idem=leg_idem,
            )
        )

    if idem_rec is not None:
        mark_idempotency_completed(
            idem_rec,
            {"receipt_ids": [str(r.id) for r in created_receipts]},
        )
    db.commit()
    return created_receipts


def confirm_receipt_settlement(
    db: Session,
    *,
    receipt_id: uuid.UUID,
    current_user: User,
    payload: ConfirmReceiptSettlementRequest | None = None,
) -> CustomerReceiptResponse:
    if not _has_permission(db, current_user, "billing", "confirm_settlement"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'billing:confirm_settlement' is required to confirm settlements.",
        )

    receipt = BillingRepository.get_receipt_for_update(db, receipt_id)
    if receipt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer receipt not found.")
    if receipt.settlement_status == "CONFIRMED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Receipt {receipt.receipt_number} is already confirmed.",
        )

    target_bank_id = (payload.bank_account_id if payload and payload.bank_account_id else receipt.bank_account_id)
    bank_acc: BankAccount | None = None
    if receipt.payment_mode != "CASH" and target_bank_id is not None:
        bank_acc = AccountingRepository.get_bank_account_for_update(db, target_bank_id)
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected bank account not found or inactive.",
            )
        receipt.bank_account_id = bank_acc.id

    if payload and payload.reference_number and payload.reference_number.strip():
        receipt.reference_number = payload.reference_number.strip()
    if payload and payload.settlement_date is not None:
        receipt.receipt_date = payload.settlement_date
    validate_open_posting_date(db, receipt.receipt_date)

    for alloc in receipt.allocations:
        inv = BillingRepository.get_invoice_for_update(db, alloc.invoice_id)
        if inv is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Allocated invoice missing.")
        _apply_confirmed_allocation_to_invoice(
            inv,
            allocated=_q2(alloc.allocated_amount),
            user_id=current_user.id,
        )
        alloc.is_confirmed = True

    now = datetime.now(timezone.utc)
    receipt.settlement_status = "CONFIRMED"
    receipt.confirmed_at = now
    receipt.confirmed_by_user_id = current_user.id

    journal = post_customer_receipt_journal(
        db,
        receipt_id=receipt.id,
        receipt_number=receipt.receipt_number,
        receipt_date=receipt.receipt_date,
        payment_mode=receipt.payment_mode,
        total_amount=receipt.total_amount,
        allocated_amount=receipt.allocated_amount,
        unallocated_amount=receipt.unallocated_amount,
        customer_name=receipt.customer.name if receipt.customer else "",
        user_id=current_user.id,
        bank_gl_account_id=bank_acc.gl_account_id if bank_acc else None,
    )
    if journal is not None:
        receipt.journal_entry_id = journal.id
    if bank_acc is not None:
        bank_acc.current_balance = _q2(bank_acc.current_balance + _q2(receipt.total_amount))
        counter_acc = AccountingRepository.get_account_by_code(
            db, "1100" if receipt.allocated_amount > _ZERO_Q2 else "2200"
        )
        db.add(
            BankTransaction(
                bank_account_id=bank_acc.id,
                transaction_date=receipt.receipt_date,
                transaction_type="DEPOSIT",
                transfer_direction="IN",
                amount=_q2(receipt.total_amount),
                counter_account_id=counter_acc.id,  # type: ignore[union-attr]
                reference_number=receipt.reference_number or receipt.receipt_number,
                description=f"{receipt.payment_mode} settlement {receipt.receipt_number}",
                journal_entry_id=receipt.journal_entry_id,
                created_by_user_id=current_user.id,
            )
        )

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_RECEIPT_CONFIRMED",
            entity_type="customer_receipts",
            entity_id=receipt.id,
            after_data={
                "receipt_number": receipt.receipt_number,
                "settlement_status": "CONFIRMED",
            },
        )
    )
    db.commit()
    db.refresh(receipt)
    return serialize_receipt(receipt)


def allocate_customer_advance(
    db: Session,
    *,
    receipt_id: uuid.UUID,
    payload: CustomerReceiptAllocateRequest,
    current_user: User,
) -> CustomerReceiptResponse:
    receipt = BillingRepository.get_receipt_for_update(db, receipt_id)
    if receipt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer receipt not found.")
    if receipt.settlement_status != "CONFIRMED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only CONFIRMED receipts can allocate advance balances to invoices.",
        )

    req_sum = _q2(sum((_q2(a.allocated_amount) for a in payload.allocations), _ZERO_Q2))
    if req_sum > _q2(receipt.unallocated_amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Allocation sum (Rs. {req_sum}) exceeds remaining unallocated advance "
                f"(Rs. {receipt.unallocated_amount}) on {receipt.receipt_number}."
            ),
        )

    existing_alloc_by_inv = {a.invoice_id: a for a in receipt.allocations}
    alloc_date = payload.allocation_date or datetime.now(timezone.utc).date()
    if alloc_date < receipt.receipt_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Allocation date cannot be before receipt date.",
        )
    validate_open_posting_date(db, alloc_date)

    for req in payload.allocations:
        inv = BillingRepository.get_invoice_for_update(db, req.invoice_id)
        if inv is None or inv.customer_id != receipt.customer_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Allocated invoice not found for this customer.",
            )
        amt = _q2(req.allocated_amount)
        _apply_confirmed_allocation_to_invoice(
            inv,
            allocated=amt,
            user_id=current_user.id,
        )
        if inv.id in existing_alloc_by_inv:
            alloc_row = existing_alloc_by_inv[inv.id]
            alloc_row.allocated_amount = _q2(alloc_row.allocated_amount + amt)
        else:
            alloc_row = ReceiptAllocation(
                receipt_id=receipt.id,
                invoice_id=inv.id,
                allocated_amount=amt,
                is_confirmed=True,
                allocated_by_user_id=current_user.id,
            )
            db.add(alloc_row)
            db.flush()

        post_advance_allocation_journal(
            db,
            allocation_id=alloc_row.id,
            receipt_number=receipt.receipt_number,
            invoice_number=inv.invoice_number,
            entry_date=alloc_date,
            allocated_amount=amt,
            customer_name=receipt.customer.name if receipt.customer else "",
            user_id=current_user.id,
        )

    receipt.allocated_amount = _q2(receipt.allocated_amount + req_sum)
    receipt.unallocated_amount = _q2(receipt.total_amount - receipt.allocated_amount)

    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CUSTOMER_ADVANCE_ALLOCATED",
            entity_type="customer_receipts",
            entity_id=receipt.id,
            after_data={
                "receipt_number": receipt.receipt_number,
                "newly_allocated": str(req_sum),
                "unallocated_remaining": str(receipt.unallocated_amount),
            },
        )
    )
    db.commit()
    db.refresh(receipt)
    return serialize_receipt(receipt)


def get_invoice_print_data(db: Session, *, invoice_id: uuid.UUID) -> InvoicePrintResponse:
    shop_row = BillingRepository.get_shop_settings(db)
    inv_resp = get_invoice(db, invoice_id=invoice_id)
    deliveries = list_deliveries(db, invoice_id=invoice_id)

    alloc_rows = list(
        db.scalars(
            select(ReceiptAllocation)
            .where(ReceiptAllocation.invoice_id == invoice_id)
            .order_by(ReceiptAllocation.created_at.asc())
        ).all()
    )
    allocations = [
        {
            "receipt_number": a.receipt.receipt_number if a.receipt else "",
            "receipt_date": str(a.receipt.receipt_date) if a.receipt else "",
            "payment_mode": a.receipt.payment_mode if a.receipt else "",
            "reference_number": a.receipt.reference_number if a.receipt else None,
            "settlement_status": a.receipt.settlement_status if a.receipt else "",
            "allocated_amount": str(_q2(a.allocated_amount)),
            "is_confirmed": a.is_confirmed,
        }
        for a in alloc_rows
    ]
    return InvoicePrintResponse(
        shop=ShopSettingsResponse.model_validate(shop_row),
        invoice=inv_resp,
        deliveries=deliveries,
        allocations=allocations,
    )
