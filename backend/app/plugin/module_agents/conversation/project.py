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


class ProjectDetails(MappedBase):
    """Project 展示信息独立存储，兼容现有 projects 表结构。"""

    __tablename__ = "agent_project_details"

    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    creation_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
