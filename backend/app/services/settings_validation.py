"""Centralized ERP configuration validation for Shop, Invoice, GST, Financial Year, and Posting Accounts."""

from datetime import date, datetime
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import Account, BankAccount
from app.models.billing import SalesInvoice, ShopSettings
from app.models.governance import AccountingPeriod, FiscalYear
from app.repositories.billing import BillingRepository
from app.schemas.settings_validation import (
    SettingsValidationItem,
    SettingsValidationResponse,
    SettingsValidationStatus,
)

INDIAN_GST_STATE_NAMES: dict[str, str] = {
    "01": "Jammu & Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman & Diu (Legacy)",
    "26": "Dadra & Nagar Haveli and Daman & Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (Pre-division)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman & Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
    "99": "Centre Jurisdiction",
}

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
_INVOICE_PREFIX_RE = re.compile(r"^[A-Z0-9][A-Z0-9/-]{0,15}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_shop_gst_pair(
    gstin: str | None,
    state_code: str | None,
) -> tuple[str | None, str | None]:
    """Validate Indian GSTIN and 2-digit GST state code consistency strictly."""
    g = gstin.strip().upper() if gstin and gstin.strip() else None
    s = state_code.strip() if state_code and state_code.strip() else None
    if g is not None:
        if not _GSTIN_RE.match(g):
            raise ValueError("Invalid 15-character Indian GSTIN format.")
        if s is None:
            s = g[:2]
    if s is not None and s not in INDIAN_GST_STATE_NAMES:
        raise ValueError(f"State code '{s}' is not a valid Indian GST state code (01-38, 97, 99).")
    if g is not None and s is not None and g[:2] != s:
        raise ValueError(f"State code '{s}' must match the first two digits of GSTIN ('{g[:2]}').")
    return g, s


def inspect_invoice_sequence_status(
    db: Session,
    prefix: str,
    next_num: int,
) -> tuple[int, str | None, str | None]:
    """Return (max_issued_seq, colliding_number, exact_duplicate_code) for a given prefix."""
    clean_prefix = (prefix or "INV").strip().upper()
    prefix_tok = f"{clean_prefix}-"
    existing_codes = list(
        db.scalars(
            select(SalesInvoice.invoice_number).where(
                SalesInvoice.invoice_number.like(f"{clean_prefix}-%")
            )
        ).all()
    )
    max_seq = 0
    max_code: str | None = None
    exact_target = f"{clean_prefix}-{next_num:04d}"
    exact_dup: str | None = None
    for code in existing_codes:
        if not isinstance(code, str) or not code.startswith(prefix_tok):
            continue
        if code == exact_target:
            exact_dup = code
        tail = code[len(prefix_tok) :]
        if tail.isdigit():
            num_val = int(tail)
            if num_val > max_seq:
                max_seq = num_val
                max_code = code
    return max_seq, max_code, exact_dup


