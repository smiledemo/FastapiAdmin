from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class ArchiveIndex(HospitalRow):
    __tablename__ = "hospital_archive_index"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_archive_index_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        CheckConstraint("status IN ('queued','ready','metadata_only','failed','withdrawn')", name="ck_archive_index_status"),
        CheckConstraint("projection IN ('pending','ready','remove_pending','removed')", name="ck_archive_index_projection"),
        Index("ix_archive_index_work", "status", "updated_at"),
        Index("ix_archive_index_sync", "projection", "retry_at"),
    )

    version_id: Mapped[int] = mapped_column(unique=True)
    approval_id: Mapped[int] = mapped_column(ForeignKey("hospital_archive_approval.id"))
    status: Mapped[str] = mapped_column(String(16))
    chunk_count: Mapped[int]
    error_code: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    projection: Mapped[str] = mapped_column(String(16))
    projected_ordinal: Mapped[int]
    retry_at: Mapped[datetime | None] = mapped_column(DateTime)
    projection_error: Mapped[bool]


class ArchiveKnowledgeChunk(HospitalRow):
    __tablename__ = "hospital_archive_knowledge_chunk"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "index_id"], ["hospital_archive_index.tenant_id", "hospital_archive_index.id"], ondelete="CASCADE"),
        UniqueConstraint("tenant_id", "chunk_key", name="uq_archive_knowledge_chunk_key"),
        UniqueConstraint("index_id", "ordinal", name="uq_archive_knowledge_chunk_order"),
    )

    index_id: Mapped[int]
    ordinal: Mapped[int]
    chunk_key: Mapped[str] = mapped_column(String(40))
    page_number: Mapped[int]
    page_label: Mapped[str] = mapped_column(String(200))
    review_revision: Mapped[int]
    section: Mapped[str] = mapped_column(String(24))
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    normalized: Mapped[str] = mapped_column(Text)
