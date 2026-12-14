from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow

OPEN_DISPOSITION = "kind IN ('destroy', 'transfer') AND status IN ('pending', 'approved')"


class ArchiveDisposition(HospitalRow):
    __tablename__ = "hospital_archive_disposition"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "archive_id"], ["hospital_archive.tenant_id", "hospital_archive.id"]),
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("version_id", "requested_by", "request_key", name="uq_archive_disposition_request"),
        CheckConstraint("requested_by <> reviewer_id", name="ck_archive_disposition_separate"),
        CheckConstraint(
            "(kind = 'hold' AND status IN ('held', 'released')) OR "
            "(kind IN ('destroy', 'transfer') AND status IN ('pending', 'approved', 'rejected', 'cancelled', 'completed'))",
            name="ck_archive_disposition_state",
        ),
        Index("ix_archive_disposition_scope", "tenant_id", "archive_id", "status"),
        Index("ix_archive_disposition_list", "tenant_id", "status", "id"),
        Index("uq_archive_disposition_open", "version_id", unique=True,
              postgresql_where=text(OPEN_DISPOSITION), sqlite_where=text(OPEN_DISPOSITION)),
    )

    archive_id: Mapped[int]
    version_id: Mapped[int]
    kind: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    requested_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(250))
    basis: Mapped[str] = mapped_column(String(250))
    snapshot: Mapped[dict] = mapped_column(JSON)
    history: Mapped[list[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
