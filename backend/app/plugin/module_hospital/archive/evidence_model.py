from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class EvidenceReference(HospitalRow):
    __tablename__ = "hospital_evidence_reference"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "source_version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("tenant_id", "target_kind", "target_id", "created_by", "request_key", name="uq_hospital_evidence_request"),
        Index("ix_hospital_evidence_target", "tenant_id", "target_kind", "target_id", "target_revision", "id"),
        CheckConstraint("status IN ('candidate', 'confirmed', 'discarded')", name="ck_hospital_evidence_status"),
    )

    target_kind: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[int]
    target_revision: Mapped[int]
    source_version_id: Mapped[int]
    source_approval_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_approval.id"))
    location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    reason: Mapped[str] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(16))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)


def for_target(tenant_id, kind, target_id, revision):
    return (
        EvidenceReference.tenant_id == tenant_id,
        EvidenceReference.target_kind == kind,
        EvidenceReference.target_id == target_id,
        EvidenceReference.target_revision == revision,
    )
