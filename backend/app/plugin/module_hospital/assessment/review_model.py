from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class AssessmentEvent(HospitalRow):
    __tablename__ = "hospital_assessment_event"
    __table_args__ = (
        UniqueConstraint("tenant_id", "target_kind", "target_id", "revision", name="uq_assess_event_revision"),
        Index("ix_assess_event_history", "tenant_id", "target_kind", "target_id", "action", "revision"),
    )

    target_kind: Mapped[str] = mapped_column(String(12))
    target_id: Mapped[int]
    revision: Mapped[int]
    action: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(500))
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class AssessmentMetric(HospitalRow):
    __tablename__ = "hospital_assessment_metric"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "item_id"], ["hospital_assessment_item.tenant_id", "hospital_assessment_item.id"]),
        ForeignKeyConstraint(["tenant_id", "source_version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        ForeignKeyConstraint(["tenant_id", "metric_run_id"], ["hospital_metric_run.tenant_id", "hospital_metric_run.id"], name="fk_assess_metric_run"),
        CheckConstraint(
            "(origin = 'run' AND metric_run_id IS NOT NULL AND source_version_id IS NULL AND source_approval_id IS NULL) OR "
            "(origin IN ('manual', 'csv') AND metric_run_id IS NULL AND source_version_id IS NOT NULL AND source_approval_id IS NOT NULL)",
            name="ck_assess_metric_source",
        ),
        UniqueConstraint("item_id", "code", "version", name="uq_assess_metric_version"),
        Index("ix_assess_metric_item", "tenant_id", "item_id", "code", "version"),
    )

    item_id: Mapped[int]
    code: Mapped[str] = mapped_column(String(64))
    version: Mapped[int]
    value: Mapped[Decimal] = mapped_column(Numeric(32, 6))
    unit: Mapped[str] = mapped_column(String(40))
    definition: Mapped[str] = mapped_column(String(100))
    cutoff: Mapped[date] = mapped_column(Date)
    origin: Mapped[str] = mapped_column(String(12))
    source_version_id: Mapped[int | None]
    metric_run_id: Mapped[int | None]
    source_approval_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_archive_approval.id"))
    location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)


class AssessmentIssue(HospitalRow):
    __tablename__ = "hospital_assessment_issue"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "item_id"], ["hospital_assessment_item.tenant_id", "hospital_assessment_item.id"]),
        UniqueConstraint("item_id", "created_by", "request_key", name="uq_assess_issue_request"),
        Index("ix_assess_issue_item", "tenant_id", "item_id", "status", "due_on"),
        CheckConstraint("(kind = 'integration_gap' AND item_id IS NULL) OR (kind <> 'integration_gap' AND item_id IS NOT NULL)", name="ck_assess_issue_source"),
    )

    item_id: Mapped[int | None]
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(150))
    finding: Mapped[str] = mapped_column(Text)
    measure: Mapped[str] = mapped_column(Text)
    assignee_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    due_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int]
    attempt: Mapped[int]
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
