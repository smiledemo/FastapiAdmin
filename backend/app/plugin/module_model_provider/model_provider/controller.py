from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse

from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.router_class import OperationLogRoute
from app.common.response import ResponseSchema, SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.base_params import PaginationQueryParam
from app.core.dependencies import AuthPermission
from app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderQueryParam, ModelProviderUpdateSchema, ModelsManagerCreateSchema, ModelsManagerOutSchema, ModelsManagerQueryParam, ModelsManagerUpdateSchema

from .service import ModelProviderService

ModelProviderRouter = APIRouter(route_class=OperationLogRoute, prefix="/model_provider", tags=["模型供应商管理"])

@ModelProviderRouter.get(
    "/list",
    summary="查询模型供应商列表",
    description="查询模型供应商列表",
    response_model=ResponseSchema[list[ModelProviderOutSchema]]
)
async def get_model_provider_list(
    page: Annotated[PaginationQueryParam, Depends()],
    search: Annotated[ModelProviderQueryParam, Depends()],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_model_provider:get:list"]))]
) -> JSONResponse:
    """
    查询模型供应商列表

    参数:
    - page (PaginationQueryParam): 分页查询参数模型
    - search (ModelProviderQueryParam): 查询参数模型
    - auth (AuthSchema): 认证信息模型

    返回:
    - JSONResponse: 分页查询结果JSON响应
    """
    result_dict = await ModelProviderService.get_model_provider_page_service(
        auth=auth,
        page_no=page.page_no,
        page_size=page.page_size,
        search=search,
        order_by=page.order_by
    )
    logger.info("查询模型供应商列表成功")
    return SuccessResponse(data=result_dict, msg="查询模型供应商列表成功")

@ModelProviderRouter.get(
    "/detail/{id}",
    summary="查询模型供应商详情",
    description="查询模型供应商详情",
    response_model=ResponseSchema[ModelProviderOutSchema]
)
async def get_model_provider_detail(
    id: Annotated[int ,Path(description="模型供应商ID")],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_model_provider:get:detail"]))]
) -> JSONResponse:
    """
    查询模型供应商详情

    参数:
    - id(int):模型供应商ID
    - auth(AuthSchema): 认证信息模型

    响应:
    - 模型供应商详情JSON响应
    """
    result_dict = await ModelProviderService.get_detail_by_id_setvice(auth=auth, id=id)
    logger.info(f"获取模型供应商详情成功 {id}")
    return SuccessResponse(data=result_dict, msg="获取模型供应商详情成功")

@ModelProviderRouter.post(
    "/create",
    summary="新增模型供应商",
    description="新增模型供应商",
    response_model=ResponseSchema[ModelProviderOutSchema]
)
async def create_model_provider(
    data: ModelProViderCreateSchema,
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_model_provider:post:create"]))]
) -> JSONResponse:
    """
    新增模型供应商信息

    参数:
    - data(ModelProViderCreateSchema): 模型供应商创建实体
    - auth(AuthSchema): 认证信息模型

    返回:
    - JSONResponse: 新增模型供应商JSON响应
    """
    result_dict = await ModelProviderService.create_model_provider_service(auth=auth, data=data)
    logger.info(f"新增模型供应商成功: {result_dict}")
    return SuccessResponse(data=result_dict, msg="新增模型供应商成功")

@ModelProviderRouter.put(
    "/update/{id}",
    summary="更新模型供应商",
    description="更新模型供应商",
    response_model=ResponseSchema[ModelProviderOutSchema]
)
async def update_model_provider(
    data: ModelProviderUpdateSchema,
    id: Annotated[int, Path(description="模型供应商id")],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_model_provider:put:update"]))]
) -> JSONResponse:
    """
    根据ID更新模型供应商信息

    参数:
    - data(ModelProviderUpdateSchema): 模型供应商更新实体
    - id(int): 模型供应商id
    - auth(AuthSchema): 认证信息模型

    返回:
    - JSONResponse: 修改模型供应商JSON响应
    """
    result_dict = await ModelProviderService.update_model_provider_service(id=id, data=data, auth=auth)
    logger.info(f"模型供应商修改成功 {result_dict}")
    return SuccessResponse(data=result_dict, msg="模型供应商修改成功")

@ModelProviderRouter.delete(
    "/delete/{id}",
    summary="删除模型供应商",
    description="删除模型供应商",
    response_model=ResponseSchema[None]
)
async def delete_model_provider(
    id: Annotated[int, Path(description="模型供应商id")],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_model_provider:delete:delete"]))]
) -> JSONResponse:
    """
    根据ID删除模型供应商信息

    参数:
    - id(int): 模型供应商ID
    - auth(AuthSchema): 认证信息

    返回:
    - JSONResponse: 删除模型供应商json响应
    """
    await ModelProviderService.delete_model_provider_service(id=id, auth=auth)
    logger.info(f"删除模型供应商成功 {id}")
    return SuccessResponse(msg="删除模型供应商成功")

@ModelProviderRouter.get(
    "/models-manager-list",
    summary="模型供应商对应模型列表",
    description="模型供应商对应模型列表",
    response_model=ResponseSchema[list[ModelsManagerOutSchema]]

)
async def get_models_manager_list(
    page: Annotated[PaginationQueryParam, Depends()],
    search: Annotated[ModelsManagerQueryParam, Depends()],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:get:list"]))]
) -> JSONResponse:
    """
    查询模型供应商对应的模型列表

    参数:
    - page(PaginationQueryParam): 分页查询参数
    - search(ModelsManagerQueryParam): 查询参数
    - auth(AuthSchema): 认证信息

    响应:
    - JSONResponse: 分页查询结果JSON响应
    """

    result_dict = await ModelProviderService.get_models_manager_page_service(
        auth=auth,
        page_no=page.page_no,
        page_size=page.page_size,
        search=search,
        order_by=page.order_by
    )
    logger.info("模型供应商对应的模型管理列表查询成功")
    return SuccessResponse(data=result_dict, msg="模型供应商对应的模型管理列表查询成功")

