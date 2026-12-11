"""FastAPI application entry point for Adinath Agro Service ERP."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import SessionLocal
from app.services.backup import run_scheduled_backup_if_due, sanitize_backup_text

_request_logger = get_logger("http")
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
                extra={"extra_fields": {"error": sanitize_backup_text(str(exc))}},
            )
        await asyncio.sleep(900)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Start optional scheduled database backup worker when enabled via environment."""
    settings = get_settings()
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
    configure_logging("DEBUG" if settings.DEBUG else "INFO")

    application = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        debug=settings.DEBUG,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    if settings.CORS_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    application.include_router(api_router, prefix=settings.API_PREFIX)

    @application.middleware("http")
    async def log_http_requests(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        _request_logger.info(
            "http_request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": elapsed_ms,
                }
            },
        )
        return response

    return application


app = create_application()
