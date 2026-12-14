from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow
from .review_model import AssessmentEvent as AssessmentEvent
from .review_model import AssessmentIssue as AssessmentIssue
from .review_model import AssessmentMetric as AssessmentMetric


class Standard(HospitalRow):
    __tablename__ = "hospital_assessment_standard"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_assess_standard_tenant"),
        UniqueConstraint("tenant_id", "business_type", "version", name="uq_assess_standard_version"),
    )

    business_type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(150))
    version: Mapped[str] = mapped_column(String(80))
    source_name: Mapped[str] = mapped_column(String(200))
    source_sha256: Mapped[str] = mapped_column(String(64))
    source_note: Mapped[str] = mapped_column(String(500))
    diagnostics: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    released_at: Mapped[datetime | None] = mapped_column(DateTime)
    release_note: Mapped[str | None] = mapped_column(String(500))


class StandardNode(HospitalRow):
    __tablename__ = "hospital_assessment_node"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "standard_id"], ["hospital_assessment_standard.tenant_id", "hospital_assessment_standard.id"]),
        UniqueConstraint("standard_id", "key", name="uq_assess_node_key"),
        Index("ix_assess_node_tree", "tenant_id", "standard_id", "parent_key", "position"),
    )

    standard_id: Mapped[int]
    key: Mapped[str] = mapped_column(String(80))
    parent_key: Mapped[str | None] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(Text)
    actionable: Mapped[bool]
    position: Mapped[int]
    source: Mapped[dict] = mapped_column(JSON)


class AssessmentProject(HospitalRow):
    __tablename__ = "hospital_assessment_project"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "standard_id"], ["hospital_assessment_standard.tenant_id", "hospital_assessment_standard.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_assess_project_tenant"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_assess_project_request"),
    )

    standard_id: Mapped[int]
    resource_id: Mapped[int] = mapped_column(ForeignKey("hospital_resource.id"), unique=True)
    trial: Mapped[bool]
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class AssessmentRound(HospitalRow):
    __tablename__ = "hospital_assessment_round"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["hospital_assessment_project.tenant_id", "hospital_assessment_project.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_assess_round_tenant"),
        UniqueConstraint("project_id", "number", name="uq_assess_round_number"),
        UniqueConstraint("project_id", "request_key", name="uq_assess_round_request"),
    )

    project_id: Mapped[int]
    number: Mapped[int]
    cutoff: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(server_default=text("0"))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id", name="fk_assess_round_reviewer"))
    mode: Mapped[str] = mapped_column(String(16), server_default="blank")
    source_round_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_assessment_round.id", name="fk_assess_round_source"))
    scope_node_ids: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True))
    request_key: Mapped[str | None] = mapped_column(String(128))
    request_digest: Mapped[str | None] = mapped_column(String(64))


class RoundItem(HospitalRow):
    __tablename__ = "hospital_assessment_item"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "round_id"], ["hospital_assessment_round.tenant_id", "hospital_assessment_round.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_assess_item_tenant"),
        UniqueConstraint("round_id", "node_id", name="uq_assess_round_item"),
    )

    round_id: Mapped[int]
    node_id: Mapped[int] = mapped_column(ForeignKey("hospital_assessment_node.id"))
    revision: Mapped[int]
    workflow_state: Mapped[str] = mapped_column(String(24), server_default="draft")
    responsibilities: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    conclusion: Mapped[str | None] = mapped_column(String(24))
    conclusion_note: Mapped[str | None] = mapped_column(String(500))
    concluded_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    concluded_at: Mapped[datetime | None] = mapped_column(DateTime)


class MaterialRequirement(HospitalRow):
    __tablename__ = "hospital_assessment_material"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "item_id"], ["hospital_assessment_item.tenant_id", "hospital_assessment_item.id"]),
        Index("ix_assess_material_item", "tenant_id", "item_id", "id"),
    )

    item_id: Mapped[int]
    title: Mapped[str] = mapped_column(String(150))
    choice_group: Mapped[str | None] = mapped_column(String(80))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    campus_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_campus.id"))


class AssessmentReminder(HospitalRow):
    __tablename__ = "hospital_assessment_reminder"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "item_id"], ["hospital_assessment_item.tenant_id", "hospital_assessment_item.id"]),
        UniqueConstraint("item_id", "actor_id", "recipient_id", "request_key", name="uq_assess_reminder_delivery"),
        Index("ix_assess_reminder_recipient", "tenant_id", "recipient_id", "id"),
    )

    item_id: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    recipient_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(250))
    request_key: Mapped[str] = mapped_column(String(128))
    delivered_at: Mapped[datetime] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