@ModelProviderRouter.get(
    "/models-manager-detail/{id}",
    summary="查询模型供应商对应的模型详情",
    description="查询模型供应商对应的模型详情",
    response_model=ResponseSchema[ModelsManagerOutSchema]
)
async def get_models_manager_detail(
    id: Annotated[int, Path(description="模型管理id")],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:get:detail"]))]
) -> JSONResponse:
    """
    根据id查询模型供应商对应的模型信息

    参数:
    - id(int): 模型id
    - auth(AuthSchema): 认证信息

    返回:
    - JSONResponse: 模型信息查询结果JSON响应
    """

    result_dict = await ModelProviderService.get_models_manager_detail_by_id_service(auth=auth, id=id)
    logger.info(f"模型供应商对应的模型管理详情查询成功: {id}")
    return SuccessResponse(data=result_dict, msg="模型供应商对应的模型管理详情查询成功")

@ModelProviderRouter.post(
    "/create-manager-models",
    summary="新增模型供应商对应的模型信息",
    description="新增模型供应商对应的模型信息",
    response_model=ResponseSchema[ModelsManagerOutSchema]
)
async def create_manager_models(
    data: ModelsManagerCreateSchema,
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:post:create"]))]
) -> JSONResponse:
    """
    新增模型供应商对应的模型信息

    参数:
    - data(ModelsManagerCreateSchema): 模型供应商对应的模型信息
    - auth(AuthSchema): 认证信息

    返回:
    - JSONResponse: 新增模型信息结果JSON响应
    """
    result_dict = await ModelProviderService.create_models_manager_service(auth=auth, data=data)
    logger.info(f"新增模型供应商对应的模型信息成功：{result_dict}")
    return SuccessResponse(data=result_dict, msg="新增模型供应商对应的模型信息成功：")

@ModelProviderRouter.put(
    "/update-manager-models/{id}",
    summary="修改模型供应商对应的模型信息",
    description="修改模型供应商对应的模型信息",
    response_model=ResponseSchema[ModelsManagerOutSchema]
)
async def update_manager_models(
    id: Annotated[int, Path(description="模型id")],
    data: ModelsManagerUpdateSchema,
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:put:update"]))]
) -> JSONResponse:
    """
    更新模型供应商对应的模型信息

    参数:
    - id(int): 模型id
    - data(ModelsManagerUpdateSchema): 更新模型信息
    - auth(AuthSchema): 认证信息

    返回
    - JSONResponse: 更新模型信息结果JSON响应
    """
    result_dict = await ModelProviderService.update_models_manager_service(id=id, data=data, auth=auth)
    logger.info(f"更新模型供应商对应的模型信息成功：{result_dict}")
    return SuccessResponse(data=result_dict, msg="更新模型供应商对应的模型信息成功：")

@ModelProviderRouter.delete(
    "/delete-manager-models/{id}",
    summary="删除模型供应商对应的模型信息",
    description="删除模型供应商对应的模型信息",
    response_model=ResponseSchema[None]
)
async def delete_manager_models(
    id: Annotated[int, Path(description="模型信息id")],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:delete:delete"]))]
) -> JSONResponse:
    """
    删除模型供应商对应的模型信息

    参数:
    - id(int): 模型id
    - auth(AuthSchema): 认证信息

    返回
    - JSONResponse: 删除模型信息JSON响应
    """
    await ModelProviderService.delete_models_manager_service(id=id, auth=auth)
    logger.info(f"删除模型供应商对应的模型信息成功")
    return SuccessResponse(msg="删除模型供应商对应的模型信息成功")

@ModelProviderRouter.get(
    "/models/v2",
    summary="获取 v2 格式的模型列表",
    description="获取 v2 格式的模型列表",
    response_model=ResponseSchema[list[ModelsManagerOutSchema]]
)
async def get_v2_models(
    auth: Annotated[AuthSchema, Depends(AuthPermission(["models_manager:get:model_v2_list"]))],
    model_type: Annotated[str, Query(description="模型类型")]="chat"
) -> JSONResponse:
    """
    获取 v2 格式的模型列表，按 provider 分组。

    v2 模型 spec 格式: provider_id:model_id
    返回数据供前端选择器使用
    """

    result = await ModelProviderService.get_models_group_by_provider_service(model_type=model_type, auth=auth)
    logger.info(f"获取 v2 格式的模型列表成功：{result}")
    return SuccessResponse(data=result, msg="获取 v2 格式的模型列表成功")
    
@ModelProviderRouter.get(
    "/models/status",
    summary="检查模型状态",
    description="检查模型状态",
    response_model=ResponseSchema[str]
)
async def get_models_status(
    auth: Annotated[AuthSchema, Depends(AuthPermission(["model_managet:get:models_status"]))],
    spec: Annotated[str, Query(description="模型表示id")] = None
) -> JSONResponse:
    """
    根据 full spec 检查模型状态

    参数:
    - spec(str): provider_id:model_id(模型供应商标识:模型标识)
    """
    if not spec:
        raise CustomException("模型spec不能为空")
    result = await ModelProviderService.test_model_status_by_spec(spec=spec, auth=auth)
    return SuccessResponse(data=result,msg="模型状态检测完成")