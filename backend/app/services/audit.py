"""Read-only Global Audit Log Viewer service with strict RBAC, SQL pagination, and PII/secret redaction."""

from datetime import date, datetime, time, timezone
from math import ceil
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import Text, and_, asc, cast, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.governance import AuditLog
from app.schemas.audit import (
    AuditFilterMetadataResponse,
    AuditLogDetailResponse,
    AuditLogListResponse,
    AuditLogSummaryItem,
    AuditModuleOption,
    AuditStatus,
    AuditUserOption,
)
from app.services.auth import get_user_permissions, get_user_roles

_AUTH_USER_ACTIONS: frozenset[str] = frozenset(
    {
        "LOGIN_SUCCESS",
        "LOGIN_FAILED",
        "LOGIN_MFA_CHALLENGED",
        "LOGIN_TOTP_SUCCESS",
        "LOGIN_TOTP_FAILED",
        "LOGIN_RECOVERY_CODE_USED",
        "LOGOUT",
        "LOGOUT_OTHER_SESSIONS",
        "PASSWORD_CHANGED",
        "PASSWORD_RESET_OTP_SENT",
        "PASSWORD_RESET_OTP_VERIFIED",
        "PASSWORD_RESET_OTP_DELIVERY_FAILED",
        "PASSWORD_RESET_COMPLETED",
        "TOTP_ENROLLMENT_STARTED",
        "TOTP_REPLACED",
        "TOTP_DISABLED",
        "MFA_RECOVERY_CODES_REGENERATED",
        "SESSION_REVOKED",
        "USER_SESSIONS_REVOKED",
        "REFRESH_TOKEN_REUSE_DETECTED",
        "USER_BOOTSTRAPPED",
        "OWNER_SETUP_COMPLETED",
    }
)

AUDIT_MODULE_SPECS: tuple[tuple[str, str], ...] = (
    ("AUTHENTICATION", "Authentication"),
    ("INVENTORY", "Inventory"),
    ("STOCK_ADJUSTMENTS", "Stock Adjustments"),
    ("PURCHASE_AND_GRN", "Purchase & GRN"),
    ("SUPPLIER_BILLS_PAYMENTS", "Supplier Bills & Payments"),
    ("BILLING_AND_RETURNS", "Billing & Sales Returns"),
    ("CUSTOMER_SUPPLIER_LEDGERS", "Customer & Supplier Ledgers"),
    ("EXPENSES", "Expenses"),
    ("ACCOUNTING_AND_JOURNALS", "Accounting & Journals"),
    ("SETTINGS_AND_USERS", "Settings & User Management"),
)

_MODULE_LABELS: dict[str, str] = dict(AUDIT_MODULE_SPECS)

_SECRET_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "otp",
    "totp",
    "recovery",
    "encryption_key",
    "private_key",
    "api_key",
    "credential",
    "authorization",
    "cookie",
    "jwt",
    "hash",
    "salt",
    "session_id",
)

_PII_MASK_KEYS: frozenset[str] = frozenset(
    {
        "email",
        "mobile",
        "mobile_number",
        "phone",
        "phone_number",
        "address",
        "street_address",
        "pan",
        "aadhaar",
        "bank_account_number",
        "account_number",
        "ifsc",
        "ifsc_code",
    }
)

_REF_KEYS: tuple[str, ...] = (
    "invoice_number",
    "bill_number",
    "po_number",
    "grn_number",
    "return_number",
    "receipt_number",
    "refund_number",
    "payment_number",
    "expense_number",
    "entry_number",
    "reversal_entry_number",
    "adjustment_number",
    "closing_journal_number",
    "file_name",
    "closing_date",
    "sku",
    "code",
    "period_name",
    "fiscal_year_name",
    "role_name",
    "username",
    "name",
)


def require_audit_viewer_access(db: Session, current_user: User) -> None:
    """Restrict global audit logs strictly to authorized Owner or Administrator users."""
    roles = {r.lower() for r in get_user_roles(db, current_user.id)}
    if "owner" in roles:
        return
    if "admin" not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only authorized Owner or Administrator users may access the global audit log.",
        )
    perms = get_user_permissions(db, current_user.id)
    if "audit:view" not in perms:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'audit:view' is required to inspect global audit logs.",
        )


def _mask_email(raw: str) -> str:
    s = raw.strip()
    if "@" not in s:
        return "***"
    local, domain = s.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _mask_phone_or_id(raw: str) -> str:
    s = raw.strip()
    if len(s) <= 4:
        return "****"
    return f"{'*' * (len(s) - 4)}{s[-4:]}"