def validate_transaction_posting_config(
    db: Session,
    *,
    operation: str,
    payment_mode: str | None = None,
    bank_account_id: uuid.UUID | None = None,
    required_account_codes: tuple[str, ...] = (),
    require_invoice_sequence: bool = False,
) -> ShopSettings:
    """Block critical transaction posting when mandatory Shop, Invoice, GST, or GL settings are invalid."""
    shop = BillingRepository.get_shop_settings(db)

    if not (shop.shop_name or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot complete {operation}: Shop Name is missing in Settings -> Shop & Invoice Settings.",
        )

    if (shop.currency_code or "").strip().upper() != "INR":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Cannot complete {operation}: Store currency '{shop.currency_code}' is invalid; "
                "default currency must be INR in Settings."
            ),
        )

    gstin = (shop.gstin or "").strip().upper() or None
    state_code = (shop.state_code or "").strip() or None
    if gstin is not None:
        if not _GSTIN_RE.match(gstin):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot complete {operation}: Configured Shop GSTIN '{gstin}' is invalid. Correct it in Settings -> Shop & Invoice Settings.",
            )
        if state_code is None or state_code not in INDIAN_GST_STATE_NAMES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot complete {operation}: Shop State Code '{state_code}' is invalid for configured GSTIN. Update Settings -> Shop & Invoice Settings.",
            )
        if gstin[:2] != state_code:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Cannot complete {operation}: Shop State Code '{state_code}' conflicts with GSTIN prefix '{gstin[:2]}'. "
                    "Fix this mismatch in Settings -> Shop & Invoice Settings."
                ),
            )

    if require_invoice_sequence:
        prefix = (shop.invoice_prefix or "").strip().upper()
        if not prefix or not _INVOICE_PREFIX_RE.match(prefix):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot complete {operation}: Invalid invoice prefix in Settings -> Shop & Invoice Settings.",
            )
        if int(shop.next_invoice_number or 0) < 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot complete {operation}: Next invoice number must be >= 1 in Settings -> Shop & Invoice Settings.",
            )

    codes_needed = set(required_account_codes)
    if payment_mode:
        mode = payment_mode.strip().upper()
        if mode == "CASH":
            codes_needed.add("1010")
        elif mode in {"UPI", "BANK", "CHEQUE", "OTHER"}:
            codes_needed.add("1020")

    if bank_account_id is not None:
        bank_acc = db.scalar(select(BankAccount).where(BankAccount.id == bank_account_id))
        if bank_acc is None or not bank_acc.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot complete {operation}: Selected Bank Account is missing or inactive. Update Settings -> Bank Accounts.",
            )
        if bank_acc.gl_account_id is not None:
            mapped_gl = db.scalar(select(Account).where(Account.id == bank_acc.gl_account_id))
            if mapped_gl is None or not mapped_gl.is_active:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Cannot complete {operation}: Bank Account '{bank_acc.account_name}' points to an inactive or missing GL account. "
                        "Update Settings -> Chart of Accounts / Bank Accounts."
                    ),
                )

    if codes_needed:
        found = {
            acc.code: acc
            for acc in db.scalars(select(Account).where(Account.code.in_(sorted(codes_needed)))).all()
        }
        # Only raise for missing codes if COA has already been initialized, otherwise let _require_accounts_by_code seed
        any_accounts = db.scalar(select(func.count(Account.id))) or 0
        if any_accounts > 0:
            missing = [code for code in sorted(codes_needed) if code not in found]
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Cannot complete {operation}: Mandatory accounting ledger code(s) {', '.join(missing)} "
                        "are missing. Configure them in Settings -> Chart of Accounts."
                    ),
                )
        inactive = [f"{code} ({found[code].name})" for code in sorted(codes_needed) if code in found and not found[code].is_active]
        if inactive:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Cannot complete {operation}: Mandatory accounting account(s) {', '.join(inactive)} are inactive. "
                    "Reactivate them in Settings -> Chart of Accounts."
                ),
            )

    return shop


