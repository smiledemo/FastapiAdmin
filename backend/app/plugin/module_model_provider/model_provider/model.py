from tkinter import NO
from token import OP
from typing import Optional

from git import Tree
from pydantic import Json
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, Nullable, String
from app.core.base_model import ModelMixin, TenantMixin, UserMixin


class ModelProviderModel(ModelMixin, TenantMixin, UserMixin):
    """
    模型提供商管理实体类
    """

    __tablename__: str = "model_provider"
    __table_args__: dict[str, str] = {"comment": "模型供应商表"}

    provider_id: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, index=True, comment="供应商稳定表示"
    )
    display_name: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="展示名称"
    )
    provider_type: Mapped[str | None] = mapped_column(
        String(32), nullable=True, default="opanai", comment="供应商适配类型，默认openai"
    )

    default_protocal: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="默认协议，如openai_compatible"
    )
    base_url: Mapped[str] = mapped_column(
        String(500), nullable=False, comment="模型请求基础 URL"
    )
    models_endpoint: Mapped[str | None] = mapped_column(
        String(200), nullable=True, comment="聊天/通用模型列表端点"
    )
    embedding_base_url: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="Embedding 模型请求基础 URL"
    )
    embedding_models_endpoint: Mapped[str | None] = mapped_column(
        String(200), nullable=True, comment="Embedding 模型列表端点"
    )
    rerank_base_url: Mapped[str | None] = mapped_column(
        String(200), nullable=True, comment="Rerank 模型请求基础 URL"
    )
    rerank_models_endpoint: Mapped[str | None] = mapped_column(
        String(200), nullable=True, comment="Rerank 模型列表端点"
    )
    api_key_env: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="API Key 环境变量名"
    )
    api_key: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="直接配置的 API Key"
    )

    capabilities: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, comment="支持能力： chat/embedding/rerank"
    )
    enabled_models: Mapped[list[dict]] = mapped_column(
        JSON, nullable=False, default=list, comment="已启用模型配置对象"
    )
    headers_json: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, comment="额外请求头"
    )
    extra_json: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, comment="扩展配置"
    )

    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True, comment="供应商是否启用"
    )
    is_builtin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否内置"
    )

class ModelsManagerModel(ModelMixin, TenantMixin, UserMixin):
    """
    模型供应商对应的模型配置
    """
    
    __tablename__: str = "model_provider_models"
    __table_args__: dict[str, str] = {"comment": "模型供应商对应的模型配置表"}

    model_id: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, index=True, comment="模型配置稳定表示"
    )

    model_provider_id: Mapped[str] = mapped_column(
        String(200), nullable=False, comment="模型供应商id"
    )

    display_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="模型展示名称" 
    )

    model_type: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="模型类型"
    )

    protocol_override: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="协议覆盖"
    )

    base_url_override: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="base url 覆盖"
    )

    dimension: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="维度"
    )

    batch_size: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="batch size"
    )

    source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="manual", comment="来源：manual/auto 等"
    )

    context_length: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="上下文长度"
    )

    supported_parameters: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, comment="支持的参数列表"
    )

    extra: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, comment="额外信息"
    )

    request_body_overrides: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, comment="请求体信息"
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, comment="是否启用"
    )