def redact_audit_payload(value: Any) -> Any:
    """Defense-in-depth read-time sanitizer hiding secrets and masking personal contact/account data."""
    if value is None:
        return None
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            k_low = k_str.strip().lower()
            if any(m in k_low for m in _SECRET_MARKERS):
                cleaned[k_str] = "[REDACTED]"
            elif k_low in _PII_MASK_KEYS and isinstance(v, str) and v.strip():
                if "email" in k_low:
                    cleaned[k_str] = _mask_email(v)
                elif "address" in k_low:
                    cleaned[k_str] = "[MASKED ADDRESS]"
                else:
                    cleaned[k_str] = _mask_phone_or_id(v)
            else:
                cleaned[k_str] = redact_audit_payload(v)
        return cleaned
    if isinstance(value, list):
        return [redact_audit_payload(item) for item in value]
    return value


def classify_audit_module(entity_type: str, action: str) -> tuple[str, str]:
    et = (entity_type or "").strip().lower()
    act = (action or "").strip().upper()

    if et == "refresh_tokens" or (et == "users" and act in _AUTH_USER_ACTIONS):
        return "AUTHENTICATION", _MODULE_LABELS["AUTHENTICATION"]
    if et in {"products", "product_categories"}:
        return "INVENTORY", _MODULE_LABELS["INVENTORY"]
    if et in {"stock_adjustment", "stock_adjustments"}:
        return "STOCK_ADJUSTMENTS", _MODULE_LABELS["STOCK_ADJUSTMENTS"]
    if et in {"purchase_orders", "goods_receipt_notes"}:
        return "PURCHASE_AND_GRN", _MODULE_LABELS["PURCHASE_AND_GRN"]
    if et in {"supplier_bills", "supplier_payments", "purchase_returns"}:
        return "SUPPLIER_BILLS_PAYMENTS", _MODULE_LABELS["SUPPLIER_BILLS_PAYMENTS"]
    if et in {"customers", "suppliers"} or act in {
        "CUSTOMER_ADVANCE_ALLOCATED",
        "SUPPLIER_ADVANCE_ALLOCATED",
    }:
        return "CUSTOMER_SUPPLIER_LEDGERS", _MODULE_LABELS["CUSTOMER_SUPPLIER_LEDGERS"]
    if et in {
        "sales_invoices",
        "sales_deliveries",
        "sales_returns",
        "customer_receipts",
        "customer_refunds",
    }:
        return "BILLING_AND_RETURNS", _MODULE_LABELS["BILLING_AND_RETURNS"]
    if et in {"expenses", "expense_categories", "expense_payments"}:
        return "EXPENSES", _MODULE_LABELS["EXPENSES"]
    if et in {
        "accounts",
        "journal_entries",
        "bank_accounts",
        "bank_transactions",
        "bank_statement_imports",
        "bank_statement_lines",
        "daily_cash_closings",
    }:
        return "ACCOUNTING_AND_JOURNALS", _MODULE_LABELS["ACCOUNTING_AND_JOURNALS"]
    return "SETTINGS_AND_USERS", _MODULE_LABELS["SETTINGS_AND_USERS"]


def _module_sql_clause(module_key: str):
    key = module_key.strip().upper()
    if key == "AUTHENTICATION":
        return or_(
            AuditLog.entity_type == "refresh_tokens",
            and_(AuditLog.entity_type == "users", AuditLog.action.in_(_AUTH_USER_ACTIONS)),
        )
    if key == "INVENTORY":
        return AuditLog.entity_type.in_(("products", "product_categories"))
    if key == "STOCK_ADJUSTMENTS":
        return AuditLog.entity_type.in_(("stock_adjustment", "stock_adjustments"))
    if key == "PURCHASE_AND_GRN":
        return AuditLog.entity_type.in_(("purchase_orders", "goods_receipt_notes"))
    if key == "SUPPLIER_BILLS_PAYMENTS":
        return AuditLog.entity_type.in_(("supplier_bills", "supplier_payments", "purchase_returns"))
    if key == "CUSTOMER_SUPPLIER_LEDGERS":
        return or_(
            AuditLog.entity_type.in_(("customers", "suppliers")),
            AuditLog.action.in_(("CUSTOMER_ADVANCE_ALLOCATED", "SUPPLIER_ADVANCE_ALLOCATED")),
        )
    if key == "BILLING_AND_RETURNS":
        return or_(
            AuditLog.entity_type.in_(
                ("sales_invoices", "sales_deliveries", "sales_returns", "customer_refunds")
            ),
            and_(
                AuditLog.entity_type == "customer_receipts",
                AuditLog.action != "CUSTOMER_ADVANCE_ALLOCATED",
            ),
        )
    if key == "EXPENSES":
        return AuditLog.entity_type.in_(("expenses", "expense_categories", "expense_payments"))
    if key == "ACCOUNTING_AND_JOURNALS":
        return AuditLog.entity_type.in_(
            (
                "accounts",
                "journal_entries",
                "bank_accounts",
                "bank_transactions",
                "bank_statement_imports",
                "bank_statement_lines",
                "daily_cash_closings",
            )
        )
    if key == "SETTINGS_AND_USERS":
        known_other = (
            "refresh_tokens",
            "products",
            "product_categories",
            "stock_adjustment",
            "stock_adjustments",
            "purchase_orders",
            "goods_receipt_notes",
            "supplier_bills",
            "supplier_payments",
            "purchase_returns",
            "customers",
            "suppliers",
            "sales_invoices",
            "sales_deliveries",
            "sales_returns",
            "customer_receipts",
            "customer_refunds",
            "expenses",
            "expense_categories",
            "expense_payments",
            "accounts",
            "journal_entries",
            "bank_accounts",
            "bank_transactions",
            "bank_statement_imports",
            "bank_statement_lines",
            "daily_cash_closings",
            "users",
        )
        return or_(
            ~AuditLog.entity_type.in_(known_other),
            and_(AuditLog.entity_type == "users", ~AuditLog.action.in_(_AUTH_USER_ACTIONS)),
        )
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Unsupported module filter '{module_key}'.",
    )


