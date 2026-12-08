"""Health check response schema."""

from typing import Literal

from pydantic import BaseModel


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
