# -*- coding: utf-8 -*-

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field
from fastapi import Query
from app.core.validator import DateTimeStr
from datetime import datetime
from app.common.enums import QueueEnum
from app.core.base_params import BaseQueryParam, TenantByQueryParam, UserByQueryParam
from app.core.base_schema import BaseSchema, TenantBySchema, UserBySchema, UserIdSchema

class KnowledgeFilesCreateSchema(BaseModel):
    """
    知识文件新增模型
    """
    file_id: str = Field(default=..., description='文件唯一 ID')
    kb_id: str = Field(default=..., description='所属知识库 ID')
    parent_id: str | None = Field(default=None, description='父级文件 ID')
    filename: str = Field(default=..., description='文件名')
    original_filename: str | None = Field(default=None, description='原始文件名')
    file_type: str = Field(default=..., description='文件类型')
    path: str = Field(default=..., description='文件存储路径')
    minio_url: str | None = Field(default=None, description='MinIO 文件地址')
    markdown_file: str | None = Field(default=None, description='Markdown 文件路径')
    status: str = Field(default="0", description='文件处理状态')
    content_hash: str = Field(default=..., description='文件内容哈希')
    file_size: int = Field(default=..., description='文件大小（字节）')
    chunk_count: int = Field(default=..., description='分块数量')
    token_count: int = Field(default=..., description='Token 数量')
    content_type: str | None = Field(default=None, description='内容类型')
    processing_params: dict = Field(default=..., description='处理参数')
    is_folder: bool = Field(default=..., description='是否为文件夹')
    error_message: str | None = Field(default=None, description='处理错误信息')
    tenant_id: int = Field(default=..., description='租户ID')


class KnowledgeFilesUpdateSchema(KnowledgeFilesCreateSchema):
    """
    知识文件更新模型
    """
    ...


class KnowledgeFilesOutSchema(KnowledgeFilesCreateSchema, BaseSchema, UserIdSchema, TenantBySchema):
    """
    知识文件响应模型
    """
    model_config = ConfigDict(from_attributes=True)


@dataclass
class KnowledgeFilesQueryParam(BaseQueryParam, UserByQueryParam, TenantByQueryParam):
    """知识文件查询参数"""

    def __init__(
        self,
        file_id: str | None = Query(None, description="文件唯一 ID"),
        kb_id: str | None = Query(None, description="所属知识库 ID"),
        parent_id: str | None = Query(None, description="父级文件 ID"),
        filename: str | None = Query(None, description="文件名"),
        original_filename: str | None = Query(None, description="原始文件名"),
    ) -> None:
        # 模糊查询字段
        self.file_id = (QueueEnum.like.value, file_id)
        # 模糊查询字段
        self.kb_id = (QueueEnum.like.value, kb_id)
        # 模糊查询字段
        self.parent_id = (QueueEnum.like.value, parent_id)
        # 模糊查询字段
        self.filename = (QueueEnum.like.value, filename)
        # 模糊查询字段
        self.original_filename = (QueueEnum.like.value, original_filename)
        
