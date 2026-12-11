"""Deployment readiness validation across environment isolation, security, GST/shop setup, and DB migrations."""

from dataclasses import asdict, dataclass, field
from datetime import date
import re
from urllib.parse import urlparse

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, LOCAL_DB_HOSTS, Settings
from app.models.auth import Role, User, UserRole
from app.models.billing import ShopSettings
from app.models.governance import FiscalYear

VALID_INDIAN_GST_STATE_CODES = frozenset(
    [f"{idx:02d}" for idx in range(1, 39)] + ["97", "99"]
)
_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")


@dataclass(frozen=True, slots=True)
class ReadinessCheckItem:
    key: str
    category: str
    severity: str  # BLOCKER | WARNING | PASS
    message: str


@dataclass(slots=True)
class DeploymentReadinessReport:
    environment: str
    ready_for_deployment: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[ReadinessCheckItem] = field(default_factory=list)
    provider_status: dict[str, object] = field(default_factory=dict)
    database_status: dict[str, object] = field(default_factory=dict)
    shop_gst_status: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "environment": self.environment,
            "ready_for_deployment": self.ready_for_deployment,
            "blocker_count": len(self.blockers),
            "warning_count": len(self.warnings),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "checks": [asdict(item) for item in self.checks],
            "provider_status": dict(self.provider_status),
            "database_status": dict(self.database_status),
            "shop_gst_status": dict(self.shop_gst_status),
        }


def _is_weak_secret(val: str | None) -> bool:
    s = (val or "").strip()
    if len(s) < 32:
        return True
    lower = s.lower()
    return any(
        marker in lower
        for marker in (
            "change-me",
            "local-dev-only",
            "placeholder",
            "<generate",
            "example",
            "changeme",
        )
    )


