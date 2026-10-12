
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from app.core.database import async_db_session
from dataclasses import dataclass, field
from app.core.base_schema import AuthSchema
from app.core.base_crud import CRUDBase
from app.core.exceptions import CustomException
from app.plugin.module_model_provider.model_provider.model import ModelProviderModel, ModelsManagerModel
from app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderUpdateSchema, ModelsManagerCreateSchema, ModelsManagerUpdateSchema
from app.plugin.module_model_provider.model_provider.utils import resolve_api_key


class ModelProviderCRUD(CRUDBase[ModelProviderModel, ModelProViderCreateSchema, ModelProviderUpdateSchema]):
    """模型供应商管理数据层"""

    def __init__(self, auth: AuthSchema) -> None:
        """
        初始化模型供应商数据层

        参数：
        - auth（AuthSchema）：认证信息模型（含 DB 会话等上下文）

        返回：
        - None
        """
        self.auth = auth
        super().__init__(model=ModelProviderModel, auth=auth)

    async def get_list_crud(
            self,
            search: dict | None = None,
            order_by: list[dict[str, str]] | None = None,
            preload: list[str | Any] | None = None,
    ) -> Sequence[ModelProviderModel]:
        """
        获取模型提供商列表

        参数：
        - search（dict | None）：查询参数对象
        - order_by（list[dict[str, str]] | None)：排序参数列表
        - preload（list[str | Any] | None）：预加载关系，未提供时使用模型默认项

        返回：
        - Sequence[ModelProviderModel]：模型提供商列表
        """
        return await self.list(
            search=search,
            order_by=order_by,
            preload=preload,
        )
    
    async def get_by_id_crud(
        self,
        id: int,
        preload: list[str | Any] | None = None
    ) -> ModelProviderModel | None:
        """
        根据ID获取模型供应商详细信息

        参数：
        - id（int）：模型供应商id
        - preload (list[str | Any] | None): 预加载关系，未提供时使用模型默认项

        响应：
        - ModelProviderModel | None：模型供应商信息，不存在则返回None
        """
        return await self.get(
            id=id,
            preload=preload
        )
    
    async def get_by_provider_id_crud(
            self,
            provider_id: str,
            preload: list[str | Any] | None = None 
    ) -> ModelProviderOutSchema | None:
        """
        根据模型供应商稳定表示查询供应商信息

        参数:
        - provider_id(str): 模型供应商稳定表示
        - preload(list[str | Any] | None): 预加载关系，未提供时使用模型默认项

        响应:
        - ModelProviderOutSchema | None: 模型供应商信息，不存在则返回None
        """
        return await self.get(
            preload=preload,
            provider_id=provider_id)
    

class ModelsManagerCRUD(CRUDBase[ModelsManagerModel, ModelsManagerCreateSchema, ModelsManagerUpdateSchema]):
    """
    模型供应商对应的模型管理数据层
    """

    def __init__(self, auth: AuthSchema) -> None:
        """
        初始化模型供应商对应的模型管理数据层

        参数:
        - auth(AuthSchema): 认证信息（含 DB 会话等上下文信息）

        返回:
        - None
        """
        self.auth = auth
        super().__init__(model=ModelsManagerModel, auth=auth)

@dataclass(frozen=True)
class ModelInfo:
    """不可变的模型信息，供运行时使用。"""

    provider_id: str
    model_id: str
    model_type: str  # chat / embedding / rerank
    display_name: str

    # 运行时配置
    api_key: str
    base_url: str
    provider_type: str  # openai / anthropic / gemini / openrouter

    # 可选配置
    headers: dict[str, str] = field(default_factory=dict)
    # provider 级 extra_json，不是 OpenAI chat 的 extra_body。
    extra: dict[str, Any] = field(default_factory=dict)
    request_body_overrides: dict[str, Any] = field(default_factory=dict)

    # Embedding 专属
    dimension: int | None = None
    batch_size: int = 40

    @property
    def spec(self) -> str:
        return f"{self.provider_id}:{self.model_id}"

    def to_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_type": self.model_type,
            "display_name": self.display_name,
            "api_key": self.api_key,
            "base_url": self.base_url,
            "provider_type": self.provider_type,
            "headers": self.headers,
            "extra": self.extra,
            "request_body_overrides": self.request_body_overrides,
            "dimension": self.dimension,
            "batch_size": self.batch_size,
        }

class ModelProviderMapper:

    @staticmethod
    def _get_base_url_for_type(provider: Any, model_type: str) -> str:
        if model_type == "embedding" and provider.embedding_base_url:
            return provider.embedding_base_url
        if model_type == "rerank" and provider.rerank_base_url:
            return provider.rerank_base_url
        return provider.base_url

    @classmethod
    async def get_model_info(cls, spec: str) -> ModelInfo | None:
        """ 根据spec获取模型信息 """
        provider_id, model_id = spec.split(":", 1)
        print("spec", spec)
        print("provider_id", provider_id)
        print("model_id", model_id)
        async with async_db_session() as session:
            p_result = await session.execute(select(ModelProviderModel).where(ModelProviderModel.provider_id == provider_id))
            p_info = p_result.scalars().one_or_none()
            if p_info is None:
                raise CustomException(msg=f"不存在的模型供应商：{provider_id}")

            m_result = await session.execute(select(ModelsManagerModel).where(ModelsManagerModel.model_id == model_id))
            m_info = m_result.scalars().one_or_none()
            if m_info is None:
                raise CustomException(msg=f"不存在的模型：{model_id}")

            api_key = resolve_api_key(p_info)

            model_type = m_info.model_type or "chat"
            base_url = m_info.base_url_override or cls._get_base_url_for_type(p_info, model_type)

            info = ModelInfo(
                provider_id=provider_id,
                model_id=model_id,
                model_type=model_type,
                display_name=m_info.display_name or model_id,
                api_key=api_key or "",
                base_url=base_url,
                provider_type=p_info.provider_type,
                headers=dict(p_info.headers_json or {}),
                extra=dict(p_info.extra_json or {}),
                request_body_overrides=dict(m_info.request_body_overrides or {}),
                dimension=m_info.dimension,
                batch_size=m_info.batch_size or 40,
            )
            return info

    @classmethod
    async def get_all_specs(cls, model_type: str | None = None) -> list[ModelInfo]:
        async with async_db_session() as session:
            provider_result = await session.execute(
                select(ModelProviderModel).where(ModelProviderModel.is_enabled == True).order_by(ModelProviderModel.provider_id.asc())
            )
            provider_list = provider_result.scalars().all()

            provider_ids = [p.provider_id for p in provider_list] if provider_list else []

            if not provider_ids:
                raise CustomException(msg="模型供应商为空")

            stmt = select(ModelsManagerModel).where(ModelsManagerModel.model_provider_id.in_(provider_ids)).order_by(ModelsManagerModel.model_id.asc())

            if model_type:
                stmt = stmt.where(ModelsManagerModel.model_type == model_type)

            model_result = await session.execute(stmt)
            grouped = defaultdict(list)
            for m in model_result.scalars().all():
                grouped[m.model_provider_id].append(m)

            model_info_list: list[ModelInfo] = []
            for p_info in provider_list:
                api_key = resolve_api_key(p_info)
                provider_id = p_info.provider_id
                m_info_list = grouped.get(provider_id, [])

                for m_info in m_info_list:
                    model_id = m_info.model_id
                    model_type = m_info.model_type or "chat"
                    base_url = m_info.base_url_override or cls._get_base_url_for_type(p_info, model_type)
        
                    info = ModelInfo(
                        provider_id=provider_id,
                        model_id=model_id,
                        model_type=model_type,
                        display_name=m_info.display_name or model_id,
                        api_key=api_key or "",
                        base_url=base_url,
                        provider_type=p_info.provider_type,
                        headers=dict(p_info.headers_json or {}),
                        extra=dict(p_info.extra_json or {}),
                        request_body_overrides=dict(m_info.request_body_overrides or {}),
                        dimension=m_info.dimension,
                        batch_size=m_info.batch_size or 40,
                    )
                    model_info_list.append(info)

        return model_info_list