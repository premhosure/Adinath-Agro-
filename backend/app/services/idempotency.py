"""Idempotency protection service backed by the governance idempotency_keys table."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.governance import IdempotencyKey


def hash_request_payload(payload: dict[str, Any]) -> str:
    """Compute a stable SHA-256 hex digest for canonical request JSON."""
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def reserve_idempotency_key(
    db: Session,
    *,
    user_id: uuid.UUID,
    idempotency_key: str | None,
    operation_type: str,
    payload: dict[str, Any],
) -> tuple[IdempotencyKey | None, dict[str, Any] | None]:
    """Verify or register an idempotency key inside the current DB transaction.

    Returns ``(record, cached_response)``. When ``cached_response`` is present,
    the caller should return it immediately without re-executing side effects.
    """
    if not idempotency_key or not idempotency_key.strip():
        return None, None

    cleaned_key = idempotency_key.strip()[:128]
    req_hash = hash_request_payload(payload)
    now = datetime.now(timezone.utc)

    existing = db.scalar(
        select(IdempotencyKey)
        .where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.idempotency_key == cleaned_key,
        )
        .with_for_update()
    )
    if existing is not None:
        if existing.request_hash != req_hash or existing.operation_type != operation_type:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used with a different request payload.",
            )
        if existing.status == "COMPLETED" and existing.response_reference is not None:
            return existing, existing.response_reference
        if existing.status == "IN_PROGRESS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A request with this Idempotency-Key is already in progress.",
            )
        existing.status = "IN_PROGRESS"
        existing.expires_at = now + timedelta(hours=24)
        db.flush()
        return existing, None

    record = IdempotencyKey(
        user_id=user_id,
        idempotency_key=cleaned_key,
        operation_type=operation_type,
        request_hash=req_hash,
        status="IN_PROGRESS",
        expires_at=now + timedelta(hours=24),
    )
    db.add(record)
    db.flush()
    return record, None


def mark_idempotency_completed(
    record: IdempotencyKey | None,
    response_reference: dict[str, Any],
) -> None:
    """Persist completed response metadata on an idempotency record."""
    if record is None:
        return
    record.status = "COMPLETED"
    record.response_reference = response_reference
