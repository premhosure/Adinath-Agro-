"""Single-store shop configuration and invoice preferences model."""

from sqlalchemy import Boolean, CheckConstraint, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ShopSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store business profile, GST identity, and invoice formatting preferences."""

    __tablename__ = "shop_settings"
    __table_args__ = (
        CheckConstraint("char_length(btrim(shop_name)) > 0", name="shop_name_non_empty"),
        CheckConstraint(
            "gstin IS NULL OR (gstin = upper(btrim(gstin)) AND gstin ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$')",
            name="valid_gstin",
        ),
        CheckConstraint(
            "state_code IS NULL OR state_code ~ '^[0-9]{2}$'",
            name="valid_state_code",
        ),
        CheckConstraint(
            "char_length(btrim(invoice_prefix)) > 0",
            name="invoice_prefix_non_empty",
        ),
        CheckConstraint("next_invoice_number >= 1", name="next_invoice_positive"),
    )

    shop_name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        default="ADINATH AGRO SERVICE",
        server_default=text("'ADINATH AGRO SERVICE'"),
    )
    business_type: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
        default="Agricultural Products Shop Management",
        server_default=text("'Agricultural Products Shop Management'"),
    )
    owner_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency_code: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    financial_year_label: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="April to March",
        server_default=text("'April to March'"),
    )
    invoice_prefix: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="INV",
        server_default=text("'INV'"),
    )
    next_invoice_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    print_size: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="A4",
        server_default=text("'A4'"),
    )
    print_format: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="Standard A4",
        server_default=text("'Standard A4'"),
    )
    enable_round_off: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    authorized_signatory_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    invoice_footer_note: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        default="Thank you for your business!",
        server_default=text("'Thank you for your business!'"),
    )
    revenue_recognition_policy: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="PENDING_CA_CONFIRMATION",
        server_default=text("'PENDING_CA_CONFIRMATION'"),
    )
    gst_time_of_supply_policy: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="PENDING_CA_CONFIRMATION",
        server_default=text("'PENDING_CA_CONFIRMATION'"),
    )

    @validates("gstin")
    def _clean_gstin(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @validates("invoice_prefix")
    def _clean_prefix(self, _key: str, value: str) -> str:
        return value.strip().upper()
