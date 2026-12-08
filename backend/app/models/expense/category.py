"""Configurable operating expense category mapped to a GL expense ledger account."""

from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ExpenseCategory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Operating expense category mapped to an EXPENSE account in the Chart of Accounts."""

    __tablename__ = "expense_categories"
    __table_args__ = (
        UniqueConstraint("code"),
        CheckConstraint(
            "code = upper(btrim(code)) AND char_length(code) > 0",
            name="code_normalized",
        ),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint("default_gst_rate >= 0 AND default_gst_rate <= 100", name="valid_default_gst"),
        Index("uq_expense_categories_lower_name", text("lower(btrim(name))"), unique=True),
        Index(None, "is_active", "name"),
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    default_gst_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    default_itc_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    account = relationship("Account", lazy="joined")

    @validates("code")
    def _norm_code(self, _key: str, value: str) -> str:
        return value.strip().upper()

    @validates("name")
    def _clean_name(self, _key: str, value: str) -> str:
        return value.strip()
