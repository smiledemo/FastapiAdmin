
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, String, Integer, Text, DateTime, Boolean
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, UserMixin, TenantMixin
from app.utils.datetime_utils import utc_now_naive, format_utc_datetime


class Skill(ModelMixin, UserMixin, TenantMixin):
    """Skill 元数据模型（内容存文件系统，索引存数据库）"""

    __tablename__: str = "skills"
    __table_args__ = (
        {"comment": "技能元数据表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True, comment="技能唯一标识（目录名）"
    )
    name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="技能名称（来自 SKILL.md frontmatter.name）"
    )
    description: Mapped[str] = mapped_column(
        Text, nullable=False, comment="技能描述（来自 SKILL.md frontmatter.description）"
    )
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="upload", index=True, comment="来源: builtin/upload/remote"
    )
    tool_dependencies: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, comment="依赖的内置工具名列表"
    )
    mcp_dependencies: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, comment="依赖的 MCP 服务名列表"
    )
    skill_dependencies: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, comment="依赖的其他 skill slug 列表"
    )
    dir_path: Mapped[str] = mapped_column(
        String(512), nullable=False, comment="共享技能目录路径（相对 Skill 数据根目录）"
    )
    version: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="技能版本（内置 skill 使用语义化版本）"
    )
    content_hash: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="技能目录内容哈希（内置 skill 安装时计算）"
    )
    share_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, comment="共享权限配置"
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, comment="是否启用"
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=utc_now_naive
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=utc_now_naive, onupdate=utc_now_naive
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "source_type": self.source_type,
            "tool_dependencies": self.tool_dependencies or [],
            "mcp_dependencies": self.mcp_dependencies or [],
            "skill_dependencies": self.skill_dependencies or [],
            "dir_path": self.dir_path,
            "version": self.version,
            "content_hash": self.content_hash,
            "share_config": self.share_config or {},
            "enabled": bool(self.enabled),
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }