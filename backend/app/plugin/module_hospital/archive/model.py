from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, case, false, text
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class ArchiveDirectory(HospitalRow):
    __tablename__ = "hospital_archive_directory"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_archive_directory_tenant_id"),
        UniqueConstraint("tenant_id", "code", name="uq_archive_directory_code"),
        ForeignKeyConstraint(["tenant_id", "parent_id"], ["hospital_archive_directory.tenant_id", "hospital_archive_directory.id"]),
    )

    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(64))
    parent_id: Mapped[int | None]


class ArchiveCategory(HospitalRow):
    __tablename__ = "hospital_archive_category"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_archive_category_tenant_id"),
        UniqueConstraint("tenant_id", "code", name="uq_archive_category_code"),
    )

    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(64))


class Archive(HospitalRow):
    __tablename__ = "hospital_archive"
    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_archive_tenant_id"),)

    current_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("hospital_archive_version.id", name="fk_archive_current_version", use_alter=True)
    )


class ArchiveVersion(HospitalRow):
    __tablename__ = "hospital_archive_version"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_archive_version_tenant_id"),
        UniqueConstraint("tenant_id", "archive_id", "version_no", name="uq_archive_version_number"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_archive_version_request"),
        ForeignKeyConstraint(["tenant_id", "archive_id"], ["hospital_archive.tenant_id", "hospital_archive.id"]),
        ForeignKeyConstraint(["tenant_id", "directory_id"], ["hospital_archive_directory.tenant_id", "hospital_archive_directory.id"]),
        ForeignKeyConstraint(["tenant_id", "category_id"], ["hospital_archive_category.tenant_id", "hospital_archive_category.id"]),
        CheckConstraint("version_no > 0", name="ck_archive_version_positive"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_archive_version_validity"),
        CheckConstraint("retention_years IS NULL OR retention_years > 0", name="ck_archive_version_retention"),
        CheckConstraint("NOT retention_permanent OR retention_years IS NULL", name="ck_archive_version_retention_kind"),
    )

    archive_id: Mapped[int]
    version_no: Mapped[int]
    base_version_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_archive_version.id"))
    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"), unique=True)
    directory_id: Mapped[int]
    category_id: Mapped[int]
    document_number: Mapped[str | None] = mapped_column(String(100))
    formed_on: Mapped[date | None] = mapped_column(Date)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    responsible_user_id: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    retention_years: Mapped[int | None]
    retention_permanent: Mapped[bool] = mapped_column(Boolean, server_default=false())
    paper_location: Mapped[str | None] = mapped_column(String(250))
    organisation_snapshot: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    workflow_revision: Mapped[int] = mapped_column(server_default=text("0"))


class ArchiveObject(HospitalRow):
    """A confirmed, private original. A version has at most one original."""

    __tablename__ = "hospital_archive_object"
    __table_args__ = (
        UniqueConstraint("version_id", name="uq_archive_object_version"),
        UniqueConstraint("location_digest", name="uq_archive_object_location"),
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        CheckConstraint("byte_size > 0", name="ck_archive_object_size"),
        CheckConstraint("length(sha256) = 64", name="ck_archive_object_sha256_length"),
    )

    version_id: Mapped[int]
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(1024))
    location_digest: Mapped[str] = mapped_column(String(64))
    storage_version: Mapped[str | None] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    scan_pages: Mapped[list | None] = mapped_column(JSON(none_as_null=True))

    @property
    def scan_output_pages(self):
        return sum(len(page.get("pdf_pages") or [page["position"]]) for page in self.scan_pages or [])


class ArchiveUpload(HospitalRow):
    __tablename__ = "hospital_archive_upload"
    __table_args__ = (UniqueConstraint("tenant_id", "resource_id", "user_id", "request_key", name="uq_archive_upload_request"),)

    token: Mapped[str] = mapped_column(String(32), unique=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64))
    bucket: Mapped[str] = mapped_column(String(63))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    object_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_archive_object.id"), unique=True)
    cleaned_at: Mapped[datetime | None] = mapped_column(DateTime)
    scan_manifest: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    scan_progress: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class ArchiveRendition(HospitalRow):
    """A verified user-specific derivative produced by a trusted processor."""

    __tablename__ = "hospital_archive_rendition"

    original_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_object.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    action: Mapped[str] = mapped_column(String(64))
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(180), unique=True)
    storage_version: Mapped[str | None] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class ArchiveExtraction(HospitalRow):
    __tablename__ = "hospital_archive_extraction"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_archive_extraction_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        CheckConstraint("status IN ('queued', 'running', 'ready', 'failed')", name="ck_archive_extraction_status"),
    )

    version_id: Mapped[int] = mapped_column(unique=True)
    original_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_object.id"))
    requested_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    expected_pages: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempt: Mapped[int]
    claims: Mapped[int]
    lease_token: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    error_code: Mapped[str | None] = mapped_column(String(32))
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class ArchiveProofread(HospitalRow):
    __tablename__ = "hospital_archive_proofread"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "extraction_id"], ["hospital_archive_extraction.tenant_id", "hospital_archive_extraction.id"]),
        UniqueConstraint("extraction_id", "page_number", "revision", name="uq_archive_proofread_revision"),
        CheckConstraint("page_number > 0 AND revision > 0", name="ck_archive_proofread_positive"),
    )

    extraction_id: Mapped[int]
    page_number: Mapped[int]
    revision: Mapped[int]
    editor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime)
    content: Mapped[dict] = mapped_column(JSON)


