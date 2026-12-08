"""Fiscal-year-scoped document numbering sequence model."""

import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, SmallInteger, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class DocumentSequence(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-fiscal-year sequence definition for each ERP document type."""

    __tablename__ = "document_sequences"
    __table_args__ = (
        UniqueConstraint("document_type", "fiscal_year_id"),
        CheckConstraint("next_number >= 1", name="next_number_positive"),
        CheckConstraint("padding_length BETWEEN 1 AND 12", name="padding_length_range"),
        CheckConstraint(
            "document_type = upper(btrim(document_type)) AND char_length(document_type) > 0",
            name="document_type_normalized",
        ),
    )

    document_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fiscal_years.id", ondelete="RESTRICT"),
        nullable=False,
    )
    prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    next_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    padding_length: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=4,
        server_default=text("4"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    @validates("document_type")
    def _normalize_doc_type(self, _key: str, value: str) -> str:
        """Normalize document_type to uppercase."""
        return value.strip().upper()

    @validates("prefix")
    def _normalize_prefix(self, _key: str, value: str) -> str:
        """Trim prefix whitespace."""
        return value.strip()
