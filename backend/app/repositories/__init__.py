"""Shared database repository utilities including safe sequential document numbering."""

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session


def generate_next_code(
    db: Session,
    *,
    prefix: str,
    table_model: type,
    column_attr,
    padding: int = 4,
) -> str:
    """Generate a deterministic sequential code (e.g. PO-0001) under a transaction advisory lock."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"seq_{prefix}"},
    )
    existing_codes = list(
        db.scalars(
            select(column_attr).where(column_attr.like(f"{prefix}-%"))
        ).all()
    )
    max_num = 0
    prefix_token = f"{prefix}-"
    for code in existing_codes:
        if isinstance(code, str) and code.startswith(prefix_token):
            tail = code[len(prefix_token) :]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
    return f"{prefix}-{max_num + 1:0{padding}d}"
