"""Application settings loaded from environment variables via Pydantic Settings.

Supports three isolated environments:
- local: Docker Desktop PostgreSQL for local development and automated tests
- staging: Separate Supabase PostgreSQL project
- production: Separate Supabase PostgreSQL project
"""

from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

BACKEND_DIR = Path(__file__).resolve().parents[2]
LOCAL_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})

EnvironmentName = Literal["local", "development", "staging", "production", "test"]
SslMode = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]


def _normalize_postgres_url(raw_url: str, sslmode: str | None = None) -> str:
    """Normalize PostgreSQL URLs to use psycopg (v3) and apply sslmode if missing."""
    parsed = make_url(raw_url.strip())
    if parsed.drivername in {"postgres", "postgresql"}:
        parsed = parsed.set(drivername="postgresql+psycopg")

    if sslmode and "sslmode" not in parsed.query:
        query = dict(parsed.query)
        query["sslmode"] = sslmode
        parsed = parsed.set(query=query)

    return parsed.render_as_string(hide_password=False)


class Settings(BaseSettings):
    """Runtime configuration for the Adinath Agro Service ERP backend."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    APP_NAME: str = "Adinath Agro Service ERP API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: EnvironmentName = "local"
    DEBUG: bool = False
    API_PREFIX: str = "/api"

    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    # Authentication & JWT configuration (override JWT_SECRET_KEY via env outside local dev)
    JWT_SECRET_KEY: str = "local-dev-only-jwt-secret-change-me-32chars"
    JWT_ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    JWT_ISSUER: str = "adinath-agro-erp"
    JWT_AUDIENCE: str = "adinath-agro-erp-users"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    REMEMBER_DEVICE_REFRESH_DAYS: int = 30
    INACTIVITY_TIMEOUT_MINUTES: int = 30
    MAX_FAILED_LOGIN_ATTEMPTS: int = 5
    ACCOUNT_LOCKOUT_MINUTES: int = 15
    FRONTEND_BASE_URL: str = "http://localhost:5173"

    # OTP, Invitation & Two-Factor Security
    OTP_EXPIRE_MINUTES: int = 5
    OTP_RESEND_COOLDOWN_SECONDS: int = 60
    OTP_MAX_ATTEMPTS: int = 5
    OTP_RATE_LIMIT_WINDOW_MINUTES: int = 15
    OTP_RATE_LIMIT_MAX_REQUESTS: int = 5
    INVITATION_EXPIRE_HOURS: int = 48
    OTP_HMAC_SECRET: str | None = None
    TOTP_ENCRYPTION_KEY: str | None = None
    PROVIDER_TIMEOUT_SECONDS: int = 10
    PROVIDER_MAX_RETRIES: int = 2

    # Email Delivery Adapter (never fallback to fake delivery in staging/production)
    EMAIL_PROVIDER: Literal["none", "smtp", "resend", "sendgrid", "webhook"] = "none"
    EMAIL_FROM_ADDRESS: str = "no-reply@adinathagro.local"
    EMAIL_FROM_NAME: str = "Adinath Agro Service ERP"
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_USE_TLS: bool = True
    SMTP_USE_SSL: bool = False
    EMAIL_API_KEY: str | None = None
    EMAIL_API_URL: str | None = None

    # SMS Delivery Adapter (Indian OTP / DLT SMS gateways)
    SMS_PROVIDER: Literal["none", "msg91", "fast2sms", "twilio", "webhook"] = "none"
    SMS_SENDER_ID: str | None = None
    SMS_API_KEY: str | None = None
    SMS_API_URL: str | None = None
    SMS_TEMPLATE_ID: str | None = None
    SMS_ENTITY_ID: str | None = None
    SMS_ACCOUNT_SID: str | None = None
    SMS_FROM_NUMBER: str | None = None

    # PostgreSQL configuration (Local Docker default; Staging/Production use Supabase)
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5433
    POSTGRES_DB: str = "adinath_agro_erp"
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_SSLMODE: SslMode | None = None

    # Full connection URIs (recommended for Supabase Staging & Production)
    DATABASE_URL: str | None = None
    DIRECT_DATABASE_URL: str | None = None

    # SQLAlchemy & Psycopg tuning for local + managed cloud Postgres
    SQLALCHEMY_ECHO: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 300
    DB_PREPARED_STATEMENTS: bool = True

    # Deployment Security & Observability Controls
    EXPOSE_API_DOCS: bool | None = None
    ENABLE_SECURITY_HEADERS: bool = True
    ENABLE_HSTS: bool | None = None
    HSTS_MAX_AGE_SECONDS: int = 31536000
    TRUST_PROXY_HEADERS: bool = False
    LOG_FORMAT: Literal["text", "json"] = "text"
    ENFORCE_PRODUCTION_READINESS: bool = True

    # Database Backup & Recovery configuration
    BACKUP_DIR: str = str(BACKEND_DIR.parent / "backups")
    BACKUP_ENCRYPTION_KEY: str | None = None
    BACKUP_REQUIRE_ENCRYPTION: bool = False
    BACKUP_DOCKER_CONTAINER: str = "adinath_agro_postgres"
    BACKUP_SCHEDULE_ENABLED: bool = False
    BACKUP_SCHEDULE_CRON_HOUR: int = 2
    BACKUP_SCHEDULE_CRON_MINUTE: int = 0
    BACKUP_RETENTION_DAILY: int = 7
    BACKUP_RETENTION_WEEKLY: int = 4
    BACKUP_RETENTION_MONTHLY: int = 6
    BACKUP_RETENTION_PRE_MIGRATION: int = 10
    SUPABASE_PLAN: str = "free"
    SUPABASE_PITR_ENABLED: bool = False

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> object:
        """Accept either a JSON array or a comma-separated string of origins."""
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                return json.loads(raw)
            return [origin.strip() for origin in raw.split(",") if origin.strip()]
        return value

    @field_validator("API_PREFIX")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API_PREFIX starts with a single leading slash without a trailing slash."""
        stripped = value.strip()
        if not stripped or stripped == "/":
            return ""
        return "/" + stripped.strip("/")

    @property
    def is_local(self) -> bool:
        """Return True when running in local/development/test mode."""
        return self.APP_ENV in {"local", "development", "test"}

    @property
    def is_staging(self) -> bool:
        """Return True when running in staging mode."""
        return self.APP_ENV == "staging"

    @property
    def is_production(self) -> bool:
        """Return True when running in production mode."""
        return self.APP_ENV == "production"

    @property
    def docs_enabled(self) -> bool:
        """Disable interactive OpenAPI/Swagger UI outside local dev unless explicitly enabled."""
        if self.EXPOSE_API_DOCS is not None:
            return bool(self.EXPOSE_API_DOCS)
        return self.is_local or self.DEBUG

    @property
    def hsts_enabled(self) -> bool:
        """Enable HSTS response header in staging/production unless explicitly disabled."""
        if self.ENABLE_HSTS is not None:
            return bool(self.ENABLE_HSTS)
        return self.is_staging or self.is_production

    @property
    def effective_cors_origins(self) -> list[str]:
        """Return normalized CORS origin list without trailing slashes."""
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS if o and o.strip()]

    def _effective_sslmode(self, host: str | None) -> str | None:
        """Return explicit sslmode or default to 'require' for non-local staging/prod hosts."""
        if self.POSTGRES_SSLMODE:
            return self.POSTGRES_SSLMODE
        if self.APP_ENV in {"staging", "production"} and host not in LOCAL_DB_HOSTS:
            return "require"
        return None

    def _resolve_url_with_ssl(self, raw_url: str) -> str:
        """Normalize a PostgreSQL URI and apply environment-appropriate sslmode."""
        host = make_url(raw_url.strip()).host
        return _normalize_postgres_url(
            raw_url,
            sslmode=self._effective_sslmode(host),
        )

    @property
    def sqlalchemy_database_uri(self) -> str:
        """Return the SQLAlchemy PostgreSQL connection URI using psycopg (v3)."""
        if self.DATABASE_URL:
            return self._resolve_url_with_ssl(self.DATABASE_URL)

        sslmode = self._effective_sslmode(self.POSTGRES_HOST)
        query = {"sslmode": sslmode} if sslmode else {}
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
            query=query,
        ).render_as_string(hide_password=False)

    @property
    def alembic_database_uri(self) -> str:
        """Return the migration URI (DIRECT_DATABASE_URL if set, else runtime URI)."""
        if self.DIRECT_DATABASE_URL:
            return self._resolve_url_with_ssl(self.DIRECT_DATABASE_URL)
        return self.sqlalchemy_database_uri

    @property
    def database_host(self) -> str | None:
        """Return the resolved host name for the configured runtime database."""
        return make_url(self.sqlalchemy_database_uri).host

    @property
    def is_local_database_target(self) -> bool:
        """Return True when both runtime and migration URIs target local hosts."""
        runtime_host = make_url(self.sqlalchemy_database_uri).host
        alembic_host = make_url(self.alembic_database_uri).host
        return runtime_host in LOCAL_DB_HOSTS and alembic_host in LOCAL_DB_HOSTS


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (supports optional ENV_FILE override)."""
    env_file = os.getenv("ENV_FILE")
    if env_file:
        return Settings(_env_file=env_file)
    return Settings()
