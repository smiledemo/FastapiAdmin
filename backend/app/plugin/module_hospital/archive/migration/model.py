from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...model import HospitalRow


class ArchiveMigrationBatch(HospitalRow):
    __tablename__ = "hospital_archive_migration_batch"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "batch_key", name="uq_archive_migration_batch"),
        UniqueConstraint("tenant_id", "id", "source", name="uq_archive_migration_batch_source"),
    )

    source: Mapped[str] = mapped_column(String(64))
    batch_key: Mapped[str] = mapped_column(String(64))
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class ArchiveMigrationEntry(HospitalRow):
    __tablename__ = "hospital_archive_migration_entry"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id", "source"], [
            "hospital_archive_migration_batch.tenant_id", "hospital_archive_migration_batch.id", "hospital_archive_migration_batch.source",
        ]),
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("tenant_id", "source", "document_key", "source_revision", name="uq_archive_migration_source_revision"),
        UniqueConstraint("tenant_id", "source", "document_key", "sequence", name="uq_archive_migration_source_sequence"),
        Index("ix_archive_migration_batch_entries", "tenant_id", "batch_id", "document_key", "sequence"),
    )

    source: Mapped[str] = mapped_column(String(64))
    batch_id: Mapped[int]
    document_key: Mapped[str] = mapped_column(String(100))
    source_revision: Mapped[str] = mapped_column(String(100))
    sequence: Mapped[int]
    sample: Mapped[bool]
    expected: Mapped[dict] = mapped_column(JSON)
    version_id: Mapped[int | None] = mapped_column(unique=True)
    upload_token: Mapped[str | None] = mapped_column(String(32))
    stored_at: Mapped[datetime | None] = mapped_column(DateTime)
