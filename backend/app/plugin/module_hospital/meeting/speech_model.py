from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class MeetingRecording(HospitalRow):
    __tablename__ = "hospital_meeting_recording"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_meeting_recording_tenant"),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_recording_request"),
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        Index("ix_meeting_recording_expiry", "status", "expires_at"),
        Index("ix_meeting_recording_list", "tenant_id", "meeting_id", "id"),
    )

    meeting_id: Mapped[int]
    record_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_meeting_record.id"))
    title: Mapped[str] = mapped_column(String(150))
    media_type: Mapped[str] = mapped_column(String(32))
    byte_size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    bucket: Mapped[str] = mapped_column(String(120))
    object_key: Mapped[str] = mapped_column(String(200))
    storage_version: Mapped[str | None] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    retention_days: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class SpeechJob(HospitalRow):
    __tablename__ = "hospital_meeting_speech_job"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_meeting_speech_job_tenant"),
        UniqueConstraint("recording_id", "requested_by", "request_key", name="uq_meeting_speech_job_request"),
        ForeignKeyConstraint(["tenant_id", "recording_id"], ["hospital_meeting_recording.tenant_id", "hospital_meeting_recording.id"]),
        Index("ix_meeting_speech_queue", "status", "updated_at", "id"),
    )

    recording_id: Mapped[int]
    requested_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(120))
    model_version: Mapped[str] = mapped_column(String(150))
    language: Mapped[str] = mapped_column(String(12))
    hotwords: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12))
    attempts: Mapped[int]
    lease_token: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    external_id: Mapped[str | None] = mapped_column(String(160))
    error_code: Mapped[str | None] = mapped_column(String(32))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class TranscriptVersion(HospitalRow):
    __tablename__ = "hospital_meeting_transcript"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_meeting_transcript_tenant"),
        UniqueConstraint("recording_id", "number", name="uq_meeting_transcript_number"),
        UniqueConstraint("recording_id", "created_by", "request_key", name="uq_meeting_transcript_request"),
        ForeignKeyConstraint(["tenant_id", "recording_id"], ["hospital_meeting_recording.tenant_id", "hospital_meeting_recording.id"]),
        ForeignKeyConstraint(["tenant_id", "job_id"], ["hospital_meeting_speech_job.tenant_id", "hospital_meeting_speech_job.id"]),
        ForeignKeyConstraint(["tenant_id", "parent_id"], ["hospital_meeting_transcript.tenant_id", "hospital_meeting_transcript.id"]),
    )

    recording_id: Mapped[int]
    job_id: Mapped[int]
    parent_id: Mapped[int | None]
    number: Mapped[int]
    segments: Mapped[list] = mapped_column(JSON)
    segment_count: Mapped[int]
    reason: Mapped[str | None] = mapped_column(String(250))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str | None] = mapped_column(String(128))
    request_digest: Mapped[str | None] = mapped_column(String(64))
