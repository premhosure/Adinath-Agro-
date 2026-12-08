"""Database connectivity health tests for PostgreSQL, SQLAlchemy, and Psycopg."""

from collections.abc import Generator

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import check_db_connection, engine, get_db
from app.main import app


def test_sqlalchemy_postgresql_connectivity() -> None:
    """SQLAlchemy uses PostgreSQL + Psycopg and succeeds on SELECT 1."""
    assert engine.dialect.name == "postgresql"
    assert engine.driver == "psycopg"
    assert check_db_connection() is True


def test_database_health_endpoint_returns_ok(client: TestClient) -> None:
    """GET /api/health/db returns 200 OK when PostgreSQL is reachable."""
    response = client.get("/api/health/db")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "status": "ok",
        "database": "connected",
        "dialect": "postgresql",
    }


def test_database_health_endpoint_returns_503_on_db_error(client: TestClient) -> None:
    """GET /api/health/db returns 503 Service Unavailable when a SQLAlchemyError occurs."""

    class FailingSession:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def override_get_db() -> Generator[Session, None, None]:
        yield FailingSession()  # type: ignore[misc]

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = client.get("/api/health/db")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {"detail": "Database connection failed"}
