

from sqlalchemy import Index, UniqueConstraint, String, Integer, Text, Boolean, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, TenantMixin, UserMixin

class KnowledgeChunk(ModelMixin, UserMixin, TenantMixin):
    """
    knowledge_chunks表
    """

    __tablename__: str = "knowledge_chunks"
    __table_args__: dict[str, str] = {"comment": "知识库 Chunk 表"}

    chunk_id: Mapped[str] = mapped_column(String(128), nullable=False, comment="Chunk 唯一 ID")
    file_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="所属文件 ID",
    )
    kb_id: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        index=True,
        comment="所属知识库 ID",
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="Chunk 在文件中的序号")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="Chunk 文本内容")
    start_char_pos: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="起始字符位置")
    end_char_pos: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="结束字符位置")
    start_token_pos: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="起始 token 位置")
    end_token_pos: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="结束 token 位置")
    graph_structure_indexed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True, comment="图结构是否已索引"
    )
    graph_indexed: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, default=False, index=True, comment="图是否已索引"
    )
    graph_extraction_details: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: {"status": "pending", "attempt_count": 0},
        comment="图抽取详情",
    )
    ent_ids: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="实体 ID 列表")
    tags: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="标签")
    extraction_result: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="抽取结果")