def _is_local_origin(origin: str) -> bool:
    host = (urlparse(origin).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _expected_alembic_heads() -> list[str]:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    return list(script.get_heads())


def evaluate_deployment_readiness(
    settings: Settings,
    db: Session | None = None,
) -> DeploymentReadinessReport:
    """Evaluate configuration, security, provider, DB pooling/migrations, and Shop/GST readiness."""
    checks: list[ReadinessCheckItem] = []
    blockers: list[str] = []
    warnings: list[str] = []

    def _add(key: str, category: str, severity: str, message: str) -> None:
        checks.append(ReadinessCheckItem(key=key, category=category, severity=severity, message=message))
        if severity == "BLOCKER":
            blockers.append(message)
        elif severity == "WARNING":
            warnings.append(message)

    is_remote_env = settings.APP_ENV in {"staging", "production"}
    from app.services.messaging import get_provider_status

    prov = get_provider_status(settings)

    # 1. Environment & Database Isolation
    runtime_url = make_url(settings.sqlalchemy_database_uri)
    alembic_url = make_url(settings.alembic_database_uri)
    runtime_host = (runtime_url.host or "").lower()
    alembic_host = (alembic_url.host or "").lower()
    sslmode = str(runtime_url.query.get("sslmode") or "")

    if is_remote_env:
        if settings.is_local_database_target or runtime_host in LOCAL_DB_HOSTS or alembic_host in LOCAL_DB_HOSTS:
            _add("env.db_isolation", "environment", "BLOCKER", f"APP_ENV={settings.APP_ENV} must not target local/Docker PostgreSQL.")
        else:
            _add("env.db_isolation", "environment", "PASS", f"APP_ENV={settings.APP_ENV} targets remote PostgreSQL host '{runtime_host}'.")

        if sslmode not in {"require", "verify-ca", "verify-full"}:
            _add("env.db_ssl", "environment", "BLOCKER", f"PostgreSQL SSL mode must be 'require' or stricter in {settings.APP_ENV}.")
        else:
            _add("env.db_ssl", "environment", "PASS", f"PostgreSQL SSL enforcement active (sslmode={sslmode}).")

        if settings.DEBUG:
            _add("env.debug", "environment", "BLOCKER", f"DEBUG must be false in {settings.APP_ENV}.")
        else:
            _add("env.debug", "environment", "PASS", "DEBUG is disabled.")

        if settings.SQLALCHEMY_ECHO:
            _add("env.sql_echo", "environment", "WARNING", "SQLALCHEMY_ECHO is enabled; disable to avoid noisy query logs.")

        if runtime_url.port == 6543 and settings.DB_PREPARED_STATEMENTS:
            _add("env.pgbouncer_ps", "database", "BLOCKER", "DB_PREPARED_STATEMENTS must be false when using Supabase PgBouncer port 6543.")
        elif runtime_url.port == 6543 and not settings.DIRECT_DATABASE_URL:
            _add("env.direct_url", "database", "BLOCKER", "DIRECT_DATABASE_URL (port 5432) is required alongside pooler DATABASE_URL for Alembic and pg_dump.")
        else:
            _add("env.pooling", "database", "PASS", "Database pooler and direct migration URL configuration are consistent.")
    else:
        if not settings.is_local_database_target:
            _add(
                "env.local_db_guard",
                "environment",
                "BLOCKER",
                f"Local/development environment points to non-local host '{runtime_host}'. Refusing accidental remote DB access.",
            )
        else:
            _add("env.local_db_guard", "environment", "PASS", f"Local environment safely isolated to '{runtime_host}:{runtime_url.port}'.")

    # 2. Security Configuration (Secrets, CORS, Docs, Tokens)
    jwt_s = (settings.JWT_SECRET_KEY or "").strip()
    otp_s = (settings.OTP_HMAC_SECRET or "").strip()
    totp_s = (settings.TOTP_ENCRYPTION_KEY or "").strip()
    bkp_s = (settings.BACKUP_ENCRYPTION_KEY or "").strip()

    if is_remote_env:
        if _is_weak_secret(jwt_s):
            _add("sec.jwt", "security", "BLOCKER", "JWT_SECRET_KEY must be a non-default >= 32-character secret.")
        else:
            _add("sec.jwt", "security", "PASS", "JWT_SECRET_KEY meets strength requirement.")

        if _is_weak_secret(otp_s):
            _add("sec.otp_hmac", "security", "BLOCKER", "OTP_HMAC_SECRET must be set (>= 32 chars) and must not fallback to JWT_SECRET_KEY.")
        elif otp_s == jwt_s:
            _add("sec.otp_hmac_distinct", "security", "BLOCKER", "OTP_HMAC_SECRET must be distinct from JWT_SECRET_KEY.")
        else:
            _add("sec.otp_hmac", "security", "PASS", "OTP_HMAC_SECRET is configured and distinct.")

        if _is_weak_secret(totp_s):
            _add("sec.totp_key", "security", "BLOCKER", "TOTP_ENCRYPTION_KEY must be set (>= 32 chars) and must not fallback to JWT_SECRET_KEY.")
        elif totp_s in {jwt_s, otp_s}:
            _add("sec.totp_distinct", "security", "BLOCKER", "TOTP_ENCRYPTION_KEY must be distinct from JWT_SECRET_KEY and OTP_HMAC_SECRET.")
        else:
            _add("sec.totp_key", "security", "PASS", "TOTP_ENCRYPTION_KEY is configured and distinct.")

        if _is_weak_secret(bkp_s) or not (settings.BACKUP_REQUIRE_ENCRYPTION or is_remote_env):
            _add("sec.backup_enc", "security", "BLOCKER", "BACKUP_ENCRYPTION_KEY (>= 32 chars) and encryption-at-rest are required in staging/production.")
        else:
            _add("sec.backup_enc", "security", "PASS", "Backup encryption at rest is configured.")

        cors_origins = settings.effective_cors_origins
        if not cors_origins:
            _add("sec.cors_empty", "security", "BLOCKER", "CORS_ORIGINS must specify explicit trusted HTTPS frontend origin(s).")
        elif any("*" in o for o in cors_origins):
            _add("sec.cors_wildcard", "security", "BLOCKER", "CORS_ORIGINS must not contain wildcard '*' when credentials are enabled.")
        elif any(not o.startswith("https://") for o in cors_origins):
            _add("sec.cors_https", "security", "BLOCKER", "All CORS_ORIGINS in staging/production must use https://.")
        elif settings.is_production and any(_is_local_origin(o) for o in cors_origins):
            _add("sec.cors_localhost", "security", "BLOCKER", "Production CORS_ORIGINS must not permit localhost/127.0.0.1.")
        else:
            _add("sec.cors", "security", "PASS", f"CORS restricted to {len(cors_origins)} explicit HTTPS origin(s).")

        fb_url = (settings.FRONTEND_BASE_URL or "").strip()
        if not fb_url.startswith("https://") or (settings.is_production and _is_local_origin(fb_url)):
            _add("sec.frontend_url", "security", "BLOCKER", "FRONTEND_BASE_URL must use https:// (and non-localhost in production) for invite links.")
        else:
            _add("sec.frontend_url", "security", "PASS", "FRONTEND_BASE_URL uses HTTPS.")

        if settings.is_production and settings.docs_enabled:
            _add("sec.docs", "security", "WARNING", "API Swagger/OpenAPI docs are exposed in production; set EXPOSE_API_DOCS=false.")
        else:
            _add("sec.docs", "security", "PASS", "Public API docs disabled outside local/debug.")
    else:
        if _is_weak_secret(jwt_s):
            _add("sec.jwt_local", "security", "WARNING", "Local development placeholder JWT_SECRET_KEY is active (expected locally, forbidden in staging/prod).")
        if not otp_s or not totp_s:
            _add("sec.otp_totp_local", "security", "WARNING", "OTP_HMAC_SECRET / TOTP_ENCRYPTION_KEY unset locally (falling back to JWT_SECRET_KEY in local mode only).")

    if settings.ACCESS_TOKEN_EXPIRE_MINUTES > 30:
        _add("sec.access_ttl", "security", "WARNING", "ACCESS_TOKEN_EXPIRE_MINUTES exceeds recommended 15–30 minute limit.")
    if not settings.ENABLE_SECURITY_HEADERS:
        _add("sec.headers", "security", "WARNING", "ENABLE_SECURITY_HEADERS is disabled.")

    # 3. Email and SMS Delivery Adapters
    if not prov["email_configured"]:
        _add(
            "comms.email",
            "messaging",
            "WARNING" if not settings.is_production else "WARNING",
            "Email provider is not configured (EMAIL_PROVIDER=none); email OTP recovery and email invitations are disabled.",
        )
    else:
        _add("comms.email", "messaging", "PASS", f"Email provider configured ({prov['email_provider']}).")

    if not prov["sms_configured"]:
        _add(
            "comms.sms",
            "messaging",
            "WARNING",
            "SMS provider is not configured (SMS_PROVIDER=none); mobile OTP recovery and SMS invitations are disabled.",
        )
    else:
        _add("comms.sms", "messaging", "PASS", f"SMS provider configured ({prov['sms_provider']}).")

    # 4. Live Database, Alembic Head, Owner User & Shop/GST Audit
    db_info: dict[str, object] = {
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_recycle": settings.DB_POOL_RECYCLE,
        "prepared_statements": settings.DB_PREPARED_STATEMENTS,
        "supabase_plan": settings.SUPABASE_PLAN,
        "supabase_pitr_enabled": settings.SUPABASE_PITR_ENABLED,
    }
    shop_info: dict[str, object] = {}

    if db is not None:
        try:
            db.execute(text("SELECT 1"))
            db_info["connected"] = True
            _add("db.connect", "database", "PASS", "PostgreSQL connectivity verified (SELECT 1).")
        except Exception as exc:
            db_info["connected"] = False
            _add("db.connect", "database", "BLOCKER", f"PostgreSQL connectivity failed: {type(exc).__name__}.")

        if db_info.get("connected"):
            try:
                heads = _expected_alembic_heads()
                current_revs = list(db.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
                db_info["expected_heads"] = heads
                db_info["current_revisions"] = current_revs
                at_head = bool(current_revs) and set(current_revs) == set(heads)
                db_info["migrations_at_head"] = at_head
                if at_head:
                    _add("db.alembic", "database", "PASS", f"Alembic revision matches head ({', '.join(heads)}).")
                else:
                    _add("db.alembic", "database", "BLOCKER", f"Database revision {current_revs} does not match Alembic head {heads}.")
            except Exception as exc:
                db_info["migrations_at_head"] = False
                _add("db.alembic", "database", "BLOCKER", f"Unable to verify alembic_version: {type(exc).__name__}.")

            # Owner presence
            owner_count = (
                db.scalar(
                    select(func.count(func.distinct(User.id)))
                    .join(UserRole, UserRole.user_id == User.id)
                    .join(Role, Role.id == UserRole.role_id)
                    .where(Role.name == "owner", User.is_active.is_(True))
                )
                or 0
            )
            db_info["active_owner_count"] = int(owner_count)
            if owner_count == 0:
                _add("auth.owner", "security", "WARNING", "No active Owner account exists yet; first-time Owner registration setup required after deploy.")
            else:
                _add("auth.owner", "security", "PASS", f"{owner_count} active Owner account(s) present.")

            # Shop & GST configuration check (read-only)
            shop = db.scalar(select(ShopSettings).limit(1))
            if shop is None:
                shop_info["configured"] = False
                _add("shop.missing", "shop_gst", "WARNING", "ShopSettings record has not been initialized yet.")
            else:
                gstin_clean = (shop.gstin or "").strip().upper() or None
                state_clean = (shop.state_code or "").strip() or None
                gstin_valid = bool(gstin_clean and _GSTIN_RE.match(gstin_clean))
                state_valid = bool(state_clean and state_clean in VALID_INDIAN_GST_STATE_CODES)
                state_matches_gstin = (not gstin_valid) or (state_clean == gstin_clean[:2])
                shop_info = {
                    "configured": True,
                    "shop_name": shop.shop_name,
                    "has_gstin": bool(gstin_clean),
                    "gstin_valid_format": gstin_valid,
                    "state_code": state_clean,
                    "state_code_valid_indian": state_valid,
                    "gstin_state_consistent": state_matches_gstin,
                    "has_address": bool((shop.address or "").strip()),
                    "has_phone": bool((shop.phone or "").strip()),
                    "invoice_prefix": shop.invoice_prefix,
                    "next_invoice_number": shop.next_invoice_number,
                    "financial_year_label": shop.financial_year_label,
                    "enable_round_off": shop.enable_round_off,
                }
                if not gstin_clean:
                    _add("shop.gstin", "shop_gst", "WARNING", "Shop GSTIN is empty in Settings -> Business Profile; verify before generating B2B tax invoices.")
                elif not gstin_valid:
                    _add("shop.gstin", "shop_gst", "BLOCKER", "Shop GSTIN format is invalid (must be 15-character Indian GSTIN).")
                if not state_valid:
                    _add(
                        "shop.state_code",
                        "shop_gst",
                        "BLOCKER" if is_remote_env else "WARNING",
                        f"Shop state_code='{state_clean}' is not a valid Indian GST state code (01-38, 97, 99). Intra/inter-state CGST+SGST vs IGST determination will default to IGST until corrected.",
                    )
                elif not state_matches_gstin:
                    _add("shop.gst_mismatch", "shop_gst", "BLOCKER", f"Shop state_code '{state_clean}' does not match GSTIN prefix '{gstin_clean[:2]}'.")
                else:
                    _add("shop.gst_state", "shop_gst", "PASS", f"Shop GSTIN and state_code '{state_clean}' verified.")

                if not (shop.address or "").strip() or not (shop.phone or "").strip():
                    _add("shop.contact", "shop_gst", "WARNING", "Shop address or phone number is incomplete for A4 tax invoice printing.")

            # Active Fiscal Year check
            today = date.today()
            active_fy = db.scalar(select(FiscalYear).where(FiscalYear.status == "ACTIVE").limit(1))
            if active_fy is None:
                shop_info["active_fiscal_year"] = None
                _add(
                    "shop.fiscal_year",
                    "shop_gst",
                    "WARNING",
                    "No explicit ACTIVE FiscalYear record in database; transactions rely on implicit Apr-Mar year until initialized in Settings -> Fiscal Year.",
                )
            else:
                covers_today = active_fy.start_date <= today <= active_fy.end_date
                shop_info["active_fiscal_year"] = active_fy.code
                shop_info["active_fy_covers_today"] = covers_today
                if covers_today:
                    _add("shop.fiscal_year", "shop_gst", "PASS", f"Active Fiscal Year '{active_fy.code}' covers today ({today}).")
                else:
                    _add("shop.fiscal_year", "shop_gst", "WARNING", f"Active Fiscal Year '{active_fy.code}' ({active_fy.start_date}..{active_fy.end_date}) does not cover today ({today}).")

    return DeploymentReadinessReport(
        environment=settings.APP_ENV,
        ready_for_deployment=(len(blockers) == 0),
        blockers=blockers,
        warnings=warnings,
        checks=checks,
        provider_status=prov,
        database_status=db_info,
        shop_gst_status=shop_info,
    )


def assert_production_startup_ready(settings: Settings) -> DeploymentReadinessReport:
    """Fail closed at startup if critical production security/environment blockers exist."""
    report = evaluate_deployment_readiness(settings, db=None)
    if settings.is_production and settings.ENFORCE_PRODUCTION_READINESS and report.blockers:
        joined = "; ".join(report.blockers)
        raise RuntimeError(f"Refusing insecure production startup: {joined}")
    return report
