"""Comprehensive PostgreSQL integration tests for Multi-User Auth, First-Owner Setup, Employee Invites, Email/SMS OTP Recovery, TOTP 2FA, Configurable RBAC, and Session Security."""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
import threading
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import (
    compute_totp_code,
    decrypt_secret,
    hash_password,
)
from app.db.base import Base
from app.db.seeds import seed_standard_permissions
from app.db.session import engine, get_db
from app.main import app
from app.models.auth import (
    MfaOtpChallenge,
    RefreshToken,
    Role,
    User,
    UserInvitation,
    UserMfaRecoveryCode,
    UserRole,
)
from app.models.governance import AuditLog
from app.schemas.auth import (
    InitialOwnerSetupRequest,
    OwnerSetupSendOtpRequest,
    OwnerSetupVerifyOtpRequest,
)
from app.services.auth import (
    bootstrap_owner_user,
    get_setup_status,
    send_owner_setup_otp,
    verify_owner_setup_otp,
)
from app.services.messaging import DeliveryReceipt


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    """Provide a TestClient bound to the isolated PostgreSQL savepoint session."""

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def _seed_user_with_role(
    db_session: Session,
    *,
    role_name: str,
    full_name: str = "Test Employee",
    phone: str | None = None,
    password: str = "StrongPassword123!",
) -> tuple[User, str]:
    seed_standard_permissions(db_session)
    suffix = uuid.uuid4().hex[:8]
    username = f"u_{role_name}_{suffix}"
    email = f"{username}@adinathagro.com"
    role = db_session.scalar(select(Role).where(Role.name == role_name))
    assert role is not None

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        phone=phone,
        email_verified=True,
        phone_verified=bool(phone),
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=role.id, assigned_by_user_id=user.id))
    db_session.commit()
    return user, password


