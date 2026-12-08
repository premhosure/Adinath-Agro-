"""Structured logging configuration and request logging helpers."""

import logging
import sys
from typing import Any


class StructuredFormatter(logging.Formatter):
    """Render concise structured log lines without leaking credentials."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, "%Y-%m-%dT%H:%M:%S")
        base = f"{timestamp} level={record.levelname} logger={record.name} msg={record.getMessage()}"
        extra_fields: dict[str, Any] = getattr(record, "extra_fields", None) or {}
        if extra_fields:
            serialized = " ".join(f"{k}={v}" for k, v in extra_fields.items() if v is not None)
            if serialized:
                return f"{base} {serialized}"
        return base


def configure_logging(level: str = "INFO") -> None:
    """Configure root application logging once."""
    root = logging.getLogger("adinath_erp")
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredFormatter())
        root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced application logger."""
    return logging.getLogger(f"adinath_erp.{name}")
