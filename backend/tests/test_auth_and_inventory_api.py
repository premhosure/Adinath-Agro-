"""Integration tests for Auth, Dashboard, Category/Product CRUD, and UOM conversions."""

from collections.abc import Generator
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.seeds import seed_standard_roles
from app.db.session import get_db
from app.main import app
from app.models.auth import User, UserRole
from app.models.inventory import InventoryBalance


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


def _create_ephemeral_owner(
    db_session: Session,
    api_client: TestClient,
) -> tuple[str, dict[str, object]]:
    """Ensure an isolated test Owner user exists in this rolled-back session and log in."""
    suffix = uuid.uuid4().hex[:8]
    username = f"test_owner_{suffix}"
    password = "StrongPassword123!"

    roles = {role.name: role for role in seed_standard_roles(db_session)}
    user = User(
        username=username,
        email=f"{username}@adinathagro.com",
        password_hash=hash_password(password),
        full_name="Test Owner",
        phone="+919876543210",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserRole(user_id=user.id, role_id=roles["owner"].id, assigned_by_user_id=user.id)
    )
    db_session.commit()

    login_resp = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert login_resp.status_code == 200
    return password, login_resp.json()


def test_setup_status_login_refresh_logout_and_lockout(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify setup status, Argon2id/JWT login, refresh rotation, logout, and lockout."""
    status_resp = api_client.get("/api/auth/setup-status")
    assert status_resp.status_code == 200
    needs_setup = status_resp.json()["needs_setup"]

    if needs_setup:
        suffix = uuid.uuid4().hex[:8]
        setup_resp = api_client.post(
            "/api/auth/setup",
            json={
                "username": f"boot_owner_{suffix}",
                "email": f"boot_{suffix}@adinathagro.com",
                "password": "StrongPassword123!",
                "full_name": "Bootstrap Owner",
            },
        )
        assert setup_resp.status_code == 201
        tokens = setup_resp.json()
        password = "StrongPassword123!"
    else:
        password, tokens = _create_ephemeral_owner(db_session, api_client)

    username = tokens["user"]["username"]
    assert "owner" in tokens["user"]["roles"]

    blocked_setup = api_client.post(
        "/api/auth/setup",
        json={
            "username": f"blocked_{uuid.uuid4().hex[:6]}",
            "email": f"blocked_{uuid.uuid4().hex[:6]}@adinathagro.com",
            "password": "StrongPassword123!",
            "full_name": "Blocked Owner",
        },
    )
    assert blocked_setup.status_code == 403
    assert api_client.get("/api/auth/setup-status").json() == {"needs_setup": False}

    me_resp = api_client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == username

    refresh_resp = api_client.post(
        "/api/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refresh_resp.status_code == 200
    rotated = refresh_resp.json()
    assert rotated["refresh_token"] != tokens["refresh_token"]

    reused_resp = api_client.post(
        "/api/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert reused_resp.status_code == 401

    login_resp = api_client.post(
        "/api/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert login_resp.status_code == 200
    fresh = login_resp.json()

    logout_resp = api_client.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {fresh['access_token']}"},
        json={"refresh_token": fresh["refresh_token"]},
    )
    assert logout_resp.status_code == 204

    for attempt in range(5):
        bad_resp = api_client.post(
            "/api/auth/login",
            json={"username_or_email": username, "password": "WrongPassword!"},
        )
        expected_code = 423 if attempt == 4 else 401
        assert bad_resp.status_code == expected_code


def test_inventory_category_product_crud_validation_and_dashboard(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify protected access, category CRUD, product rules, search, pagination, and dashboard."""
    db_tables = set(inspect(db_session.connection()).get_table_names(schema="public"))
    assert "product_uom_conversions" in db_tables

    # Unauthenticated access rejected across protected routes
    assert api_client.get("/api/inventory/categories").status_code == 401
    assert api_client.get("/api/inventory/products").status_code == 401
    assert api_client.get("/api/dashboard/summary").status_code == 401

    _, tokens = _create_ephemeral_owner(db_session, api_client)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    suffix = uuid.uuid4().hex[:6].upper()
    baseline_dash = api_client.get("/api/dashboard/summary", headers=headers).json()

    # Category CRUD: create, get, update, duplicate check
    cat_a_resp = api_client.post(
        "/api/inventory/categories",
        headers=headers,
        json={"name": f"Fertilizers {suffix}", "description": "Soil nutrients"},
    )
    assert cat_a_resp.status_code == 201
    cat_a_id = cat_a_resp.json()["id"]

    cat_b_resp = api_client.post(
        "/api/inventory/categories",
        headers=headers,
        json={"name": f"TempUnused {suffix}", "description": "Temp category"},
    )
    assert cat_b_resp.status_code == 201
    cat_b_id = cat_b_resp.json()["id"]

    assert (
        api_client.post(
            "/api/inventory/categories",
            headers=headers,
            json={"name": f"fertilizers {suffix.lower()}"},
        ).status_code
        == 409
    )

    cat_patch = api_client.patch(
        f"/api/inventory/categories/{cat_a_id}",
        headers=headers,
        json={"description": "Updated soil nutrients"},
    )
    assert cat_patch.status_code == 200
    assert cat_patch.json()["description"] == "Updated soil nutrients"

    # Unused category can be deleted cleanly
    assert (
        api_client.delete(
            f"/api/inventory/categories/{cat_b_id}",
            headers=headers,
        ).status_code
        == 204
    )

    # Opening stock fabrication must be rejected
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={
                "sku": f"FAB-{suffix}",
                "name": "Fabricated Stock",
                "opening_stock": "10.000",
            },
        ).status_code
        == 422
    )

    # Validation rejections: negative price, max < min, expiry without batch, bad UOM factor
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={
                "sku": f"BADPRICE-{suffix}",
                "name": "Invalid Price",
                "default_sale_price": "-10.00",
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={
                "sku": f"BADBOUND-{suffix}",
                "name": "Invalid Bounds",
                "min_stock_level": "20",
                "max_stock_level": "10",
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={
                "sku": f"BADEXP-{suffix}",
                "name": "Invalid Expiry Rule",
                "track_batch": False,
                "track_expiry": True,
            },
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={
                "sku": f"BADUOM-{suffix}",
                "name": "Invalid UOM",
                "base_uom": "kg",
                "purchase_uom": "bag",
                "purchase_uom_factor": "0",
            },
        ).status_code
        == 422
    )

    # Create products without fabricating opening stock (with purchase/sales UOM conversion)
    sku1 = f"UREA-{suffix}"
    barcode1 = f"890999{suffix}"
    p1_resp = api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": sku1.lower(),
            "barcode": barcode1,
            "name": f"Neem Coated Urea {suffix}",
            "category_id": cat_a_id,
            "item_type": "goods",
            "base_uom": "kg",
            "purchase_uom": "bag",
            "purchase_uom_factor": "50",
            "sales_uom": "kg",
            "gst_rate": "5.00",
            "is_tax_inclusive": True,
            "default_purchase_price": "240.0000",
            "default_sale_price": "266.5000",
            "min_stock_level": "10.000",
            "max_stock_level": "100.000",
        },
    )
    assert p1_resp.status_code == 201
    p1 = p1_resp.json()
    assert p1["sku"] == sku1
    assert p1["quantity_on_hand"] == "0.000"
    assert p1["weighted_avg_cost"] == "0.0000"
    assert p1["total_inventory_value"] == "0.00"
    assert p1["purchase_uom"] == "bag"
    assert Decimal(p1["purchase_uom_factor"]) == Decimal("50")

    # Duplicate SKU rejected regardless of case
    assert (
        api_client.post(
            "/api/inventory/products",
            headers=headers,
            json={"sku": sku1.lower(), "name": "Duplicate SKU Item"},
        ).status_code
        == 409
    )

    # Referenced category cannot be deleted
    assert (
        api_client.delete(
            f"/api/inventory/categories/{cat_a_id}",
            headers=headers,
        ).status_code
        == 409
    )

    # Create a second category and 2 more items for search/filter/pagination coverage
    cat_seeds_id = api_client.post(
        "/api/inventory/categories",
        headers=headers,
        json={"name": f"Hybrid Seeds {suffix}"},
    ).json()["id"]

    p2_resp = api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": f"SEED-{suffix}",
            "name": f"Cotton Hybrid Packet {suffix}",
            "category_id": cat_seeds_id,
            "item_type": "goods",
            "base_uom": "packet",
            "track_batch": True,
            "track_expiry": True,
            "default_purchase_price": "720.0000",
            "default_sale_price": "864.0000",
            "min_stock_level": "15.000",
        },
    )
    assert p2_resp.status_code == 201

    p3_resp = api_client.post(
        "/api/inventory/products",
        headers=headers,
        json={
            "sku": f"CONSULT-{suffix}",
            "name": f"Soil Advisory {suffix}",
            "category_id": cat_seeds_id,
            "item_type": "service",
            "base_uom": "visit",
            "default_sale_price": "500.0000",
        },
    )
    assert p3_resp.status_code == 201

    # Search uses product name AND category name, NEVER barcode
    by_name = api_client.get(
        "/api/inventory/products",
        headers=headers,
        params={"search": f"Neem Coated Urea {suffix}"},
    ).json()
    assert by_name["total"] == 1
    assert by_name["items"][0]["id"] == p1["id"]

    by_category = api_client.get(
        "/api/inventory/products",
        headers=headers,
        params={"search": f"Hybrid Seeds {suffix}"},
    ).json()
    assert by_category["total"] == 2

    by_barcode = api_client.get(
        "/api/inventory/products",
        headers=headers,
        params={"search": barcode1},
    ).json()
    assert by_barcode["total"] == 0

    # Category filter + Pagination
    page1 = api_client.get(
        "/api/inventory/products",
        headers=headers,
        params={"category_id": cat_seeds_id, "page": 1, "page_size": 1},
    ).json()
    page2 = api_client.get(
        "/api/inventory/products",
        headers=headers,
        params={"category_id": cat_seeds_id, "page": 2, "page_size": 1},
    ).json()
    assert page1["total"] == 2
    assert len(page1["items"]) == 1
    assert len(page2["items"]) == 1
    assert page1["items"][0]["id"] != page2["items"][0]["id"]

    # Edit product details and verify persistence
    patch_resp = api_client.patch(
        f"/api/inventory/products/{p1['id']}",
        headers=headers,
        json={
            "name": f"Updated Urea {suffix}",
            "default_sale_price": "272.0000",
            "sales_uom": "sack",
            "sales_uom_factor": "25",
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["name"] == f"Updated Urea {suffix}"
    assert patched["default_sale_price"] == "272.0000"
    assert patched["sales_uom"] == "sack"
    assert Decimal(patched["sales_uom_factor"]) == Decimal("25")

    detail = api_client.get(f"/api/inventory/products/{p1['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["name"] == f"Updated Urea {suffix}"

    # Deactivate & reactivate product cleanly
    deact_resp = api_client.patch(
        f"/api/inventory/products/{p1['id']}/status",
        headers=headers,
        json={"is_active": False},
    )
    assert deact_resp.status_code == 200
    assert deact_resp.json()["is_active"] is False

    react_resp = api_client.patch(
        f"/api/inventory/products/{p1['id']}/status",
        headers=headers,
        json={"is_active": True},
    )
    assert react_resp.status_code == 200
    assert react_resp.json()["is_active"] is True

    # Products with stock balance/movements cannot be deleted; use deactivation instead
    bal = db_session.query(InventoryBalance).filter(InventoryBalance.product_id == p1["id"]).one()
    bal.quantity_on_hand = Decimal("5.000")
    bal.weighted_avg_cost = Decimal("240.0000")
    bal.total_inventory_value = Decimal("1200.00")
    db_session.commit()

    blocked_delete = api_client.delete(
        f"/api/inventory/products/{p1['id']}",
        headers=headers,
    )
    assert blocked_delete.status_code == 409

    # Dashboard summary reflects real PostgreSQL values and deltas
    dash = api_client.get("/api/dashboard/summary", headers=headers).json()
    assert dash["total_products"] == baseline_dash["total_products"] + 3
    assert dash["active_products"] == baseline_dash["active_products"] + 3
    assert dash["total_categories"] == baseline_dash["total_categories"] + 2
    assert dash["low_stock_count"] == baseline_dash["low_stock_count"] + 2
    assert Decimal(dash["total_inventory_value"]) == (
        Decimal(baseline_dash["total_inventory_value"]) + Decimal("1200.00")
    )
    assert Decimal(dash["today_sales"]) >= Decimal("0.00")
    assert Decimal(dash["today_purchases"]) == Decimal(baseline_dash["today_purchases"])
    assert Decimal(dash["outstanding_customer_balances"]) >= Decimal("0.00")
    assert dash["sales_module_available"] is True
    assert len(dash["inventory_summary"]) >= 3
