"""FastAPI application entry point for Adinath Agro Service ERP."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import (
    configure_logging,
    get_logger,
    get_request_id,
    reset_request_id,
    sanitize_log_text,
    set_request_id,
)
from app.core.readiness import assert_production_startup_ready
from app.db.session import SessionLocal
from app.services.backup import run_scheduled_backup_if_due, sanitize_backup_text

_request_logger = get_logger("http")
_error_logger = get_logger("error")
_backup_scheduler_logger = get_logger("backup.scheduler")


async def _scheduled_backup_worker() -> None:
    """Background loop checking scheduled daily/weekly/monthly backup eligibility."""
    while True:
        try:
            settings = get_settings()
            if settings.BACKUP_SCHEDULE_ENABLED:
                now = datetime.now(timezone.utc)
                due_after = now.replace(
                    hour=settings.BACKUP_SCHEDULE_CRON_HOUR,
                    minute=settings.BACKUP_SCHEDULE_CRON_MINUTE,
                    second=0,
                    microsecond=0,
                )
                if now >= due_after:
                    with SessionLocal() as db:
                        run_scheduled_backup_if_due(db, settings_override=settings, now_override=now)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _backup_scheduler_logger.error(
                "scheduled_backup_tick_error",
                extra={
                    "extra_fields": {
                        "error_type": type(exc).__name__,
                        "error": sanitize_backup_text(str(exc)),
                    }
                },
            )
        await asyncio.sleep(900)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Validate production readiness and start optional scheduled backup worker."""
    settings = get_settings()
    assert_production_startup_ready(settings)
    task: asyncio.Task[None] | None = None
    if settings.BACKUP_SCHEDULE_ENABLED:
        task = asyncio.create_task(_scheduled_backup_worker())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


def create_application() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    configure_logging("DEBUG" if settings.DEBUG else "INFO", fmt=settings.LOG_FORMAT)

    application = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        debug=settings.DEBUG,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )

    cors_origins = settings.effective_cors_origins
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Accept", "Idempotency-Key", "X-Request-ID"],
            expose_headers=["Content-Disposition", "X-Request-ID"],
        )

    application.include_router(api_router, prefix=settings.API_PREFIX)

    @application.exception_handler(SQLAlchemyError)
    async def handle_database_exception(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or get_request_id() or "-"
        _error_logger.error(
            "database_connection_error",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "request_id": req_id,
                    "error_type": type(exc).__name__,
                    "detail": sanitize_log_text(str(exc)),
                }
            },
        )
        return JSONResponse(
            status_code=503,
            content={"detail": "Database service temporarily unavailable.", "request_id": req_id},
        )

    @application.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or get_request_id() or "-"
        _error_logger.error(
            "unhandled_exception",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "request_id": req_id,
                    "error_type": type(exc).__name__,
                    "detail": sanitize_log_text(str(exc)),
                }
            },
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error.", "request_id": req_id},
        )

    @application.middleware("http")
    async def log_http_requests(request: Request, call_next):
        started = time.perf_counter()
        raw_req_id = (request.headers.get("X-Request-ID") or "").strip()[:64]
        req_id = raw_req_id or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        ctx_token = set_request_id(req_id)
        try:
            try:
                response = await call_next(request)
            except SQLAlchemyError as db_exc:
                _error_logger.error(
                    "database_middleware_error",
                    extra={
                        "extra_fields": {
                            "method": request.method,
                            "path": request.url.path,
                            "request_id": req_id,
                            "error_type": type(db_exc).__name__,
                            "detail": sanitize_log_text(str(db_exc)),
                        }
                    },
                )
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "Database service temporarily unavailable.", "request_id": req_id},
                )
            except Exception as exc:
                _error_logger.error(
                    "unhandled_middleware_exception",
                    extra={
                        "extra_fields": {
                            "method": request.method,
                            "path": request.url.path,
                            "request_id": req_id,
                            "error_type": type(exc).__name__,
                            "detail": sanitize_log_text(str(exc)),
                        }
                    },
                )
                response = JSONResponse(
                    status_code=500,
                    content={"detail": "Internal server error.", "request_id": req_id},
                )

            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            response.headers.setdefault("X-Request-ID", req_id)
            if settings.ENABLE_SECURITY_HEADERS:
                response.headers.setdefault("X-Content-Type-Options", "nosniff")
                response.headers.setdefault("X-Frame-Options", "DENY")
                response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                if settings.hsts_enabled:
                    response.headers.setdefault(
                        "Strict-Transport-Security",
                        f"max-age={settings.HSTS_MAX_AGE_SECONDS}; includeSubDomains",
                    )
                auth_prefix = f"{settings.API_PREFIX}/auth/"
                acc_prefix = f"{settings.API_PREFIX}/account/"
                if request.url.path.startswith((auth_prefix, acc_prefix)):
                    response.headers.setdefault("Cache-Control", "no-store")
                    response.headers.setdefault("Pragma", "no-cache")

            log_extra = {
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": elapsed_ms,
                    "request_id": req_id,
                }
            }
            if response.status_code >= 500:
                _request_logger.error("http_request_server_error", extra=log_extra)
            elif response.status_code >= 400:
                _request_logger.warning("http_request_client_error", extra=log_extra)
            else:
                _request_logger.info("http_request", extra=log_extra)
            return response
        finally:
            reset_request_id(ctx_token)

    return application


app = create_application()
