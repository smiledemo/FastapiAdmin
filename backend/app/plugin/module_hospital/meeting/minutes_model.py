from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class MinutesSuggestion(HospitalRow):
    __tablename__ = "hospital_meeting_minutes_suggestion"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        ForeignKeyConstraint(["tenant_id", "transcript_id"], ["hospital_meeting_transcript.tenant_id", "hospital_meeting_transcript.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_meeting_suggestion_tenant"),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_suggestion_request"),
        Index("ix_meeting_suggestion_meeting", "tenant_id", "meeting_id", "id"),
    )

    meeting_id: Mapped[int]
    transcript_id: Mapped[int]
    source: Mapped[list] = mapped_column(JSON)
    title: Mapped[str] = mapped_column(String(150))
    summary: Mapped[str] = mapped_column(Text)
    decisions: Mapped[list] = mapped_column(JSON)
    model: Mapped[str] = mapped_column(String(150))
    prompt_version: Mapped[str] = mapped_column(String(48))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class MinutesVersion(HospitalRow):
    __tablename__ = "hospital_meeting_minutes"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        ForeignKeyConstraint(["tenant_id", "transcript_id"], ["hospital_meeting_transcript.tenant_id", "hospital_meeting_transcript.id"]),
        ForeignKeyConstraint(["tenant_id", "suggestion_id"], ["hospital_meeting_minutes_suggestion.tenant_id", "hospital_meeting_minutes_suggestion.id"]),
        ForeignKeyConstraint(["tenant_id", "parent_id"], ["hospital_meeting_minutes.tenant_id", "hospital_meeting_minutes.id"]),
        ForeignKeyConstraint(["tenant_id", "archive_version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_meeting_minutes_tenant"),
        UniqueConstraint("meeting_id", "number", name="uq_meeting_minutes_number"),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_minutes_request"),
        Index("ix_meeting_minutes_meeting", "tenant_id", "meeting_id", "number"),
    )

    meeting_id: Mapped[int]
    number: Mapped[int]
    parent_id: Mapped[int | None]
    transcript_id: Mapped[int | None]
    suggestion_id: Mapped[int | None]
    source: Mapped[list] = mapped_column(JSON)
    body: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    confirmation_note: Mapped[str | None] = mapped_column(String(250))
    archive_version_id: Mapped[int | None]
    archive_sha256: Mapped[str | None] = mapped_column(String(64))
    archive_upload_token: Mapped[str | None] = mapped_column(String(32))
    archive_created_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
