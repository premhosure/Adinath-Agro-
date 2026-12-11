"""Health check, System Health monitoring, and deployment readiness API endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import require_permission, require_roles
from app.core.config import Settings, get_settings
from app.core.logging import get_logger, sanitize_log_text
from app.db.session import get_db
from app.models.auth import User
from app.schemas.health import (
    DatabaseHealthResponse,
    HealthResponse,
    ReadinessProbeResponse,
    SystemHealthResponse,
)
from app.services.health import (
    get_database_health_status,
    get_health_status,
    get_readiness_probe,
    get_system_health,
)

router = APIRouter(tags=["health"])
_logger = get_logger("health")


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Minimal liveness health check",
)
def health_check(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return minimal service liveness status without touching a database or exposing secrets."""
    return get_health_status(settings)


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Database connectivity health check",
)
def database_health_check(
    db: Annotated[Session, Depends(get_db)],
) -> DatabaseHealthResponse:
    """Verify live PostgreSQL connectivity via SQLAlchemy and Psycopg."""
    try:
        return get_database_health_status(db)
    except SQLAlchemyError as exc:
        _logger.error(
            "database_health_check_failed",
            extra={"extra_fields": {"error_type": type(exc).__name__, "detail": sanitize_log_text(str(exc))}},
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed",
        ) from exc


@router.get(
    "/health/ready",
    response_model=ReadinessProbeResponse,
    status_code=status.HTTP_200_OK,
    summary="Deployment readiness probe (DB, migrations, and safe status)",
)
def readiness_probe(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> ReadinessProbeResponse:
    """Verify PostgreSQL connectivity, Alembic head sync, and deployment readiness."""
    probe, _ = get_readiness_probe(settings, db)
    if probe.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return probe


@router.get(
    "/health/readiness-report",
    status_code=status.HTTP_200_OK,
    summary="Authorized Administrator/Owner deployment readiness checklist",
)
def readiness_report(
    _user: Annotated[User, Depends(require_permission("settings", "manage"))],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, object]:
    """Return non-secret environment, security, provider, DB, and Shop/GST readiness checks."""
    _, report = get_readiness_probe(settings, db)
    return report


@router.get(
    "/health/system",
    response_model=SystemHealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Authorized Owner/Administrator System Health & Monitoring status",
)
def system_health_check(
    _role_user: Annotated[User, Depends(require_roles("owner", "admin"))],
    _perm_user: Annotated[User, Depends(require_permission("settings", "manage"))],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> SystemHealthResponse:
    """Return non-sensitive component health for Settings -> System Health."""
    return get_system_health(settings, db)
