from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class FieldScheduleVersion(HospitalRow):
    __tablename__ = "hospital_field_schedule"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_field_schedule_tenant"),
        UniqueConstraint("meeting_id", "number", name="uq_field_schedule_number"),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_field_schedule_request"),
        Index("uq_field_schedule_active", "meeting_id", unique=True, postgresql_where=text("active"), sqlite_where=text("active")),
    )

    meeting_id: Mapped[int]
    number: Mapped[int]
    active: Mapped[bool]
    plan: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(250))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class FieldScheduleSlot(HospitalRow):
    __tablename__ = "hospital_field_schedule_slot"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_field_schedule.tenant_id", "hospital_field_schedule.id"]),
        Index("ix_field_schedule_slot_lookup", "tenant_id", "resource_key", "starts_at", "ends_at"),
    )

    version_id: Mapped[int]
    task_key: Mapped[str] = mapped_column(String(48))
    resource_key: Mapped[str] = mapped_column(String(110))
    campus_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_campus.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)


class FieldScheduleNotice(HospitalRow):
    __tablename__ = "hospital_field_schedule_notice"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_field_schedule.tenant_id", "hospital_field_schedule.id"]),
        UniqueConstraint("version_id", "user_id", name="uq_field_schedule_notice"),
        Index("ix_field_schedule_notice_inbox", "tenant_id", "user_id", "id"),
    )

    version_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    response: Mapped[str | None] = mapped_column(String(12))
    response_note: Mapped[str | None] = mapped_column(String(250))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime)
    followup_read_at: Mapped[datetime | None] = mapped_column(DateTime)
