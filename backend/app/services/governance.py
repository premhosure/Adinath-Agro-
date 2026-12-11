"""Shared governance services: accounting-period enforcement and sequential numbering."""

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.governance import AccountingPeriod, DocumentSequence, FiscalYear
from app.repositories import generate_next_code


def resolve_fiscal_year_for_date(db: Session, entry_date: date) -> FiscalYear | None:
    """Return the configured fiscal year covering a transaction date, if any."""
    return db.scalar(
        select(FiscalYear).where(
            FiscalYear.start_date <= entry_date,
            FiscalYear.end_date >= entry_date,
        )
    )


def validate_open_posting_date(db: Session, entry_date: date) -> FiscalYear | None:
    """Enforce open fiscal-year and accounting-period rules when governance periods exist."""
    any_fy = db.scalar(select(FiscalYear.id).limit(1))
    if any_fy is None:
        return None

    fy = resolve_fiscal_year_for_date(db, entry_date)
    if fy is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"No configured fiscal year covers transaction date {entry_date.isoformat()}.",
        )
    if fy.status not in {"OPEN", "ACTIVE"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Fiscal year '{fy.name}' is {fy.status}; posting on {entry_date.isoformat()} is blocked.",
        )

    any_period_for_fy = db.scalar(
        select(AccountingPeriod.id).where(AccountingPeriod.fiscal_year_id == fy.id).limit(1)
    )
    if any_period_for_fy is not None:
        period = db.scalar(
            select(AccountingPeriod).where(
                AccountingPeriod.fiscal_year_id == fy.id,
                AccountingPeriod.start_date <= entry_date,
                AccountingPeriod.end_date >= entry_date,
            )
        )
        if period is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"No accounting period covers date {entry_date.isoformat()} in fiscal year '{fy.name}'.",
            )
        if period.status != "OPEN":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Accounting period '{period.name}' is {period.status}; posting on {entry_date.isoformat()} is blocked.",
            )

    return fy


def next_governed_document_number(
    db: Session,
    *,
    document_type: str,
    default_prefix: str,
    entry_date: date,
    table_model: type,
    column_attr,
    padding: int = 4,
    enforce_open_period: bool = True,
) -> str:
    """Allocate a transaction-safe sequential number using DocumentSequence when configured."""
    doc_type = document_type.strip().upper()
    prefix_clean = default_prefix.strip().upper()
    fy = (
        validate_open_posting_date(db, entry_date)
        if enforce_open_period
        else resolve_fiscal_year_for_date(db, entry_date)
    )

    if fy is not None:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"seq_{doc_type}_{fy.id}"},
        )
        seq = db.scalar(
            select(DocumentSequence)
            .where(
                DocumentSequence.document_type == doc_type,
                DocumentSequence.fiscal_year_id == fy.id,
                DocumentSequence.is_active.is_(True),
            )
            .with_for_update(of=DocumentSequence)
        )
        if seq is not None:
            seq_prefix = (seq.prefix or prefix_clean).strip().upper()
            eff_padding = int(seq.padding_length or padding)
            existing_codes = list(
                db.scalars(select(column_attr).where(column_attr.like(f"{seq_prefix}-%"))).all()
            )
            max_existing = 0
            tok = f"{seq_prefix}-"
            for code in existing_codes:
                if isinstance(code, str) and code.startswith(tok):
                    tail = code[len(tok) :]
                    if tail.isdigit():
                        max_existing = max(max_existing, int(tail))
            next_num = max(int(seq.next_number or 1), max_existing + 1)
            seq.next_number = next_num + 1
            return f"{seq_prefix}-{next_num:0{eff_padding}d}"

    return generate_next_code(
        db,
        prefix=prefix_clean,
        table_model=table_model,
        column_attr=column_attr,
        padding=padding,
    )
