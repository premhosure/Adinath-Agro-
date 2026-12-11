"""PostgreSQL integration tests for Database Backup, Encryption, Verification, Retention, Permissions, and Separate-DB Restore."""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
from app.models.auth import User, UserRole
from app.models.governance import AuditLog, DatabaseBackup, Notification
from app.services.backup import (
    apply_backup_retention,
    determine_scheduled_tier,
    restore_backup_to_target_db,
    run_database_backup,
    run_scheduled_backup_if_due,
    sanitize_backup_text,
    verify_backup_integrity,
    verify_backup_restore_sandbox,
)


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def _create_user_with_role(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> tuple[User, dict[str, str]]:
    suffix = uuid.uuid4().hex[:8]
    username = f"bkp_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Backup {role_name.title()}",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=roles[role_name].id, assigned_by_user_id=user.id))
    db_session.commit()

    login = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert login.status_code == 200, login.text
    return user, {"Authorization": f"Bearer {login.json()['access_token']}"}


def _local_backup_settings(tmp_path: Path, *, encryption_key: str | None = None, require_enc: bool = False) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="local",
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5433,
        POSTGRES_DB="adinath_agro_erp",
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="postgres",
        BACKUP_DIR=str(tmp_path),
        BACKUP_ENCRYPTION_KEY=encryption_key,
        BACKUP_REQUIRE_ENCRYPTION=require_enc,
        BACKUP_RETENTION_DAILY=2,
        BACKUP_RETENTION_WEEKLY=2,
        BACKUP_RETENTION_MONTHLY=2,
        BACKUP_RETENTION_PRE_MIGRATION=2,
    )


