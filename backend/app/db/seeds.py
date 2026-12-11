"""Idempotent database seed utilities for RBAC roles, permissions, and agricultural defaults."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.auth.permission import Permission, RolePermission
from app.models.auth.role import Role


@dataclass(frozen=True, slots=True)
class StandardRoleSpec:
    """Definition for a built-in RBAC role."""

    name: str
    display_name: str
    description: str


STANDARD_ROLES: tuple[StandardRoleSpec, ...] = (
    StandardRoleSpec(
        name="owner",
        display_name="Owner",
        description="Business owner with full administrative, financial, and override authority.",
    ),
    StandardRoleSpec(
        name="admin",
        display_name="Administrator",
        description="Configurable administrator managing users, configuration, and operations.",
    ),
    StandardRoleSpec(
        name="manager",
        display_name="Manager",
        description="Store operations manager overseeing approvals, inventory, sales, and purchasing.",
    ),
    StandardRoleSpec(
        name="accountant",
        display_name="Accountant",
        description="Accounting specialist managing journals, GST, reconciliations, assets, and periods.",
    ),
    StandardRoleSpec(
        name="staff",
        display_name="Staff",
        description="Counter and store staff handling daily billing, receipts, and stock operations.",
    ),
)

SPECIALIZED_ROLES: tuple[StandardRoleSpec, ...] = (
    StandardRoleSpec(
        name="sales_staff",
        display_name="Sales Staff",
        description="Sales team managing billing, customer operations, and authorized customer receipts.",
    ),
    StandardRoleSpec(
        name="inventory_staff",
        display_name="Inventory Staff",
        description="Warehouse team managing products, stock movements, adjustments, and goods receipts.",
    ),
)

ALL_ROLE_SPECS: tuple[StandardRoleSpec, ...] = STANDARD_ROLES + SPECIALIZED_ROLES

PERMISSION_SPECS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("dashboard", "view", "View live ERP dashboard metrics", ("owner", "admin", "manager", "accountant", "staff", "sales_staff", "inventory_staff")),
    ("inventory_catalog", "view", "View products and stock levels", ("owner", "admin", "manager", "accountant", "staff", "sales_staff", "inventory_staff")),
    ("inventory_catalog", "manage", "Create and edit products", ("owner", "admin", "manager", "staff", "inventory_staff")),
    ("inventory_stock", "adjust", "Create and cancel stock adjustment requests", ("owner", "admin", "manager", "staff", "inventory_staff")),
    ("inventory_stock", "approve", "Approve or reject two-person stock adjustments", ("owner", "admin", "manager")),
    ("categories", "manage", "Create, edit, and deactivate categories", ("owner", "admin", "manager", "inventory_staff")),
    ("suppliers", "view", "View suppliers and price history", ("owner", "admin", "manager", "accountant", "staff", "inventory_staff")),
    ("suppliers", "manage", "Create and edit suppliers", ("owner", "admin", "manager")),
    ("purchasing", "view", "View purchase orders and GRNs", ("owner", "admin", "manager", "accountant", "staff", "inventory_staff")),
    ("purchasing", "create", "Create purchase orders", ("owner", "admin", "manager", "staff")),
    ("purchasing", "approve", "Approve or cancel purchase orders", ("owner", "admin", "manager")),
    ("purchasing", "receive", "Post goods receipt notes (GRN)", ("owner", "admin", "manager", "staff", "inventory_staff")),
    ("purchasing", "bill", "Create, post, and reverse supplier bills", ("owner", "admin", "manager", "accountant")),
    ("purchasing", "pay", "Record supplier payments and advance allocations", ("owner", "admin", "manager", "accountant")),
    ("purchasing", "return", "Create, post, and reverse purchase returns and debit notes", ("owner", "admin", "manager")),
    ("ledgers", "view", "View customer and supplier ledgers and ageing statements", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("ledgers", "export", "Export customer and supplier ledger Excel and PDF statements", ("owner", "admin", "manager", "accountant")),
    ("accounting", "view", "View chart of accounts and journals", ("owner", "admin", "manager", "accountant")),
    ("accounting", "manage", "Post journal, bank, and petty cash entries", ("owner", "admin", "accountant")),
    ("accounting", "reverse", "Reverse posted journal entries", ("owner", "admin", "accountant")),
    ("reports", "view", "View financial and inventory reports", ("owner", "admin", "manager", "accountant")),
    ("settings", "manage", "Manage ERP configuration and accounts", ("owner", "admin")),
    ("audit", "view", "View global immutable audit logs and event details", ("owner", "admin")),
    ("fiscal", "view", "View financial years, accounting periods, and closing status", ("owner", "admin", "manager", "accountant")),
    ("fiscal", "manage", "Create and activate financial years and generate monthly periods", ("owner", "admin")),
    ("fiscal", "close", "Validate and close accounting periods and perform year-end closing", ("owner", "admin", "accountant")),
    ("fiscal", "reopen", "Reopen closed accounting periods with mandatory audit reason", ("owner", "admin")),
    ("backup", "view", "View database backup history, schedule status, and recovery guidance", ("owner", "admin")),
    ("backup", "manage", "Trigger manual backups, verify archive integrity, and run retention cleanup", ("owner", "admin")),
    ("users", "view", "View user accounts, invitations, and activity", ("owner", "admin")),
    ("users", "invite", "Send, resend, and revoke employee invitations", ("owner", "admin")),
    ("users", "manage", "Edit employee roles, status, and revoke sessions", ("owner", "admin")),
    ("roles", "manage", "Configure role permission assignments", ("owner", "admin")),
    ("customers", "view", "View customers and balances", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("customers", "manage", "Create and edit customer profiles", ("owner", "admin", "manager", "staff", "sales_staff")),
    ("billing", "view", "View sales invoices, deliveries, and receipts", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("billing", "create", "Create draft sales invoices", ("owner", "admin", "manager", "staff", "sales_staff")),
    ("billing", "post", "Post sales invoices", ("owner", "admin", "manager", "staff", "sales_staff")),
    ("billing", "deliver", "Create stock deliveries against invoices", ("owner", "admin", "manager", "staff", "sales_staff")),
    ("billing", "receipt", "Record customer receipts and allocate payments", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("billing", "confirm_settlement", "Confirm offline UPI or cheque settlements", ("owner", "admin", "manager", "accountant")),
    ("billing", "reverse", "Reverse posted invoices and create credit notes", ("owner", "admin", "manager")),
    ("billing", "override_price", "Override catalog selling price on invoice", ("owner", "admin", "manager")),
    ("billing", "override_discount", "Apply line or invoice discounts", ("owner", "admin", "manager")),
    ("billing", "override_credit", "Override customer credit limit", ("owner", "admin", "manager")),
    ("billing", "return_create", "Create and edit draft sales returns", ("owner", "admin", "manager", "staff", "sales_staff")),
    ("billing", "return_post", "Post sales returns and restore stock", ("owner", "admin", "manager")),
    ("billing", "refund", "Issue customer refunds and credit settlements", ("owner", "admin", "manager", "accountant")),
    ("expenses", "view", "View expense register, categories, and payments", ("owner", "admin", "manager", "accountant", "staff")),
    ("expenses", "category_manage", "Create, edit, and deactivate expense categories", ("owner", "admin", "manager", "accountant")),
    ("expenses", "create", "Create and edit draft expense vouchers", ("owner", "admin", "manager", "accountant", "staff")),
    ("expenses", "post", "Post expense vouchers to general ledger", ("owner", "admin", "manager", "accountant")),
    ("expenses", "approve", "Approve operating expense vouchers", ("owner", "admin", "manager")),
    ("expenses", "pay", "Record expense payments", ("owner", "admin", "manager", "accountant")),
    ("expenses", "reverse", "Reverse posted expense vouchers", ("owner", "admin", "manager", "accountant")),
    ("cash_bank", "view", "View cash book, UPI register, bank book, and payment summaries", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("cash_bank", "manage", "Record bank transfers, deposits, withdrawals, and UPI confirmations", ("owner", "admin", "manager", "accountant")),
    ("cash_bank", "reconcile", "Import bank statements and reconcile bank/UPI entries", ("owner", "admin", "manager", "accountant")),
    ("cash_bank", "close", "Submit daily physical cash closing counts and summaries", ("owner", "admin", "manager", "accountant", "staff", "sales_staff")),
    ("cash_bank", "approve_closing", "Reopen closed cash days or post authorized cash variance adjustments", ("owner", "admin", "manager")),
    ("cash_bank", "export", "Export Cash, UPI, Bank Book, BRS, Closing, and Payment Summary reports", ("owner", "admin", "manager", "accountant")),
)

DEFAULT_ROLE_PERMISSIONS: dict[str, set[str]] = {}
for _module, _action, _desc, _roles in PERMISSION_SPECS:
    _perm_key = f"{_module}:{_action}"
    for _role_name in _roles:
        DEFAULT_ROLE_PERMISSIONS.setdefault(_role_name, set()).add(_perm_key)


DEFAULT_AGRI_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Fertilizers", "Urea, DAP, NPK complexes, and potash fertilizers"),
    ("Seeds", "Hybrid and improved crop seeds"),
    ("Pesticides", "Insecticides, fungicides, and crop protection"),
    ("Herbicides", "Pre- and post-emergence weed control"),
    ("Micronutrients", "Zinc, boron, sulphur, and chelated plant nutrients"),
    ("Plant Growth Regulators", "Bio-stimulants and growth enhancers"),
    ("Farm Tools & Equipment", "Sprayers, nozzles, and agricultural tools"),
)

DEFAULT_SYSTEM_ACCOUNTS: tuple[tuple[str, str, str, str, str], ...] = (
    ("1010", "Cash in Hand", "ASSET", "DEBIT", "Counter cash drawer"),
    ("1020", "Bank Control", "ASSET", "DEBIT", "Primary business bank control ledger"),
    ("1030", "Petty Cash", "ASSET", "DEBIT", "Store petty cash float control"),
    ("1100", "Accounts Receivable", "ASSET", "DEBIT", "Customer credit balances receivable"),
    ("1150", "Supplier Advances", "ASSET", "DEBIT", "Advance payments paid to suppliers awaiting bill settlement"),
    ("1200", "Inventory", "ASSET", "DEBIT", "Single-store inventory asset at weighted average cost"),
    ("1310", "Input CGST Credit", "ASSET", "DEBIT", "Eligible CGST Input Tax Credit on purchases and expenses"),
    ("1320", "Input SGST Credit", "ASSET", "DEBIT", "Eligible SGST Input Tax Credit on purchases and expenses"),
    ("1330", "Input IGST Credit", "ASSET", "DEBIT", "Eligible IGST Input Tax Credit on interstate supplies"),
    ("2100", "Accounts Payable", "LIABILITY", "CREDIT", "Trade payables to suppliers"),
    ("2120", "Expenses Payable", "LIABILITY", "CREDIT", "Accrued operating expense payables awaiting payment"),
    ("2150", "Goods Received Not Invoiced (GRNI)", "LIABILITY", "CREDIT", "Accrued liability for GRNs awaiting supplier bill"),
    ("2200", "Customer Advances", "LIABILITY", "CREDIT", "Unallocated customer payments and advance balances"),
    ("2210", "Sales Return Credit Payable", "LIABILITY", "CREDIT", "Customer credits from posted sales returns awaiting refund or offset"),
    ("2310", "Output CGST Payable", "LIABILITY", "CREDIT", "CGST collected on taxable sales invoices"),
    ("2320", "Output SGST Payable", "LIABILITY", "CREDIT", "SGST collected on taxable sales invoices"),
    ("2330", "Output IGST Payable", "LIABILITY", "CREDIT", "IGST collected on interstate sales invoices"),
    ("3100", "Owner Capital", "EQUITY", "CREDIT", "Owner equity and opening capital"),
    ("3200", "Retained Earnings", "EQUITY", "CREDIT", "Accumulated net profit or loss transferred at financial year closing"),
    ("4100", "Sales Revenue", "REVENUE", "CREDIT", "Agricultural product counter and invoice sales"),
    ("4110", "Sales Returns & Allowances", "REVENUE", "DEBIT", "Contra-revenue reduction from posted sales returns"),
    ("5100", "Cost of Goods Sold", "EXPENSE", "DEBIT", "Weighted average inventory cost of goods sold"),
    ("5190", "Inventory Write-Off & Spoilage", "EXPENSE", "DEBIT", "Damaged or disposed returned inventory write-off"),
    ("5200", "Operating Expenses", "EXPENSE", "DEBIT", "Shop utilities, transport, and maintenance"),
    ("5210", "Rent Expense", "EXPENSE", "DEBIT", "Shop, godown, and warehouse rent"),
    ("5220", "Electricity Expense", "EXPENSE", "DEBIT", "Shop and cold-storage electricity charges"),
    ("5230", "Employee Salaries", "EXPENSE", "DEBIT", "Staff salaries and wages"),
    ("5240", "Transportation Expense", "EXPENSE", "DEBIT", "Goods freight and delivery transport costs"),
    ("5250", "Loading and Unloading", "EXPENSE", "DEBIT", "Hamali, loading, and unloading labour"),
    ("5260", "Telephone and Internet", "EXPENSE", "DEBIT", "Phone, mobile recharge, and broadband bills"),
    ("5270", "Office Supplies", "EXPENSE", "DEBIT", "Stationery, printer rolls, and office consumables"),
    ("5280", "Repairs and Maintenance", "EXPENSE", "DEBIT", "Rack, shutter, and equipment maintenance"),
    ("5290", "Vehicle Expenses", "EXPENSE", "DEBIT", "Fuel, servicing, and delivery vehicle upkeep"),
    ("5300", "Bank Charges", "EXPENSE", "DEBIT", "Bank transaction, NEFT, and POS charges"),
    ("5310", "Miscellaneous Expenses", "EXPENSE", "DEBIT", "Other sundry shop expenses"),
    ("5320", "Cash Over / Short Adjustment", "EXPENSE", "DEBIT", "Authorized cash drawer shortage or overage variance adjustment"),
)

DEFAULT_EXPENSE_CATEGORIES: tuple[tuple[str, str, str, str], ...] = (
    ("ECAT-RENT", "Rent", "5210", "Shop, warehouse, and storage rent"),
    ("ECAT-ELEC", "Electricity", "5220", "Shop electricity and power backup bills"),
    ("ECAT-SAL", "Employee Salaries", "5230", "Monthly staff salaries and daily wages"),
    ("ECAT-TRANS", "Transportation", "5240", "Freight and transport charges"),
    ("ECAT-LOAD", "Loading and Unloading", "5250", "Labour for bag loading and unloading"),
    ("ECAT-TEL", "Telephone and Internet", "5260", "Telecom and internet service charges"),
    ("ECAT-OFF", "Office Supplies", "5270", "Billing paper, stationery, and office supplies"),
    ("ECAT-REP", "Repairs and Maintenance", "5280", "Shop repairs, fittings, and maintenance"),
    ("ECAT-VEH", "Vehicle Expenses", "5290", "Fuel and maintenance for delivery vehicles"),
    ("ECAT-BANK", "Bank Charges", "5300", "Bank account fees and transaction charges"),
    ("ECAT-MISC", "Miscellaneous Expenses", "5310", "General sundry operating expenses"),
)


def seed_standard_accounts_and_expense_categories(db: Session) -> None:
    """Idempotently ensure extended COA accounts and the 11 standard expense categories exist."""
    from app.models.accounting import Account
    from app.models.expense import ExpenseCategory

    acc_payload = [
        {
            "code": code,
            "name": name,
            "account_type": acc_type,
            "normal_balance": norm,
            "is_system": True,
            "is_active": True,
            "description": desc,
        }
        for code, name, acc_type, norm, desc in DEFAULT_SYSTEM_ACCOUNTS
    ]
    db.execute(pg_insert(Account).values(acc_payload).on_conflict_do_nothing(index_elements=["code"]))
    db.flush()

    acc_by_code = {
        a.code: a
        for a in db.scalars(
            select(Account).where(Account.code.in_([c for c, *_ in DEFAULT_SYSTEM_ACCOUNTS]))
        ).all()
    }
    cat_payload = []
    for code, name, acc_code, desc in DEFAULT_EXPENSE_CATEGORIES:
        acc = acc_by_code.get(acc_code)
        if acc is not None:
            cat_payload.append(
                {
                    "code": code,
                    "name": name,
                    "description": desc,
                    "account_id": acc.id,
                    "is_system": True,
                    "is_active": True,
                }
            )
    if cat_payload:
        db.execute(
            pg_insert(ExpenseCategory)
            .values(cat_payload)
            .on_conflict_do_nothing(index_elements=["code"])
        )
        db.flush()


def seed_standard_roles(db: Session) -> list[Role]:
    """Insert the five baseline Stage 1 roles idempotently without creating duplicates."""
    payload = [
        {
            "name": spec.name,
            "display_name": spec.display_name,
            "description": spec.description,
            "is_active": True,
        }
        for spec in STANDARD_ROLES
    ]
    stmt = pg_insert(Role).values(payload).on_conflict_do_nothing(index_elements=["name"])
    db.execute(stmt)
    db.flush()

    role_names = [spec.name for spec in STANDARD_ROLES]
    return list(db.scalars(select(Role).where(Role.name.in_(role_names)).order_by(Role.name)).all())


def seed_all_roles(db: Session) -> list[Role]:
    """Insert all built-in ERP roles (including specialized Sales and Inventory staff roles)."""
    payload = [
        {
            "name": spec.name,
            "display_name": spec.display_name,
            "description": spec.description,
            "is_active": True,
        }
        for spec in ALL_ROLE_SPECS
    ]
    stmt = pg_insert(Role).values(payload).on_conflict_do_nothing(index_elements=["name"])
    db.execute(stmt)
    db.flush()

    role_names = [spec.name for spec in ALL_ROLE_SPECS]
    return list(db.scalars(select(Role).where(Role.name.in_(role_names)).order_by(Role.name)).all())


def seed_standard_permissions(db: Session) -> list[Permission]:
    """Insert built-in module/action permissions and role grants idempotently."""
    roles = {r.name: r for r in seed_all_roles(db)}
    perm_payload = [
        {
            "module": module,
            "action": action,
            "description": desc,
            "is_active": True,
        }
        for module, action, desc, _ in PERMISSION_SPECS
    ]
    db.execute(
        pg_insert(Permission)
        .values(perm_payload)
        .on_conflict_do_nothing(index_elements=["module", "action"])
    )
    db.flush()

    perms = list(
        db.scalars(
            select(Permission).where(
                Permission.module.in_([spec[0] for spec in PERMISSION_SPECS])
            )
        ).all()
    )
    perms_by_key = {f"{p.module}:{p.action}": p for p in perms}

    role_perm_payload = []
    for module, action, _, allowed_roles in PERMISSION_SPECS:
        perm = perms_by_key.get(f"{module}:{action}")
        if perm is None:
            continue
        for role_name in allowed_roles:
            role = roles.get(role_name)
            if role is not None:
                role_perm_payload.append({"role_id": role.id, "permission_id": perm.id})

    if role_perm_payload:
        db.execute(
            pg_insert(RolePermission)
            .values(role_perm_payload)
            .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
        )
        db.flush()

    return perms


def main() -> None:
    """CLI entry point to seed standard roles and permissions into PostgreSQL."""
    with SessionLocal() as db:
        with db.begin():
            seed_standard_permissions(db)


if __name__ == "__main__":
    main()
