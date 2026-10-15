
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from app.common.enums import QueueEnum
from app.core.base_schema import BaseSchema, UserBySchema
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission


class KnowledgeBasesCreateSchema(BaseModel):
    """
    knowledge_bases新增知识库基础信息
    """

    kb_id: str = Field(default=None, description="")
    name: str = Field(default=..., description="")
    description: str | None = Field(default=None, description="")
    kb_type: str = Field(default=..., description="")
    embedding_model_spec: str = Field(default=..., description="")
    llm_model_spec: str | None = Field(default=None, description="")
    query_params: dict = Field(default=None, description="")
    additional_params: dict = Field(default=None, description="")
    is_published: bool = Field(default=False, description="是否发布到知识库广场")
    mindmap: dict | None = Field(default=None, description="")
    mindmap_file_ids: dict | None = Field(default=None, description="")
    mindmap_metadata: dict | None = Field(default=None, description="")
    sample_questions: dict | None = Field(default=None, description="")


class KnowledgeBasesUpdateSchema(BaseModel):
    """
    knowledge_bases更新知识库基础信息
    """

    kb_id: str = Field(default=None, description="")
    name: str = Field(default=None, description="")
    description: str | None = Field(default=None, description="")
    kb_type: str = Field(default=None, description="")
    embedding_model_spec: str = Field(default=None, description="")
    llm_model_spec: str | None = Field(default=None, description="")
    query_params: dict = Field(default=None, description="")
    additional_params: dict = Field(default=None, description="")
    is_published: bool = Field(default=False, description="是否发布到知识库广场")
    mindmap: dict | None = Field(default=None, description="")
    mindmap_file_ids: dict | None = Field(default=None, description="")
    mindmap_metadata: dict | None = Field(default=None, description="")
    sample_questions: dict | None = Field(default=None, description="")


class ChunkParserConfigSchema(BaseModel):
    """用户可维护的分块参数。"""

    chunk_token_num: int = Field(default=512, ge=50, le=4096)
    overlapped_percent: int = Field(default=0, ge=0, le=30)
    delimiter: str = Field(default="\\n", min_length=1, max_length=100)
    language: Literal["Chinese", "English"] = "Chinese"


class ManualIndexConfigSchema(BaseModel):
    """知识库级手动入库配置。传 null 表示清空配置。"""

    chunk_preset_id: Literal["general", "qa", "book", "laws", "semantic", "separator"] = "general"
    chunk_parser_config: ChunkParserConfigSchema = Field(default_factory=ChunkParserConfigSchema)


class ManualIndexConfigUpdateSchema(BaseModel):
    manual_index_config: ManualIndexConfigSchema | None = None


class KnowledgeQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=10_000)
    meta: dict[str, Any] = Field(default_factory=dict)


class KnowledgeBasesOutSchema(KnowledgeBasesCreateSchema, BaseSchema, UserBySchema):
    """
    knowledge_bases响应模型
    """

    model_config = ConfigDict(from_attributes=True)


class KnowledgeBasesQueryParam:
    """knowledge_bases查询参数"""

    def __init__(
        self,
        kb_id: str | None = Query(None, description=""),
        name: str | None = Query(None, description=""),
        kb_type: str | None = Query(None, description=""),
        embedding_model_spec: str | None = Query(None, description=""),
        llm_model_spec: str | None = Query(None, description=""),
        is_published: bool | None = Query(None, description="是否发布到知识库广场"),
    ) -> None:
        # 模糊查询字段
        self.kb_id = (QueueEnum.like.value, kb_id)
        # 模糊查询字段
        self.name = (QueueEnum.like.value, name)
        # 模糊查询字段
        self.kb_type = (QueueEnum.like.value, kb_type)
        # 模糊查询字段
        self.embedding_model_spec = (QueueEnum.like.value, embedding_model_spec)
        # 模糊查询字段
        self.llm_model_spec = (QueueEnum.like.value, llm_model_spec)
        self.is_published = is_published

@dataclass(frozen=True, slots=True)
class KnowledgeBaseSummary:
    """知识库列表、权限过滤与资源选择共用的内部摘要。"""

    kb_id: str
    name: str
    description: str | None
    kb_type: str
    embedding_model_spec: str | None
    llm_model_spec: str | None
    query_params: dict[str, Any]
    additional_params: dict[str, Any]
    share_config: dict[str, Any]
    created_by: str | None
    created_time: datetime | None
    file_count: int = 0
    folder_count: int = 0
    row_count: int = 0
    total_size: int = 0
    chunk_count: int = 0
    token_count: int = 0
    pending_parse_count: int = 0
    pending_index_count: int = 0
    processing_count: int = 0
    effective_permission: ResourcePermission | None = None

    @property
    def can_manage(self) -> bool:
        """返回当前调用者是否拥有管理权限。"""
        return self.effective_permission == ResourcePermission.MANAGE

@dataclass(frozen=True, slots=True)
class KnowledgeBaseDetail(KnowledgeBaseSummary):
    """知识库详情读取模型，在摘要基础上增加详情页字段。"""

    mindmap: dict[str, Any] | None = None
    sample_questions: tuple[str, ...] = ()
    files: dict[str, dict[str, Any]] | None = None
    files_truncated: bool = False
    files_page_size: int | None = None
