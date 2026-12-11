"""System health, database connectivity, connection pool, migration, and monitoring services."""

from datetime import datetime, timezone
import time

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, Settings
from app.core.logging import get_logger, sanitize_log_text
from app.db.session import check_db_connection
from app.models.governance import DatabaseBackup
from app.schemas.health import (
    DatabaseHealthResponse,
    HealthResponse,
    ReadinessProbeResponse,
    SystemHealthComponentResponse,
    SystemHealthResponse,
)
from app.services.messaging import get_provider_status

_APP_STARTED_MONOTONIC = time.monotonic()
_logger = get_logger("health")


def get_health_status(settings: Settings) -> HealthResponse:
    """Build the minimal liveness response without connecting to a database."""
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        environment=settings.APP_ENV,
        version=settings.APP_VERSION,
    )


def get_database_health_status(db: Session) -> DatabaseHealthResponse:
    """Verify live PostgreSQL connectivity via SQLAlchemy."""
    check_db_connection(db)
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else "postgresql"
    return DatabaseHealthResponse(
        status="ok",
        database="connected",
        dialect=dialect,
    )


def get_readiness_probe(settings: Settings, db: Session) -> tuple[ReadinessProbeResponse, dict[str, object]]:
    """Evaluate deployment readiness probe and return safe non-secret probe + full admin report."""
    from app.core.readiness import evaluate_deployment_readiness

    report = evaluate_deployment_readiness(settings, db=db)
    db_connected = bool(report.database_status.get("connected", False))
    migrations_ok = bool(report.database_status.get("migrations_at_head", False))
    is_operational = db_connected and migrations_ok and (report.ready_for_deployment or settings.is_local)
    probe = ReadinessProbeResponse(
        status="ready" if is_operational else "not_ready",
        environment=report.environment,
        database="connected" if db_connected else "error",
        migrations_at_head=migrations_ok,
        email_configured=bool(report.provider_status.get("email_configured", False)),
        sms_configured=bool(report.provider_status.get("sms_configured", False)),
        blocker_count=len(report.blockers),
        warning_count=len(report.warnings),
    )
    return probe, report.to_dict()


def _expected_alembic_heads() -> list[str]:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return list(ScriptDirectory.from_config(cfg).get_heads())


def _safe_pool_status(db: Session, *, db_available: bool, settings: Settings) -> tuple[str, str]:
    if not db_available:
        return "Unavailable", "Connection pool status unavailable while database connection is down."
    try:
        bind = db.get_bind()
        pool = getattr(bind, "pool", None)
        if pool is None:
            return "Operational", f"Configured pool size {settings.DB_POOL_SIZE} (max overflow {settings.DB_MAX_OVERFLOW})."

        size_fn = getattr(pool, "size", None)
        in_fn = getattr(pool, "checkedin", None)
        out_fn = getattr(pool, "checkedout", None)
        over_fn = getattr(pool, "overflow", None)
        if callable(size_fn) and callable(in_fn) and callable(out_fn) and callable(over_fn):
            pool_size = int(size_fn())
            checked_in = int(in_fn())
            checked_out = int(out_fn())
            overflow = int(over_fn())
            max_capacity = max(1, settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)
            if checked_out >= int(max_capacity * 0.85):
                return (
                    "Warning",
                    f"High connection pool utilization: {checked_out} active, {checked_in} idle, pool size {pool_size}, overflow {overflow}.",
                )
            return (
                "Operational",
                f"Active {checked_out}, idle {checked_in}, pool size {pool_size}, overflow {overflow} (max {max_capacity}).",
            )
        return "Operational", f"Pool type {type(pool).__name__} active (prepared statements: {settings.DB_PREPARED_STATEMENTS})."
    except Exception:
        return "Operational", f"Configured pool size {settings.DB_POOL_SIZE}, max overflow {settings.DB_MAX_OVERFLOW}."


