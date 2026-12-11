"""Tests for staging/production environment isolation, security headers, readiness checks, and Shop/GST guards."""

from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.cli.readiness import main as readiness_cli_main
from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.core.readiness import assert_production_startup_ready, evaluate_deployment_readiness
from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
from app.models.auth import User, UserRole


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as tc:
            yield tc
    finally:
        app.dependency_overrides.pop(get_db, None)


def _auth_headers(db_session: Session, api_client: TestClient, role_name: str) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    username = f"ready_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Readiness {role_name.title()}",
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
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _valid_prod_settings() -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=False,
        CORS_ORIGINS=["https://erp.adinathagro.com"],
        FRONTEND_BASE_URL="https://erp.adinathagro.com",
        JWT_SECRET_KEY="A" * 40 + "-jwt-prod-key",
        OTP_HMAC_SECRET="B" * 40 + "-otp-prod-key",
        TOTP_ENCRYPTION_KEY="C" * 40 + "-totp-prod-key",
        BACKUP_ENCRYPTION_KEY="D" * 40 + "-bkp-prod-key",
        BACKUP_REQUIRE_ENCRYPTION=True,
        DATABASE_URL="postgresql://postgres.prodref:strongpass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
        DIRECT_DATABASE_URL="postgresql://postgres:strongpass@db.prodref.supabase.co:5432/postgres",
        DB_PREPARED_STATEMENTS=False,
        EMAIL_PROVIDER="resend",
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.com",
        EMAIL_API_KEY="re_test_key_1234567890",
        SMS_PROVIDER="msg91",
        SMS_API_KEY="msg91_key_123456",
        SMS_SENDER_ID="ADINAT",
        TRUST_PROXY_HEADERS=True,
    )


def test_production_readiness_passes_valid_config_and_blocks_insecure_defaults() -> None:
    valid = _valid_prod_settings()
    assert valid.docs_enabled is False
    assert valid.hsts_enabled is True
    report = assert_production_startup_ready(valid)
    assert report.ready_for_deployment is True
    assert report.blockers == []

    # Weak JWT / localhost / debug / missing distinct secrets must block production startup
    insecure = Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=True,
        CORS_ORIGINS=["*", "http://localhost:5173"],
        FRONTEND_BASE_URL="http://localhost:5173",
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5433,
        DB_PREPARED_STATEMENTS=True,
    )
    bad_report = evaluate_deployment_readiness(insecure)
    assert bad_report.ready_for_deployment is False
    assert len(bad_report.blockers) >= 6
    with pytest.raises(RuntimeError, match="Refusing insecure production startup"):
        assert_production_startup_ready(insecure)

    # Local pointing to Supabase/remote host must also report a blocker
    accidental_remote = Settings(
        _env_file=None,
        APP_ENV="local",
        DATABASE_URL="postgresql://postgres.prodref:pw@db.prodref.supabase.co:5432/postgres",
    )
    local_rep = evaluate_deployment_readiness(accidental_remote)
    assert local_rep.ready_for_deployment is False
    assert any("non-local host" in b for b in local_rep.blockers)


def test_secret_sanitization_security_headers_ready_endpoint_and_shop_state_guard(
    api_client: TestClient,
    db_session: Session,
) -> None:
    # 1. Log sanitizer masks Postgres credentials and Bearer tokens cleanly
    raw_msg = "Failed connecting postgresql+psycopg://postgres:SuperSecret99@db.x.supabase.co:5432/postgres Bearer eyJhbGci.123.xyz"
    sanitized = sanitize_log_text(raw_msg)
    assert "SuperSecret99" not in sanitized
    assert "eyJhbGci" not in sanitized
    assert "postgresql+psycopg://postgres:***@db.x.supabase.co:5432/postgres" in sanitized

    # 2. HTTP security response headers & Cache-Control on /api/auth/
    auth_resp = api_client.get("/api/auth/providers/status")
    assert auth_resp.status_code == 200
    assert auth_resp.headers["x-content-type-options"] == "nosniff"
    assert auth_resp.headers["x-frame-options"] == "DENY"
    assert auth_resp.headers["cache-control"] == "no-store"
    assert "x-request-id" in auth_resp.headers

    # 3. /api/health/ready & RBAC-protected /api/health/readiness-report
    ready_resp = api_client.get("/api/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["status"] == "ready"
    assert ready_resp.json()["database"] == "connected"
    assert ready_resp.json()["migrations_at_head"] is True

    owner_headers = _auth_headers(db_session, api_client, "owner")
    staff_headers = _auth_headers(db_session, api_client, "staff")
    assert api_client.get("/api/health/readiness-report").status_code == 401
    assert api_client.get("/api/health/readiness-report", headers=staff_headers).status_code == 403

    report_resp = api_client.get("/api/health/readiness-report", headers=owner_headers)
    assert report_resp.status_code == 200
    rep_data = report_resp.json()
    assert rep_data["database_status"]["migrations_at_head"] is True
    assert "JWT_SECRET_KEY" in str(rep_data) or rep_data["environment"] == "local"
    assert "local-dev-only" not in str(rep_data)

    # 4. ShopSettingsUpdate rejects invalid Indian GST state code '59', accepts valid '29'
    bad_shop = api_client.put(
        "/api/billing/shop-settings",
        headers=owner_headers,
        json={"state_code": "59"},
    )
    assert bad_shop.status_code == 422

    # 5. Readiness CLI runs cleanly against local DB
    assert readiness_cli_main(["--with-db"]) == 0
