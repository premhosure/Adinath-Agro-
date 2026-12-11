"""Owner-controlled employee invitation model."""

from datetime import datetime
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.core.security import normalize_indian_phone
from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class UserInvitation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Owner/Admin-issued employee onboarding invitation."""

    __tablename__ = "user_invitations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'EXPIRED', 'REVOKED')",
            name="valid_invitation_status",
        ),
        CheckConstraint(
            "verification_channel IN ('EMAIL', 'SMS')",
            name="valid_invitation_channel",
        ),
        CheckConstraint(
            "email IS NOT NULL OR phone_normalized IS NOT NULL",
            name="invitation_contact_required",
        ),
        Index(
            "ix_user_invitations_pending_email",
            "email",
            unique=True,
            postgresql_where=text("status = 'PENDING' AND email IS NOT NULL"),
        ),
        Index(
            "ix_user_invitations_pending_phone",
            "phone_normalized",
            unique=True,
            postgresql_where=text("status = 'PENDING' AND phone_normalized IS NOT NULL"),
        ),
        Index("ix_user_invitations_token_hash", "token_hash", unique=True),
    )

    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone_normalized: Mapped[str | None] = mapped_column(String(20), nullable=True)

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_channel: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="EMAIL",
        server_default=text("'EMAIL'"),
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="PENDING",
        server_default=text("'PENDING'"),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    contact_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resent_count: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="SENT",
        server_default=text("'SENT'"),
    )

    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    accepted_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @validates("email")
    def _normalize_email(self, _key: str, value: str | None) -> str | None:
        return value.strip().lower() if value and value.strip() else None

    @validates("phone")
    def _normalize_phone(self, _key: str, value: str | None) -> str | None:
        cleaned = value.strip() if value and value.strip() else None
        self.phone_normalized = normalize_indian_phone(cleaned, strict_mobile=False) if cleaned else None
        return cleaned