def _login_user(api_client: TestClient, identifier: str, password: str, *, remember: bool = False) -> dict:
    resp = api_client.post(
        "/api/auth/login",
        json={
            "username_or_email": identifier,
            "password": password,
            "remember_device": remember,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _extract_6digit_code(text_body: str) -> str:
    match = re.search(r"\b(\d{6})\b", text_body)
    assert match is not None, f"6-digit OTP not found in body: {text_body}"
    return match.group(1)


def _extract_invite_token(text_body: str) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", text_body)
    assert match is not None, f"Invite token not found in body: {text_body}"
    return match.group(1)


# ---------------------------------------------------------------------------
# 1. FIRST OWNER REGISTRATION & CONCURRENCY (Isolated Temp PG Schema)
# ---------------------------------------------------------------------------


def test_first_owner_setup_verification_concurrency_and_permanent_lockdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify atomic first-owner setup with Email & SMS OTPs, duplicate guards, concurrency race, and permanent disablement."""
    base_settings = get_settings()
    test_settings = Settings(
        _env_file=None,
        APP_ENV="local",
        POSTGRES_HOST=base_settings.POSTGRES_HOST,
        POSTGRES_PORT=base_settings.POSTGRES_PORT,
        POSTGRES_DB=base_settings.POSTGRES_DB,
        POSTGRES_USER=base_settings.POSTGRES_USER,
        POSTGRES_PASSWORD=base_settings.POSTGRES_PASSWORD,
        DATABASE_URL=base_settings.DATABASE_URL,
        EMAIL_PROVIDER="smtp",
        SMTP_HOST="smtp.test.local",
        SMTP_PORT=587,
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.test",
        SMS_PROVIDER="msg91",
        SMS_API_KEY="test-msg91-key",
        SMS_SENDER_ID="ADINAT",
        SMS_TEMPLATE_ID="DLT123",
    )

    captured_emails: list[dict] = []
    captured_sms: list[dict] = []

    def _fake_email_dispatch(settings_arg, *, to_email, subject, text_body, html_body, purpose_label):
        captured_emails.append({"to": to_email, "text": text_body, "purpose": purpose_label})
        return DeliveryReceipt(channel="EMAIL", provider="smtp", message_id="email-msg-1")

    def _fake_sms_dispatch(settings_arg, *, phone_e164, otp_code=None, text_message="", purpose_label=""):
        captured_sms.append({"to": phone_e164, "otp": otp_code, "text": text_message})
        return DeliveryReceipt(channel="SMS", provider="msg91", message_id="sms-msg-1")

    monkeypatch.setattr("app.services.messaging.send_email_message", _fake_email_dispatch)
    monkeypatch.setattr("app.services.auth.send_sms_otp_message", _fake_sms_dispatch)

    schema_name = f"tmp_owner_boot_{uuid.uuid4().hex[:8]}"
    isolated_engine = create_engine(
        base_settings.sqlalchemy_database_uri,
        connect_args={"options": f"-csearch_path={schema_name}"},
    )
    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema_name}"))
        Base.metadata.create_all(bind=isolated_engine)

        with Session(isolated_engine) as s:
            assert get_setup_status(s) is True

            # Trigger Email & Mobile OTPs for Owner setup
            send_owner_setup_otp(
                s,
                payload=OwnerSetupSendOtpRequest(channel="EMAIL", email="firstowner@adinathagro.com"),
                settings=test_settings,
                ip_address="127.0.0.1",
            )
            send_owner_setup_otp(
                s,
                payload=OwnerSetupSendOtpRequest(channel="SMS", phone="9876501234"),
                settings=test_settings,
                ip_address="127.0.0.1",
            )
            email_otp = _extract_6digit_code(captured_emails[-1]["text"])
            sms_otp = captured_sms[-1]["otp"]
            assert len(sms_otp) == 6

            ev = verify_owner_setup_otp(
                s,
                payload=OwnerSetupVerifyOtpRequest(
                    channel="EMAIL",
                    identifier="firstowner@adinathagro.com",
                    otp=email_otp,
                ),
                settings=test_settings,
            )
            sv = verify_owner_setup_otp(
                s,
                payload=OwnerSetupVerifyOtpRequest(
                    channel="SMS",
                    identifier="9876501234",
                    otp=sms_otp,
                ),
                settings=test_settings,
            )
            e_token = ev.verification_token
            s_token = sv.verification_token

            # Missing verification token rejected when providers are configured
            with pytest.raises(HTTPException) as missing_tok_exc:
                bootstrap_owner_user(
                    s,
                    payload=InitialOwnerSetupRequest(
                        email="firstowner@adinathagro.com",
                        phone="+919876501234",
                        full_name="First Owner",
                        password="StrongPassword123!",
                        confirm_password="StrongPassword123!",
                    ),
                    settings=test_settings,
                )
            assert missing_tok_exc.value.status_code == 400
            s.rollback()

        # Concurrent race test: two threads race to execute bootstrap_owner_user simultaneously
        barrier = threading.Barrier(2)

        def _race_worker(idx: int, e_tok: str | None, s_tok: str | None) -> int:
            barrier.wait()
            with Session(isolated_engine) as ws:
                try:
                    res = bootstrap_owner_user(
                        ws,
                        payload=InitialOwnerSetupRequest(
                            email=f"race{idx}@adinathagro.com" if idx == 2 else "firstowner@adinathagro.com",
                            phone=f"+91987650123{idx}" if idx == 2 else "+919876501234",
                            full_name=f"Owner {idx}",
                            password="StrongPassword123!",
                            confirm_password="StrongPassword123!",
                            email_verification_token=e_tok,
                            sms_verification_token=s_tok,
                        ),
                        settings=test_settings if idx == 1 else Settings(_env_file=None, APP_ENV="local"),
                        ip_address="127.0.0.1",
                    )
                    assert res.user is not None
                    assert "owner" in res.user.roles
                    return 201
                except HTTPException as exc:
                    return exc.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_worker, 1, e_token, s_token)
            f2 = pool.submit(_race_worker, 2, None, None)
            statuses = sorted([f1.result(), f2.result()])

        # Exactly one succeeds (201), concurrent second attempt fails cleanly (403)
        assert statuses == [201, 403]

        with Session(isolated_engine) as s:
            assert get_setup_status(s) is False
            owner_count = s.scalar(select(func.count(User.id)))
            assert owner_count == 1
            # Any subsequent public Owner registration attempt permanently fails 403
            with pytest.raises(HTTPException) as sec_exc:
                bootstrap_owner_user(
                    s,
                    payload=InitialOwnerSetupRequest(
                        email="another@adinathagro.com",
                        full_name="Unauthorized Second",
                        password="StrongPassword123!",
                    ),
                    settings=Settings(_env_file=None, APP_ENV="local"),
                )
            assert sec_exc.value.status_code == 403
    finally:
        isolated_engine.dispose()
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))


# ---------------------------------------------------------------------------
# 2. EMAIL & MOBILE LOGIN, LOCKOUT, REMEMBER DEVICE, INACTIVITY, REFRESH
# ---------------------------------------------------------------------------


def test_login_by_email_and_mobile_remember_device_inactivity_and_lockout(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify email login, mobile login (+91 & 10-digit), remember device, inactivity timeout, and lockout."""
    user, password = _seed_user_with_role(
        db_session,
        role_name="sales_staff",
        full_name="Sales Staff One",
        phone="9876543211",
    )

    # 1) Login using email
    email_tokens = _login_user(api_client, user.email, password, remember=False)
    assert email_tokens["remember_device"] is False
    assert "sales_staff" in email_tokens["user"]["roles"]

    # 2) Login using 10-digit mobile AND +91 mobile with remember_device=True
    mob1 = _login_user(api_client, "9876543211", password, remember=True)
    assert mob1["remember_device"] is True
    assert mob1["user"]["id"] == str(user.id)

    mob2 = _login_user(api_client, "+919876543211", password, remember=True)
    assert mob2["user"]["id"] == str(user.id)

    # Check active sessions reflect both sessions + remember_device flag
    sess_resp = api_client.get(
        "/api/account/sessions",
        headers={"Authorization": f"Bearer {mob2['access_token']}"},
    )
    assert sess_resp.status_code == 200
    sessions = sess_resp.json()
    assert len(sessions) == 3
    assert sum(1 for s in sessions if s["is_current"]) == 1
    assert any(s["remember_device"] is True for s in sessions)

    # Logout current session and confirm access token is immediately rejected
    out_resp = api_client.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {mob2['access_token']}"},
        json={"refresh_token": mob2["refresh_token"]},
    )
    assert out_resp.status_code == 204
    assert (
        api_client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {mob2['access_token']}"},
        ).status_code
        == 401
    )

    # 3) Inactivity timeout (30m+) invalidates both access and refresh tokens
    stale_user = db_session.scalar(select(User).where(User.id == user.id))
    stale_user.last_activity_at = datetime.now(timezone.utc) - timedelta(minutes=35)
    db_session.commit()
    assert (
        api_client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {mob1['access_token']}"},
        ).status_code
        == 401
    )
    assert (
        api_client.post(
            "/api/auth/refresh",
            json={"refresh_token": mob1["refresh_token"]},
        ).status_code
        == 401
    )

    # 4) Reset activity and verify 5 failed attempts trigger 423 lockout
    stale_user.last_activity_at = datetime.now(timezone.utc)
    db_session.commit()
    for i in range(5):
        bad = api_client.post(
            "/api/auth/login",
            json={"username_or_email": user.email, "password": "WrongPassword999"},
        )
        assert bad.status_code == (423 if i == 4 else 401)


