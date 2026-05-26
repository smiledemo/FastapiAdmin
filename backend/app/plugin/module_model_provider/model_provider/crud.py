
from collections.abc import Sequence
from typing import Any

from app.api.v1.module_system.auth.schema import AuthSchema
from app.core.base_crud import CRUDBase
from app.plugin.module_model_provider.model_provider.model import ModelProviderModel, ModelsManagerModel
from app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderUpdateSchema, ModelsManagerCreateSchema, ModelsManagerUpdateSchema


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