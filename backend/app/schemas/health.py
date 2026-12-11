"""Health check and System Monitoring response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

SystemHealthStatus = Literal["Operational", "Warning", "Unavailable", "Not Configured"]


class HealthResponse(BaseModel):
    """Response payload returned by the health check endpoint."""

    status: Literal["ok"] = "ok"
    service: str
    environment: str
    version: str


class DatabaseHealthResponse(BaseModel):
    """Response payload returned by the database connectivity health check endpoint."""

    status: Literal["ok"] = "ok"
    database: Literal["connected"] = "connected"
    dialect: str


class ReadinessProbeResponse(BaseModel):
    """Non-secret deployment readiness status for orchestrator/load-balancer health checks."""

    status: Literal["ready", "not_ready"]
    environment: str
    database: Literal["connected", "error"]
    migrations_at_head: bool
    email_configured: bool
    sms_configured: bool
    blocker_count: int
    warning_count: int


class SystemHealthComponentResponse(BaseModel):
    """Non-sensitive runtime status row for an ERP infrastructure/service component."""

    component: str
    category: str
    status: SystemHealthStatus
    last_checked_at: datetime
    details: str


class SystemHealthResponse(BaseModel):
    """Authorized Owner/Administrator system health & monitoring snapshot."""

    overall_status: Literal["Operational", "Warning", "Unavailable"]
    application_version: str
    environment: str
    checked_at: datetime
    uptime_seconds: int
    components: list[SystemHealthComponentResponse]

