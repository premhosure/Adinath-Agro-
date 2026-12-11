"""Tests for System Health Monitoring API, RBAC, DB unavailability, logging redaction, and correlation IDs."""

from collections.abc import Generator
import logging
import uuid

from fastapi import APIRouter
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import reset_request_id, set_request_id
from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import create_application
from app.models.auth import User, UserRole
from app.services.health import get_system_health
from app.services.messaging import ProviderDeliveryError, send_email_message, send_sms_otp_message


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_application()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app, raise_server_exceptions=False) as tc:
            yield tc
    finally:
        app.dependency_overrides.clear()


def _create_user_headers(
    db_session: Session,
    api_client: TestClient,
    role_name: str,
) -> tuple[User, dict[str, str]]:
    suffix = uuid.uuid4().hex[:8]
    username = f"syshealth_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Health {role_name.title()}",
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


def test_system_health_rbac_components_no_secrets_and_db_unavailable(
    api_client: TestClient,
    db_session: Session,
) -> None:
    _, owner_headers = _create_user_headers(db_session, api_client, "owner")
    _, admin_headers = _create_user_headers(db_session, api_client, "admin")
    _, manager_headers = _create_user_headers(db_session, api_client, "manager")
    _, staff_headers = _create_user_headers(db_session, api_client, "staff")

    # 1. RBAC: Unauthenticated 401; non-admin/manager/staff 403; Owner & Admin 200
    assert api_client.get("/api/health/system").status_code == 401
    assert api_client.get("/api/health/system", headers=staff_headers).status_code == 403
    assert api_client.get("/api/health/system", headers=manager_headers).status_code == 403

    admin_res = api_client.get("/api/health/system", headers=admin_headers)
    assert admin_res.status_code == 200

    res = api_client.get("/api/health/system", headers=owner_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["overall_status"] in {"Operational", "Warning"}
    assert body["application_version"]
    assert body["environment"] == "local"
    assert body["checked_at"]

    by_name = {c["component"]: c for c in body["components"]}
    expected_components = {
        "FastAPI Application",
        "PostgreSQL Database",
        "Database Connection Pool",
        "Database Migrations",
        "Email Provider",
        "SMS OTP Provider",
        "Database Backup System",
    }
    assert expected_components.issubset(by_name.keys())
    assert by_name["FastAPI Application"]["status"] == "Operational"
    assert by_name["PostgreSQL Database"]["status"] == "Operational"
    assert by_name["Database Connection Pool"]["status"] in {"Operational", "Warning"}
    assert by_name["Database Migrations"]["status"] == "Operational"
    assert by_name["Email Provider"]["status"] == "Not Configured"
    assert by_name["SMS OTP Provider"]["status"] == "Not Configured"

    # Never expose DB URI, passwords, host/port connection metadata, or JWT/secret material
    raw_text = res.text
    settings = get_settings()
    assert "postgresql+psycopg://" not in raw_text
    assert "postgres:postgres" not in raw_text
    assert ":5433" not in raw_text
    assert settings.JWT_SECRET_KEY not in raw_text
    if len(settings.POSTGRES_PASSWORD) > 10:
        assert settings.POSTGRES_PASSWORD not in raw_text

    secret_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        POSTGRES_PASSWORD="UniqueSuperSecretDbPassword99",
        JWT_SECRET_KEY="UniqueJwtSecretForHealthTest1234567890",
        EMAIL_API_KEY="secret-sendgrid-key-value",
        SMS_API_KEY="secret-msg91-key-value",
    )
    sec_health = get_system_health(secret_settings, db_session).model_dump_json()
    assert "UniqueSuperSecretDbPassword99" not in sec_health
    assert "UniqueJwtSecretForHealthTest1234567890" not in sec_health
    assert "secret-sendgrid-key-value" not in sec_health
    assert "secret-msg91-key-value" not in sec_health

    # 2. Simulate Database Unavailable cleanly in get_system_health without leaking tracebacks or credentials
    class FailingDbSession:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("could not connect to postgresql+psycopg://postgres:TopSecretPw@localhost:5433/db"),
            )

        def get_bind(self) -> None:
            return None

    unavail = get_system_health(settings, FailingDbSession())  # type: ignore[arg-type]
    assert unavail.overall_status == "Unavailable"
    unavail_map = {c.component: c for c in unavail.components}
    assert unavail_map["PostgreSQL Database"].status == "Unavailable"
    assert unavail_map["Database Connection Pool"].status == "Unavailable"
    assert unavail_map["Database Migrations"].status == "Unavailable"
    assert unavail_map["Database Backup System"].status == "Unavailable"
    serialized = unavail.model_dump_json()
    assert "TopSecretPw" not in serialized
    assert "postgresql+psycopg://" not in serialized


