"""Permission and role-permission models for RBAC authorization."""

import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Permission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Module/action permission entry."""

    __tablename__ = "permissions"
    __table_args__ = (
        UniqueConstraint("module", "action"),
        CheckConstraint(
            "module = lower(btrim(module)) AND char_length(module) > 0",
            name="module_normalized",
        ),
        CheckConstraint(
            "action = lower(btrim(action)) AND char_length(action) > 0",
            name="action_normalized",
        ),
    )

    module: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    @validates("module", "action")
    def _normalize_module_action(self, _key: str, value: str) -> str:
        """Normalize permission module and action identifiers."""
        return value.strip().lower()


class RolePermission(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Associates permissions with roles without duplicate grants."""

    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission_id"),)

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        nullable=False,
    )
