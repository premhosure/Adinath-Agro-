"""Pydantic schemas for authentication, initial owner setup, and session management."""

from datetime import datetime
import uuid

from pydantic import BaseModel, EmailStr, Field


class SetupStatusResponse(BaseModel):
    """Indicates whether initial owner bootstrap is required."""

    needs_setup: bool


class InitialOwnerSetupRequest(BaseModel):
    """Payload to create the very first Owner account when no users exist."""

    username: str = Field(min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)


class LoginRequest(BaseModel):
    """Credentials payload for local FastAPI authentication."""

    username_or_email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshTokenRequest(BaseModel):
    """Payload to rotate a refresh token and obtain a new access token."""

    refresh_token: str = Field(min_length=16, max_length=256)


class LogoutRequest(BaseModel):
    """Payload to revoke the active refresh token session."""

    refresh_token: str | None = Field(default=None, max_length=256)


class AuthenticatedUserResponse(BaseModel):
    """Public profile, RBAC roles, and resolved permissions of the authenticated user."""

    id: uuid.UUID
    username: str
    email: str
    full_name: str
    phone: str | None
    is_active: bool
    roles: list[str]
    permissions: list[str] = []
    last_login_at: datetime | None


class TokenResponse(BaseModel):
    """JWT access + rotating refresh token pair returned on login/refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthenticatedUserResponse
