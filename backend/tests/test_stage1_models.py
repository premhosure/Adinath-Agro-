"""PostgreSQL integration tests for Stage 1 foundation, auth, RBAC, and governance models."""

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import uuid

from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds import STANDARD_ROLES, seed_standard_roles
from app.models import (
    AccountingPeriod,
    ApprovalRequest,
    AuditLog,
    Base,
    DocumentSequence,
    FiscalYear,
    IdempotencyKey,
    MfaOtpChallenge,
    Notification,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserMfaRecoveryCode,
    UserRole,
)

EXPECTED_STAGE1_TABLES = {
    "users",
    "roles",
    "permissions",
    "user_roles",
    "role_permissions",
    "user_mfa_recovery_codes",
    "mfa_otp_challenges",
    "refresh_tokens",
    "fiscal_years",
    "accounting_periods",
    "document_sequences",
    "approval_requests",
    "audit_logs",
    "idempotency_keys",
    "notifications",
}


def _create_test_user(
    db_session: Session,
    *,
    username: str = "tester",
    email: str = "tester@example.com",
) -> User:
    user = User(
        username=username,
        email=email,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$hashvalue",
        full_name="Test User",
    )
    db_session.add(user)
    db_session.flush()
    return user


def _assert_integrity_error(db_session: Session, record: object) -> None:
    """Flush a single record inside an isolated savepoint and expect IntegrityError."""
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(record)
            db_session.flush()


def test_model_metadata_and_database_tables_registered(db_session: Session) -> None:
    """All 15 Stage 1 tables are registered in Base.metadata and exist in PostgreSQL."""
    assert EXPECTED_STAGE1_TABLES.issubset(set(Base.metadata.tables.keys()))

    db_tables = set(inspect(db_session.connection()).get_table_names(schema="public"))
    assert EXPECTED_STAGE1_TABLES.issubset(db_tables)

    assert {
        User,
        Role,
        Permission,
        UserRole,
        RolePermission,
        UserMfaRecoveryCode,
        MfaOtpChallenge,
        RefreshToken,
        FiscalYear,
        AccountingPeriod,
        DocumentSequence,
        ApprovalRequest,
        AuditLog,
        IdempotencyKey,
        Notification,
    }


def test_user_username_and_email_uniqueness(db_session: Session) -> None:
    """Usernames and emails normalize cleanly and reject case-insensitive duplicates."""
    first = _create_test_user(
        db_session,
        username="  AgroOwner ",
        email=" Owner@AdinathAgro.Local ",
    )
    assert first.username == "agroowner"
    assert first.email == "owner@adinathagro.local"

    _assert_integrity_error(
        db_session,
        User(
            username="AGROOWNER",
            email="other@adinathagro.local",
            password_hash="hashed",
            full_name="Duplicate Username",
        ),
    )
    _assert_integrity_error(
        db_session,
        User(
            username="another_user",
            email="owner@adinathagro.local",
            password_hash="hashed",
            full_name="Duplicate Email",
        ),
    )


def test_role_permission_uniqueness_and_idempotent_role_seeding(db_session: Session) -> None:
    """Roles, permissions, and repeated role seeding enforce uniqueness without duplicates."""
    seeded_first = seed_standard_roles(db_session)
    seeded_second = seed_standard_roles(db_session)

    assert len(seeded_first) == 5
    assert [r.name for r in seeded_first] == sorted(spec.name for spec in STANDARD_ROLES)
    assert [r.id for r in seeded_first] == [r.id for r in seeded_second]

    _assert_integrity_error(db_session, Role(name="Owner", description="Duplicate role"))

    perm = Permission(module="Invoices", action="Create", description="Create invoice")
    db_session.add(perm)
    db_session.flush()
    assert perm.module == "invoices"
    assert perm.action == "create"

    _assert_integrity_error(db_session, Permission(module="invoices", action="CREATE"))


def test_user_role_duplicate_prevention(db_session: Session) -> None:
    """Duplicate user_roles and role_permissions assignments are rejected."""
    user = _create_test_user(db_session, username="staff_one", email="staff1@example.com")
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    staff_role = roles["staff"]

    db_session.add(UserRole(user_id=user.id, role_id=staff_role.id))
    db_session.flush()

    _assert_integrity_error(db_session, UserRole(user_id=user.id, role_id=staff_role.id))

    perm = Permission(module="inventory", action="view")
    db_session.add(perm)
    db_session.flush()

    db_session.add(RolePermission(role_id=staff_role.id, permission_id=perm.id))
    db_session.flush()

    _assert_integrity_error(
        db_session, RolePermission(role_id=staff_role.id, permission_id=perm.id)
    )


