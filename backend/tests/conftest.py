"""Shared Pytest fixtures and safety guards for backend tests."""

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import engine
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def guard_against_non_local_test_environment() -> None:
    """Prevent automated tests from targeting staging/production or non-local DB hosts."""
    get_settings.cache_clear()
    settings = get_settings()
    if settings.is_production:
        raise RuntimeError("Automated tests must never run with APP_ENV='production'.")
    if not settings.is_local_database_target:
        raise RuntimeError(
            "Automated tests must only target a local PostgreSQL host, "
            f"got host={settings.database_host!r}."
        )


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient instance."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide an isolated PostgreSQL session wrapped in a rolled-back transaction."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
