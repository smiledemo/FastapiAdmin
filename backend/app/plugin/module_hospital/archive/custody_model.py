from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow

ACTIVE_PAPER = "kind = 'loan' AND medium = 'paper' AND status = 'active'"


class ArchiveCustody(HospitalRow):
    __tablename__ = "hospital_archive_custody"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("version_id", "requested_by", "request_key", name="uq_archive_custody_request"),
        CheckConstraint("requested_by <> reviewer_id", name="ck_archive_custody_separate"),
        CheckConstraint("kind IN ('loan', 'transfer', 'review')", name="ck_archive_custody_kind"),
        CheckConstraint("status IN ('pending', 'approved', 'active', 'completed', 'rejected', 'cancelled')", name="ck_archive_custody_status"),
        Index("ix_archive_custody_version", "tenant_id", "version_id", "kind", "status"),
        Index("ix_archive_custody_reviewers", "tenant_id", "reviewer_id", "status"),
        Index("ix_archive_custody_due", "kind", "status", "due_on"),
        Index("uq_archive_custody_active_paper", "version_id", unique=True, postgresql_where=text(ACTIVE_PAPER), sqlite_where=text(ACTIVE_PAPER)),
    )

    version_id: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int]
    requested_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(250))
    medium: Mapped[str | None] = mapped_column(String(16))
    paper_location: Mapped[str | None] = mapped_column(String(250))
    destination: Mapped[str | None] = mapped_column(String(250))
    due_on: Mapped[date | None] = mapped_column(Date)
    next_review_on: Mapped[date | None] = mapped_column(Date)
    review_outcome: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str | None] = mapped_column(String(250))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
