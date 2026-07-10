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
    description: str | None = Field(default=None, description='')
    kb_type: str = Field(default=..., description='')
    embedding_model_spec: str = Field(default=..., description='')
    llm_model_spec: str = Field(default=None, description='')
    query_params: dict = Field(default=None, description='')
    additional_params: dict = Field(default=None, description='')
    share_config: dict = Field(default=None, description='')
    mindmap: dict = Field(default=None, description='')
    mindmap_file_ids: dict = Field(default=None, description='')
    mindmap_metadata: dict = Field(default=None, description='')
    sample_questions: dict = Field(default=None, description='')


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
        
