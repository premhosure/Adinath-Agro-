"""Structured logging configuration, request correlation context, and secret redaction helpers."""

import contextvars
import json
import logging
import re
import sys
from typing import Any

_CREDENTIAL_URI_RE = re.compile(r"(postgres(?:ql)?(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_SECRET_KV_RE = re.compile(
    r"((?:password|secret|api_key|authkey|token|otp)\s*[=:]\s*)([^\s,;'\"]+)",
    re.IGNORECASE,
)

_request_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


def set_request_id(request_id: str | None) -> contextvars.Token[str | None]:
    """Bind the active request correlation ID for downstream loggers."""
    return _request_id_ctx.set(request_id)


def reset_request_id(token: contextvars.Token[str | None]) -> None:
    """Restore the previous request correlation ID context."""
    _request_id_ctx.reset(token)


def get_request_id() -> str | None:
    """Return the active request correlation ID, if bound."""
    return _request_id_ctx.get()


def sanitize_log_text(raw: str | None) -> str:
    """Redact database passwords, bearer tokens, secrets, and OTP fields before logging."""
    if not raw:
        return ""
    cleaned = _CREDENTIAL_URI_RE.sub(r"\1***\3", raw)
    cleaned = _BEARER_RE.sub(r"\1***", cleaned)
    cleaned = _SECRET_KV_RE.sub(r"\1***", cleaned)
    return cleaned


class _RequestIdFilter(logging.Filter):
    """Attach the active correlation ID to every log record at emit time."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id") or getattr(record, "request_id") is None:
            setattr(record, "request_id", get_request_id())
        return True


class StructuredFormatter(logging.Formatter):
    """Render concise structured text or JSON log lines without leaking credentials."""

    def __init__(self, fmt_mode: str = "text") -> None:
        super().__init__()
        self.fmt_mode = "json" if (fmt_mode or "").lower() == "json" else "text"

    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, "%Y-%m-%dT%H:%M:%S")
        msg = sanitize_log_text(record.getMessage())
        extra_fields: dict[str, Any] = dict(getattr(record, "extra_fields", None) or {})
        active_req_id = getattr(record, "request_id", None) or get_request_id()
        if active_req_id and "request_id" not in extra_fields:
            extra_fields["request_id"] = active_req_id

        clean_extra = {
            k: sanitize_log_text(str(v)) if isinstance(v, str) else v
            for k, v in extra_fields.items()
            if v is not None
        }
        if self.fmt_mode == "json":
            payload: dict[str, Any] = {
                "timestamp": timestamp,
                "level": record.levelname,
                "logger": record.name,
                "module": record.module,
                "msg": msg,
            }
            if clean_extra:
                payload.update(clean_extra)
            if record.exc_info:
                payload["exception"] = sanitize_log_text(self.formatException(record.exc_info))
            return json.dumps(payload, ensure_ascii=True, default=str)

        base = f"{timestamp} level={record.levelname} logger={record.name} msg={msg}"
        if clean_extra:
            serialized = " ".join(f"{k}={v}" for k, v in clean_extra.items())
            if serialized:
                base = f"{base} {serialized}"
        if record.exc_info:
            base = f"{base}\n{sanitize_log_text(self.formatException(record.exc_info))}"
        return base


def configure_logging(level: str = "INFO", fmt: str = "text") -> None:
    """Configure root application logging safely for local text or production JSON output."""
    root = logging.getLogger("adinath_erp")
    formatter = StructuredFormatter(fmt_mode=fmt)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        handler.addFilter(_RequestIdFilter())
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(formatter)
            if not any(isinstance(flt, _RequestIdFilter) for flt in handler.filters):
                handler.addFilter(_RequestIdFilter())
    if not any(isinstance(flt, _RequestIdFilter) for flt in root.filters):
        root.addFilter(_RequestIdFilter())
    root.setLevel(getattr(logging, level.upper(), logging.INFO))


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced application logger with correlation ID filter attached."""
    child = logging.getLogger(f"adinath_erp.{name}")
    if not any(isinstance(flt, _RequestIdFilter) for flt in child.filters):
        child.addFilter(_RequestIdFilter())
    return child
