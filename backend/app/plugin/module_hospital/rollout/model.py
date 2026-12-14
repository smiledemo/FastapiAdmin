from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class Rollout(HospitalRow):
    __tablename__ = "hospital_rollout"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_hospital_rollout_code"),
        UniqueConstraint("tenant_id", "id", name="uq_hospital_rollout_tenant"),
    )

    code: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(120))
    scope_kind: Mapped[str] = mapped_column(String(8))
    scope_id: Mapped[int]
    scope_name: Mapped[str] = mapped_column(String(100))
    departments: Mapped[list[dict]] = mapped_column(JSON)
    pilot_department_ids: Mapped[list[int]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    receiver_id: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    handoff: Mapped[dict | None] = mapped_column(JSON)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime)


class RolloutBatch(HospitalRow):
    __tablename__ = "hospital_rollout_batch"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "rollout_id"], ["hospital_rollout.tenant_id", "hospital_rollout.id"]),
        UniqueConstraint("tenant_id", "rollout_id", "sequence", name="uq_hospital_rollout_batch_sequence"),
    )

    rollout_id: Mapped[int]
    sequence: Mapped[int]
    name: Mapped[str] = mapped_column(String(100))
    department_ids: Mapped[list[int]] = mapped_column(JSON)
    roster: Mapped[list[dict]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    evidence: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
