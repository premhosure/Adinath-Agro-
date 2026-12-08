"""Role model for RBAC authorization."""

from sqlalchemy import Boolean, CheckConstraint, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Role(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Application role assigned to users (Owner, Admin, Manager, Accountant, Staff)."""

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("name"),
        CheckConstraint(
            "name = lower(btrim(name)) AND char_length(name) > 0",
            name="name_normalized",
        ),
    )

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    @validates("name")
    def _normalize_name(self, _key: str, value: str) -> str:
        """Normalize role name to lowercase and populate display_name if unset."""
        cleaned = value.strip()
        if not self.display_name:
            self.display_name = cleaned
        return cleaned.lower()