def _format_size(size_bytes: int | None) -> str:
    val = int(size_bytes or 0)
    if val < 1024:
        return f"{val} B"
    if val < 1024 * 1024:
        return f"{val / 1024:.1f} KB"
    return f"{val / (1024 * 1024):.2f} MB"


def get_system_health(settings: Settings, db: Session) -> SystemHealthResponse:
    """Build a non-sensitive component health snapshot for Owner/Administrator monitoring."""
    now = datetime.now(timezone.utc)
    uptime_secs = max(0, int(time.monotonic() - _APP_STARTED_MONOTONIC))
    components: list[SystemHealthComponentResponse] = []

    # 1. FastAPI Application
    docs_state = "enabled" if settings.docs_enabled else "disabled"
    components.append(
        SystemHealthComponentResponse(
            component="FastAPI Application",
            category="Application",
            status="Operational",
            last_checked_at=now,
            details=f"Version {settings.APP_VERSION} ({settings.APP_ENV}), uptime {uptime_secs}s, Swagger UI {docs_state}.",
        )
    )

    # 2. PostgreSQL Database Connectivity
    db_ok = False
    db_status = "Unavailable"
    db_detail = "Database connection check failed."
    t0 = time.perf_counter()
    try:
        check_db_connection(db)
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        bind = db.get_bind()
        dialect = bind.dialect.name if bind is not None else "postgresql"
        db_ok = True
        db_status = "Operational"
        db_detail = f"PostgreSQL ({dialect}) connected (query latency {latency_ms} ms)."
    except SQLAlchemyError as exc:
        _logger.error(
            "system_health_db_unavailable",
            extra={"extra_fields": {"error_type": type(exc).__name__, "detail": sanitize_log_text(str(exc))}},
        )
        db_status = "Unavailable"
        db_detail = "PostgreSQL connection unavailable. Check database service status."
    except Exception as exc:
        _logger.error(
            "system_health_db_error",
            extra={"extra_fields": {"error_type": type(exc).__name__, "detail": sanitize_log_text(str(exc))}},
        )
        db_status = "Unavailable"
        db_detail = "PostgreSQL connection check failed."

    components.append(
        SystemHealthComponentResponse(
            component="PostgreSQL Database",
            category="Database",
            status=db_status,
            last_checked_at=now,
            details=db_detail,
        )
    )

    # 3. Database Connection Pool
    pool_status, pool_detail = _safe_pool_status(db, db_available=db_ok, settings=settings)
    components.append(
        SystemHealthComponentResponse(
            component="Database Connection Pool",
            category="Database",
            status=pool_status,
            last_checked_at=now,
            details=pool_detail,
        )
    )

    # 4. Latest Database Migration (Alembic)
    mig_status = "Unavailable"
    mig_detail = "Migration status unavailable while database is disconnected."
    if db_ok:
        try:
            heads = _expected_alembic_heads()
            current_revs = list(db.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
            if current_revs and set(current_revs) == set(heads):
                mig_status = "Operational"
                mig_detail = f"Latest migration revision {', '.join(current_revs)} matches Alembic head."
            elif not current_revs:
                mig_status = "Warning"
                mig_detail = f"No migration revision recorded in alembic_version (expected head {', '.join(heads)})."
            else:
                mig_status = "Warning"
                mig_detail = f"Active revision {', '.join(current_revs)} behind expected head {', '.join(heads)}."
        except SQLAlchemyError as exc:
            _logger.warning(
                "system_health_migration_check_failed",
                extra={"extra_fields": {"error_type": type(exc).__name__}},
            )
            mig_status = "Warning"
            mig_detail = "Unable to verify alembic_version metadata."

    components.append(
        SystemHealthComponentResponse(
            component="Database Migrations",
            category="Database",
            status=mig_status,
            last_checked_at=now,
            details=mig_detail,
        )
    )

    # 5. Email Provider
    prov = get_provider_status(settings)
    if prov["email_configured"]:
        email_status = "Operational"
        email_detail = f"Configured via {prov['email_provider']} adapter."
    else:
        email_status = "Not Configured"
        email_detail = "Email provider not configured (EMAIL_PROVIDER=none); OTP & invitation emails disabled."
    components.append(
        SystemHealthComponentResponse(
            component="Email Provider",
            category="Messaging",
            status=email_status,
            last_checked_at=now,
            details=email_detail,
        )
    )

    # 6. SMS Provider
    if prov["sms_configured"]:
        sms_status = "Operational"
        sms_detail = f"Configured via {prov['sms_provider']} gateway."
    else:
        sms_status = "Not Configured"
        sms_detail = "SMS OTP gateway not configured (SMS_PROVIDER=none); mobile OTP disabled."
    components.append(
        SystemHealthComponentResponse(
            component="SMS OTP Provider",
            category="Messaging",
            status=sms_status,
            last_checked_at=now,
            details=sms_detail,
        )
    )

    # 7. Database Backup System
    bkp_status = "Unavailable"
    bkp_detail = "Backup status unavailable while database is disconnected."
    if db_ok:
        try:
            latest_ok = db.scalar(
                select(DatabaseBackup)
                .where(
                    DatabaseBackup.environment == settings.APP_ENV,
                    DatabaseBackup.status.in_(("VERIFIED", "COMPLETED")),
                )
                .order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
                .limit(1)
            )
            latest_attempt = db.scalar(
                select(DatabaseBackup)
                .where(DatabaseBackup.environment == settings.APP_ENV)
                .order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
                .limit(1)
            )
            sched_txt = "scheduled auto-backup enabled" if settings.BACKUP_SCHEDULE_ENABLED else "manual trigger mode"
            if latest_attempt is not None and latest_attempt.status == "FAILED":
                bkp_status = "Warning"
                bkp_detail = f"Latest {latest_attempt.backup_type} backup attempt failed ({sched_txt}). Check Backup & Recovery."
            elif latest_ok is not None:
                age_days = max(0, (now - latest_ok.started_at).days) if latest_ok.started_at else 0
                if age_days > 7:
                    bkp_status = "Warning"
                    bkp_detail = (
                        f"Last verified {latest_ok.backup_type} backup is {age_days} day(s) old "
                        f"({_format_size(latest_ok.file_size_bytes)}, {sched_txt})."
                    )
                else:
                    bkp_status = "Operational"
                    enc_txt = "encrypted" if latest_ok.is_encrypted else "unencrypted"
                    bkp_detail = (
                        f"Last verified {latest_ok.backup_type} backup ({_format_size(latest_ok.file_size_bytes)}, {enc_txt}); "
                        f"Alembic rev {latest_ok.alembic_revision or 'n/a'}; {sched_txt}."
                    )
            else:
                bkp_status = "Not Configured" if not settings.BACKUP_SCHEDULE_ENABLED else "Warning"
                bkp_detail = f"No verified backups recorded yet for '{settings.APP_ENV}' ({sched_txt})."
        except SQLAlchemyError as exc:
            _logger.warning(
                "system_health_backup_check_failed",
                extra={"extra_fields": {"error_type": type(exc).__name__}},
            )
            bkp_status = "Warning"
            bkp_detail = "Unable to query database backup history."

    components.append(
        SystemHealthComponentResponse(
            component="Database Backup System",
            category="Reliability",
            status=bkp_status,
            last_checked_at=now,
            details=bkp_detail,
        )
    )

    if any(c.status == "Unavailable" for c in components):
        overall = "Unavailable"
    elif any(c.status in {"Warning", "Not Configured"} for c in components):
        overall = "Warning"
    else:
        overall = "Operational"

    return SystemHealthResponse(
        overall_status=overall,
        application_version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        checked_at=now,
        uptime_seconds=uptime_secs,
        components=components,
    )
