# -*- coding: utf-8 -*-

from datetime import datetime
from sqlalchemy import JSON, String, Integer, Text, DateTime, Boolean
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, UserMixin, TenantMixin


class KnowledgeBasesModel(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_bases表
    """

    __tablename__: str = "knowledge_bases"
    __table_args__: dict[str, str] = {"comment": "knowledge_bases"}

    kb_id: Mapped[str | None] = mapped_column(String(80), nullable=False, comment="知识库唯一 ID 编码")
    name: Mapped[str | None] = mapped_column(String(255), nullable=False, comment="知识库名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=False, comment="知识库描述")
    kb_type: Mapped[str | None] = mapped_column(String(32), nullable=False, comment="知识库类型: milvus、dify")
    embedding_model_spec: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="嵌入模型标识")
    llm_model_spec: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="语言模型标识")
    query_params: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="检索参数")
    additional_params: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="附加参数")
    share_config: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="共享设置（已废弃，共享权限改由 knowledge_base_share 表维护）")
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True, comment="是否发布到知识库广场")
    mindmap: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="思维导图")
    mindmap_file_ids: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="思维导图文件ids")
    mindmap_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="思维导图元数据")
    sample_questions: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="示例问题")
