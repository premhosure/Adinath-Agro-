"""Read-only FastAPI routes for the Global Audit Log Viewer (immutable records)."""

from datetime import date
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.auth import User
from app.schemas.audit import (
    AuditFilterMetadataResponse,
    AuditLogDetailResponse,
    AuditLogListResponse,
)
from app.services import audit as audit_service

router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])


@router.get("/filters", response_model=AuditFilterMetadataResponse)
def get_audit_filters(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AuditFilterMetadataResponse:
    """Return available modules, action types, and user options for audit filtering."""
    return audit_service.get_audit_filter_metadata(db, current_user=current_user)


@router.get("", response_model=AuditLogListResponse)
def list_audit_logs(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user_id: uuid.UUID | None = Query(default=None),
    module: str | None = Query(default=None),
    action: str | None = Query(default=None),
    reference: str | None = Query(default=None, max_length=128),
    search: str | None = Query(default=None, max_length=160),
    sort_by: Literal["created_at", "action", "entity_type", "user_name"] = Query(default="created_at"),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AuditLogListResponse:
    """Paginated global audit log query executed cleanly in PostgreSQL."""
    return audit_service.list_audit_logs(
        db,
        current_user=current_user,
        date_from=date_from,
        date_to=date_to,
        user_id=user_id,
        module=module,
        action=action,
        reference=reference,
        search=search,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )


@router.get("/{audit_id}", response_model=AuditLogDetailResponse)
def get_audit_log_detail(
    audit_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AuditLogDetailResponse:
    """Return a single redacted audit record including before/after snapshots."""
    return audit_service.get_audit_log_detail(db, audit_id=audit_id, current_user=current_user)
