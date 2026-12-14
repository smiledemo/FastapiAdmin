from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase


class HospitalRow(MappedBase):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("platform_tenant.id"), index=True)


class Campus(HospitalRow):
    __tablename__ = "hospital_campus"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_hospital_campus_code"),)

    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Organisation(HospitalRow):
    """Additional attributes for the platform department tree."""

    __tablename__ = "hospital_organisation"
    __table_args__ = (UniqueConstraint("tenant_id", "dept_id", name="uq_hospital_organisation_dept"),)

    dept_id: Mapped[int] = mapped_column(ForeignKey("sys_dept.id"))
    kind: Mapped[str] = mapped_column(String(24))


class BusinessUnit(HospitalRow):
    __tablename__ = "hospital_business_unit"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_hospital_unit_code"),)

    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(24))
    campus_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_campus.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class UnitDepartment(HospitalRow):
    __tablename__ = "hospital_unit_department"
    __table_args__ = (UniqueConstraint("unit_id", "dept_id", name="uq_hospital_unit_dept"),)

    unit_id: Mapped[int] = mapped_column(ForeignKey("hospital_business_unit.id"))
    dept_id: Mapped[int] = mapped_column(ForeignKey("sys_dept.id"))


class Appointment(HospitalRow):
    __tablename__ = "hospital_appointment"

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"), index=True)
    dept_id: Mapped[int] = mapped_column(ForeignKey("sys_dept.id"))
    campus_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_campus.id"))
    post: Mapped[str] = mapped_column(String(64))
    is_primary: Mapped[bool] = mapped_column(Boolean)
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class HospitalRole(HospitalRow):
    __tablename__ = "hospital_role"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_hospital_role_code"),)

    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(100))
    actions: Mapped[list[str]] = mapped_column(JSON)


class Grant(HospitalRow):
    __tablename__ = "hospital_grant"

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"), index=True)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_appointment.id"))
    role_id: Mapped[int] = mapped_column(ForeignKey("hospital_role.id"))
    action: Mapped[str | None] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(24))
    scope_id: Mapped[int | None] = mapped_column(Integer)
    effect: Mapped[str] = mapped_column(String(8))
    max_classification: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(250))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class Resource(HospitalRow):
    """Authorization attributes for a specific business object version."""

    __tablename__ = "hospital_resource"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", "key", name="uq_hospital_resource_key"),)

    kind: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(150))
    owner_dept_id: Mapped[int] = mapped_column(ForeignKey("sys_dept.id"), index=True)
    campus_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_campus.id"))
    classification: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))


class ResourceCampus(HospitalRow):
    __tablename__ = "hospital_resource_campus"
    __table_args__ = (UniqueConstraint("resource_id", "campus_id", name="uq_hospital_resource_campus"),)

    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"))
    campus_id: Mapped[int] = mapped_column(ForeignKey("hospital_campus.id"))


class GrantRequest(HospitalRow):
    __tablename__ = "hospital_grant_request"

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"))
    action: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(250))
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_reason: Mapped[str | None] = mapped_column(String(250))
    grant_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_grant.id"), unique=True)


class Audit(HospitalRow):
    __tablename__ = "hospital_audit"

    actor_id: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    action: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
