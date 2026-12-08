"""Chart of Accounts model for double-entry accounting."""

import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Account(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """General ledger account inside the chart of accounts."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("code"),
        CheckConstraint(
            "code = upper(btrim(code)) AND char_length(code) > 0",
            name="code_normalized",
        ),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint(
            "account_type IN ('ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE')",
            name="valid_account_type",
        ),
        CheckConstraint(
            "normal_balance IN ('DEBIT', 'CREDIT')",
            name="valid_normal_balance",
        ),
        Index("uq_accounts_lower_name", text("lower(btrim(name))"), unique=True),
        Index(None, "account_type", "is_active"),
    )

    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(String(16), nullable=False)
    normal_balance: Mapped[str] = mapped_column(String(8), nullable=False)
    parent_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    parent_account = relationship("Account", remote_side="Account.id")

    @validates("code")
    def _normalize_code(self, _key: str, value: str) -> str:
        return value.strip().upper()

    @validates("name")
    def _clean_name(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("account_type", "normal_balance")
    def _upper_enum(self, _key: str, value: str) -> str:
        return value.strip().upper()
