# -*- coding: utf-8 -*-

from datetime import datetime
from sqlalchemy import String, Integer, Text, DateTime, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, UserMixin, TenantMixin


class KnowledgeBasesModel(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_bases表
    """
    __tablename__: str = 'knowledge_bases'
    __table_args__: dict[str, str] = {'comment': 'knowledge_bases'}
    __loader_options__: list[str] = ["created_by", "updated_by", "deleted_by"]

    kb_id: Mapped[str | None] = mapped_column(String(80), nullable=False, comment='知识库唯一 ID 编码')
    name: Mapped[str | None] = mapped_column(String(255), nullable=False, comment='知识库名称')
    kb_type: Mapped[str | None] = mapped_column(String(32), nullable=False, comment='知识库类型: milvus、dify')
    embedding_model_spec: Mapped[str | None] = mapped_column(String(512), nullable=True, comment='')
    llm_model_spec: Mapped[str | None] = mapped_column(String(512), nullable=True, comment='')
    query_params: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    additional_params: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    share_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    mindmap: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    mindmap_file_ids: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    mindmap_metadata: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    sample_questions: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment='')
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True, comment='')
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment='')
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment='')