class ArchiveApproval(HospitalRow):
    __tablename__ = "hospital_archive_approval"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("version_id", "submitted_revision", name="uq_archive_approval_submission"),
        UniqueConstraint("tenant_id", "id", name="uq_archive_approval_tenant_id"),
        CheckConstraint("submitted_by <> reviewer_id", name="ck_archive_approval_separate_users"),
        CheckConstraint(
            "(substitute_id IS NULL AND escalated_at IS NULL) OR (substitute_id IS NOT NULL AND substitute_id <> submitted_by AND substitute_id <> reviewer_id)",
            name="ck_archive_approval_substitute",
        ),
        CheckConstraint("status IN ('pending', 'approved', 'returned', 'withdrawn', 'expired', 'invalidated')", name="ck_archive_approval_status"),
        Index("ix_archive_approval_inbox", "tenant_id", "reviewer_id", "status", "due_at"),
        Index("ix_archive_approval_due", "status", "due_at"),
        Index("ix_archive_approval_substitute", "tenant_id", "substitute_id", "status"),
    )

    version_id: Mapped[int]
    original_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_object.id"))
    submitted_revision: Mapped[int]
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    submitted_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    substitute_id: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id", name="fk_archive_approval_substitute"))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime)
    submission_note: Mapped[str] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(16))
    submitted_at: Mapped[datetime] = mapped_column(DateTime)
    due_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str | None] = mapped_column(String(250))


    @hybrid_property
    def active_reviewer_id(self):
        return self.substitute_id if self.escalated_at is not None else self.reviewer_id

    @active_reviewer_id.inplace.expression
    @classmethod
    def _active_reviewer_expression(cls):
        return case((cls.escalated_at.is_not(None), cls.substitute_id), else_=cls.reviewer_id)


class ArchiveCollaborator(HospitalRow):
    __tablename__ = "hospital_archive_collaborator"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "approval_id"], ["hospital_archive_approval.tenant_id", "hospital_archive_approval.id"]),
        UniqueConstraint("approval_id", "user_id", name="uq_archive_collaborator_user"),
        UniqueConstraint("approval_id", "position", name="uq_archive_collaborator_position"),
        CheckConstraint("position BETWEEN 1 AND 10", name="ck_archive_collaborator_position"),
        Index("ix_archive_collaborator_user", "tenant_id", "user_id", "approval_id"),
    )

    approval_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    position: Mapped[int]
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class ArchiveNotice(HospitalRow):
    __tablename__ = "hospital_archive_notice"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("tenant_id", "event_key", "recipient_id", name="uq_archive_notice_delivery"),
        Index("ix_archive_notice_recipient", "tenant_id", "recipient_id", "id"),
        Index("ix_archive_notice_version_kind", "tenant_id", "version_id", "kind"),
    )

    version_id: Mapped[int]
    recipient_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    event_key: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)


class ArchiveExemption(HospitalRow):
    __tablename__ = "hospital_archive_exemption"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_archive_exemption_tenant"),
        UniqueConstraint("version_id", "requester_id", "request_key", name="uq_archive_exemption_request"),
        CheckConstraint("status IN ('pending','approved','rejected','withdrawn','revoked','exhausted','invalidated')", name="ck_archive_exemption_status"),
        CheckConstraint("remaining >= 0 AND remaining <= requested_uses", name="ck_archive_exemption_remaining"),
        CheckConstraint("requester_id <> reviewer_id", name="ck_archive_exemption_separate"),
        Index("ix_archive_exemption_inbox", "tenant_id", "reviewer_id", "id"),
    )

    version_id: Mapped[int]
    original_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_object.id"))
    requester_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    purpose: Mapped[str] = mapped_column(String(250))
    requested_hours: Mapped[int]
    requested_uses: Mapped[int]
    remaining: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int]
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    review_until: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)


class ArchiveExemptionDecision(HospitalRow):
    __tablename__ = "hospital_archive_exemption_decision"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "exemption_id"], ["hospital_archive_exemption.tenant_id", "hospital_archive_exemption.id"]),
        UniqueConstraint("exemption_id", "actor_id", "request_key", name="uq_archive_exemption_decision"),
    )

    exemption_id: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(250))
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class ArchiveExemptionClaim(HospitalRow):
    __tablename__ = "hospital_archive_exemption_claim"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "exemption_id"], ["hospital_archive_exemption.tenant_id", "hospital_archive_exemption.id"]),
        UniqueConstraint("exemption_id", "recipient_id", "request_key", name="uq_archive_exemption_claim"),
    )

    exemption_id: Mapped[int]
    recipient_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(250))
    trace: Mapped[str] = mapped_column(String(32), unique=True)
    claimed_at: Mapped[datetime] = mapped_column(DateTime)
    remaining: Mapped[int]