def test_backup_permissions_and_non_admin_restrictions(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Only owner and admin can view or manage backups; unauthenticated and operational roles are denied."""
    assert api_client.get("/api/backups").status_code == 401
    assert api_client.post("/api/backups", json={"backup_type": "MANUAL"}).status_code == 401

    _mgr, mgr_headers = _create_user_with_role(db_session, api_client, "manager")
    _acct, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _staff, staff_headers = _create_user_with_role(db_session, api_client, "staff")

    for hdrs in (mgr_headers, acct_headers, staff_headers):
        assert api_client.get("/api/backups", headers=hdrs).status_code == 403
        assert api_client.post("/api/backups", headers=hdrs, json={"backup_type": "MANUAL"}).status_code == 403
        assert api_client.post("/api/backups/retention/cleanup", headers=hdrs).status_code == 403

    _owner, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    ov = api_client.get("/api/backups", headers=owner_headers)
    assert ov.status_code == 200, ov.text
    body = ov.json()
    assert "schedule" in body
    assert body["schedule"]["supabase_pitr_enabled"] is False
    assert "pg_client_mode" in body["schedule"]


def test_local_encrypted_backup_integrity_separate_db_restore_and_business_invariants(
    db_session: Session,
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Verify real local pg_dump backup, AES-CTR+HMAC encryption, tamper detection, and separate DB restore."""
    owner, _headers = _create_user_with_role(db_session, api_client, "owner")
    enc_key = "test-adinath-backup-key-32-chars-ok!"
    settings = _local_backup_settings(tmp_path, encryption_key=enc_key, require_enc=True)

    # 1. Create encrypted custom backup against live local Docker PostgreSQL
    res = run_database_backup(
        db_session,
        backup_type="PRE_MIGRATION",
        triggered_by_user=owner,
        notes="Automated restore verification backup",
        settings_override=settings,
    )
    assert res.status == "VERIFIED"
    assert res.is_encrypted is True
    assert res.encryption_algorithm == "AES256-CTR-HMAC-SHA256"
    assert res.file_name.endswith(".dump.enc")
    assert res.file_size_bytes > 0
    assert res.checksum_sha256 is not None
    assert res.alembic_revision is not None
    assert res.integrity_verified is True

    # Plaintext .dump must NOT remain on disk after encrypted archival
    dump_files = list((tmp_path / "local").glob("*.dump"))
    enc_files = list((tmp_path / "local").glob("*.dump.enc"))
    assert dump_files == []
    assert len(enc_files) == 1

    # 2. Verify archive integrity (decrypt + checksum + pg_restore --list)
    verified = verify_backup_integrity(
        db_session,
        backup_id=res.id,
        current_user=owner,
        settings_override=settings,
    )
    assert verified.status == "VERIFIED"
    assert verified.verification_summary is not None
    assert int(verified.verification_summary["toc_entry_count"]) > 20
    assert verified.verification_summary["missing_critical_tables"] == []

    # 3. Attempting to overwrite active DB without explicit confirmation & flags MUST fail (409)
    with pytest.raises(Exception) as active_exc:
        restore_backup_to_target_db(
            db_session,
            backup_id=res.id,
            target_database="adinath_agro_erp",
            settings_override=settings,
        )
    assert "409" in str(active_exc.value) or "Refusing to overwrite" in str(active_exc.value)

    # 4. Sandbox restore into isolated ephemeral PostgreSQL DB & verify all business tables, GL balance & stock
    restore_res = verify_backup_restore_sandbox(
        db_session,
        backup_id=res.id,
        confirm_sandbox_restore=True,
        current_user=owner,
        settings_override=settings,
    )
    assert restore_res.restored_successfully is True
    assert restore_res.alembic_compatible is True
    assert restore_res.gl_balanced is True
    assert restore_res.negative_stock_count == 0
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
        assert tbl in restore_res.table_counts

    # 5. Tampering with encrypted archive MUST fail verification cleanly
    with open(enc_files[0], "r+b") as fh:
        fh.seek(40)
        orig = fh.read(1)
        fh.seek(40)
        fh.write(bytes([orig[0] ^ 0xFF]))
    with pytest.raises(Exception) as tamper_exc:
        verify_backup_integrity(
            db_session,
            backup_id=res.id,
            current_user=owner,
            settings_override=settings,
        )
    assert "422" in str(tamper_exc.value) or "checksum" in str(tamper_exc.value).lower()


def test_scheduled_backup_retention_cleanup_failure_logging_and_env_isolation(
    db_session: Session,
    api_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify tier scheduling, retention protection, failure notifications/sanitization, and staging/prod guards."""
    owner, _headers = _create_user_with_role(db_session, api_client, "owner")
    settings = _local_backup_settings(tmp_path)

    # Verify Daily/Weekly/Monthly classification rules
    assert determine_scheduled_tier(datetime(2026, 5, 1, 2, 0, tzinfo=timezone.utc)) == "MONTHLY"
    assert determine_scheduled_tier(datetime(2026, 5, 3, 2, 0, tzinfo=timezone.utc)) == "WEEKLY"  # Sunday
    assert determine_scheduled_tier(datetime(2026, 5, 4, 2, 0, tzinfo=timezone.utc)) == "DAILY"  # Monday

    # 1. Scheduled backup runs once per day cleanly, and second same-day call skips safely
    monday = datetime(2026, 5, 4, 2, 0, tzinfo=timezone.utc)
    sched_1 = run_scheduled_backup_if_due(db_session, settings_override=settings, now_override=monday)
    assert sched_1 is not None
    assert sched_1.backup_type == "DAILY"
    sched_2 = run_scheduled_backup_if_due(db_session, settings_override=settings, now_override=monday)
    assert sched_2 is None

    # 2. Retention cleanup: create 4 DAILY records with expired retain_until except newest -> keeps 2 (DAILY limit)
    env_dir = tmp_path / "local"
    env_dir.mkdir(parents=True, exist_ok=True)
    past = datetime.now(timezone.utc) - timedelta(days=30)
    old_ids = []
    for i in range(4):
        f_path = env_dir / f"old_daily_{i}.dump"
        f_path.write_bytes(b"PGDMP_DUMMY")
        row = DatabaseBackup(
            environment="local",
            database_identifier="localhost:5433/adinath_agro_erp",
            backup_type="DAILY",
            retention_tier="DAILY",
            status="VERIFIED",
            file_name=f_path.name,
            storage_path=str(f_path),
            file_size_bytes=f_path.stat().st_size,
            retain_until=past,
            started_at=past + timedelta(hours=i),
            completed_at=past + timedelta(hours=i),
        )
        db_session.add(row)
        db_session.flush()
        old_ids.append(row.id)
    db_session.commit()

    cleanup = apply_backup_retention(db_session, current_user=owner, settings_override=settings)
    assert cleanup.deleted_count == 3  # sched_1 + newest old_daily_3 = 2 kept; oldest 3 pruned
    for idx in range(3):
        refreshed = db_session.get(DatabaseBackup, old_ids[idx])
        assert refreshed is not None and refreshed.status == "DELETED_BY_RETENTION"
        assert not (env_dir / f"old_daily_{idx}.dump").exists()
    assert db_session.get(DatabaseBackup, sched_1.id).status == "VERIFIED"

    # 3. Backup failure handling: secret sanitization + FAILED DB status + CRITICAL Notification + AuditLog
    assert "postgresql://postgres:***@db.ref.supabase.co" in sanitize_backup_text(
        "error on postgresql://postgres:SuperSecret123@db.ref.supabase.co:5432/postgres PGPASSWORD=leak"
    )
    assert "SuperSecret123" not in (sanitize_backup_text("postgresql://postgres:SuperSecret123@host/db") or "")

    def _fail_pg_cmd(*_args, **_kwargs):
        raise RuntimeError("connection failed postgresql://u:TopSecretPwd@db.host:5432/postgres")

    monkeypatch.setattr("app.services.backup._run_pg_command", _fail_pg_cmd)
    with pytest.raises(Exception):
        run_database_backup(db_session, backup_type="MANUAL", triggered_by_user=owner, settings_override=settings)

    failed_row = db_session.scalar(
        select(DatabaseBackup).where(DatabaseBackup.status == "FAILED").order_by(DatabaseBackup.created_at.desc())
    )
    assert failed_row is not None
    assert "TopSecretPwd" not in (failed_row.error_message or "")

    notif = db_session.scalar(
        select(Notification).where(
            Notification.user_id == owner.id,
            Notification.event_type == "DATABASE_BACKUP_FAILED",
            Notification.entity_id == failed_row.id,
        )
    )
    assert notif is not None and notif.priority == "CRITICAL"

    fail_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == "DATABASE_BACKUP_FAILED",
            AuditLog.entity_id == failed_row.id,
        )
    )
    assert fail_audit is not None

    # 4. Staging & Production safeguards: require encryption key and block UI sandbox restore in production
    staging_no_key = Settings(
        _env_file=None,
        APP_ENV="staging",
        DATABASE_URL="postgresql://postgres.st:pw@aws-0.pooler.supabase.com:6543/postgres",
        DIRECT_DATABASE_URL="postgresql://postgres:pw@db.st.supabase.co:5432/postgres",
        BACKUP_ENCRYPTION_KEY="",
    )
    with pytest.raises(Exception) as st_exc:
        run_database_backup(db_session, backup_type="MANUAL", triggered_by_user=owner, settings_override=staging_no_key)
    assert "BACKUP_ENCRYPTION_KEY" in str(st_exc.value)

    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql://postgres.pr:pw@aws-0.pooler.supabase.com:6543/postgres",
        DIRECT_DATABASE_URL="postgresql://postgres:pw@db.pr.supabase.co:5432/postgres",
        BACKUP_ENCRYPTION_KEY="strong-prod-backup-key-32chars!!",
    )
    assert prod_settings.is_production is True
    with pytest.raises(Exception) as prod_exc:
        verify_backup_restore_sandbox(
            db_session,
            backup_id=sched_1.id,
            confirm_sandbox_restore=True,
            current_user=owner,
            settings_override=prod_settings,
        )
    assert "403" in str(prod_exc.value) or "disabled" in str(prod_exc.value).lower()
