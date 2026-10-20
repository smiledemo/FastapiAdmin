
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import Index, UniqueConstraint, String, Integer, Text, Boolean, JSON, DateTime

from app.core.base_model import ModelMixin, TenantMixin, UserMixin
from app.utils.datetime_utils import utc_now

class KnowledgeGraphEntity(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_graph_entities表
    """

    __tablename__: str = "knowledge_graph_entities"
    __table_args__ = (
        UniqueConstraint("entity_id", name="uq_knowledge_graph_entities_entity_id"),
        UniqueConstraint("kb_id", "normalized_name", "label", name="uq_knowledge_graph_entities_identity"),
        Index("ix_knowledge_graph_entities_kb_id", "kb_id"),
        Index("ix_knowledge_graph_entities_vector_pending", "kb_id", "vector_status", "vector_next_retry_at"),
        {"comment": "知识图谱实体表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=False, comment="实体唯一 ID 编码")
    kb_id: Mapped[str | None] = mapped_column(String(80),  nullable=False, comment="所属知识库 ID")
    normalized_name: Mapped[str | None] = mapped_column(String(512), nullable=False, comment="归一化后的实体名称")
    label: Mapped[str | None] = mapped_column(String(128), nullable=False, comment="实体标签/类型")
    name: Mapped[str | None] = mapped_column(String(512), nullable=False, comment="实体名称")
    attributes: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="实体属性")
    vector_status: Mapped[str | None] = mapped_column(
        String(16), nullable=False, default="pending", comment="向量化状态: pending、processing、success、failed"
    )
    vector_attempt_count: Mapped[int | None] = mapped_column(Integer, nullable=False, default=0, comment="向量化尝试次数")
    vector_last_error: Mapped[str | None] = mapped_column(Text, nullable=True, comment="向量化最后一次错误信息")
    vector_next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="向量化下次重试时间"
    )
    vector_locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="向量化锁定截止时间"
    )
    vector_lock_token: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="向量化锁令牌")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, comment="更新时间"
    )


class KnowledgeGraphEntityMention(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_graph_entity_mentions表
    """

    __tablename__: str = "knowledge_graph_entity_mentions"
    __table_args__ = (
        UniqueConstraint("entity_id", "chunk_id", name="uq_knowledge_graph_entity_mentions_entity_chunk"),
        Index("ix_knowledge_graph_entity_mentions_kb_id", "kb_id"),
        Index("ix_knowledge_graph_entity_mentions_file_id", "file_id"),
        Index("ix_knowledge_graph_entity_mentions_chunk_id", "chunk_id"),
        {"comment": "知识图谱实体在 chunk 中的引用表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    entity_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=False,
        comment="实体 ID",
    )
    kb_id: Mapped[str | None] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    file_id: Mapped[str | None] = mapped_column(
        String(64), nullable=False, comment="所属文件 ID"
    )
    chunk_id: Mapped[str | None] = mapped_column(
        String(128), nullable=False, comment="所属分块 ID"
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )


class KnowledgeGraphTriple(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_graph_triples表
    """

    __tablename__: str = "knowledge_graph_triples"
    __table_args__ = (
        UniqueConstraint("triple_id", name="uq_knowledge_graph_triples_triple_id"),
        Index("ix_knowledge_graph_triples_kb_id", "kb_id"),
        Index("ix_knowledge_graph_triples_vector_pending", "kb_id", "vector_status", "vector_next_retry_at"),
        {"comment": "知识图谱三元组表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    triple_id: Mapped[str | None] = mapped_column(String(64), nullable=False, comment="三元组唯一 ID 编码")
    kb_id: Mapped[str | None] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    source_entity_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=False,
        comment="源实体 ID",
    )
    target_entity_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=False,
        comment="目标实体 ID",
    )
    relation_type: Mapped[str | None] = mapped_column(String(256), nullable=False, comment="关系类型")
    content: Mapped[str | None] = mapped_column(Text, nullable=False, comment="三元组内容")
    vector_status: Mapped[str | None] = mapped_column(
        String(16), nullable=False, default="pending", comment="向量化状态: pending、processing、success、failed"
    )
    vector_attempt_count: Mapped[int | None] = mapped_column(Integer, nullable=False, default=0, comment="向量化尝试次数")
    vector_last_error: Mapped[str | None] = mapped_column(Text, nullable=True, comment="向量化最后一次错误信息")
    vector_next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="向量化下次重试时间"
    )
    vector_locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="向量化锁定截止时间"
    )
    vector_lock_token: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="向量化锁令牌")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, comment="更新时间"
    )


class KnowledgeGraphTripleMention(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_graph_triple_mentions表
    """

    __tablename__: str = "knowledge_graph_triple_mentions"
    __table_args__ = (
        UniqueConstraint("triple_id", "chunk_id", name="uq_knowledge_graph_triple_mentions_triple_chunk"),
        Index("ix_knowledge_graph_triple_mentions_kb_id", "kb_id"),
        Index("ix_knowledge_graph_triple_mentions_file_id", "file_id"),
        Index("ix_knowledge_graph_triple_mentions_chunk_id", "chunk_id"),
        {"comment": "知识图谱三元组在 chunk 中的引用表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键 ID")
    triple_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=False,
        comment="三元组 ID",
    )
    kb_id: Mapped[str | None] = mapped_column(
        String(80), nullable=False, comment="所属知识库 ID"
    )
    file_id: Mapped[str | None] = mapped_column(
        String(64), nullable=False, comment="所属文件 ID"
    )
    chunk_id: Mapped[str | None] = mapped_column(
        String(128), nullable=False, comment="所属分块 ID"
    )
    text: Mapped[str | None] = mapped_column(Text, nullable=True, comment="引用文本")
    extractor_type: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="抽取器类型")
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utc_now, comment="创建时间"
    )
