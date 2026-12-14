from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow
from .batch_model import MetricBatch as MetricBatch
from .batch_model import MetricBatchRow as MetricBatchRow
from .run_model import MetricRun as MetricRun
from .run_model import MetricSnapshot as MetricSnapshot


class MetricDefinition(HospitalRow):
    __tablename__ = "hospital_metric_definition"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_metric_definition_tenant"),
        UniqueConstraint("tenant_id", "code", name="uq_metric_definition_code"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_metric_definition_request"),
    )
    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"), unique=True)
    code: Mapped[str] = mapped_column(String(64))
    responsible_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class MetricVersion(HospitalRow):
    __tablename__ = "hospital_metric_version"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "definition_id"], ["hospital_metric_definition.tenant_id", "hospital_metric_definition.id"]),
        ForeignKeyConstraint(["definition_id", "rollback_from"], ["hospital_metric_version.definition_id", "hospital_metric_version.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_metric_version_tenant"),
        UniqueConstraint("definition_id", "id", name="uq_metric_version_parent"),
        UniqueConstraint("definition_id", "number", name="uq_metric_version_number"),
        UniqueConstraint("definition_id", "created_by", "request_key", name="uq_metric_version_request"),
        CheckConstraint("status IN ('draft','pending_review','approved','published','discarded')", name="ck_metric_version_status"),
        CheckConstraint("NOT active OR status = 'published'", name="ck_metric_version_active"),
        Index("uq_metric_version_active", "definition_id", unique=True, postgresql_where=text("active"), sqlite_where=text("active")),
        Index(
            "uq_metric_version_open",
            "definition_id",
            unique=True,
            postgresql_where=text("status IN ('draft','pending_review','approved')"),
            sqlite_where=text("status IN ('draft','pending_review','approved')"),
        ),
    )
    definition_id: Mapped[int]
    number: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int]
    active: Mapped[bool] = mapped_column(Boolean)
    formula: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    important: Mapped[bool] = mapped_column(Boolean)
    rollback_from: Mapped[int | None]
    submission_revision: Mapped[int | None]
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class MetricVersionEvent(HospitalRow):
    __tablename__ = "hospital_metric_version_event"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_metric_version.tenant_id", "hospital_metric_version.id"]),
        UniqueConstraint("version_id", "revision", name="uq_metric_event_revision"),
        UniqueConstraint("version_id", "actor_id", "request_key", name="uq_metric_event_request"),
    )
    version_id: Mapped[int]
    revision: Mapped[int]
    action: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(Text)
    request_key: Mapped[str | None] = mapped_column(String(128))
    request_digest: Mapped[str | None] = mapped_column(String(64))
