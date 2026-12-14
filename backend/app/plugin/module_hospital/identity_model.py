"""A pre-provisioned hospital account's stable identity-provider binding."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .model import HospitalRow


class HospitalIdentity(HospitalRow):
    __tablename__ = "hospital_identity"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer", "subject", name="uq_hospital_identity_subject"),
        CheckConstraint("kind IN ('staff', 'expert')", name="ck_hospital_identity_kind"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id", ondelete="CASCADE"), unique=True)
    issuer: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(10))
    revision: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
