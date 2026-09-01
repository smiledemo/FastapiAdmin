
from collections import defaultdict
from re import A
import traceback

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_model_provider import model_provider
from app.plugin.module_model_provider.chat import select_model
from app.plugin.module_model_provider.embed import select_embedding_model
from app.plugin.module_model_provider.model_provider.crud import ModelProviderCRUD, ModelsManagerCRUD
from app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderQueryParam, ModelProviderUpdateSchema, ModelsManagerCreateSchema, ModelsManagerOutSchema, ModelsManagerUpdateSchema
from app.plugin.module_model_provider.rerank import get_reranker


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
        #TODO 后续加入模型供应商中模型被使用后，不允许删除，重点是Embedding模型
        await ModelProviderCRUD.delete(id=id)

    @classmethod
    async def get_models_manager_page_service(
        cls,
        auth: AuthSchema,
        page_no: int,
        page_size: int,
        search: ModelProviderQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None
    ) -> dict:
        """
        模型管理分页查询

        参数：
        - auth(AuthSchema): 认证信息
        - page_no(int): 页码(从1开始)
        - page_size(int): 每页大小
        - search(ModelProviderQueryParam): 查询参数
        - order_by(list[dict[str, str]]): 排序字段列表

        响应:
        - dict: 分页结果（结构由`CURD`返回约定）
        """
        offset = (page_no - 1) * page_size
        return await ModelsManagerCRUD(auth).page(
            offset=offset,
            limit=page_size,
            search=search.__dict__ if search else {},
            order_by=order_by or [{"id":"asc"}],
            out_schema=ModelsManagerOutSchema
        )
    
    @classmethod
    async def get_models_manager_detail_by_id_service(
        cls,
        id: int,
        auth: AuthSchema
    ) -> dict:
        """
        模型管理详情查询

        参数:
        - id(int): 模型管理id
        - auth(AuthSchema): 认证信息

        响应:
        - dict: 模型管理详情字典
        """
        detail = await ModelsManagerCRUD(auth).get(id=id)
        if not detail:
            raise CustomException("模型供应商对应的模型不存在")
        return ModelsManagerOutSchema.model_validate(detail).model_dump()
    
    @classmethod
    async def create_models_manager_service(
        cls,
        data: ModelsManagerCreateSchema,
        auth: AuthSchema
    ) -> dict:
        """
        新增模型管理信息

        参数:
        - data(ModelsManagerCreateSchema): 模型管理信息
        - auth(AuthSchema): 认证信息

        返回:
        - dict: 新增后的模型信息字典
        """
        if not data.model_id:
            raise CustomException("模型管理稳定表示不允许为空")
        # 检查模型管理稳定表示是否存在
        models_exist = await ModelsManagerCRUD(auth).get(model_id=data.model_id)
        if models_exist:
            raise CustomException("模型供应商对应的模型稳定表示已存在")
        # 将pydantic转为字典
        # exclude_unset=True只更新前端/调用方 “主动传过来” 的字段，忽略没传的字段，不覆盖为 None / 默认值。
        models_manager_dict = data.model_dump(exclude_unset=True)
        new_models_manager = await ModelsManagerCRUD(auth).create(data=models_manager_dict)
        new_models_manager_dict = ModelsManagerOutSchema.model_validate(new_models_manager).model_dump()
        return new_models_manager_dict
    
    @classmethod
    async def update_models_manager_service(
        cls,
        id: int,
        data: ModelsManagerUpdateSchema,
        auth: AuthSchema
    ) -> dict:
        """
        更新模型管理信息

        参数:
        - id(int): 模型管理id
        - data(ModelsManagerUpdateSchema): 模型管理信息
        - auth(AuthSchema): 认证信息

        返回:
        - dict: 更新后的模型信息字典
        """
        if not data.model_id:
            raise CustomException("模型供应商对应的模型稳定表示不存在")
        model_exist = await ModelsManagerCRUD(auth).get(id=id)
        if not model_exist:
            raise CustomException("模型供应商对应的模型不存在")
        model_id_exist = await ModelsManagerCRUD(auth).get(model_id=data.model_id)
        if model_id_exist and model_id_exist.id != id:
            raise CustomException("模型供应商对应的模型稳定表示已存在")
        models_manager_dict = data.model_dump(exclude_unset=True)
        new_models_manager = await ModelsManagerCRUD(auth).update(id=id, data=models_manager_dict)
        return ModelsManagerOutSchema.model_validate(new_models_manager).model_dump()
    
    @classmethod
    async def delete_models_manager_service(
        cls,
        id: int,
        auth: AuthSchema
    ) -> None:
        """
        删除模型供应商对应的模型信息

        参数:
        - id(int): 模型id
        - auth(AuthSchema): 认证信息

        返回
        - None
        """
        #TODO 后续加入模型被使用后不允许删除，尤其是Embedding模型
        await ModelsManagerCRUD(auth).delete(id=id)

    @classmethod
    async def get_models_group_by_provider_service(
        cls,
        model_type: str,
        auth: AuthSchema
    ) -> list[dict]:
        """
        根据模型类型查询模型集合，并根据模型供应商分组

        参数:
        - model_type(str): 模型类型
        - auth(AuthSchema): 认证信息

        返回:
        - dict: 根据模型供应商分组后的信息
        """
        # 根据模型类型查询模型集合
        search = {"model_type": model_type}
        models_result = await ModelsManagerCRUD(auth).get_list(search=search)
        # model_list = [ModelsManagerOutSchema.model_validate(model).model_dump() for model in models_result]
        # 根据模型供应商 provider_id 分组
        group_model = defaultdict(list)
        for model in models_result:
            group_model[model.model_provider_id].append(model)

        # 进一步转换为list格式
        model_list = []
        for provider_id, models in group_model.items():
            model_items = [
                ModelsManagerOutSchema.model_validate(model).model_dump() for model in models
            ]
            model_list.append({
                "provider_id": provider_id,
                "models": model_items
            })
        
        return model_list
    
    @classmethod
    async def test_model_status_by_spec(
        cls,
        spec: str,
        auth: AuthSchema
    ) -> dict:
        """ 根据 full spec 检查模型连接状态 """
        model_provider_id, model_id = spec.split(":", maxsplit=1)
        mp = await ModelProviderCRUD(auth).get(provider_id=model_provider_id)
        res = await ModelsManagerCRUD(auth).get(model_provider_id=model_provider_id, model_id=model_id)
        if not res:
            raise  CustomException(msg="模型未找到")
        try:
            info = ModelsManagerOutSchema.model_validate(res)
            info.provider_type = mp.provider_type
            info.api_key = mp.api_key
            info.base_url = mp.base_url
            info.request_body_overrides={"max_tokens":50}
            print(info)
            if info.model_type == "embedding":
                # 向量化模型
                model = select_embedding_model(info)
                success, message = await model.test_connection()
                return {
                    "spec": spec,
                    "status": "available" if success else "unavailable",
                    "message": "连接正常" if success else message,
                    "model_type": "embedding"
                }
            if info.model_type == "rerank":
                model = get_reranker(info)
                success, message = await model.test_connection()
                return {
                    "spec": spec,
                    "status": "available" if success else "unavailable",
                    "message": "连接正常" if success else message,
                    "model_type": "rerank",
                }
            model = select_model(info)
            test_messages = [{"role": "user", "content": "Say 1"}]
            response = await model.call(test_messages, stream=False)
            if response and response.content:
                print(response.content)
                return {"spec": spec, "status": "available", "message": "连接正常", "model_type": "chat"}
            return {"spec": spec, "status": "unavailable", "message": "响应无效", "model_type": "chat"}

        except Exception as e:
            traceback.print_exc()
            raise CustomException(msg=f"error: {e}")
        return {}