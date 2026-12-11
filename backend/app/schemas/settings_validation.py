"""Schemas for centralized ERP Settings & Configuration Validation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

SettingsValidationStatus = Literal["Valid", "Missing", "Invalid", "Requires verification"]


class SettingsValidationItem(BaseModel):
    """Single configuration checklist entry under Settings."""

    key: str
    category: str
    item: str
    status: SettingsValidationStatus
    message: str
    last_updated_at: datetime | None = None


class SettingsValidationResponse(BaseModel):
    """Summary and item-level configuration checklist for Owner/Admin Settings view."""

    overall_status: SettingsValidationStatus
    can_post_transactions: bool
    valid_count: int
    missing_count: int
    invalid_count: int
    requires_verification_count: int
    last_updated_at: datetime | None = None
    items: list[SettingsValidationItem]
