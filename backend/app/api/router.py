"""Central API router aggregating all route modules."""

from fastapi import APIRouter

from app.api.routes.accounting import router as accounting_router
from app.api.routes.account import router as account_router
from app.api.routes.audit import router as audit_router
from app.api.routes.auth import router as auth_router
from app.api.routes.backups import router as backups_router
from app.api.routes.billing import router as billing_router
from app.api.routes.cash_bank import router as cash_bank_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.expenses import router as expenses_router
from app.api.routes.fiscal import router as fiscal_router
from app.api.routes.health import router as health_router
from app.api.routes.insights import router as insights_router
from app.api.routes.inventory import router as inventory_router
from app.api.routes.ledgers import router as ledgers_router
from app.api.routes.purchasing import router as purchasing_router
from app.api.routes.reports import router as reports_router
from app.api.routes.sales_returns import router as sales_returns_router
from app.api.routes.users import router as users_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(account_router)
api_router.include_router(users_router)
api_router.include_router(dashboard_router)
api_router.include_router(inventory_router)
api_router.include_router(purchasing_router)
api_router.include_router(accounting_router)
api_router.include_router(billing_router)
api_router.include_router(sales_returns_router)
api_router.include_router(expenses_router)
api_router.include_router(insights_router)
api_router.include_router(ledgers_router)
api_router.include_router(cash_bank_router)
api_router.include_router(backups_router)
api_router.include_router(fiscal_router)
api_router.include_router(audit_router)
api_router.include_router(reports_router)
