
from tkinter import NO

from fastapi import Query
from openai import BaseModel
from pydantic import ConfigDict, Field

from backend.app.common.enums import QueueEnum
from backend.app.core.base_schema import BaseSchema, TenantBySchema, UserBySchema


class ModelProViderCreateSchema(BaseModel):
    """模型供应商创建实体"""

    provider_id: str = Field(..., max_length=100, description="模型供应商稳定表示")
    display_name: str = Field(..., max_length=100, description="模型供应商展示名称")
    provider_type: str = Field(..., default="openai", max_length=32, description="供应商适配类型，默认openai")
    base_url: str = Field(..., max_length=500, description="模型请求基础 URL")
    api_key_env: str | None = Field(default=None, description="API Key 环境变量名")
    api_key: str | None = Field(default=None, description="API Key")
    models_endpoint: str | None = Field(default=None, description="聊天/通用模型列表端点")
    embedding_base_url: str | None = Field(default=None, description="Embedding 模型请求基础 URL")
    embedding_models_endpoint: str | None = Field(default=None, description="Embedding 模型列表端点")
    rerank_base_url: str | None = Field(default=None, description="Rerank 模型请求基础 URL")
    rerank_models_endpoint: str | None = Field(default=None, description="Rerank 模型列表端点")
    capabilities: list[str] = Field(..., description="支持能力： chat/embedding/rerank")
    is_enabled: bool = Field(default=True, description="供应商是否启用")
    headers_json: dict | None = Field(default=None, description="额外请求头")
    extra_json: dict | None = Field(default=None, description="扩展配置")

    model_config = ConfigDict(from_attributes=True)

class ModelProviderUpdateSchema(ModelProViderCreateSchema):
    """模型供应商更新实体"""
    model_config = ConfigDict(from_attributes=True)

class ModelProviderOutSchema(ModelProViderCreateSchema, BaseSchema, UserBySchema, TenantBySchema):
    """模型供应商管理响应"""

    model_config = ConfigDict(
        arbitrary_types_allowed=True,  # 允许任意类型（如自定义类）
        from_attributes=True           # ORM对象 → Pydantic 自动转换
    )

class ModelProviderQueryParam:
    """模型供应商管理查询参数"""

    def __init__(
            self,
            display_name: str | None = Query(None, description="模型供应商展示名称")
    ) -> None:
        # 模糊查询字段
        self.display_name = (QueueEnum.like.value, display_name)