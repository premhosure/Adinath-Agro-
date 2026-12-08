"""SQLAlchemy 2.x engine and session factory setup for local and Supabase PostgreSQL."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


def create_db_engine(settings: Settings | None = None) -> Engine:
    """Create a SQLAlchemy Engine configured for local Docker or Supabase PostgreSQL."""
    active_settings = settings or get_settings()
    connect_args: dict[str, Any] = {}
    if not active_settings.DB_PREPARED_STATEMENTS:
        # Required when routing runtime traffic through PgBouncer transaction pooling.
        connect_args["prepare_threshold"] = None

    return create_engine(
        active_settings.sqlalchemy_database_uri,
        echo=active_settings.SQLALCHEMY_ECHO,
        pool_pre_ping=True,
        pool_size=active_settings.DB_POOL_SIZE,
        max_overflow=active_settings.DB_MAX_OVERFLOW,
        pool_recycle=active_settings.DB_POOL_RECYCLE,
        connect_args=connect_args,
    )


engine = create_db_engine()

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def check_db_connection(db: Session | None = None) -> bool:
    """Verify PostgreSQL connectivity by executing a lightweight SELECT 1 query."""
    if db is not None:
        db.execute(text("SELECT 1"))
        return True

    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return True


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session for FastAPI route dependencies."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