def _derive_status(action: str) -> AuditStatus:
    act = (action or "").upper()
    if act.endswith("_FAILED") or "FAILURE" in act or act == "DATABASE_BACKUP_FAILED":
        return "FAILED"
    if any(
        tok in act
        for tok in (
            "REUSE_DETECTED",
            "REVOKED",
            "REVERSED",
            "REJECTED",
            "CANCELLED",
            "DEACTIVATED",
            "REOPENED",
            "DELETED",
            "IGNORED",
        )
    ):
        return "WARNING"
    return "SUCCESS"


def _humanize_action(action: str) -> str:
    return (action or "").replace("_", " ").strip().title()


def _extract_reference(
    entity_id: uuid.UUID,
    before_data: dict[str, Any] | None,
    after_data: dict[str, Any] | None,
) -> str:
    for payload in (after_data, before_data):
        if isinstance(payload, dict):
            for key in _REF_KEYS:
                val = payload.get(key)
                if isinstance(val, (str, int)) and str(val).strip():
                    return str(val).strip()
    return str(entity_id)[:8].upper()


def _build_description(
    action: str,
    reference_id: str,
    before_data: dict[str, Any] | None,
    after_data: dict[str, Any] | None,
) -> str:
    label = _humanize_action(action)
    safe_after = after_data if isinstance(after_data, dict) else {}
    safe_before = before_data if isinstance(before_data, dict) else {}

    details: list[str] = []
    reason = safe_after.get("reopening_reason") or safe_after.get("reason") or safe_after.get("closing_notes")
    if isinstance(reason, str) and reason.strip():
        details.append(reason.strip()[:90])

    amt = (
        safe_after.get("grand_total")
        or safe_after.get("total_amount")
        or safe_after.get("total_debit")
        or safe_after.get("amount")
    )
    if amt not in (None, "", "0.00"):
        details.append(f"Rs. {amt}")

    mode = safe_after.get("payment_mode")
    if isinstance(mode, str) and mode.strip():
        details.append(mode.strip().upper())

    status_val = safe_after.get("status") or safe_after.get("financial_status")
    if isinstance(status_val, str) and status_val.strip():
        details.append(status_val.strip().upper())
    elif isinstance(safe_before.get("status"), str) and not status_val:
        details.append(f"was {safe_before.get('status')}")

    base = f"{label} ({reference_id})"
    return f"{base} — {', '.join(details)}" if details else base


def _serialize_summary(row: AuditLog, user_name: str) -> AuditLogSummaryItem:
    safe_before = redact_audit_payload(row.before_data)
    safe_after = redact_audit_payload(row.after_data)
    mod_key, mod_label = classify_audit_module(row.entity_type, row.action)
    ref_id = _extract_reference(row.entity_id, safe_before, safe_after)
    return AuditLogSummaryItem(
        id=row.id,
        created_at=row.created_at,
        user_id=row.user_id,
        user_name=user_name,
        action=row.action,
        action_label=_humanize_action(row.action),
        module_key=mod_key,
        module_label=mod_label,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        reference_id=ref_id,
        description=_build_description(row.action, ref_id, safe_before, safe_after),
        status=_derive_status(row.action),
        ip_address=row.ip_address,
        correlation_id=row.correlation_id,
    )


