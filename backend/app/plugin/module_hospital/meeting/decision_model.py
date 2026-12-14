from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class DecisionTask(HospitalRow):
    __tablename__ = "hospital_meeting_decision"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "meeting_id"], ["hospital_meeting.tenant_id", "hospital_meeting.id"]),
        ForeignKeyConstraint(["tenant_id", "minutes_id"], ["hospital_meeting_minutes.tenant_id", "hospital_meeting_minutes.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_meeting_decision_tenant"),
        UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_decision_request"),
        Index("ix_meeting_decision_list", "tenant_id", "meeting_id", "status", "due_on"),
        Index("ix_meeting_decision_due", "status", "due_on", "id"),
    )

    meeting_id: Mapped[int]
    minutes_id: Mapped[int]
    decision_index: Mapped[int]
    segment_index: Mapped[int | None]
    title: Mapped[str] = mapped_column(String(150))
    instruction: Mapped[str] = mapped_column(Text)
    assignee_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    due_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int]
    attempt: Mapped[int]
    deadline_cycle: Mapped[int]
    last_due_notice: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))


class DecisionEvent(HospitalRow):
    __tablename__ = "hospital_meeting_decision_event"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "task_id"], ["hospital_meeting_decision.tenant_id", "hospital_meeting_decision.id"]),
        UniqueConstraint("task_id", "revision", name="uq_meeting_decision_event"),
    )

    task_id: Mapped[int]
    revision: Mapped[int]
    action: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    note: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class DecisionNotice(HospitalRow):
    __tablename__ = "hospital_meeting_decision_notice"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "task_id"], ["hospital_meeting_decision.tenant_id", "hospital_meeting_decision.id"]),
        UniqueConstraint("task_id", "recipient_id", "delivery_key", name="uq_meeting_decision_delivery"),
        Index("ix_meeting_decision_inbox", "tenant_id", "recipient_id", "id"),
    )

    task_id: Mapped[int]
    recipient_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    kind: Mapped[str] = mapped_column(String(24))
    delivery_key: Mapped[str] = mapped_column(String(64))
    delivered_at: Mapped[datetime] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
