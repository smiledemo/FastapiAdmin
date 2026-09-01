# -*- coding: utf-8 -*-

from sqlalchemy import String, Integer, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, UserMixin, TenantMixin


class KnowledgeShareModel(ModelMixin, UserMixin, TenantMixin):
    """
    知识库共享权限表：统一维护知识库的读/管理共享关系

    存储采用规范化设计——每个授权目标（部门/用户）一行，便于反查与关联查询。
    - access_level=global：dept_id、user_uid 均为空，每个 (kb_id, scope) 仅一行
    - access_level=department：dept_id 有值，每个共享部门一行
    - access_level=user：user_uid 有值，每个共享用户一行
    """

    __tablename__: str = "knowledge_base_share"
    __table_args__ = (
        Index("ix_kb_scope", "kb_id", "scope"),
        Index("ix_kb_share_dept", "dept_id"),
        Index("ix_kb_share_user", "user_uid"),
        {"comment": "知识库共享权限表"},
    )

    kb_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
        comment="知识库主键ID",
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False, comment="权限范围: read/manage")
    access_level: Mapped[str] = mapped_column(String(16), nullable=False, default="global", comment="共享等级: global/department/user")
    dept_id: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="共享部门ID（access_level=department 时有值）")
    user_uid: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="共享用户标识（access_level=user 时有值）")
