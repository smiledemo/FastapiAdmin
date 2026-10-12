

import os

from app.plugin.module_model_provider.model_provider.model import ModelProviderModel


def resolve_api_key(provider: ModelProviderModel) -> str | None:
    """解析 provider 的 API Key，优先直接配置，其次从环境变量读取。"""
    if provider.api_key:
        return provider.api_key
    if provider.api_key_env:
        return os.getenv(provider.api_key_env)
    return None