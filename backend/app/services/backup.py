"""PostgreSQL 16 backup, encryption, integrity verification, retention cleanup, and sandbox restore service."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from fastapi import HTTPException, status
import psycopg
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.security import decrypt_backup_file, encrypt_backup_file
from app.models.auth.role import Role
from app.models.auth.user import User
from app.models.auth.user_role import UserRole
from app.models.governance.audit_log import AuditLog
from app.models.governance.database_backup import DatabaseBackup
from app.models.governance.notification import Notification
from app.schemas.backup import (
    BackupOverviewResponse,
    BackupRestoreVerifyResponse,
    BackupRetentionCleanupResponse,
    BackupScheduleSummary,
    DatabaseBackupResponse,
)
from app.services.messaging import is_email_configured, send_email_message

_logger = get_logger("backup")

_PG_URI_CRED_RE = re.compile(r"(postgres(?:ql)?(?:\+psycopg)?://[^:\s/]+:)([^@\s]+)(@)")
_PGPASSWORD_ENV_RE = re.compile(r"(PGPASSWORD\s*=\s*)(\S+)", re.IGNORECASE)
_SAFE_DB_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{1,62}$")

_CRITICAL_VERIFY_TABLES: tuple[str, ...] = (
    "users",
    "roles",
    "products",
    "inventory_balances",
    "suppliers",
    "customers",
    "purchase_orders",
    "goods_receipt_notes",
    "supplier_bills",
    "supplier_payments",
    "sales_invoices",
    "sales_deliveries",
    "customer_receipts",
    "expenses",
    "accounts",
    "journal_entries",
    "journal_entry_lines",
    "audit_logs",
    "alembic_version",
)


def sanitize_backup_text(raw: str | None) -> str | None:
    """Strip database passwords and URIs from error text before logging or persistence."""
    if raw is None:
        return None
    cleaned = _PG_URI_CRED_RE.sub(r"\1***\3", str(raw))
    cleaned = _PGPASSWORD_ENV_RE.sub(r"\1***", cleaned)
    return cleaned.strip()[:1500]


def _get_pg_target(settings: Settings) -> dict[str, str | int | None]:
    parsed = make_url(settings.alembic_database_uri)
    host = parsed.host or settings.POSTGRES_HOST or "localhost"
    port = int(parsed.port or settings.POSTGRES_PORT or 5432)
    database = parsed.database or settings.POSTGRES_DB or "postgres"
    username = parsed.username or settings.POSTGRES_USER or "postgres"
    password = parsed.password or settings.POSTGRES_PASSWORD or ""
    sslmode = parsed.query.get("sslmode") if parsed.query else None
    return {
        "host": host,
        "port": port,
        "database": database,
        "username": username,
        "password": password,
        "sslmode": sslmode,
        "identifier": f"{host}:{port}/{database}",
    }


def detect_pg_client_mode(settings: Settings) -> str:
    """Determine whether PostgreSQL backup binaries run natively or via Docker container."""
    if shutil.which("pg_dump") and shutil.which("pg_restore") and shutil.which("psql"):
        return "native"
    if settings.is_local_database_target and shutil.which("docker"):
        try:
            proc = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.Running}}", settings.BACKUP_DOCKER_CONTAINER],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().lower() == "true":
                return f"docker:{settings.BACKUP_DOCKER_CONTAINER}"
        except Exception:
            pass
    return "unavailable"


def _run_pg_command(
    settings: Settings,
    *,
    tool: str,
    args: list[str],
    target: dict[str, str | int | None],
    database_override: str | None = None,
    stdin_path: Path | None = None,
    stdout_path: Path | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[bytes]:
    """Execute pg_dump, pg_restore, or psql cleanly via native binaries or Docker exec."""
    mode = detect_pg_client_mode(settings)
    if mode == "unavailable":
        raise RuntimeError(
            "PostgreSQL client binaries (pg_dump/pg_restore/psql) were not found on PATH "
            f"and Docker container '{settings.BACKUP_DOCKER_CONTAINER}' is unavailable."
        )

    db_name = database_override or str(target["database"])
    username = str(target["username"])
    password = str(target["password"] or "")
    host = str(target["host"])
    port = int(target["port"])

    is_offline_list = tool == "pg_restore" and "--list" in args

    if mode == "native":
        if is_offline_list:
            cmd = [tool, *args]
            env = os.environ.copy()
        else:
            cmd = [tool, "-h", host, "-p", str(port), "-U", username, "-d", db_name, *args]
            env = os.environ.copy()
            if password:
                env["PGPASSWORD"] = password
            if target.get("sslmode"):
                env["PGSSLMODE"] = str(target["sslmode"])
    else:
        container = settings.BACKUP_DOCKER_CONTAINER
        cmd = ["docker", "exec"]
        if stdin_path is not None:
            cmd.append("-i")
        if is_offline_list:
            cmd.extend([container, tool, *args])
        else:
            # Inside the PostgreSQL container, connect on internal container port 5432 cleanly
            if password:
                cmd.extend(["-e", f"PGPASSWORD={password}"])
            cmd.extend([container, tool, "-h", "localhost", "-p", "5432", "-U", username, "-d", db_name, *args])
        env = os.environ.copy()

    def _exec(in_fh, out_fh):
        return subprocess.run(
            cmd,
            stdin=in_fh,
            stdout=out_fh if out_fh is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=timeout,
            check=False,
        )

    if stdin_path is not None and stdout_path is not None:
        with open(stdin_path, "rb") as f_in, open(stdout_path, "wb") as f_out:
            return _exec(f_in, f_out)
    if stdin_path is not None:
        with open(stdin_path, "rb") as f_in:
            return _exec(f_in, None)
    if stdout_path is not None:
        with open(stdout_path, "wb") as f_out:
            return _exec(None, f_out)
    return _exec(None, None)


def _ensure_env_backup_dir(settings: Settings) -> Path:
    base = Path(settings.BACKUP_DIR)
    if not base.is_absolute():
        base = (Path(__file__).resolve().parents[3] / base).resolve()
    env_dir = base / settings.APP_ENV
    env_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(env_dir, 0o700)
    except OSError:
        pass
    return env_dir


def _sha256_file(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def _materialize_plain_dump(record: DatabaseBackup, settings: Settings):
    """Yield a readable unencrypted .dump path (decrypting to temp file if encrypted)."""
    if not record.storage_path:
        raise FileNotFoundError("Backup record has no storage path.")
    stored_path = Path(record.storage_path)
    if not stored_path.exists():
        raise FileNotFoundError(f"Backup file '{record.file_name}' is missing on disk.")

    if not record.is_encrypted:
        yield stored_path
        return

    enc_key = (settings.BACKUP_ENCRYPTION_KEY or "").strip()
    if not enc_key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY is required to verify or restore an encrypted backup.")

    fd, tmp_name = tempfile.mkstemp(prefix="adinath_bkp_", suffix=".dump")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        decrypt_backup_file(stored_path, tmp_path, enc_key)
        yield tmp_path
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _parse_pg_restore_toc(toc_text: str) -> dict[str, object]:
    lines = [ln.strip() for ln in toc_text.splitlines() if ln.strip() and not ln.strip().startswith(";")]
    table_data_lines = [ln for ln in lines if " TABLE DATA " in ln or " TABLE " in ln]
    present_critical = [
        tbl
        for tbl in _CRITICAL_VERIFY_TABLES
        if any(f" {tbl} " in ln or ln.endswith(f" {tbl}") for ln in table_data_lines)
    ]
    return {
        "toc_entry_count": len(lines),
        "table_entries_count": len(table_data_lines),
        "critical_tables_detected": len(present_critical),
        "missing_critical_tables": [t for t in _CRITICAL_VERIFY_TABLES if t not in present_critical],
    }


def _verify_archive_toc(settings: Settings, target: dict[str, str | int | None], dump_path: Path) -> dict[str, object]:
    proc = _run_pg_command(
        settings,
        tool="pg_restore",
        args=["--list"],
        target=target,
        stdin_path=dump_path,
        timeout=120,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"pg_restore --list failed: {sanitize_backup_text(err)}")
    toc_out = proc.stdout.decode("utf-8", errors="replace")
    summary = _parse_pg_restore_toc(toc_out)
    if int(summary["toc_entry_count"]) == 0:
        raise RuntimeError("Backup archive TOC is empty.")
    return summary


def _retention_limit_for_tier(settings: Settings, tier: str) -> int:
    mapping = {
        "DAILY": settings.BACKUP_RETENTION_DAILY,
        "WEEKLY": settings.BACKUP_RETENTION_WEEKLY,
        "MONTHLY": settings.BACKUP_RETENTION_MONTHLY,
        "PRE_MIGRATION": settings.BACKUP_RETENTION_PRE_MIGRATION,
        "MANUAL": settings.BACKUP_RETENTION_PRE_MIGRATION,
    }
    return max(1, int(mapping.get(tier, 7)))


def _retain_until_for_tier(now: datetime, backup_type: str, settings: Settings) -> datetime:
    if backup_type == "MONTHLY":
        days = max(30, settings.BACKUP_RETENTION_MONTHLY * 30)
    elif backup_type == "WEEKLY":
        days = max(14, settings.BACKUP_RETENTION_WEEKLY * 7)
    elif backup_type == "DAILY":
        days = max(7, settings.BACKUP_RETENTION_DAILY)
    else:
        days = max(30, settings.BACKUP_RETENTION_PRE_MIGRATION * 7)
    return now + timedelta(days=days)


def _serialize_backup(db: Session, rec: DatabaseBackup) -> DatabaseBackupResponse:
    user_name: str | None = None
    if rec.triggered_by_user_id is not None:
        user_obj = db.get(User, rec.triggered_by_user_id)
        if user_obj is not None:
            user_name = user_obj.full_name
    exists = bool(rec.storage_path and Path(rec.storage_path).exists())
    return DatabaseBackupResponse(
        id=rec.id,
        environment=rec.environment,
        database_identifier=rec.database_identifier,
        backup_type=rec.backup_type,
        retention_tier=rec.retention_tier,
        status=rec.status,
        file_name=rec.file_name,
        backup_format=rec.backup_format,
        is_encrypted=rec.is_encrypted,
        encryption_algorithm=rec.encryption_algorithm,
        file_size_bytes=int(rec.file_size_bytes or 0),
        checksum_sha256=rec.checksum_sha256,
        alembic_revision=rec.alembic_revision,
        pg_version=rec.pg_version,
        integrity_verified=rec.integrity_verified,
        verified_at=rec.verified_at,
        verification_summary=rec.verification_summary,
        retain_until=rec.retain_until,
        triggered_by_user_id=rec.triggered_by_user_id,
        triggered_by_name=user_name,
        started_at=rec.started_at,
        completed_at=rec.completed_at,
        notes=rec.notes,
        error_message=rec.error_message,
        file_exists_on_disk=exists,
        created_at=rec.created_at,
    )


def _notify_admins_backup_failure(
    db: Session,
    *,
    settings: Settings,
    backup: DatabaseBackup,
    error_text: str,
) -> None:
    admin_users = list(
        db.scalars(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(User.is_active.is_(True), Role.name.in_(("owner", "admin")))
            .distinct()
        ).all()
    )
    for usr in admin_users:
        db.add(
            Notification(
                user_id=usr.id,
                event_type="DATABASE_BACKUP_FAILED",
                priority="CRITICAL",
                title=f"Database Backup Failed ({backup.environment})",
                message=(
                    f"{backup.backup_type} backup '{backup.file_name}' for {backup.database_identifier} "
                    f"failed: {error_text[:400]}"
                ),
                entity_type="database_backups",
                entity_id=backup.id,
            )
        )
        if is_email_configured(settings) and usr.email:
            try:
                send_email_message(
                    settings,
                    to_email=usr.email,
                    subject=f"[Adinath Agro ERP] Database Backup Failed ({backup.environment})",
                    text_body=(
                        f"Backup ID: {backup.id}\n"
                        f"Environment: {backup.environment}\n"
                        f"Type: {backup.backup_type}\n"
                        f"Target: {backup.database_identifier}\n"
                        f"Error: {error_text}\n"
                    ),
                    html_body=(
                        f"<p><strong>Database Backup Failed</strong> ({backup.environment})</p>"
                        f"<p>Type: {backup.backup_type} | Target: {backup.database_identifier}</p>"
                        f"<p>Error: {error_text}</p>"
                    ),
                )
            except Exception as mail_exc:
                _logger.warning(
                    "backup_failure_email_skipped",
                    extra={"extra_fields": {"error": sanitize_backup_text(str(mail_exc))}},
                )


def run_database_backup(
    db: Session,
    *,
    backup_type: str = "MANUAL",
    triggered_by_user: User | None = None,
    notes: str | None = None,
    settings_override: Settings | None = None,
) -> DatabaseBackupResponse:
    """Create a full PostgreSQL custom-format backup, optionally encrypt at rest, and verify archive TOC."""
    settings = settings_override or get_settings()
    b_type = backup_type.strip().upper()
    if b_type not in {"MANUAL", "DAILY", "WEEKLY", "MONTHLY", "PRE_MIGRATION"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid backup_type.")

    target = _get_pg_target(settings)
    env_dir = _ensure_env_backup_dir(settings)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d_%H%M%S_%f")

    enc_key = (settings.BACKUP_ENCRYPTION_KEY or "").strip()
    must_encrypt = settings.BACKUP_REQUIRE_ENCRYPTION or settings.APP_ENV in {"staging", "production"}
    if must_encrypt and not enc_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="BACKUP_ENCRYPTION_KEY must be configured when encryption at rest is required.",
        )

    use_encryption = bool(enc_key)
    plain_name = f"adinath_{settings.APP_ENV}_{b_type.lower()}_{stamp}.dump"
    final_name = f"{plain_name}.enc" if use_encryption else plain_name
    plain_path = env_dir / plain_name
    final_path = env_dir / final_name

    alembic_rev = db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
    pg_ver_raw = db.execute(text("SELECT version()")).scalar()
    pg_ver = str(pg_ver_raw).split(",")[0][:80] if pg_ver_raw else None

    rec = DatabaseBackup(
        environment=settings.APP_ENV,
        database_identifier=str(target["identifier"]),
        backup_type=b_type,
        retention_tier=b_type,
        status="RUNNING",
        file_name=final_name,
        storage_path=str(final_path),
        backup_format="CUSTOM",
        is_encrypted=use_encryption,
        encryption_algorithm="AES256-CTR-HMAC-SHA256" if use_encryption else None,
        file_size_bytes=0,
        alembic_revision=str(alembic_rev) if alembic_rev else None,
        pg_version=pg_ver,
        retain_until=_retain_until_for_tier(now, b_type, settings),
        triggered_by_user_id=triggered_by_user.id if triggered_by_user else None,
        started_at=now,
        notes=notes.strip() if notes and notes.strip() else None,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)

    try:
        proc = _run_pg_command(
            settings,
            tool="pg_dump",
            args=["--format=custom", "--compress=6", "--no-owner", "--no-privileges"],
            target=target,
            stdout_path=plain_path,
            timeout=600,
        )
        if proc.returncode != 0 or not plain_path.exists() or plain_path.stat().st_size == 0:
            stderr_txt = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else "pg_dump returned empty output"
            raise RuntimeError(f"pg_dump exited with code {proc.returncode}: {sanitize_backup_text(stderr_txt)}")

        toc_summary = _verify_archive_toc(settings, target, plain_path)

        if use_encryption:
            encrypt_backup_file(plain_path, final_path, enc_key)
            plain_path.unlink(missing_ok=True)
            fd_check, dec_tmp = tempfile.mkstemp(prefix="adinath_chk_", suffix=".dump")
            os.close(fd_check)
            dec_path = Path(dec_tmp)
            try:
                decrypt_backup_file(final_path, dec_path, enc_key)
            finally:
                dec_path.unlink(missing_ok=True)

        try:
            os.chmod(final_path, 0o600)
        except OSError:
            pass

        done_at = datetime.now(timezone.utc)
        rec.file_size_bytes = final_path.stat().st_size
        rec.checksum_sha256 = _sha256_file(final_path)
        rec.integrity_verified = True
        rec.verified_at = done_at
        rec.verification_summary = {**toc_summary, "checksum_ok": True, "encrypted": use_encryption}
        rec.status = "VERIFIED"
        rec.completed_at = done_at
        rec.error_message = None

        db.add(
            AuditLog(
                user_id=triggered_by_user.id if triggered_by_user else None,
                action="DATABASE_BACKUP_COMPLETED",
                entity_type="database_backups",
                entity_id=rec.id,
                after_data={
                    "backup_type": rec.backup_type,
                    "environment": rec.environment,
                    "file_name": rec.file_name,
                    "file_size_bytes": rec.file_size_bytes,
                    "is_encrypted": rec.is_encrypted,
                    "alembic_revision": rec.alembic_revision,
                },
            )
        )
        db.commit()
        db.refresh(rec)
        _logger.info(
            "database_backup_completed",
            extra={"extra_fields": {"backup_id": str(rec.id), "file": rec.file_name, "bytes": rec.file_size_bytes}},
        )
        return _serialize_backup(db, rec)
    except Exception as exc:
        plain_path.unlink(missing_ok=True)
        if final_path != plain_path:
            final_path.unlink(missing_ok=True)
        err_msg = sanitize_backup_text(str(exc)) or "Unknown backup execution error."
        rec.status = "FAILED"
        rec.completed_at = datetime.now(timezone.utc)
        rec.error_message = err_msg
        rec.integrity_verified = False
        db.add(
            AuditLog(
                user_id=triggered_by_user.id if triggered_by_user else None,
                action="DATABASE_BACKUP_FAILED",
                entity_type="database_backups",
                entity_id=rec.id,
                after_data={"backup_type": rec.backup_type, "environment": rec.environment, "error": err_msg},
            )
        )
        _notify_admins_backup_failure(db, settings=settings, backup=rec, error_text=err_msg)
        db.commit()
        _logger.error("database_backup_failed", extra={"extra_fields": {"backup_id": str(rec.id), "error": err_msg}})
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database backup failed: {err_msg}",
        ) from exc


def verify_backup_integrity(
    db: Session,
    *,
    backup_id: uuid.UUID,
    current_user: User | None = None,
    settings_override: Settings | None = None,
) -> DatabaseBackupResponse:
    """Verify backup file checksum, decryption HMAC (if encrypted), and pg_restore --list TOC."""
    settings = settings_override or get_settings()
    rec = db.get(DatabaseBackup, backup_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup record not found.")
    if rec.status == "DELETED_BY_RETENTION":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Backup was already removed by retention policy.")
    if not rec.storage_path or not Path(rec.storage_path).exists():
        rec.integrity_verified = False
        rec.error_message = "Backup artifact is missing on storage."
        db.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup file is missing on disk.")

    actual_hash = _sha256_file(Path(rec.storage_path))
    if rec.checksum_sha256 and actual_hash != rec.checksum_sha256:
        rec.integrity_verified = False
        rec.status = "FAILED"
        rec.error_message = "SHA-256 checksum mismatch; backup file may be corrupted or modified."
        db.commit()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=rec.error_message)

    target = _get_pg_target(settings)
    with _materialize_plain_dump(rec, settings) as dump_path:
        toc_summary = _verify_archive_toc(settings, target, dump_path)

    rec.integrity_verified = True
    rec.verified_at = datetime.now(timezone.utc)
    rec.status = "VERIFIED"
    rec.error_message = None
    rec.verification_summary = {**toc_summary, "checksum_ok": True, "encrypted": rec.is_encrypted}
    if current_user is not None:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="DATABASE_BACKUP_VERIFIED",
                entity_type="database_backups",
                entity_id=rec.id,
                after_data={"file_name": rec.file_name, "toc_entries": toc_summary.get("toc_entry_count")},
            )
        )
    db.commit()
    db.refresh(rec)
    return _serialize_backup(db, rec)


def _create_target_database(settings: Settings, target: dict[str, str | int | None], target_db: str) -> None:
    if not _SAFE_DB_NAME_RE.match(target_db):
        raise ValueError(f"Unsafe target database identifier: {target_db!r}")
    proc = _run_pg_command(
        settings,
        tool="psql",
        args=["-v", "ON_ERROR_STOP=1", "-c", f'CREATE DATABASE "{target_db}";'],
        target=target,
        database_override="postgres",
        timeout=60,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"Failed to create target database '{target_db}': {sanitize_backup_text(err)}")


def _drop_target_database_if_exists(settings: Settings, target: dict[str, str | int | None], target_db: str) -> None:
    if not _SAFE_DB_NAME_RE.match(target_db):
        raise ValueError(f"Unsafe target database identifier: {target_db!r}")
    active_db = str(target["database"])
    if target_db in {active_db, "postgres", "template0", "template1"}:
        raise RuntimeError(f"Refusing to drop protected/active database '{target_db}'.")
    _run_pg_command(
        settings,
        tool="psql",
        args=[
            "-c",
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{target_db}' AND pid <> pg_backend_pid();",
        ],
        target=target,
        database_override="postgres",
        timeout=30,
    )
    _run_pg_command(
        settings,
        tool="psql",
        args=["-c", f'DROP DATABASE IF EXISTS "{target_db}";'],
        target=target,
        database_override="postgres",
        timeout=60,
    )


def verify_restored_database_contents(
    settings: Settings,
    *,
    target_database: str,
    expected_alembic_revision: str | None = None,
) -> dict[str, object]:
    """Connect directly to a restored PostgreSQL database and verify schema, financials, and stock."""
    parsed = make_url(settings.alembic_database_uri).set(database=target_database)
    uri = parsed.render_as_string(hide_password=False).replace("postgresql+psycopg://", "postgresql://")

    counts: dict[str, int] = {}
    with psycopg.connect(uri, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version LIMIT 1")
            row = cur.fetchone()
            restored_rev = str(row[0]) if row else None

            for tbl in (
                "users",
                "products",
                "inventory_balances",
                "suppliers",
                "customers",
                "purchase_orders",
                "goods_receipt_notes",
                "supplier_bills",
                "supplier_payments",
                "sales_invoices",
                "sales_deliveries",
                "customer_receipts",
                "expenses",
                "accounts",
                "journal_entries",
                "journal_entry_lines",
                "audit_logs",
            ):
                cur.execute(f'SELECT count(*) FROM "{tbl}"')
                counts[tbl] = int(cur.fetchone()[0])

            cur.execute(
                "SELECT COALESCE(SUM(debit_amount), 0), COALESCE(SUM(credit_amount), 0) FROM journal_entry_lines"
            )
            dr_raw, cr_raw = cur.fetchone()
            dr = Decimal(str(dr_raw)).quantize(Decimal("0.01"))
            cr = Decimal(str(cr_raw)).quantize(Decimal("0.01"))

            cur.execute(
                """
                SELECT count(*) FROM (
                    SELECT journal_entry_id
                    FROM journal_entry_lines
                    GROUP BY journal_entry_id
                    HAVING SUM(debit_amount) <> SUM(credit_amount)
                ) u
                """
            )
            unbalanced_cnt = int(cur.fetchone()[0])

            cur.execute(
                "SELECT count(*) FROM inventory_balances WHERE quantity_on_hand < 0 OR total_inventory_value < 0"
            )
            neg_inv = int(cur.fetchone()[0])
            cur.execute(
                "SELECT count(*) FROM batch_inventory_balances WHERE quantity_on_hand < 0 OR total_inventory_value < 0"
            )
            neg_batch = int(cur.fetchone()[0])

    return {
        "alembic_revision": restored_rev,
        "alembic_compatible": expected_alembic_revision is None or restored_rev == expected_alembic_revision,
        "gl_balanced": dr == cr and unbalanced_cnt == 0,
        "gl_total_debit": str(dr),
        "gl_total_credit": str(cr),
        "negative_stock_count": neg_inv + neg_batch,
        "table_counts": counts,
    }


def restore_backup_to_target_db(
    db: Session,
    *,
    backup_id: uuid.UUID,
    target_database: str,
    recreate_target: bool = True,
    allow_overwrite_active: bool = False,
    confirm_database: str | None = None,
    settings_override: Settings | None = None,
) -> BackupRestoreVerifyResponse:
    """Restore a backup archive into a separate PostgreSQL database and verify all invariants."""
    settings = settings_override or get_settings()
    target = _get_pg_target(settings)
    active_db = str(target["database"])

    if not _SAFE_DB_NAME_RE.match(target_database):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Target database name must start with a letter and use only letters, digits, and underscores.",
        )
    if target_database in {"postgres", "template0", "template1"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot target PostgreSQL system database.")
    if target_database == active_db:
        if settings.is_production or not allow_overwrite_active or confirm_database != target_database:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Refusing to overwrite active database '{active_db}'. "
                    "Restore into a separate target database first."
                ),
            )

    rec = db.get(DatabaseBackup, backup_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup record not found.")

    if rec.checksum_sha256 and rec.storage_path and Path(rec.storage_path).exists():
        if _sha256_file(Path(rec.storage_path)) != rec.checksum_sha256:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Backup checksum mismatch.")

    expected_rev = db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()

    with _materialize_plain_dump(rec, settings) as dump_path:
        _verify_archive_toc(settings, target, dump_path)
        if recreate_target and target_database != active_db:
            _drop_target_database_if_exists(settings, target, target_database)
            _create_target_database(settings, target, target_database)

        proc = _run_pg_command(
            settings,
            tool="pg_restore",
            args=["--no-owner", "--no-privileges", "--exit-on-error"],
            target=target,
            database_override=target_database,
            stdin_path=dump_path,
            timeout=600,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(f"pg_restore failed on '{target_database}': {sanitize_backup_text(err)}")

    checks = verify_restored_database_contents(
        settings,
        target_database=target_database,
        expected_alembic_revision=str(expected_rev) if expected_rev else None,
    )
    now = datetime.now(timezone.utc)
    rec.integrity_verified = bool(checks["gl_balanced"] and checks["negative_stock_count"] == 0)
    rec.verified_at = now
    rec.verification_summary = {
        **(rec.verification_summary or {}),
        "last_restore_target": target_database,
        "last_restore_checks": checks,
    }
    db.commit()

    return BackupRestoreVerifyResponse(
        backup_id=rec.id,
        file_name=rec.file_name,
        target_database=target_database,
        restored_successfully=True,
        alembic_revision=checks["alembic_revision"],  # type: ignore[arg-type]
        expected_alembic_revision=str(expected_rev) if expected_rev else None,
        alembic_compatible=bool(checks["alembic_compatible"]),
        gl_balanced=bool(checks["gl_balanced"]),
        gl_total_debit=str(checks["gl_total_debit"]),
        gl_total_credit=str(checks["gl_total_credit"]),
        negative_stock_count=int(checks["negative_stock_count"]),  # type: ignore[arg-type]
        table_counts=checks["table_counts"],  # type: ignore[arg-type]
        verified_at=now,
        message=f"Successfully restored '{rec.file_name}' into separate database '{target_database}' and verified integrity.",
    )


def verify_backup_restore_sandbox(
    db: Session,
    *,
    backup_id: uuid.UUID,
    confirm_sandbox_restore: bool,
    current_user: User,
    settings_override: Settings | None = None,
) -> BackupRestoreVerifyResponse:
    """Safely test restoration in an isolated ephemeral DB (disabled in production) and drop only that temp DB."""
    settings = settings_override or get_settings()
    if settings.is_production or not settings.is_local_database_target:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Interactive UI sandbox restoration is disabled outside local PostgreSQL. "
                "Use the documented Staging/Production administrator CLI / Supabase restore procedure."
            ),
        )
    if not confirm_sandbox_restore:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit confirmation (confirm_sandbox_restore=true) is required.",
        )

    target = _get_pg_target(settings)
    sandbox_db = f"adinath_bkp_verify_{uuid.uuid4().hex[:8]}"
    try:
        res = restore_backup_to_target_db(
            db,
            backup_id=backup_id,
            target_database=sandbox_db,
            recreate_target=True,
            settings_override=settings,
        )
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="DATABASE_BACKUP_RESTORE_VERIFIED",
                entity_type="database_backups",
                entity_id=backup_id,
                after_data={
                    "sandbox_db": sandbox_db,
                    "gl_balanced": res.gl_balanced,
                    "negative_stock_count": res.negative_stock_count,
                    "alembic_compatible": res.alembic_compatible,
                },
            )
        )
        db.commit()
        return res
    finally:
        try:
            _drop_target_database_if_exists(settings, target, sandbox_db)
        except Exception as cleanup_exc:
            _logger.warning(
                "sandbox_db_cleanup_failed",
                extra={"extra_fields": {"db": sandbox_db, "error": sanitize_backup_text(str(cleanup_exc))}},
            )


def apply_backup_retention(
    db: Session,
    *,
    current_user: User | None = None,
    settings_override: Settings | None = None,
    now_override: datetime | None = None,
) -> BackupRetentionCleanupResponse:
    """Delete backup artifacts strictly past both tier count limits and retain_until expiry."""
    settings = settings_override or get_settings()
    now = now_override or datetime.now(timezone.utc)

    valid_rows = list(
        db.scalars(
            select(DatabaseBackup)
            .where(
                DatabaseBackup.environment == settings.APP_ENV,
                DatabaseBackup.status.in_(("VERIFIED", "COMPLETED")),
            )
            .order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
        ).all()
    )
    if not valid_rows:
        return BackupRetentionCleanupResponse(
            deleted_count=0,
            deleted_ids=[],
            retained_count=0,
            message="No active backups found for retention evaluation.",
        )

    # Fail-safe: never delete the single newest valid backup in the environment
    newest_overall_id = valid_rows[0].id
    by_tier: dict[str, list[DatabaseBackup]] = {}
    for r in valid_rows:
        by_tier.setdefault(r.retention_tier, []).append(r)

    deleted_ids: list[uuid.UUID] = []
    retained_count = 0

    for tier, rows in by_tier.items():
        keep_n = _retention_limit_for_tier(settings, tier)
        for idx, row in enumerate(rows):
            within_count = idx < keep_n
            not_expired = row.retain_until is not None and row.retain_until > now
            if row.id == newest_overall_id or within_count or not_expired:
                retained_count += 1
                continue

            if row.storage_path:
                try:
                    Path(row.storage_path).unlink(missing_ok=True)
                except OSError:
                    pass
            row.status = "DELETED_BY_RETENTION"
            deleted_ids.append(row.id)

    if deleted_ids:
        db.add(
            AuditLog(
                user_id=current_user.id if current_user else None,
                action="DATABASE_BACKUP_RETENTION_CLEANUP",
                entity_type="database_backups",
                entity_id=deleted_ids[0],
                after_data={"deleted_count": len(deleted_ids), "environment": settings.APP_ENV},
            )
        )
    db.commit()
    return BackupRetentionCleanupResponse(
        deleted_count=len(deleted_ids),
        deleted_ids=deleted_ids,
        retained_count=retained_count,
        message=f"Retention policy checked: {len(deleted_ids)} expired backup(s) removed, {retained_count} retained.",
    )


def determine_scheduled_tier(when: datetime | None = None) -> str:
    dt = when or datetime.now(timezone.utc)
    if dt.day == 1:
        return "MONTHLY"
    if dt.weekday() == 6:
        return "WEEKLY"
    return "DAILY"


def run_scheduled_backup_if_due(
    db: Session,
    *,
    force: bool = False,
    settings_override: Settings | None = None,
    now_override: datetime | None = None,
) -> DatabaseBackupResponse | None:
    """Run scheduled daily/weekly/monthly backup once per UTC day unless forced, then enforce retention."""
    settings = settings_override or get_settings()
    now = now_override or datetime.now(timezone.utc)
    tier = determine_scheduled_tier(now)

    if not force:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        already = db.scalar(
            select(DatabaseBackup.id).where(
                DatabaseBackup.environment == settings.APP_ENV,
                DatabaseBackup.backup_type == tier,
                DatabaseBackup.status.in_(("VERIFIED", "COMPLETED", "RUNNING")),
                DatabaseBackup.started_at >= day_start,
            )
        )
        if already is not None:
            return None

    res = run_database_backup(
        db,
        backup_type=tier,
        triggered_by_user=None,
        notes=f"Scheduled {tier.lower()} automated backup",
        settings_override=settings,
    )
    apply_backup_retention(db, current_user=None, settings_override=settings, now_override=now)
    return res


def get_backup_overview(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    settings_override: Settings | None = None,
) -> BackupOverviewResponse:
    """Return latest backup statuses, schedule config, environment guidance, and history."""
    settings = settings_override or get_settings()
    target = _get_pg_target(settings)

    last_success = db.scalar(
        select(DatabaseBackup)
        .where(
            DatabaseBackup.environment == settings.APP_ENV,
            DatabaseBackup.status.in_(("VERIFIED", "COMPLETED")),
        )
        .order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
        .limit(1)
    )
    last_attempt = db.scalar(
        select(DatabaseBackup)
        .where(DatabaseBackup.environment == settings.APP_ENV)
        .order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
        .limit(1)
    )

    stmt = select(DatabaseBackup).where(DatabaseBackup.environment == settings.APP_ENV)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(DatabaseBackup.started_at.desc(), DatabaseBackup.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    schedule = BackupScheduleSummary(
        schedule_enabled=settings.BACKUP_SCHEDULE_ENABLED,
        schedule_cron=f"{settings.BACKUP_SCHEDULE_CRON_HOUR:02d}:{settings.BACKUP_SCHEDULE_CRON_MINUTE:02d} UTC daily",
        retention_daily=settings.BACKUP_RETENTION_DAILY,
        retention_weekly=settings.BACKUP_RETENTION_WEEKLY,
        retention_monthly=settings.BACKUP_RETENTION_MONTHLY,
        retention_pre_migration=settings.BACKUP_RETENTION_PRE_MIGRATION,
        encryption_configured=bool((settings.BACKUP_ENCRYPTION_KEY or "").strip()),
        encryption_required=settings.BACKUP_REQUIRE_ENCRYPTION or settings.APP_ENV in {"staging", "production"},
        environment=settings.APP_ENV,
        database_identifier=str(target["identifier"]),
        pg_client_mode=detect_pg_client_mode(settings),
        supabase_plan=settings.SUPABASE_PLAN,
        supabase_pitr_enabled=settings.SUPABASE_PITR_ENABLED,
        sandbox_restore_available=(not settings.is_production and settings.is_local_database_target),
    )

    guidance = [
        "1. Always take a PRE_MIGRATION backup before running 'alembic upgrade head' or production releases.",
        "2. Restore first into an isolated separate target database (e.g. 'adinath_agro_erp_restore_test') using scripts/restore-local.ps1 or CLI 'python -m app.cli.backup restore-target'.",
        "3. Verify Alembic revision, balanced GL journals (DR = CR), zero negative inventory, and business counts before cutting over.",
        "4. Staging/Production Supabase: use DIRECT_DATABASE_URL (port 5432, sslmode=require) for independent pg_dump backups, and verify your Supabase plan's PITR add-on status rather than assuming PITR is active.",
    ]

    return BackupOverviewResponse(
        last_successful_backup=_serialize_backup(db, last_success) if last_success else None,
        last_attempt=_serialize_backup(db, last_attempt) if last_attempt else None,
        schedule=schedule,
        recovery_guidance=guidance,
        items=[_serialize_backup(db, r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )
