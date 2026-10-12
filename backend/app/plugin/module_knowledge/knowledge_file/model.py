# -*- coding: utf-8 -*-

from datetime import datetime
from sqlalchemy import JSON, BigInteger, String, Integer, Text, DateTime, Boolean, UniqueConstraint, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, UserMixin, TenantMixin
from app.utils.datetime_utils import utc_now


class KnowledgeFilesModel(ModelMixin, UserMixin, TenantMixin):
    """知识文件模型"""

    __tablename__: str = "knowledge_files"
    __table_args__ = (
        UniqueConstraint("file_id", name="uq_knowledge_files_file_id"),
        {"comment": "知识文件表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True, comment="文件唯一 ID")
    kb_id: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        index=True,
        comment="所属知识库 ID",
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        comment="父级文件 ID",
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False, comment="文件名")
    original_filename: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="原始文件名")
    file_type: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="文件类型")
    path: Mapped[str | None] = mapped_column(String(1024), nullable=True, comment="文件存储路径")
    minio_url: Mapped[str | None] = mapped_column(String(1024), nullable=True, comment="MinIO 文件地址")
    markdown_file: Mapped[str | None] = mapped_column(String(1024), nullable=True, comment="Markdown 文件路径")
    status: Mapped[str | None] = mapped_column(
        String(32), nullable=True, default="uploaded", index=True, comment="文件处理状态"
    )
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True, comment="文件内容哈希")
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="文件大小（字节）")
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0, comment="分块数量")
    token_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=0, comment="Token 数量")
    content_type: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="内容类型")
    processing_params: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="处理参数")
    is_folder: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False, comment="是否为文件夹")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="处理错误信息")
    processing_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    processing_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=utc_now)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=utc_now, onupdate=utc_now
    )
