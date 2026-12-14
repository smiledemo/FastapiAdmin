from sqlalchemy import JSON, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class HospitalReport(HospitalRow):
    __tablename__ = "hospital_report"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
    )

    version_id: Mapped[int] = mapped_column(unique=True)
    request_digest: Mapped[str] = mapped_column(String(64))
    body: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    upload_token: Mapped[str] = mapped_column(String(32))
    reconciliation_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), deferred=True)


class ReportMetricRun(HospitalRow):
    __tablename__ = "hospital_report_metric_run"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["hospital_metric_run.tenant_id", "hospital_metric_run.id"]),
        UniqueConstraint("version_id", "run_id", name="uq_report_metric_run_version"),
        Index("ix_report_metric_run_lookup", "tenant_id", "run_id", "version_id"),
    )

    version_id: Mapped[int]
    run_id: Mapped[int]
