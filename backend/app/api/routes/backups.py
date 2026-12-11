"""FastAPI routes for Database Backup & Recovery status, manual backups, verification, and cleanup."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.backup import (
    BackupCreateRequest,
    BackupOverviewResponse,
    BackupRestoreVerifyRequest,
    BackupRestoreVerifyResponse,
    BackupRetentionCleanupResponse,
    DatabaseBackupResponse,
)
from app.services.backup import (
    apply_backup_retention,
    get_backup_overview,
    run_database_backup,
    verify_backup_integrity,
    verify_backup_restore_sandbox,
)

router = APIRouter(prefix="/backups", tags=["backups"])


@router.get(
    "",
    response_model=BackupOverviewResponse,
    summary="Get backup status, schedule config, recovery guidance, and backup history",
)
def read_backup_overview(
    _current_user: Annotated[User, Depends(require_permission("backup", "view"))],
    db: Annotated[Session, Depends(get_db)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> BackupOverviewResponse:
    return get_backup_overview(db, page=page, page_size=page_size)


@router.post(
    "",
    response_model=DatabaseBackupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger an immediate PostgreSQL backup",
)
def trigger_manual_backup(
    payload: BackupCreateRequest,
    current_user: Annotated[User, Depends(require_permission("backup", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> DatabaseBackupResponse:
    return run_database_backup(
        db,
        backup_type=payload.backup_type,
        triggered_by_user=current_user,
        notes=payload.notes,
    )


@router.post(
    "/{backup_id}/verify",
    response_model=DatabaseBackupResponse,
    summary="Verify checksum, encryption HMAC, and PostgreSQL archive TOC",
)
def verify_backup_endpoint(
    backup_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_permission("backup", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> DatabaseBackupResponse:
    return verify_backup_integrity(db, backup_id=backup_id, current_user=current_user)


@router.post(
    "/{backup_id}/verify-restore",
    response_model=BackupRestoreVerifyResponse,
    summary="Restore backup into an isolated sandbox DB and verify Alembic, GL balance, and stock invariants",
)
def verify_backup_restore_endpoint(
    backup_id: uuid.UUID,
    payload: BackupRestoreVerifyRequest,
    current_user: Annotated[User, Depends(require_permission("backup", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BackupRestoreVerifyResponse:
    return verify_backup_restore_sandbox(
        db,
        backup_id=backup_id,
        confirm_sandbox_restore=payload.confirm_sandbox_restore,
        current_user=current_user,
    )


@router.post(
    "/retention/cleanup",
    response_model=BackupRetentionCleanupResponse,
    summary="Apply configured daily/weekly/monthly retention cleanup",
)
def run_retention_cleanup_endpoint(
    current_user: Annotated[User, Depends(require_permission("backup", "manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> BackupRetentionCleanupResponse:
    return apply_backup_retention(db, current_user=current_user)
