"""Private knowledge workspace preferences."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class KnowledgeFavorite(HospitalRow):
    __tablename__ = "hospital_knowledge_favorite"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "entry_id", name="uq_hospital_knowledge_favorite"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    entry_id: Mapped[int] = mapped_column(ForeignKey("hospital_assessment_event.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class KnowledgeSubscription(HospitalRow):
    __tablename__ = "hospital_knowledge_subscription"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["hospital_assessment_project.tenant_id", "hospital_assessment_project.id"]),
        UniqueConstraint("tenant_id", "user_id", "project_id", name="uq_hospital_knowledge_subscription"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    project_id: Mapped[int]
    after_revision: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime)


class KnowledgeSavedSearch(HospitalRow):
    __tablename__ = "hospital_knowledge_saved_search"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "name_key", name="uq_hospital_knowledge_saved_search"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    name: Mapped[str] = mapped_column(String(60))
    name_key: Mapped[str] = mapped_column(String(180))
    filters: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)