def test_fiscal_year_date_validation_and_overlap_protection(db_session: Session) -> None:
    """Fiscal years reject reversed/equal dates and overlapping date ranges."""
    _assert_integrity_error(
        db_session,
        FiscalYear(
            name="FY Reversed",
            start_date=date(2026, 4, 2),
            end_date=date(2026, 4, 1),
        ),
    )
    _assert_integrity_error(
        db_session,
        FiscalYear(
            name="FY Invalid",
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 1),
        ),
    )

    fy1 = FiscalYear(
        name="FY 2026-27",
        start_date=date(2026, 4, 1),
        end_date=date(2027, 3, 31),
    )
    db_session.add(fy1)
    db_session.flush()

    _assert_integrity_error(
        db_session,
        FiscalYear(
            name="FY Overlap",
            start_date=date(2027, 3, 15),
            end_date=date(2028, 3, 31),
        ),
    )

    fy2 = FiscalYear(
        name="FY 2027-28",
        start_date=date(2027, 4, 1),
        end_date=date(2028, 3, 31),
    )
    db_session.add(fy2)
    db_session.flush()
    assert fy2.status == "OPEN"


def test_accounting_period_date_bounds_and_overlap_validation(db_session: Session) -> None:
    """Accounting periods must lie within parent fiscal year and not overlap."""
    fy = FiscalYear(
        name="FY 2028-29",
        start_date=date(2028, 4, 1),
        end_date=date(2029, 3, 31),
    )
    db_session.add(fy)
    db_session.flush()

    # Reversed dates
    _assert_integrity_error(
        db_session,
        AccountingPeriod(
            fiscal_year_id=fy.id,
            name="Bad Range",
            start_date=date(2028, 5, 10),
            end_date=date(2028, 5, 1),
        ),
    )

    # Out of fiscal year bounds
    _assert_integrity_error(
        db_session,
        AccountingPeriod(
            fiscal_year_id=fy.id,
            name="Out of FY",
            start_date=date(2028, 3, 25),
            end_date=date(2028, 4, 30),
        ),
    )

    april = AccountingPeriod(
        fiscal_year_id=fy.id,
        name="Apr 2028",
        start_date=date(2028, 4, 1),
        end_date=date(2028, 4, 30),
    )
    db_session.add(april)
    db_session.flush()

    # Overlapping within same fiscal year
    _assert_integrity_error(
        db_session,
        AccountingPeriod(
            fiscal_year_id=fy.id,
            name="Overlap May",
            start_date=date(2028, 4, 30),
            end_date=date(2028, 5, 31),
        ),
    )

    may = AccountingPeriod(
        fiscal_year_id=fy.id,
        name="May 2028",
        start_date=date(2028, 5, 1),
        end_date=date(2028, 5, 31),
    )
    db_session.add(may)
    db_session.flush()
    assert may.status == "OPEN"


def test_document_sequence_uniqueness_per_fiscal_year(db_session: Session) -> None:
    """Document sequences enforce one row per (document_type, fiscal_year_id)."""
    fy1 = FiscalYear(name="FY 2029-30", start_date=date(2029, 4, 1), end_date=date(2030, 3, 31))
    fy2 = FiscalYear(name="FY 2030-31", start_date=date(2030, 4, 1), end_date=date(2031, 3, 31))
    db_session.add_all([fy1, fy2])
    db_session.flush()

    seq1 = DocumentSequence(
        document_type="invoice",
        fiscal_year_id=fy1.id,
        prefix="INV-2930-",
        next_number=1,
        padding_length=4,
    )
    db_session.add(seq1)
    db_session.flush()
    assert seq1.document_type == "INVOICE"

    # Same doc type + same FY rejected
    _assert_integrity_error(
        db_session,
        DocumentSequence(
            document_type="INVOICE",
            fiscal_year_id=fy1.id,
            prefix="INV-DUP-",
        ),
    )

    # Same doc type in a different FY allowed
    seq2 = DocumentSequence(
        document_type="INVOICE",
        fiscal_year_id=fy2.id,
        prefix="INV-3031-",
    )
    db_session.add(seq2)
    db_session.flush()
    assert seq2.next_number == 1


def test_audit_log_creation_and_secret_exclusion_policy(db_session: Session) -> None:
    """Audit logs persist actions while stripping secret fields from JSONB payloads."""
    user = _create_test_user(db_session, username="auditor", email="auditor@example.com")
    target_id = uuid.uuid4()

    entry = AuditLog(
        user_id=user.id,
        action="USER_UPDATED",
        entity_type="users",
        entity_id=target_id,
        before_data={
            "username": "staff1",
            "password_hash": "old_secret_hash",
            "nested": {"otp": "999999", "is_active": True},
        },
        after_data={
            "username": "staff1",
            "password": "new_plaintext_password",
            "refresh_token": "raw-jwt-token",
            "totp_secret_encrypted": "enc-blob",
            "recovery_code": "ABCD-1234",
            "full_name": "Staff One",
        },
        ip_address="127.0.0.1",
        correlation_id="req-123",
    )
    db_session.add(entry)
    db_session.flush()
    db_session.refresh(entry)

    assert entry.before_data == {"username": "staff1", "nested": {"is_active": True}}
    assert entry.after_data == {"username": "staff1", "full_name": "Staff One"}
    serialized = json.dumps({"before": entry.before_data, "after": entry.after_data})
    for forbidden in (
        "old_secret_hash",
        "999999",
        "new_plaintext_password",
        "raw-jwt-token",
        "enc-blob",
        "ABCD-1234",
    ):
        assert forbidden not in serialized


