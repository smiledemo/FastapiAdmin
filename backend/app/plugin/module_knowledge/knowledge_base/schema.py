# -*- coding: utf-8 -*-

from pydantic import BaseModel, ConfigDict, Field
from fastapi import Query
from datetime import datetime
from app.common.enums import QueueEnum
from app.core.base_schema import BaseSchema, UserBySchema

class KnowledgeBasesCreateSchema(BaseModel):
    """
    knowledge_bases新增模型
    """
    kb_id: str = Field(default=..., description='')
    name: str = Field(default=..., description='')
    description: str | None = Field(default=None, max_length=255, description='')
    kb_type: str = Field(default=..., description='')
    embedding_model_spec: str = Field(default=..., description='')
    llm_model_spec: str = Field(default=..., description='')
    query_params: dict = Field(default=..., description='')
    additional_params: dict = Field(default=..., description='')
    share_config: dict = Field(default=..., description='')
    mindmap: dict = Field(default=..., description='')
    mindmap_file_ids: dict = Field(default=..., description='')
    mindmap_metadata: dict = Field(default=..., description='')
    sample_questions: dict = Field(default=..., description='')
    created_by: str = Field(default=..., description='')
    created_at: datetime = Field(default=..., description='')
    updated_at: datetime = Field(default=..., description='')


class KnowledgeBasesUpdateSchema(KnowledgeBasesCreateSchema):
    """
    knowledge_bases更新模型
    """
    ...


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
        created_by: str | None = Query(None, description=""),
        query_params: dict | None = Query(None, description=""),
        additional_params: dict | None = Query(None, description=""),
        share_config: dict | None = Query(None, description=""),
        mindmap: dict | None = Query(None, description=""),
        mindmap_file_ids: dict | None = Query(None, description=""),
        mindmap_metadata: dict | None = Query(None, description=""),
        sample_questions: dict | None = Query(None, description=""),
        created_at: datetime | None = Query(None, description=""),
        updated_at: datetime | None = Query(None, description=""),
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
        # 精确查询字段
        if query_params is not None:
            self.query_params = (QueueEnum.eq.value, query_params)
        # 精确查询字段
        if additional_params is not None:
            self.additional_params = (QueueEnum.eq.value, additional_params)
        # 精确查询字段
        if share_config is not None:
            self.share_config = (QueueEnum.eq.value, share_config)
        # 精确查询字段
        if mindmap is not None:
            self.mindmap = (QueueEnum.eq.value, mindmap)
        # 精确查询字段
        if mindmap_file_ids is not None:
            self.mindmap_file_ids = (QueueEnum.eq.value, mindmap_file_ids)
        # 精确查询字段
        if mindmap_metadata is not None:
            self.mindmap_metadata = (QueueEnum.eq.value, mindmap_metadata)
        # 精确查询字段
        if sample_questions is not None:
            self.sample_questions = (QueueEnum.eq.value, sample_questions)
        # 模糊查询字段
        self.created_by = (QueueEnum.like.value, created_by)
        # 精确查询字段
        if created_at is not None:
            self.created_at = (QueueEnum.eq.value, created_at)
        # 精确查询字段
        if updated_at is not None:
            self.updated_at = (QueueEnum.eq.value, updated_at)
