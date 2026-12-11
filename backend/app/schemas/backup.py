"""Pydantic schemas for Database Backup & Recovery status, history, verification, and cleanup."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field


class DatabaseBackupResponse(BaseModel):
    id: uuid.UUID
    environment: str
    database_identifier: str
    backup_type: str
    retention_tier: str
    status: str
    file_name: str
    backup_format: str
    is_encrypted: bool
    encryption_algorithm: str | None
    file_size_bytes: int
    checksum_sha256: str | None
    alembic_revision: str | None
    pg_version: str | None
    integrity_verified: bool
    verified_at: datetime | None
    verification_summary: dict[str, Any] | None
    retain_until: datetime | None
    triggered_by_user_id: uuid.UUID | None
    triggered_by_name: str | None = None
    started_at: datetime
    completed_at: datetime | None
    notes: str | None
    error_message: str | None
    file_exists_on_disk: bool = False
    created_at: datetime


class BackupCreateRequest(BaseModel):
    backup_type: Literal["MANUAL", "PRE_MIGRATION", "DAILY", "WEEKLY", "MONTHLY"] = "MANUAL"
    notes: str | None = Field(default=None, max_length=500)


class BackupScheduleSummary(BaseModel):
    schedule_enabled: bool
    schedule_cron: str
    retention_daily: int
    retention_weekly: int
    retention_monthly: int
    retention_pre_migration: int
    encryption_configured: bool
    encryption_required: bool
    environment: str
    database_identifier: str
    pg_client_mode: str
    supabase_plan: str
    supabase_pitr_enabled: bool
    sandbox_restore_available: bool


class BackupOverviewResponse(BaseModel):
    last_successful_backup: DatabaseBackupResponse | None
    last_attempt: DatabaseBackupResponse | None
    schedule: BackupScheduleSummary
    recovery_guidance: list[str]
    items: list[DatabaseBackupResponse]
    total: int
    page: int
    page_size: int


class BackupRetentionCleanupResponse(BaseModel):
    deleted_count: int
    deleted_ids: list[uuid.UUID]
    retained_count: int
    message: str


class BackupRestoreVerifyRequest(BaseModel):
    confirm_sandbox_restore: bool = False


class BackupRestoreVerifyResponse(BaseModel):
    backup_id: uuid.UUID
    file_name: str
    target_database: str
    restored_successfully: bool
    alembic_revision: str | None
    expected_alembic_revision: str | None
    alembic_compatible: bool
    gl_balanced: bool
    gl_total_debit: str
    gl_total_credit: str
    negative_stock_count: int
    table_counts: dict[str, int]
    verified_at: datetime
    message: str