def test_idempotency_key_uniqueness_and_governance_constraints(db_session: Session) -> None:
    """Idempotency keys enforce (user_id, idempotency_key) and distinct approver check works."""
    user1 = _create_test_user(db_session, username="u_idem1", email="idem1@example.com")
    user2 = _create_test_user(db_session, username="u_idem2", email="idem2@example.com")
    expires = datetime.now(timezone.utc) + timedelta(hours=24)

    k1 = IdempotencyKey(
        user_id=user1.id,
        idempotency_key="client-key-001",
        operation_type="CREATE_INVOICE",
        request_hash="a" * 64,
        expires_at=expires,
    )
    db_session.add(k1)
    db_session.flush()

    # Duplicate for same user fails
    _assert_integrity_error(
        db_session,
        IdempotencyKey(
            user_id=user1.id,
            idempotency_key="client-key-001",
            operation_type="CREATE_INVOICE",
            request_hash="a" * 64,
            expires_at=expires,
        ),
    )

    # Same key string for another user is allowed
    k2 = IdempotencyKey(
        user_id=user2.id,
        idempotency_key="client-key-001",
        operation_type="CREATE_INVOICE",
        request_hash="a" * 64,
        expires_at=expires,
    )
    db_session.add(k2)
    db_session.flush()

    # Two-person approval constraint forbids self-approval
    _assert_integrity_error(
        db_session,
        ApprovalRequest(
            entity_type="stock_adjustments",
            entity_id=uuid.uuid4(),
            approval_type="STOCK_ADJUSTMENT",
            requester_user_id=user1.id,
            approver_user_id=user1.id,
            reason="Self-approval attempt",
        ),
    )


def test_migration_revision_linkage_and_db_head(db_session: Session) -> None:
    """Migrations chain cleanly from baseline b86c4ed245a2 to current DB head."""
    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    config = Config(str(alembic_ini))
    script = ScriptDirectory.from_config(config)

    baseline = script.get_revision("b86c4ed245a2")
    assert baseline is not None
    assert baseline.down_revision is None

    stage1 = script.get_revision("81acfc6ee52f")
    assert stage1 is not None
    assert stage1.down_revision == "b86c4ed245a2"

    stage2 = script.get_revision("84a28d7316d4")
    assert stage2 is not None
    assert stage2.down_revision == "81acfc6ee52f"

    head_revs = script.get_heads()
    assert len(head_revs) == 1
    head_rev = script.get_revision(head_revs[0])
    assert head_rev is not None

    chain = [rev.revision for rev in script.walk_revisions("base", "head")]
    assert "b86c4ed245a2" in chain
    assert "81acfc6ee52f" in chain
    assert "84a28d7316d4" in chain

    db_version = db_session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert db_version == head_rev.revision


def test_mfa_refresh_token_and_notification_models(db_session: Session) -> None:
    """MFA recovery codes, OTP challenges, refresh tokens, and notifications persist cleanly."""
    user = _create_test_user(db_session, username="mfa_user", email="mfa@example.com")
    now = datetime.now(timezone.utc)

    recovery = UserMfaRecoveryCode(user_id=user.id, code_hash="hash_rc_1")
    otp = MfaOtpChallenge(
        user_id=user.id,
        otp_hash="hash_otp_1",
        purpose="LOGIN",
        expires_at=now + timedelta(minutes=10),
    )
    refresh = RefreshToken(
        user_id=user.id,
        token_hash="hash_rt_1",
        family_id=uuid.uuid4(),
        expires_at=now + timedelta(days=7),
        device_info={"user_agent": "pytest"},
    )
    notif = Notification(
        user_id=user.id,
        event_type="NEAR_EXPIRY",
        priority="HIGH",
        title="Batch expiring soon",
        message="Check stock batch expiry.",
    )
    db_session.add_all([recovery, otp, refresh, notif])
    db_session.flush()

    assert otp.failed_attempts == 0
    assert notif.priority == "HIGH"

    _assert_integrity_error(
        db_session,
        Notification(
            user_id=user.id,
            event_type="INVALID",
            priority="UNKNOWN",
            title="Bad priority",
            message="Should fail CHECK constraint.",
        ),
    )
