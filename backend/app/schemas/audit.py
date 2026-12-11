"""Pydantic schemas for the Global Immutable Audit Log Viewer."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel

AuditStatus = Literal["SUCCESS", "FAILED", "WARNING"]


class AuditModuleOption(BaseModel):
    key: str
    label: str


class AuditUserOption(BaseModel):
    id: uuid.UUID
    name: str
    username: str


class AuditFilterMetadataResponse(BaseModel):
    modules: list[AuditModuleOption]
    actions: list[str]
    users: list[AuditUserOption]


class AuditLogSummaryItem(BaseModel):
    id: uuid.UUID
    created_at: datetime
    user_id: uuid.UUID | None
    user_name: str
    action: str
    action_label: str
    module_key: str
    module_label: str
    entity_type: str
    entity_id: uuid.UUID
    reference_id: str
    description: str
    status: AuditStatus
    ip_address: str | None = None
    correlation_id: str | None = None


class AuditLogListResponse(BaseModel):
    items: list[AuditLogSummaryItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AuditLogDetailResponse(AuditLogSummaryItem):
    before_data: dict[str, Any] | None = None
    after_data: dict[str, Any] | None = None