def test_error_monitoring_correlation_ids_db_failure_and_messaging_logs(
    api_client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="adinath_erp")

    # 1. Correlation ID propagation on normal & 4xx client error
    cid = f"corr-{uuid.uuid4().hex[:8]}"
    r401 = api_client.get("/api/health/system", headers={"X-Request-ID": cid})
    assert r401.status_code == 401
    assert r401.headers["x-request-id"] == cid

    client_err_recs = [
        rec for rec in caplog.records
        if rec.name == "adinath_erp.http" and getattr(rec, "extra_fields", {}).get("request_id") == cid
    ]
    assert len(client_err_recs) == 1
    assert client_err_recs[0].levelno == logging.WARNING

    # 2. Unhandled SQLAlchemyError & generic Exception return sanitized JSON + request_id and log masked details
    test_app = create_application()
    err_router = APIRouter()

    @err_router.get("/__test/db-down")
    def _boom_db() -> dict[str, str]:
        raise OperationalError(
            "SELECT 1",
            {},
            Exception("connection failed postgresql+psycopg://postgres:SecretPass88@db.prod.supabase.co:5432/postgres"),
        )

    @err_router.get("/__test/boom-500")
    def _boom_500() -> dict[str, str]:
        raise RuntimeError("Unexpected crash with Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig")

    test_app.include_router(err_router, prefix="/api")

    caplog.clear()
    with TestClient(test_app, raise_server_exceptions=False) as err_client:
        cid_db = f"db-{uuid.uuid4().hex[:8]}"
        resp_db = err_client.get("/api/__test/db-down", headers={"X-Request-ID": cid_db})
        assert resp_db.status_code == 503
        assert resp_db.json() == {"detail": "Database service temporarily unavailable.", "request_id": cid_db}
        assert "SecretPass88" not in resp_db.text

        cid_500 = f"err-{uuid.uuid4().hex[:8]}"
        resp_500 = err_client.get("/api/__test/boom-500", headers={"X-Request-ID": cid_500})
        assert resp_500.status_code == 500
        assert resp_500.json() == {"detail": "Internal server error.", "request_id": cid_500}
        assert "eyJhbGciOiJIUzI1NiJ9" not in resp_500.text

    formatted_logs = "\n".join(caplog.messages)
    # Check logger records sanitized secrets via StructuredFormatter on error logger
    error_recs = [rec for rec in caplog.records if rec.name == "adinath_erp.error"]
    assert len(error_recs) >= 2
    from app.core.logging import StructuredFormatter

    fmt = StructuredFormatter("json")
    rendered = "\n".join(fmt.format(r) for r in error_recs)
    assert cid_db in rendered
    assert cid_500 in rendered
    assert "SecretPass88" not in rendered
    assert "eyJhbGciOiJIUzI1NiJ9" not in rendered

    # 3. Email and SMS delivery failures log cleanly through adinath_erp.messaging with masked recipient & request_id
    bad_msg_settings = Settings(
        _env_file=None,
        APP_ENV="local",
        EMAIL_PROVIDER="webhook",
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.com",
        EMAIL_API_URL="http://127.0.0.1:9/unreachable-email",
        EMAIL_API_KEY="secret-email-api-key",
        SMS_PROVIDER="webhook",
        SMS_API_URL="http://127.0.0.1:9/unreachable-sms",
        SMS_API_KEY="secret-sms-api-key",
        PROVIDER_TIMEOUT_SECONDS=1,
        PROVIDER_MAX_RETRIES=0,
    )
    caplog.clear()
    tok = set_request_id("msg-corr-123")
    try:
        with pytest.raises(ProviderDeliveryError):
            send_email_message(
                bad_msg_settings,
                to_email="owner.test@adinathagro.com",
                subject="OTP Test",
                text_body="OTP is 654321",
                html_body="<p>654321</p>",
                purpose_label="PASSWORD_RESET",
            )
        with pytest.raises(ProviderDeliveryError):
            send_sms_otp_message(
                bad_msg_settings,
                phone_e164="+919876543210",
                otp_code="654321",
                text_message="OTP is 654321",
                purpose_label="RESET_SMS",
            )
    finally:
        reset_request_id(tok)

    msg_logs = [fmt.format(r) for r in caplog.records if r.name == "adinath_erp.messaging"]
    joined_msg_logs = "\n".join(msg_logs)
    assert "email_delivery_failed" in joined_msg_logs
    assert "sms_delivery_failed" in joined_msg_logs
    assert "msg-corr-123" in joined_msg_logs
    assert "654321" not in joined_msg_logs
    assert "secret-email-api-key" not in joined_msg_logs
    assert "secret-sms-api-key" not in joined_msg_logs
    assert "9876543210" not in joined_msg_logs
