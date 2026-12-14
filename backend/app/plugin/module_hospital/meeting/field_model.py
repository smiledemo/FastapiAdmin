from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class FieldArrival(HospitalRow):
    __tablename__ = "hospital_field_arrival"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_field_schedule.tenant_id", "hospital_field_schedule.id"]),
        UniqueConstraint("version_id", "task_key", "user_id", name="uq_field_arrival"),
    )

    version_id: Mapped[int]
    task_key: Mapped[str] = mapped_column(String(48))
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    arrived_at: Mapped[datetime] = mapped_column(DateTime)


class OfflinePacket(HospitalRow):
    __tablename__ = "hospital_field_packet"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        ForeignKeyConstraint(["tenant_id", "round_id"], ["hospital_assessment_round.tenant_id", "hospital_assessment_round.id"]),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_field_packet_request"),
        Index("ix_field_packet_recipient", "tenant_id", "recipient_id", "id"),
    )

    meeting_id: Mapped[int]
    round_id: Mapped[int]
    dossier_id: Mapped[int] = mapped_column(ForeignKey("hospital_assessment_event.id"))
    recipient_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    source_ids: Mapped[list] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String(250))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    claim_count: Mapped[int]
    last_claimed_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_reason: Mapped[str | None] = mapped_column(String(250))
    cleaned_at: Mapped[datetime | None] = mapped_column(DateTime)