def validate_settings_configuration(db: Session) -> SettingsValidationResponse:
    """Evaluate all Shop, Invoice, GST, Financial Year, and Accounting settings without mutating DB."""
    shop = BillingRepository.get_shop_settings(db)
    items: list[SettingsValidationItem] = []

    def _add(
        key: str,
        category: str,
        item: str,
        item_status: SettingsValidationStatus,
        message: str,
        updated_at: datetime | None,
    ) -> None:
        items.append(
            SettingsValidationItem(
                key=key,
                category=category,
                item=item,
                status=item_status,
                message=message,
                last_updated_at=updated_at,
            )
        )

    # 1. Shop Information
    shop_name = (shop.shop_name or "").strip()
    if len(shop_name) < 2:
        _add("shop_name", "Shop Information", "Registered Shop Name", "Invalid", "Shop name is blank or shorter than 2 characters.", shop.updated_at)
    else:
        _add("shop_name", "Shop Information", "Registered Shop Name", "Valid", f"Configured as '{shop_name}'.", shop.updated_at)

    addr = (shop.address or "").strip()
    if not addr:
        _add("shop_address", "Shop Information", "Business Address", "Missing", "Registered business address is empty; required on A4 tax invoices.", shop.updated_at)
    elif len(addr) < 8:
        _add("shop_address", "Shop Information", "Business Address", "Requires verification", f"Address '{addr}' appears incomplete; verify street, town, and PIN.", shop.updated_at)
    else:
        _add("shop_address", "Shop Information", "Business Address", "Valid", f"Address configured ({len(addr)} chars).", shop.updated_at)

    gstin = (shop.gstin or "").strip().upper() or None
    state_code = (shop.state_code or "").strip() or None
    if state_code is None:
        _add("shop_state", "Shop Information", "State & GST State Code", "Missing", "Store GST state code is not set; defaults to customer state on billing.", shop.updated_at)
    elif state_code not in INDIAN_GST_STATE_NAMES:
        _add(
            "shop_state",
            "Shop Information",
            "State & GST State Code",
            "Invalid",
            f"State code '{state_code}' is not a valid Indian GST state code (01-38, 97, 99). Correct in Shop & Invoice Settings.",
            shop.updated_at,
        )
    elif gstin is not None and _GSTIN_RE.match(gstin) and gstin[:2] != state_code:
        _add(
            "shop_state",
            "Shop Information",
            "State & GST State Code",
            "Invalid",
            f"State code '{state_code}' ({INDIAN_GST_STATE_NAMES[state_code]}) does not match GSTIN state prefix '{gstin[:2]}'.",
            shop.updated_at,
        )
    else:
        _add(
            "shop_state",
            "Shop Information",
            "State & GST State Code",
            "Valid",
            f"{state_code} — {INDIAN_GST_STATE_NAMES[state_code]}",
            shop.updated_at,
        )

    if gstin is None:
        _add(
            "shop_gstin",
            "Shop Information",
            "Shop GSTIN",
            "Missing",
            "Shop GSTIN is blank. Required before issuing B2B GST tax invoices or filing GSTR-1/3B returns.",
            shop.updated_at,
        )
    elif not _GSTIN_RE.match(gstin):
        _add(
            "shop_gstin",
            "Shop Information",
            "Shop GSTIN",
            "Invalid",
            f"GSTIN '{gstin}' fails 15-character Indian GSTIN validation.",
            shop.updated_at,
        )
    else:
        _add("shop_gstin", "Shop Information", "Shop GSTIN", "Valid", f"Valid 15-char GSTIN configured ({gstin}).", shop.updated_at)

    phone = (shop.phone or "").strip()
    email = (shop.email or "").strip()
    phone_digits = re.sub(r"\D+", "", phone)
    if not phone and not email:
        _add("shop_contact", "Shop Information", "Contact Number & Email", "Missing", "Neither phone number nor store email is configured.", shop.updated_at)
    elif phone and not (7 <= len(phone_digits) <= 15):
        _add("shop_contact", "Shop Information", "Contact Number & Email", "Invalid", f"Contact number '{phone}' must have 7-15 digits.", shop.updated_at)
    elif email and not _EMAIL_RE.match(email):
        _add("shop_contact", "Shop Information", "Contact Number & Email", "Invalid", f"Store email '{email}' is not a valid email address.", shop.updated_at)
    elif not phone or not email:
        missing_part = "email address" if not email else "contact phone number"
        _add("shop_contact", "Shop Information", "Contact Number & Email", "Requires verification", f"Store {missing_part} is blank; recommended for invoice header.", shop.updated_at)
    else:
        _add("shop_contact", "Shop Information", "Contact Number & Email", "Valid", f"Phone and email ({email}) configured.", shop.updated_at)

    currency = (shop.currency_code or "").strip().upper()
    if currency == "INR":
        _add("shop_currency", "Shop Information", "Default Currency", "Valid", "INR (Indian Rupee) configured.", shop.updated_at)
    else:
        _add("shop_currency", "Shop Information", "Default Currency", "Invalid", f"Currency '{shop.currency_code}' must be INR.", shop.updated_at)

    # 2. Invoice Configuration
    inv_prefix = (shop.invoice_prefix or "").strip().upper()
    next_no = int(shop.next_invoice_number or 0)
    if not inv_prefix or not _INVOICE_PREFIX_RE.match(inv_prefix):
        _add("inv_prefix", "Invoice Configuration", "Invoice Prefix", "Invalid", "Invoice prefix must be 1-16 uppercase alphanumeric/'-' characters.", shop.updated_at)
    else:
        _add("inv_prefix", "Invoice Configuration", "Invoice Prefix", "Valid", f"Prefix '{inv_prefix}' configured.", shop.updated_at)

    max_issued, max_code, exact_dup = inspect_invoice_sequence_status(db, inv_prefix or "INV", max(1, next_no))
    if next_no < 1:
        _add("inv_sequence", "Invoice Configuration", "Invoice Numbering Sequence", "Invalid", "Next invoice number must be at least 1.", shop.updated_at)
    elif exact_dup is not None or next_no <= max_issued:
        _add(
            "inv_sequence",
            "Invoice Configuration",
            "Invoice Numbering Sequence",
            "Requires verification",
            f"Configured next number {next_no} is behind or matches issued invoice {exact_dup or max_code}; next safe sequence is {max_issued + 1}.",
            shop.updated_at,
        )
    else:
        _add(
            "inv_sequence",
            "Invoice Configuration",
            "Invoice Numbering Sequence",
            "Valid",
            f"Next invoice {inv_prefix}-{next_no:04d} is clear of all {max_issued} issued numbers.",
            shop.updated_at,
        )

    psize = (shop.print_size or "").strip().upper()
    pfmt = (shop.print_format or "").strip()
    if psize not in {"A4", "A5", "THERMAL"} or not pfmt:
        _add("inv_print", "Invoice Configuration", "Print Format & Company Details", "Invalid", f"Unsupported print size '{shop.print_size}' or blank print format.", shop.updated_at)
    elif not addr or not phone:
        _add("inv_print", "Invoice Configuration", "Print Format & Company Details", "Requires verification", f"Print layout {psize} ({pfmt}) configured, but store address/phone for print header is incomplete.", shop.updated_at)
    else:
        _add("inv_print", "Invoice Configuration", "Print Format & Company Details", "Valid", f"{psize} ({pfmt}) with store print details ready.", shop.updated_at)

    if gstin is not None and state_code in INDIAN_GST_STATE_NAMES and gstin[:2] == state_code:
        _add(
            "inv_gst_policy",
            "Invoice Configuration",
            "GST Invoice & Supply Settings",
            "Valid",
            f"CGST+SGST / IGST supply routing ready from state {state_code}; round-off={'On' if shop.enable_round_off else 'Off'}.",
            shop.updated_at,
        )
    elif state_code not in INDIAN_GST_STATE_NAMES:
        _add(
            "inv_gst_policy",
            "Invoice Configuration",
            "GST Invoice & Supply Settings",
            "Invalid",
            f"Valid GST State Code required for accurate Intra-State (CGST+SGST) vs Inter-State (IGST) split (current='{state_code}').",
            shop.updated_at,
        )
    else:
        _add(
            "inv_gst_policy",
            "Invoice Configuration",
            "GST Invoice & Supply Settings",
            "Requires verification",
            f"State code '{state_code}' set, but Shop GSTIN is missing; verify before issuing B2B tax invoices.",
            shop.updated_at,
        )

    # 3. Financial Configuration
    today = date.today()
    all_fys = list(db.scalars(select(FiscalYear).order_by(FiscalYear.start_date.desc())).all())
    fy_updated = max((f.updated_at for f in all_fys if f.updated_at is not None), default=shop.updated_at)
    active_fy = next((f for f in all_fys if f.status == "ACTIVE"), None)
    if active_fy is None:
        _add(
            "fin_fy",
            "Financial Configuration",
            "Financial Year Association",
            "Missing",
            f"FY label '{shop.financial_year_label}' saved, but no ACTIVE Fiscal Year exists in Financial Years & Periods.",
            fy_updated,
        )
    elif not (active_fy.start_date <= today <= active_fy.end_date):
        _add(
            "fin_fy",
            "Financial Configuration",
            "Financial Year Association",
            "Requires verification",
            f"Active FY {active_fy.code} ({active_fy.start_date} to {active_fy.end_date}) does not cover today ({today}).",
            active_fy.updated_at,
        )
    else:
        open_periods = db.scalar(
            select(func.count(AccountingPeriod.id)).where(
                AccountingPeriod.fiscal_year_id == active_fy.id,
                AccountingPeriod.status == "OPEN",
            )
        ) or 0
        if open_periods == 0:
            _add(
                "fin_fy",
                "Financial Configuration",
                "Financial Year Association",
                "Requires verification",
                f"Active FY {active_fy.code} has no OPEN monthly accounting periods.",
                active_fy.updated_at,
            )
        else:
            _add(
                "fin_fy",
                "Financial Configuration",
                "Financial Year Association",
                "Valid",
                f"Active {active_fy.code} ({active_fy.start_date} to {active_fy.end_date}, {open_periods} open period(s)).",
                active_fy.updated_at,
            )

    all_accounts = {a.code: a for a in db.scalars(select(Account)).all()}
    bank_rows = list(db.scalars(select(BankAccount)).all())

    pay_codes = ("1010", "1020", "1030")
    missing_pay = [c for c in pay_codes if c not in all_accounts]
    inactive_pay = [f"{c} ({all_accounts[c].name})" for c in pay_codes if c in all_accounts and not all_accounts[c].is_active]
    pay_updated = max((all_accounts[c].updated_at for c in pay_codes if c in all_accounts and all_accounts[c].updated_at), default=None)
    bad_banks = [
        b.account_name
        for b in bank_rows
        if b.is_active and b.gl_account_id is not None and (b.gl_account is None or not b.gl_account.is_active)
    ]
    if missing_pay or inactive_pay or bad_banks:
        parts = []
        if missing_pay:
            parts.append(f"missing GL codes: {', '.join(missing_pay)}")
        if inactive_pay:
            parts.append(f"inactive GL accounts: {', '.join(inactive_pay)}")
        if bad_banks:
            parts.append(f"broken bank GL link(s): {', '.join(bad_banks)}")
        _add(
            "fin_payment_accounts",
            "Financial Configuration",
            "Default Payment Modes & Cash/Bank Mappings",
            "Invalid",
            "Payment posting blocked: " + "; ".join(parts) + ".",
            pay_updated,
        )
    elif not any(b.is_active for b in bank_rows):
        _add(
            "fin_payment_accounts",
            "Financial Configuration",
            "Default Payment Modes & Cash/Bank Mappings",
            "Requires verification",
            "Cash (1010) and Bank Control (1020) active; add a dedicated active Bank Account for UPI/NEFT reconciliation.",
            pay_updated,
        )
    else:
        active_banks = sum(1 for b in bank_rows if b.is_active)
        _add(
            "fin_payment_accounts",
            "Financial Configuration",
            "Default Payment Modes & Cash/Bank Mappings",
            "Valid",
            f"Cash (1010), Bank Control (1020), Petty Cash (1030), and {active_banks} active Bank Account(s) ready.",
            pay_updated,
        )

    gst_codes = ("1310", "1320", "1330", "2310", "2320", "2330")
    missing_gst = [c for c in gst_codes if c not in all_accounts]
    inactive_gst = [f"{c} ({all_accounts[c].name})" for c in gst_codes if c in all_accounts and not all_accounts[c].is_active]
    gst_updated = max((all_accounts[c].updated_at for c in gst_codes if c in all_accounts and all_accounts[c].updated_at), default=None)
    if missing_gst or inactive_gst:
        _add(
            "fin_gst_accounts",
            "Financial Configuration",
            "GST Input & Output Ledger Accounts",
            "Invalid",
            f"Missing ({', '.join(missing_gst) or 'none'}) / inactive ({', '.join(inactive_gst) or 'none'}) GST control accounts.",
            gst_updated,
        )
    else:
        _add(
            "fin_gst_accounts",
            "Financial Configuration",
            "GST Input & Output Ledger Accounts",
            "Valid",
            "Input GST (1310/1320/1330) and Output GST (2310/2320/2330) active.",
            gst_updated,
        )

    core_codes = ("1100", "1150", "1200", "2100", "2120", "2150", "2200", "4100", "4110", "5100")
    missing_core = [c for c in core_codes if c not in all_accounts]
    inactive_core = [f"{c} ({all_accounts[c].name})" for c in core_codes if c in all_accounts and not all_accounts[c].is_active]
    core_updated = max((all_accounts[c].updated_at for c in core_codes if c in all_accounts and all_accounts[c].updated_at), default=None)
    if missing_core or inactive_core:
        _add(
            "fin_core_accounts",
            "Financial Configuration",
            "Core Accounting & Posting Mappings",
            "Invalid",
            f"Missing ({', '.join(missing_core) or 'none'}) / inactive ({', '.join(inactive_core) or 'none'}) core accounts.",
            core_updated,
        )
    else:
        _add(
            "fin_core_accounts",
            "Financial Configuration",
            "Core Accounting & Posting Mappings",
            "Valid",
            "AR (1100), AP (2100), GRNI (2150), Inventory (1200), Advances (1150/2200), Sales (4100/4110), and COGS (5100) active.",
            core_updated,
        )

    valid_c = sum(1 for x in items if x.status == "Valid")
    missing_c = sum(1 for x in items if x.status == "Missing")
    invalid_c = sum(1 for x in items if x.status == "Invalid")
    req_ver_c = sum(1 for x in items if x.status == "Requires verification")

    blocking_keys = {
        "shop_name",
        "shop_currency",
        "inv_prefix",
        "fin_payment_accounts",
        "fin_gst_accounts",
        "fin_core_accounts",
    }
    has_hard_blocker = any(x.key in blocking_keys and x.status == "Invalid" for x in items) or (
        gstin is not None and any(x.key in {"shop_gstin", "shop_state"} and x.status == "Invalid" for x in items)
    )

    if invalid_c > 0:
        overall: SettingsValidationStatus = "Invalid"
    elif missing_c > 0:
        overall = "Missing"
    elif req_ver_c > 0:
        overall = "Requires verification"
    else:
        overall = "Valid"

    return SettingsValidationResponse(
        overall_status=overall,
        can_post_transactions=not has_hard_blocker,
        valid_count=valid_c,
        missing_count=missing_c,
        invalid_count=invalid_c,
        requires_verification_count=req_ver_c,
        last_updated_at=shop.updated_at,
        items=items,
    )
