"""Product category model for single-store inventory classification."""

from sqlalchemy import Boolean, CheckConstraint, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ProductCategory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Logical product grouping for agro inputs and services."""

    __tablename__ = "product_categories"
    __table_args__ = (
        CheckConstraint("char_length(btrim(name)) > 0", name="name_non_empty"),
        Index(
            "uq_product_categories_lower_name",
            text("lower(btrim(name))"),
            unique=True,
        ),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    @validates("name")
    def _clean_name(self, _key: str, value: str) -> str:
        """Trim surrounding whitespace on category name."""
        return value.strip()