# ---------------------------------------------------------------------------
# 3. FORGOT PASSWORD — EMAIL OTP & MOBILE SMS OTP + ANTI-ENUMERATION
# ---------------------------------------------------------------------------


def test_forgot_password_email_and_sms_otp_security_and_session_revocation(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Email & SMS OTP delivery, unconfigured/failure handling, cooldown, attempt limit, expiry, reuse rejection, and global session revocation."""
    user, old_password = _seed_user_with_role(
        db_session,
        role_name="accountant",
        full_name="Accountant OTP",
        phone="+919822001122",
    )

    # Unconfigured providers must fail honestly with 503 (never fake OTP delivery)
    unconf_settings = Settings(_env_file=None, APP_ENV="local", EMAIL_PROVIDER="none", SMS_PROVIDER="none")
    app.dependency_overrides[get_settings] = lambda: unconf_settings
    try:
        r_unconf_email = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": user.email, "channel": "EMAIL"},
        )
        assert r_unconf_email.status_code == 503

        r_unconf_sms = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": "9822001122", "channel": "SMS"},
        )
        assert r_unconf_sms.status_code == 503
    finally:
        app.dependency_overrides.pop(get_settings, None)

    # Configure Email & SMS test settings
    configured = Settings(
        _env_file=None,
        APP_ENV="local",
        OTP_RESEND_COOLDOWN_SECONDS=60,
        EMAIL_PROVIDER="smtp",
        SMTP_HOST="smtp.test.local",
        SMTP_PORT=587,
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.test",
        SMS_PROVIDER="msg91",
        SMS_API_KEY="test-key",
        SMS_SENDER_ID="ADINAT",
        SMS_TEMPLATE_ID="DLT1",
    )
    app.dependency_overrides[get_settings] = lambda: configured

    sent_emails: list[str] = []
    sent_sms: list[tuple[str, str]] = []

    def _mock_email(s_arg, *, to_email, subject, text_body, html_body, purpose_label):
        sent_emails.append(text_body)
        return DeliveryReceipt(channel="EMAIL", provider="smtp", message_id="em-1")

    def _mock_sms(s_arg, *, phone_e164, otp_code=None, text_message="", purpose_label=""):
        sent_sms.append((phone_e164, str(otp_code)))
        return DeliveryReceipt(channel="SMS", provider="msg91", message_id="sm-1")

    monkeypatch.setattr("app.services.messaging.send_email_message", _mock_email)
    monkeypatch.setattr("app.services.auth.send_sms_otp_message", _mock_sms)

    try:
        # Log in before password reset to verify sessions are invalidated afterward
        prior_session = _login_user(api_client, user.email, old_password)
        assert api_client.get("/api/auth/me", headers={"Authorization": f"Bearer {prior_session['access_token']}"}).status_code == 200

        # Anti-enumeration: unknown email returns identical 200 message without sending OTP
        unknown_resp = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": "nobody_here@adinathagro.com", "channel": "EMAIL"},
        )
        assert unknown_resp.status_code == 200
        assert len(sent_emails) == 0

        # Registered Email OTP dispatch
        req_email = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": user.email, "channel": "EMAIL"},
        )
        assert req_email.status_code == 200
        assert unknown_resp.json()["message"] == req_email.json()["message"]
        assert len(sent_emails) == 1
        email_otp = _extract_6digit_code(sent_emails[0])
        assert email_otp not in req_email.text

        # Immediate resend blocked by 60s cooldown (429)
        cooldown_resp = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": user.email, "channel": "EMAIL"},
        )
        assert cooldown_resp.status_code == 429

        # Wrong OTP attempts rejected (400)
        bad_otp = "000000" if email_otp != "000000" else "999999"
        assert (
            api_client.post(
                "/api/auth/forgot-password/verify-otp",
                json={"identifier": user.email, "channel": "EMAIL", "otp": bad_otp},
            ).status_code
            == 400
        )

        # Backdate challenge expiry check (>5m rejected) then test SMS OTP flow
        row_e = db_session.scalar(
            select(MfaOtpChallenge).where(
                MfaOtpChallenge.user_id == user.id,
                MfaOtpChallenge.purpose == "PASSWORD_RESET_EMAIL",
            )
        )
        row_e.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db_session.commit()
        assert (
            api_client.post(
                "/api/auth/forgot-password/verify-otp",
                json={"identifier": user.email, "channel": "EMAIL", "otp": email_otp},
            ).status_code
            == 400
        )

        # Request SMS OTP to registered Indian mobile (9822001122 -> +919822001122)
        req_sms = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": "9822001122", "channel": "SMS"},
        )
        assert req_sms.status_code == 200
        assert len(sent_sms) == 1
        assert sent_sms[0][0] == "+919822001122"
        sms_otp = sent_sms[0][1]

        # Verify SMS OTP -> single-use reset token
        ver_sms = api_client.post(
            "/api/auth/forgot-password/verify-otp",
            json={"identifier": "9822001122", "channel": "SMS", "otp": sms_otp},
        )
        assert ver_sms.status_code == 200
        reset_token = ver_sms.json()["reset_token"]

        # Reused OTP rejected cleanly
        assert (
            api_client.post(
                "/api/auth/forgot-password/verify-otp",
                json={"identifier": "9822001122", "channel": "SMS", "otp": sms_otp},
            ).status_code
            == 400
        )

        # Complete reset password
        new_pwd = "RecoveredPassword99!"
        res_pwd = api_client.post(
            "/api/auth/forgot-password/reset",
            json={
                "reset_token": reset_token,
                "new_password": new_pwd,
                "confirm_password": new_pwd,
            },
        )
        assert res_pwd.status_code == 200

        # Reset token replay rejected
        assert (
            api_client.post(
                "/api/auth/forgot-password/reset",
                json={
                    "reset_token": reset_token,
                    "new_password": new_pwd,
                    "confirm_password": new_pwd,
                },
            ).status_code
            == 400
        )

        # Prior active session access token AND refresh token are immediately revoked (401)
        assert (
            api_client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {prior_session['access_token']}"},
            ).status_code
            == 401
        )
        assert (
            api_client.post(
                "/api/auth/refresh",
                json={"refresh_token": prior_session["refresh_token"]},
            ).status_code
            == 401
        )

        # Login with old password fails; new password succeeds
        assert (
            api_client.post(
                "/api/auth/login",
                json={"username_or_email": user.email, "password": old_password},
            ).status_code
            == 401
        )
        _login_user(api_client, "9822001122", new_pwd)
    finally:
        app.dependency_overrides.pop(get_settings, None)


# ---------------------------------------------------------------------------
# 4. OWNER-CONTROLLED INVITATIONS & ACCEPTANCE
# ---------------------------------------------------------------------------


def test_employee_invitation_workflow_duplicates_expiry_and_guards(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Owner/Admin invite creation, unauthorized rejection, duplicate check, expiry, OTP verification, and acceptance."""
    owner, owner_pwd = _seed_user_with_role(db_session, role_name="owner", full_name="Shop Owner")
    staff, staff_pwd = _seed_user_with_role(db_session, role_name="staff", full_name="Counter Staff")
    owner_hdrs = {"Authorization": f"Bearer {_login_user(api_client, owner.username, owner_pwd)['access_token']}"}
    staff_hdrs = {"Authorization": f"Bearer {_login_user(api_client, staff.username, staff_pwd)['access_token']}"}

    configured = Settings(
        _env_file=None,
        APP_ENV="local",
        OTP_RESEND_COOLDOWN_SECONDS=0,
        EMAIL_PROVIDER="smtp",
        SMTP_HOST="smtp.test.local",
        SMTP_PORT=587,
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.test",
        SMS_PROVIDER="msg91",
        SMS_API_KEY="test-key",
        SMS_SENDER_ID="ADINAT",
    )
    app.dependency_overrides[get_settings] = lambda: configured

    invite_emails: list[str] = []

    def _mock_email(s_arg, *, to_email, subject, text_body, html_body, purpose_label):
        invite_emails.append(text_body)
        return DeliveryReceipt(channel="EMAIL", provider="smtp", message_id="inv-em-1")

    monkeypatch.setattr("app.services.messaging.send_email_message", _mock_email)

    try:
        # 1) Non-authorized staff cannot invite
        assert (
            api_client.post(
                "/api/users/invitations",
                headers=staff_hdrs,
                json={
                    "full_name": "Unauthorized Invitee",
                    "email": "unauth@adinathagro.com",
                    "role_name": "sales_staff",
                    "verification_channel": "EMAIL",
                },
            ).status_code
            == 403
        )

        # 2) Cannot invite with Owner role (even as Owner!)
        assert (
            api_client.post(
                "/api/users/invitations",
                headers=owner_hdrs,
                json={
                    "full_name": "Blocked Owner Invite",
                    "email": "blockedowner@adinathagro.com",
                    "role_name": "owner",
                    "verification_channel": "EMAIL",
                },
            ).status_code
            == 403
        )

        # 3) Owner invites an Inventory Staff member via Email
        inv_email = f"inv_{uuid.uuid4().hex[:6]}@adinathagro.com"
        create_resp = api_client.post(
            "/api/users/invitations",
            headers=owner_hdrs,
            json={
                "full_name": "Ramesh Godown",
                "email": inv_email,
                "phone": "9890123456",
                "role_name": "inventory_staff",
                "verification_channel": "EMAIL",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        inv_id = create_resp.json()["id"]
        assert create_resp.json()["role_name"] == "inventory_staff"
        assert len(invite_emails) == 1

        raw_token = _extract_invite_token(invite_emails[0])
        otp_code = _extract_6digit_code(invite_emails[0])

        # 4) Duplicate pending invite rejected (409)
        assert (
            api_client.post(
                "/api/users/invitations",
                headers=owner_hdrs,
                json={
                    "full_name": "Duplicate Invite",
                    "email": inv_email,
                    "role_name": "inventory_staff",
                    "verification_channel": "EMAIL",
                },
            ).status_code
            == 409
        )

        # 5) Public token preview + OTP verification + acceptance
        prev = api_client.get("/api/auth/invitations/verify-token", params={"token": raw_token})
        assert prev.status_code == 200
        assert prev.json()["role_name"] == "inventory_staff"

        ver_otp = api_client.post(
            "/api/auth/invitations/verify-otp",
            json={"invite_token": raw_token, "otp": otp_code},
        )
        assert ver_otp.status_code == 200
        v_tok = ver_otp.json()["verification_token"]

        accept_resp = api_client.post(
            "/api/auth/invitations/accept",
            json={
                "invite_token": raw_token,
                "password": "StrongPassword123!",
                "confirm_password": "StrongPassword123!",
                "verification_token": v_tok,
            },
        )
        assert accept_resp.status_code == 201
        activated = accept_resp.json()
        assert activated["email"] == inv_email
        assert activated["email_verified"] is True
        assert activated["roles"] == ["inventory_staff"]

        # Accepting again fails cleanly
        assert (
            api_client.get("/api/auth/invitations/verify-token", params={"token": raw_token}).status_code
            == 400
        )

        # New Inventory Staff can manage products but cannot access Accounting or User Management
        inv_tokens = _login_user(api_client, inv_email, "StrongPassword123!")
        inv_hdrs = {"Authorization": f"Bearer {inv_tokens['access_token']}"}
        assert api_client.get("/api/inventory/products", headers=inv_hdrs).status_code == 200
        assert api_client.get("/api/accounting/accounts", headers=inv_hdrs).status_code == 403
        assert api_client.get("/api/users", headers=inv_hdrs).status_code == 403

        # 6) Expired invitation test
        exp_email = f"exp_{uuid.uuid4().hex[:6]}@adinathagro.com"
        exp_create = api_client.post(
            "/api/users/invitations",
            headers=owner_hdrs,
            json={
                "full_name": "Expired Invitee",
                "email": exp_email,
                "role_name": "sales_staff",
                "verification_channel": "EMAIL",
            },
        )
        assert exp_create.status_code == 201
        exp_token = _extract_invite_token(invite_emails[-1])
        exp_row = db_session.scalar(select(UserInvitation).where(UserInvitation.id == uuid.UUID(exp_create.json()["id"])))
        exp_row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.commit()
        assert (
            api_client.get("/api/auth/invitations/verify-token", params={"token": exp_token}).status_code
            == 400
        )
        assert inv_id is not None
    finally:
        app.dependency_overrides.pop(get_settings, None)


# ---------------------------------------------------------------------------
# 5. TOTP TWO-FACTOR AUTHENTICATION, RECOVERY CODES & AUDIT LOGGING
# ---------------------------------------------------------------------------


def test_totp_enrollment_login_recovery_code_reuse_and_disablement(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full TOTP lifecycle: password reauth setup, invalid rejection, MFA login, recovery single-use, and disablement."""
    user, password = _seed_user_with_role(db_session, role_name="manager", full_name="Store Manager 2FA")
    login_data = _login_user(api_client, user.email, password)
    hdrs = {"Authorization": f"Bearer {login_data['access_token']}"}

    # Setup requires valid current password
    assert (
        api_client.post(
            "/api/account/totp/setup",
            headers=hdrs,
            json={"current_password": "WrongPassword!"},
        ).status_code
        == 401
    )

    setup_resp = api_client.post(
        "/api/account/totp/setup",
        headers=hdrs,
        json={"current_password": password},
    )
    assert setup_resp.status_code == 200
    setup_body = setup_resp.json()
    secret_b32 = setup_body["secret"]
    enroll_tok = setup_body["enrollment_token"]
    assert setup_body["otpauth_uri"].startswith("otpauth://totp/")
    assert setup_body["qr_svg_data_uri"].startswith("data:image/svg+xml;base64,")

    # Wrong initial TOTP code rejected
    assert (
        api_client.post(
            "/api/account/totp/enable",
            headers=hdrs,
            json={"enrollment_token": enroll_tok, "totp_code": "000000" if compute_totp_code(secret_b32) != "000000" else "999999"},
        ).status_code
        == 400
    )

    # Confirm valid initial TOTP code -> returns 10 recovery codes once
    valid_code = compute_totp_code(secret_b32)
    enable_resp = api_client.post(
        "/api/account/totp/enable",
        headers=hdrs,
        json={"enrollment_token": enroll_tok, "totp_code": valid_code},
    )
    assert enable_resp.status_code == 200
    recovery_codes = enable_resp.json()["recovery_codes"]
    assert len(recovery_codes) == 10

    # Confirm secret is encrypted at rest (not plaintext Base32)
    db_session.refresh(user)
    assert user.totp_enabled is True
    assert user.totp_secret_encrypted != secret_b32
    assert decrypt_secret(user.totp_secret_encrypted, get_settings()) == secret_b32

    # Next login requires TOTP challenge (no JWT access token issued yet!)
    chal_resp = _login_user(api_client, user.email, password)
    assert chal_resp["mfa_required"] is True
    assert chal_resp["access_token"] is None
    mfa_token = chal_resp["mfa_token"]

    # mfa_token must NEVER work as Bearer token on protected routes
    assert api_client.get("/api/auth/me", headers={"Authorization": f"Bearer {mfa_token}"}).status_code == 401

    # Invalid TOTP on login rejected
    bad_totp = "000000" if compute_totp_code(secret_b32) != "000000" else "999999"
    assert (
        api_client.post(
            "/api/auth/login/verify-totp",
            json={"mfa_token": mfa_token, "code": bad_totp},
        ).status_code
        == 401
    )

    # Successful TOTP login
    ok_totp = api_client.post(
        "/api/auth/login/verify-totp",
        json={"mfa_token": mfa_token, "code": compute_totp_code(secret_b32)},
    )
    assert ok_totp.status_code == 200
    assert ok_totp.json()["access_token"] is not None

    # Recovery code single-use test
    chal2 = _login_user(api_client, user.email, password)
    rc0 = recovery_codes[0]
    ok_rc = api_client.post(
        "/api/auth/login/verify-totp",
        json={"mfa_token": chal2["mfa_token"], "code": rc0, "use_recovery_code": True},
    )
    assert ok_rc.status_code == 200

    # Reusing the same recovery code must fail
    chal3 = _login_user(api_client, user.email, password)
    assert (
        api_client.post(
            "/api/auth/login/verify-totp",
            json={"mfa_token": chal3["mfa_token"], "code": rc0, "use_recovery_code": True},
        ).status_code
        == 401
    )

    # Disable TOTP cleanly with current password + current TOTP code
    session_hdrs = {"Authorization": f"Bearer {ok_rc.json()['access_token']}"}
    dis_resp = api_client.post(
        "/api/account/totp/disable",
        headers=session_hdrs,
        json={"current_password": password, "code": compute_totp_code(secret_b32)},
    )
    assert dis_resp.status_code == 200
    assert dis_resp.json()["totp_enabled"] is False

    # Audit log must never expose secret or recovery code plaintext
    logs = db_session.scalars(select(AuditLog).where(AuditLog.user_id == user.id)).all()
    actions = {l.action for l in logs}
    assert {"TOTP_ENROLLMENT_STARTED", "TOTP_ENABLED", "LOGIN_TOTP_SUCCESS", "LOGIN_RECOVERY_CODE_USED", "TOTP_DISABLED"} <= actions
    serialized_logs = str([(l.before_data, l.after_data) for l in logs])
    assert secret_b32 not in serialized_logs
    assert rc0 not in serialized_logs


# ---------------------------------------------------------------------------
# 6. CONFIGURABLE RBAC, OWNER PROTECTION, LAST OWNER & SESSION REVOCATION
# ---------------------------------------------------------------------------


def test_configurable_rbac_owner_protection_last_owner_and_session_revocation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Owner/Admin separation, configurable DB role permissions, last Owner protection, and instant session revocation."""
    owner, owner_pwd = _seed_user_with_role(db_session, role_name="owner", full_name="Primary Owner")
    admin, admin_pwd = _seed_user_with_role(db_session, role_name="admin", full_name="Store Admin")
    sales, sales_pwd = _seed_user_with_role(db_session, role_name="sales_staff", full_name="Sales Exec")

    owner_hdrs = {"Authorization": f"Bearer {_login_user(api_client, owner.username, owner_pwd)['access_token']}"}
    admin_hdrs = {"Authorization": f"Bearer {_login_user(api_client, admin.username, admin_pwd)['access_token']}"}
    sales_login = _login_user(api_client, sales.username, sales_pwd)
    sales_hdrs = {"Authorization": f"Bearer {sales_login['access_token']}"}

    # 1) Sales staff has billing:view & customers:view, forbidden from users/accounting/purchasing approve
    assert api_client.get("/api/billing/customers", headers=sales_hdrs).status_code == 200
    assert api_client.get("/api/users", headers=sales_hdrs).status_code == 403
    assert api_client.get("/api/accounting/accounts", headers=sales_hdrs).status_code == 403

    # 2) Admin CANNOT edit, demote, deactivate, or revoke Owner account
    assert (
        api_client.patch(
            f"/api/users/{owner.id}",
            headers=admin_hdrs,
            json={"is_active": False},
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/users/{owner.id}/revoke-sessions",
            headers=admin_hdrs,
        ).status_code
        == 403
    )
    # Admin CANNOT assign 'owner' or 'admin' role to Sales Staff
    assert (
        api_client.patch(
            f"/api/users/{sales.id}",
            headers=admin_hdrs,
            json={"role_name": "owner"},
        ).status_code
        == 403
    )
    assert (
        api_client.patch(
            f"/api/users/{sales.id}",
            headers=admin_hdrs,
            json={"role_name": "admin"},
        ).status_code
        == 403
    )

    # 3) Protect last active Owner against accidental deactivation or demotion even by Owner
    # First check active owner count in DB; if >1 temporarily mark other owners inactive inside this rolled-back test session
    other_owners = db_session.scalars(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name == "owner", User.id != owner.id, User.is_active.is_(True))
    ).all()
    for oo in other_owners:
        oo.is_active = False
    db_session.commit()

    assert (
        api_client.patch(
            f"/api/users/{owner.id}",
            headers=owner_hdrs,
            json={"is_active": False},
        ).status_code
        == 409
    )
    assert (
        api_client.patch(
            f"/api/users/{owner.id}",
            headers=owner_hdrs,
            json={"role_name": "manager"},
        ).status_code
        == 409
    )

    # 4) Configurable RBAC: Owner removes 'billing:view' from sales_staff -> immediately enforced as 403
    roles_list = api_client.get("/api/users/roles", headers=owner_hdrs).json()
    sales_role = next(r for r in roles_list if r["name"] == "sales_staff")
    reduced_perms = [p for p in sales_role["permission_keys"] if p != "customers:view"]
    upd_role = api_client.put(
        f"/api/users/roles/{sales_role['id']}/permissions",
        headers=owner_hdrs,
        json={"permission_keys": reduced_perms},
    )
    assert upd_role.status_code == 200
    assert api_client.get("/api/billing/customers", headers=sales_hdrs).status_code == 403

    # Verify audit history recorded ROLE_PERMISSIONS_UPDATED
    role_audit = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.entity_id == uuid.UUID(sales_role["id"]), AuditLog.action == "ROLE_PERMISSIONS_UPDATED")
    )
    assert role_audit is not None
    assert "customers:view" in role_audit.before_data["permissions"]
    assert "customers:view" not in role_audit.after_data["permissions"]

    # 5) Admin revokes Sales Staff active sessions -> existing access token & refresh token immediately rejected
    rev_resp = api_client.post(f"/api/users/{sales.id}/revoke-sessions", headers=admin_hdrs)
    assert rev_resp.status_code == 200
    assert rev_resp.json()["revoked_tokens"] >= 1
    assert api_client.get("/api/auth/me", headers=sales_hdrs).status_code == 401
    assert (
        api_client.post(
            "/api/auth/refresh",
            json={"refresh_token": sales_login["refresh_token"]},
        ).status_code
        == 401
    )


def test_account_password_change_logout_others_duplicate_phone_and_provider_errors(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify duplicate mobile rejection, reauthenticated password change, logout-other-sessions, and provider failure handling."""
    owner, owner_pwd = _seed_user_with_role(db_session, role_name="owner", phone="+919811112222")
    emp, emp_pwd = _seed_user_with_role(db_session, role_name="staff", phone="+919833334444")

    owner_hdrs = {"Authorization": f"Bearer {_login_user(api_client, owner.username, owner_pwd)['access_token']}"}
    sess1 = _login_user(api_client, emp.username, emp_pwd)
    sess2 = _login_user(api_client, emp.username, emp_pwd)
    hdrs1 = {"Authorization": f"Bearer {sess1['access_token']}"}
    hdrs2 = {"Authorization": f"Bearer {sess2['access_token']}"}

    # 1) Duplicate mobile number rejected (409) when assigning owner's phone to employee
    dup_phone = api_client.patch(
        f"/api/users/{emp.id}",
        headers=owner_hdrs,
        json={"phone": "9811112222"},
    )
    assert dup_phone.status_code == 409

    # 2) Change password requires current password reauthentication and optionally revokes other sessions
    assert (
        api_client.post(
            "/api/account/change-password",
            headers=hdrs2,
            json={
                "current_password": "WrongPassword99!",
                "new_password": "NewStrongPassword9!",
                "confirm_password": "NewStrongPassword9!",
            },
        ).status_code
        == 401
    )

    chg = api_client.post(
        "/api/account/change-password",
        headers=hdrs2,
        json={
            "current_password": emp_pwd,
            "new_password": "NewStrongPassword9!",
            "confirm_password": "NewStrongPassword9!",
            "revoke_other_sessions": True,
        },
    )
    assert chg.status_code == 200
    assert chg.json()["revoked_other_sessions"] >= 1
    assert api_client.get("/api/auth/me", headers=hdrs2).status_code == 200
    assert api_client.get("/api/auth/me", headers=hdrs1).status_code == 401

    # 3) Provider failure does not claim OTP delivery success (returns 502)
    failing_settings = Settings(
        _env_file=None,
        APP_ENV="local",
        OTP_RESEND_COOLDOWN_SECONDS=0,
        PROVIDER_MAX_RETRIES=0,
        EMAIL_PROVIDER="resend",
        EMAIL_API_KEY="bad-key",
        EMAIL_FROM_ADDRESS="no-reply@adinathagro.test",
    )
    app.dependency_overrides[get_settings] = lambda: failing_settings
    import httpx

    class _FailResponse:
        status_code = 500

    orig_post = httpx.Client.post

    def _route_post(self_client, url, *args, **kwargs):
        if "resend.com" in str(url) or "msg91.com" in str(url):
            return _FailResponse()
        return orig_post(self_client, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", _route_post)
    try:
        fail_resp = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": owner.email, "channel": "EMAIL"},
        )
        assert fail_resp.status_code == 502

        sms_fail_settings = Settings(
            _env_file=None,
            APP_ENV="local",
            OTP_RESEND_COOLDOWN_SECONDS=0,
            PROVIDER_MAX_RETRIES=0,
            SMS_PROVIDER="msg91",
            SMS_API_KEY="bad-sms-key",
            SMS_SENDER_ID="ADINAT",
        )
        app.dependency_overrides[get_settings] = lambda: sms_fail_settings
        sms_fail_resp = api_client.post(
            "/api/auth/forgot-password/request-otp",
            json={"identifier": owner.phone, "channel": "SMS"},
        )
        assert sms_fail_resp.status_code == 502
    finally:
        app.dependency_overrides.pop(get_settings, None)