def get_audit_filter_metadata(db: Session, *, current_user: User) -> AuditFilterMetadataResponse:
    require_audit_viewer_access(db, current_user)
    distinct_actions = [
        a for a in db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action.asc())).all() if a
    ]
    user_rows = db.execute(
        select(User.id, User.full_name, User.username)
        .where(
            or_(
                User.id.in_(select(AuditLog.user_id).where(AuditLog.user_id.is_not(None))),
                User.is_active.is_(True),
            )
        )
        .order_by(User.full_name.asc(), User.username.asc())
    ).all()
    return AuditFilterMetadataResponse(
        modules=[AuditModuleOption(key=k, label=lbl) for k, lbl in AUDIT_MODULE_SPECS],
        actions=distinct_actions,
        users=[
            AuditUserOption(id=uid, name=(full_name or uname), username=uname)
            for uid, full_name, uname in user_rows
        ],
    )


def list_audit_logs(
    db: Session,
    *,
    current_user: User,
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: uuid.UUID | None = None,
    module: str | None = None,
    action: str | None = None,
    reference: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 25,
) -> AuditLogListResponse:
    require_audit_viewer_access(db, current_user)

    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="From date cannot be later than To date.",
        )

    filters: list[Any] = []
    if date_from is not None:
        filters.append(AuditLog.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to is not None:
        filters.append(AuditLog.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if module and module.strip():
        filters.append(_module_sql_clause(module))
    if action and action.strip():
        filters.append(func.upper(AuditLog.action) == action.strip().upper())
    if reference and reference.strip():
        ref_pat = f"%{reference.strip()}%"
        filters.append(
            or_(
                cast(AuditLog.entity_id, Text).ilike(ref_pat),
                cast(AuditLog.after_data, Text).ilike(ref_pat),
                cast(AuditLog.before_data, Text).ilike(ref_pat),
                AuditLog.correlation_id.ilike(ref_pat),
            )
        )
    if search and search.strip():
        pat = f"%{search.strip()}%"
        filters.append(
            or_(
                AuditLog.action.ilike(pat),
                AuditLog.entity_type.ilike(pat),
                cast(AuditLog.entity_id, Text).ilike(pat),
                cast(AuditLog.after_data, Text).ilike(pat),
                cast(AuditLog.before_data, Text).ilike(pat),
                AuditLog.correlation_id.ilike(pat),
                User.full_name.ilike(pat),
                User.username.ilike(pat),
            )
        )

    base_join = select(AuditLog).outerjoin(User, User.id == AuditLog.user_id)
    if filters:
        base_join = base_join.where(*filters)

    total = int(
        db.scalar(
            select(func.count(AuditLog.id))
            .select_from(AuditLog)
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(*filters)
        )
        or 0
    )

    sort_col_map = {
        "created_at": AuditLog.created_at,
        "action": AuditLog.action,
        "entity_type": AuditLog.entity_type,
        "user_name": func.coalesce(User.full_name, User.username, "System"),
    }
    order_col = sort_col_map.get(sort_by, AuditLog.created_at)
    order_fn = asc if sort_dir == "asc" else desc

    offset = (page - 1) * page_size
    rows = db.execute(
        select(AuditLog, func.coalesce(User.full_name, User.username, "System"))
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(*filters)
        .order_by(order_fn(order_col), desc(AuditLog.id))
        .offset(offset)
        .limit(page_size)
    ).all()

    items = [_serialize_summary(audit_row, actor_name) for audit_row, actor_name in rows]
    total_pages = max(1, ceil(total / page_size)) if total > 0 else 1
    return AuditLogListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_audit_log_detail(
    db: Session,
    *,
    audit_id: uuid.UUID,
    current_user: User,
) -> AuditLogDetailResponse:
    require_audit_viewer_access(db, current_user)
    row = db.execute(
        select(AuditLog, func.coalesce(User.full_name, User.username, "System"))
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(AuditLog.id == audit_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit log entry not found.")
    audit_row, actor_name = row
    safe_before = redact_audit_payload(audit_row.before_data)
    safe_after = redact_audit_payload(audit_row.after_data)
    mod_key, mod_label = classify_audit_module(audit_row.entity_type, audit_row.action)
    ref_id = _extract_reference(audit_row.entity_id, safe_before, safe_after)
    return AuditLogDetailResponse(
        id=audit_row.id,
        created_at=audit_row.created_at,
        user_id=audit_row.user_id,
        user_name=actor_name,
        action=audit_row.action,
        action_label=_humanize_action(audit_row.action),
        module_key=mod_key,
        module_label=mod_label,
        entity_type=audit_row.entity_type,
        entity_id=audit_row.entity_id,
        reference_id=ref_id,
        description=_build_description(audit_row.action, ref_id, safe_before, safe_after),
        status=_derive_status(audit_row.action),
        ip_address=audit_row.ip_address,
        correlation_id=audit_row.correlation_id,
        before_data=safe_before if isinstance(safe_before, dict) else None,
        after_data=safe_after if isinstance(safe_after, dict) else None,
    )
