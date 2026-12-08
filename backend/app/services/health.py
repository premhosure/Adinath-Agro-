"""Business logic service layer."""

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import check_db_connection
from app.schemas.health import DatabaseHealthResponse, HealthResponse


def get_health_status(settings: Settings) -> HealthResponse:
    """Build the service health response from active application settings."""
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        environment=settings.APP_ENV,
        version=settings.APP_VERSION,
    )


def get_database_health_status(db: Session) -> DatabaseHealthResponse:
    """Verify live PostgreSQL connectivity via SQLAlchemy."""
    check_db_connection(db)
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else "postgresql"
    return DatabaseHealthResponse(
        status="ok",
        database="connected",
        dialect=dialect,
    )
