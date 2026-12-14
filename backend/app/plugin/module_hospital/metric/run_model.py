from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class MetricSnapshot(HospitalRow):
    __tablename__ = "hospital_metric_snapshot"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["hospital_metric_batch.tenant_id", "hospital_metric_batch.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_metric_snapshot_tenant"),
        UniqueConstraint("batch_id", name="uq_metric_snapshot_batch"),
    )

    batch_id: Mapped[int]
    captured_at: Mapped[datetime] = mapped_column(DateTime)
    content_digest: Mapped[str] = mapped_column(String(64))
    mapping_digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)


class MetricRun(HospitalRow):
    __tablename__ = "hospital_metric_run"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "snapshot_id"], ["hospital_metric_snapshot.tenant_id", "hospital_metric_snapshot.id"]),
        ForeignKeyConstraint(["tenant_id", "replay_of"], ["hospital_metric_run.tenant_id", "hospital_metric_run.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_metric_run_tenant"),
        UniqueConstraint("snapshot_id", "requested_by", "request_key", name="uq_metric_run_request"),
        Index("ix_metric_run_queue", "status", "updated_at", "id"),
        Index("ix_metric_run_snapshot", "tenant_id", "snapshot_id", "id"),
        CheckConstraint("status IN ('queued','running','succeeded','failed')", name="ck_metric_run_status"),
    )

    snapshot_id: Mapped[int]
    replay_of: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(12))
    requested_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(600))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    rule_engine: Mapped[str] = mapped_column(String(48))
    attempts: Mapped[int]
    lease_token: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    queued_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    environment: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    evaluation: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(32))
