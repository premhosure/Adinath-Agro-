"""PostgreSQL integration tests for the Global Immutable Audit Log Viewer."""

from collections.abc import Generator
from datetime import date, datetime, timedelta, timezone
import time
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import (
    seed_standard_accounts_and_expense_categories,
    seed_standard_permissions,
    seed_standard_roles,
)
from app.db.session import get_db
from app.main import app
from app.models.auth import Permission, Role, RolePermission, User, UserRole
from app.models.governance import AuditLog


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
    username = f"aud_{role_name}_{suffix}"
    password = "StrongPassword123!"
    roles = {r.name: r for r in seed_standard_roles(db_session)}
    seed_standard_permissions(db_session)
    seed_standard_accounts_and_expense_categories(db_session)

    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name=f"Audit {role_name.title()} {suffix}",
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


def test_audit_viewer_rbac_immutability_and_redaction(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Enforce Owner/Admin-only API access, immutability (405), and strict secret/PII redaction."""
    owner, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    _, admin_headers = _create_user_with_role(db_session, api_client, "admin")
    _, mgr_headers = _create_user_with_role(db_session, api_client, "manager")
    _, acct_headers = _create_user_with_role(db_session, api_client, "accountant")
    _, staff_headers = _create_user_with_role(db_session, api_client, "staff")

    # 1. Unauthenticated rejected (401); non-Owner/non-Admin roles rejected (403)
    assert api_client.get("/api/audit-logs").status_code == 401
    assert api_client.get("/api/audit-logs/filters").status_code == 401
    for hdrs in (mgr_headers, acct_headers, staff_headers):
        assert api_client.get("/api/audit-logs", headers=hdrs).status_code == 403
        assert api_client.get("/api/audit-logs/filters", headers=hdrs).status_code == 403

    # 2. Owner and authorized Administrator allowed
    assert api_client.get("/api/audit-logs", headers=owner_headers).status_code == 200
    assert api_client.get("/api/audit-logs", headers=admin_headers).status_code == 200
    filters_resp = api_client.get("/api/audit-logs/filters", headers=admin_headers)
    assert filters_resp.status_code == 200
    assert len(filters_resp.json()["modules"]) == 10

    # 3. Secret & PII redaction check (even if legacy/crafted payload contains secrets or personal info)
    fake_entity = uuid.uuid4()
    sensitive_log = AuditLog(
        user_id=owner.id,
        action="PASSWORD_RESET_OTP_SENT",
        entity_type="users",
        entity_id=fake_entity,
        before_data={
            "email": "farmer.owner@example.com",
            "mobile_number": "+919876543210",
            "address": "Plot 42, Gandhi Market",
            "password": "OldSecretPassword!",
            "otp_code": "123456",
            "totp_secret": "JBSWY3DPEHPK3PXP",
        },
        after_data={
            "email": "farmer.owner@example.com",
            "bank_account_number": "123456789012",
            "api_key": "sk_live_secret",
            "channel": "SMS",
        },
        ip_address="127.0.0.1",
    )
    db_session.add(sensitive_log)
    db_session.commit()

    detail = api_client.get(f"/api/audit-logs/{sensitive_log.id}", headers=owner_headers)
    assert detail.status_code == 200, detail.text
    djson = detail.json()
    raw_text = detail.text
    for forbidden in (
        "OldSecretPassword!",
        "123456",
        "JBSWY3DPEHPK3PXP",
        "sk_live_secret",
        "farmer.owner@example.com",
        "+919876543210",
        "Plot 42, Gandhi Market",
        "123456789012",
    ):
        assert forbidden not in raw_text, f"Sensitive value leaked: {forbidden}"
    assert djson["module_key"] == "AUTHENTICATION"
    assert djson["before_data"]["email"].startswith("fa***@")
    assert djson["before_data"]["mobile_number"].endswith("3210")
    assert djson["before_data"]["address"] == "[MASKED ADDRESS]"

    # Also non-admin cannot read detail
    assert api_client.get(f"/api/audit-logs/{sensitive_log.id}", headers=mgr_headers).status_code == 403

    # 4. Audit logs are immutable via API (no POST/PUT/PATCH/DELETE allowed)
    assert api_client.post("/api/audit-logs", headers=owner_headers, json={}).status_code == 405
    assert api_client.put(f"/api/audit-logs/{sensitive_log.id}", headers=owner_headers, json={}).status_code == 405
    assert api_client.patch(f"/api/audit-logs/{sensitive_log.id}", headers=owner_headers, json={}).status_code == 405
    assert api_client.delete(f"/api/audit-logs/{sensitive_log.id}", headers=owner_headers).status_code == 405

    # 5. Revoking audit:view from admin blocks admin with 403 cleanly
    admin_role = db_session.scalar(select(Role).where(Role.name == "admin"))
    audit_perm = db_session.scalar(select(Permission).where(Permission.module == "audit", Permission.action == "view"))
    assert admin_role is not None and audit_perm is not None
    rp = db_session.scalar(
        select(RolePermission).where(
            RolePermission.role_id == admin_role.id,
            RolePermission.permission_id == audit_perm.id,
        )
    )
    if rp is not None:
        db_session.delete(rp)
        db_session.commit()
    assert api_client.get("/api/audit-logs", headers=admin_headers).status_code == 403


def test_audit_viewer_cross_module_integration_filters_sorting_and_scale(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify multi-module events, historical records, filters, search, sorting, and large-history DB pagination."""
    owner, owner_headers = _create_user_with_role(db_session, api_client, "owner")
    suffix = uuid.uuid4().hex[:6].upper()

    # Trigger live operations across modules so real AuditLog rows are written
    cat = api_client.post(
        "/api/inventory/categories",
        headers=owner_headers,
        json={"name": f"Audit Cat {suffix}"},
    ).json()
    prod = api_client.post(
        "/api/inventory/products",
        headers=owner_headers,
        json={
            "sku": f"AUD-{suffix}",
            "name": f"Audit Urea {suffix}",
            "category_id": cat["id"],
            "base_uom": "Bag",
            "default_purchase_price": "250.00",
            "default_sale_price": "320.00",
        },
    ).json()
    api_client.post(
        "/api/purchasing/suppliers",
        headers=owner_headers,
        json={"name": f"Audit Supplier {suffix}", "state_code": "29"},
    )
    adj = api_client.post(
        "/api/inventory/adjustments",
        headers=owner_headers,
        json={
            "product_id": prod["id"],
            "adjustment_type": "ADJUSTMENT_IN",
            "entered_uom": "Bag",
            "entered_qty": "2",
            "unit_cost": "250.00",
            "reason": f"Audit opening adj {suffix}",
        },
    ).json()

    # Check Inventory module filter & reference search
    inv_logs = api_client.get(
        "/api/audit-logs",
        headers=owner_headers,
        params={"module": "INVENTORY", "reference": f"AUD-{suffix}"},
    )
    assert inv_logs.status_code == 200, inv_logs.text
    inv_items = inv_logs.json()["items"]
    assert len(inv_items) >= 1
    assert inv_items[0]["module_key"] == "INVENTORY"
    assert inv_items[0]["reference_id"] == f"AUD-{suffix}"

    # Check Stock Adjustments & Ledgers modules
    assert (
        api_client.get(
            "/api/audit-logs",
            headers=owner_headers,
            params={"module": "STOCK_ADJUSTMENTS", "reference": adj["adjustment_number"]},
        ).json()["total"]
        >= 1
    )
    assert (
        api_client.get(
            "/api/audit-logs",
            headers=owner_headers,
            params={"module": "CUSTOMER_SUPPLIER_LEDGERS", "search": f"Audit Supplier {suffix}"},
        ).json()["total"]
        >= 1
    )

    # Check Authentication filter, action filter, user filter, and date range filter
    today_str = datetime.now(timezone.utc).date().isoformat()
    auth_logs = api_client.get(
        "/api/audit-logs",
        headers=owner_headers,
        params={
            "module": "AUTHENTICATION",
            "action": "LOGIN_SUCCESS",
            "user_id": str(owner.id),
            "date_from": today_str,
            "date_to": today_str,
            "sort_by": "created_at",
            "sort_dir": "asc",
        },
    )
    assert auth_logs.status_code == 200, auth_logs.text
    assert auth_logs.json()["total"] >= 1

    # Invalid reversed date range -> 422
    assert (
        api_client.get(
            "/api/audit-logs",
            headers=owner_headers,
            params={"date_from": "2026-12-10", "date_to": "2026-12-01"},
        ).status_code
        == 422
    )

    # Large audit history SQL pagination performance (insert 450 synthetic rows inside rolled-back tx)
    base_time = datetime.now(timezone.utc) - timedelta(days=5)
    db_session.bulk_save_objects(
        [
            AuditLog(
                user_id=owner.id,
                action="JOURNAL_POSTED",
                entity_type="journal_entries",
                entity_id=uuid.uuid4(),
                after_data={"entry_number": f"JE-BULK-{i:04d}", "total_debit": "100.00"},
                created_at=base_time + timedelta(seconds=i),
            )
            for i in range(450)
        ]
    )
    db_session.commit()

    t0 = time.perf_counter()
    paged = api_client.get(
        "/api/audit-logs",
        headers=owner_headers,
        params={"module": "ACCOUNTING_AND_JOURNALS", "page": 3, "page_size": 25},
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert paged.status_code == 200
    pdata = paged.json()
    assert pdata["total"] >= 450
    assert len(pdata["items"]) == 25
    assert pdata["page"] == 3
    assert pdata["total_pages"] >= 18
    assert elapsed_ms < 2000
