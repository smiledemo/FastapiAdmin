
from re import A

from backend.app.api.v1.module_system.auth.schema import AuthSchema
from backend.app.core.exceptions import CustomException
from backend.app.plugin.module_model_provider import model_provider
from backend.app.plugin.module_model_provider.model_provider.crud import ModelProviderCRUD
from backend.app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderQueryParam, ModelProviderUpdateSchema


class ModelProviderService:
    """模型供应商管理模块服务层"""

    @classmethod
    async def get_model_provider_page_service(
        cls,
        auth: AuthSchema,
        page_no: int,
        page_size: int,
        search: ModelProviderQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None,
    ) -> dict:
        """
        分页查询模型供应商（数据库 OFFSET/LIMIT）。

        参数:
        - auth (AuthSchema): 认证信息模型
        - page_no (int): 页码（从 1 开始）
        - page_size (int): 每页条数
        - search (ModelProviderQueryParam | None): 查询条件
        - order_by (list[dict[str, str]] | None): 排序字段列表

        返回:
        - dict: 分页结果（结构由 `CRUD.page` 返回约定）
        """
        offset = (page_no - 1) * page_size
        return await ModelProviderCRUD(auth).page(
            offset=offset,
            limit=page_size,
            order_by=order_by or [{"id": "asc"}],
            search=search.__dict__ if search else {},
            out_schema=ModelProviderOutSchema,
        )
    
    @classmethod
    async def get_model_provider_list_service(
        cls,
        auth: AuthSchema,
        search: ModelProviderQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None
    ) -> list[dict]:
        """
        获取供应商列表

        参数：
        - auth（AuthSchema）：认证信息模型
        - search（ModelProviderQueryParam | None）：查询参数对象
        - order_by（list[dict[str, str]] | None）：排序参数列表
        """
        model_provider_list = await ModelProviderCRUD(auth).get_list_crud(
            search=search,
            order_by=order_by
        )
        return model_provider_list
    
    @classmethod
    async def get_detail_by_id_setvice(
        cls,
        auth: AuthSchema,
        id: int
    ) -> dict:
        """
        根据ID获取模型供应商详情

        参数:
        - auth(AuthSchema): 认证信息
        - id(int): 模型供应商ID

        响应:
        - dict: 模型供应商详情字典
        """
        model_provider_detail = await ModelProviderCRUD(auth).get_by_id_crud(id=id)
        if not model_provider_detail:
            raise CustomException(msg="模型供应商不存在")
        return ModelProviderOutSchema.model_validate(model_provider_detail).model_dump()
    
    @classmethod
    async def create_model_provider_service(
        cls,
        data: ModelProViderCreateSchema,
        auth: AuthSchema
    ) -> dict:
        """
        新增模型供应商信息

        参数:
        - data(ModelProViderCreateSchema): 模型供应商新增信息
        - auth(AuthSchema): 

        响应:
        - dict: 新增后的模型供应商字典
        """
        if not data.provider_id:
            raise CustomException("模型供应商稳定表示不能为空")
        # 检查provider_id模型供应商稳定表示是否存在
        provider_id_data = await ModelProviderCRUD(auth).get_by_provider_id_crud(provider_id=data.provider_id)
        if provider_id_data:
            raise CustomException("已存在模型供应商稳定表示")
        # 将Pydantic模型转为转为普通字典
        model_provider_dict = data.model_dump(exclude_unset=True)
        new_model_provider = await ModelProviderCRUD(auth).create(data=model_provider_dict)
        new_model_provider_dict = ModelProviderOutSchema.model_validate(new_model_provider).model_dump()
        return new_model_provider_dict
    
    @classmethod
    async def update_model_provider_service(
        cls,
        id: int,
        data: ModelProviderUpdateSchema,
        auth: AuthSchema
    ) -> dict:
        """
        修改模型供应商信息

        参数:
        - id(int): 模型供应商id
        - data(ModelProviderUpdateSchema): 更新模型供应商信息
        - auth(AuthSchema): 认证信息

        返回:
        - dict: 更新后的模型供应商信息
        """
        if not data.provider_id:
            raise CustomException("模型供应商稳定表示不能为空")
        # 检查模型供应商是否已存在
        model_provider_exist = await ModelProviderCRUD(auth).get_by_id_crud(id=id)
        if not model_provider_exist:
            raise CustomException("模型供应商不存在")
        # 检查模型供应商稳定表示是否存在
        model_provider_id_exist = await ModelProviderCRUD(auth).get_by_provider_id_crud(provider_id=data.provider_id)
        if model_provider_id_exist and model_provider_id_exist.id != id:
            raise CustomException("模型供应商稳定表示已存在")
        # 更新模型供应商信息
        model_provider_dict = data.model_dump(exclude_unset=True)
        new_model_provider = await ModelProviderCRUD(auth).update(id=id, data=model_provider_dict)
        new_model_provider_dict = ModelProviderOutSchema.model_validate(new_model_provider).model_dump()
        return new_model_provider_dict
    
    @classmethod
    async def delete_model_provider_service(
        cls,
        id: int,
        auth: AuthSchema
    ) -> None:
        """
        删除模型供应商

        参数:
        - id(int): 模型供应商id
        - auth(AuthSchema): 认证信息

        返回:
        - None
        """
        #TODO 后续加入模型供应商被使用后，不允许删除，重点是Embedding模型
        await ModelProviderCRUD.delete(id=id)