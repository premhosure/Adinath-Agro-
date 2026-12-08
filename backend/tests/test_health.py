"""Tests for the health check endpoint."""

from fastapi.testclient import TestClient

from app.core.config import get_settings


def test_health_check_returns_ok(client: TestClient) -> None:
    """GET /api/health returns 200 OK and expected application metadata."""
    settings = get_settings()

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "status": "ok",
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "version": settings.APP_VERSION,
    }
