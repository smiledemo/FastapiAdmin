"""Agent Conversation 绑定的用户 Project。"""

from __future__ import annotations

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase


class Project(MappedBase):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("id", "uid", name="uq_projects_id_uid"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    uid: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    workdir_path: Mapped[str] = mapped_column(String(512), nullable=False)
    directory_mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
