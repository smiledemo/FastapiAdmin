from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow
from .decision_model import DecisionEvent as DecisionEvent
from .decision_model import DecisionNotice as DecisionNotice
from .decision_model import DecisionTask as DecisionTask
from .field_model import FieldArrival as FieldArrival
from .field_model import OfflinePacket as OfflinePacket
from .minutes_model import MinutesSuggestion as MinutesSuggestion
from .minutes_model import MinutesVersion as MinutesVersion
from .schedule_model import FieldScheduleNotice as FieldScheduleNotice
from .schedule_model import FieldScheduleSlot as FieldScheduleSlot
from .schedule_model import FieldScheduleVersion as FieldScheduleVersion
from .speech_model import MeetingRecording as MeetingRecording
from .speech_model import SpeechJob as SpeechJob
from .speech_model import TranscriptVersion as TranscriptVersion


class Meeting(HospitalRow):
    __tablename__ = "hospital_meeting"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_hospital_meeting_tenant"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_hospital_meeting_request"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["hospital_assessment_project.tenant_id", "hospital_assessment_project.id"]),
        Index("ix_hospital_meeting_schedule", "tenant_id", "status", "starts_at", "id"),
    )

    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"), unique=True)
    project_id: Mapped[int | None]
    location: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    agenda: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int]
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class MeetingParticipant(HospitalRow):
    __tablename__ = "hospital_meeting_participant"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        UniqueConstraint("meeting_id", "user_id", name="uq_hospital_meeting_person"),
        Index("ix_hospital_meeting_person_queue", "tenant_id", "user_id", "meeting_id"),
    )

    meeting_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    role: Mapped[str] = mapped_column(String(16))
    required: Mapped[bool]
    status: Mapped[str] = mapped_column(String(12))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str | None] = mapped_column(String(250))
    revision: Mapped[int]


class MeetingRecord(HospitalRow):
    __tablename__ = "hospital_meeting_record"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_hospital_meeting_record_request"),
        Index("ix_hospital_meeting_record_history", "tenant_id", "meeting_id", "id"),
    )

    meeting_id: Mapped[int]
    kind: Mapped[str] = mapped_column(String(20))
    location: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    round_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_assessment_round.id"))
    node_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_assessment_node.id"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_assessment_issue.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
