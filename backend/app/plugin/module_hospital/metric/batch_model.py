from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class MetricBatch(HospitalRow):
    __tablename__ = "hospital_metric_batch"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "definition_id"], ["hospital_metric_definition.tenant_id", "hospital_metric_definition.id"]),
        ForeignKeyConstraint(["definition_id", "version_id"], ["hospital_metric_version.definition_id", "hospital_metric_version.id"]),
        ForeignKeyConstraint(["tenant_id", "previous_id"], ["hospital_metric_batch.tenant_id", "hospital_metric_batch.id"]),
        ForeignKeyConstraint(["tenant_id", "sealed_run_id"], ["hospital_metric_run.tenant_id", "hospital_metric_run.id"], name="fk_metric_batch_sealed_run", use_alter=True),
        UniqueConstraint("tenant_id", "id", name="uq_metric_batch_tenant"),
        UniqueConstraint("definition_id", "created_by", "request_key", name="uq_metric_batch_request"),
        UniqueConstraint("previous_id", name="uq_metric_batch_successor"),
        Index("uq_metric_batch_period", "version_id", "period", "starts_on", unique=True, postgresql_where=text("previous_id IS NULL"), sqlite_where=text("previous_id IS NULL")),
        CheckConstraint("starts_on <= ends_on AND ends_on <= cutoff", name="ck_metric_batch_dates"),
        CheckConstraint("status IN ('draft','returned','submitted','approved')", name="ck_metric_batch_status"),
    )

    definition_id: Mapped[int]
    version_id: Mapped[int]
    previous_id: Mapped[int | None]
    period: Mapped[str] = mapped_column(String(8))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    cutoff: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    reason: Mapped[str] = mapped_column(String(600))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime)
    sealed_run_id: Mapped[int | None]
    revision_kind: Mapped[str | None] = mapped_column(String(16))
    workflow: Mapped[list] = mapped_column(JSON)


class MetricBatchRow(HospitalRow):
    __tablename__ = "hospital_metric_batch_row"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["hospital_metric_batch.tenant_id", "hospital_metric_batch.id"]),
        UniqueConstraint("batch_id", "scope_key", name="uq_metric_batch_scope"),
        Index("ix_metric_batch_assignee", "tenant_id", "assignee_id", "batch_id"),
    )

    batch_id: Mapped[int]
    scope_key: Mapped[str] = mapped_column(String(48))
    organisation: Mapped[dict] = mapped_column(JSON)
    assignee_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    numerator: Mapped[int | None] = mapped_column(BigInteger)
    denominator: Mapped[int | None] = mapped_column(BigInteger)
    provenance: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    revision: Mapped[int]
