
from tkinter import NO

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from app.common.enums import QueueEnum
from app.core.base_schema import BaseSchema, TenantBySchema, UserBySchema


class ModelProViderCreateSchema(BaseModel):
    """模型供应商创建实体"""

    provider_id: str = Field(..., max_length=100, description="模型供应商稳定表示")
    display_name: str = Field(..., max_length=100, description="模型供应商展示名称")
    provider_type: str = Field(default="openai", max_length=32, description="供应商适配类型，默认openai")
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

    # 开启让 Pydantic 模型可以直接从 ORM 对象（如数据库模型）读取数据，自动赋值给字段
    model_config = ConfigDict(from_attributes=True)

class ModelProviderUpdateSchema(ModelProViderCreateSchema):
    """模型供应商更新实体"""
    model_config = ConfigDict(from_attributes=True)

class ModelProviderOutSchema(ModelProViderCreateSchema, BaseSchema):
    """模型供应商管理响应"""

    model_config = ConfigDict(
        arbitrary_types_allowed=True,  # 允许任意类型（如自定义类,模型里出现了不是 Python 基础类型的字段）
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

class ModelsManagerCreateSchema(BaseModel):
    """模型供应商对应的模型创建实体"""

    model_id: str = Field(..., max_length=100, description="模型管理稳定表示")
    model_provider_id: str = Field(..., description="模型供应商id")
    display_name: str | None = Field(default=None, max_length=100, description="模型展示名称")
    model_type: str = Field(..., max_length=50, description="模型类型")
    protocol_override: str | None = Field(default=None, max_length=100, description="协议覆盖")
    base_url_override: str | None = Field(default=None, max_length=100, description="base url 覆盖")
    dimension: int | None = Field(default=None, description="维度")
    batch_size: int | None = Field(default=None, description="batch size")

    model_config = ConfigDict(from_attributes=True)

class ModelsManagerUpdateSchema(ModelsManagerCreateSchema):
    """模型管理更新实体"""
    model_config = ConfigDict(from_attributes=True)

class ModelsManagerOutSchema(ModelsManagerCreateSchema, BaseSchema):
    """模型管理响应"""
    provider_type: str | None = Field(default=None, description="供应商类型")
    base_url: str | None = Field(default=None, description="base_url")
    api_key: str | None = Field(default=None, description="api_key")
    request_body_overrides: dict | None = Field(default=None, description="request_body_overrides")
    model_config = ConfigDict(from_attributes=True)

class ModelsManagerQueryParam:
    """模型供应商对应的模型管理查询参数"""
    def __init__(
            self,
            model_provider_id: str | None = Query(None, description="模型供应商id"),
            display_name: str | None = Query(None, description="模型供应商对应的模型展示名称")
    ) -> None:
        self.model_provider_id = (QueueEnum.eq.value, model_provider_id)
        # 模糊查询字段
        self.display_name = (QueueEnum.like.value, display_name)
