"""Environment configuration compatibility tests for Local, Staging, and Production."""

from app.core.config import Settings
from app.db.session import create_db_engine


def test_local_docker_settings_target_local_host() -> None:
    """Local environment targets Docker PostgreSQL without requiring remote SSL."""
    settings = Settings(
        _env_file=None,
        APP_ENV="local",
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5433,
        POSTGRES_DB="adinath_agro_erp",
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="postgres",
    )

    assert settings.is_local is True
    assert settings.is_staging is False
    assert settings.is_production is False
    assert settings.is_local_database_target is True
    assert (
        settings.sqlalchemy_database_uri
        == "postgresql+psycopg://postgres:postgres@localhost:5433/adinath_agro_erp"
    )
    assert settings.alembic_database_uri == settings.sqlalchemy_database_uri


def test_staging_supabase_settings_enforce_ssl_and_direct_alembic_url() -> None:
    """Staging Supabase configuration normalizes URIs, enforces SSL, and separates Alembic URI."""
    settings = Settings(
        _env_file=None,
        APP_ENV="staging",
        DATABASE_URL="postgres://postgres.stagingref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
        DIRECT_DATABASE_URL="postgresql://postgres:secret@db.stagingref.supabase.co:5432/postgres",
        DB_PREPARED_STATEMENTS=False,
    )

    assert settings.is_staging is True
    assert settings.is_local is False
    assert settings.is_local_database_target is False
    assert (
        settings.sqlalchemy_database_uri
        == "postgresql+psycopg://postgres.stagingref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"
    )
    assert (
        settings.alembic_database_uri
        == "postgresql+psycopg://postgres:secret@db.stagingref.supabase.co:5432/postgres?sslmode=require"
    )

    engine = create_db_engine(settings)
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.driver == "psycopg"
    finally:
        engine.dispose()


def test_production_supabase_settings_remain_isolated_from_local() -> None:
    """Production Supabase configuration identifies as production and enforces SSL."""
    settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql://postgres.prodref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require",
        DB_PREPARED_STATEMENTS=False,
    )

    assert settings.is_production is True
    assert settings.is_local is False
    assert settings.is_local_database_target is False
    assert settings.database_host == "aws-0-ap-south-1.pooler.supabase.com"
    assert (
        settings.sqlalchemy_database_uri
        == "postgresql+psycopg://postgres.prodref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"
    )
