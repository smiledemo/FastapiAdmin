from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse

from app.core.logger import log
from app.core.router_class import OperationLogRoute
from app.common.response import ResponseSchema, SuccessResponse
from backend.app.api.v1.module_system.auth.schema import AuthSchema
from backend.app.core.base_params import PaginationQueryParam
from backend.app.core.dependencies import AuthPermission
from backend.app.plugin.module_model_provider.model_provider.schema import ModelProViderCreateSchema, ModelProviderOutSchema, ModelProviderQueryParam, ModelProviderUpdateSchema

from .service import ModelProviderService

ModelProviderRouter = APIRouter(route_class=OperationLogRoute, prefix="/model-provide", tags=["模型供应商管理"])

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
    log.info("查询模型供应商列表成功")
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
    log.info(f"获取模型供应商详情成功 {id}")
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
    log.info(f"新增模型供应商成功: {result_dict}")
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
    log.info(f"模型供应商修改成功 {result_dict}")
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
    log.info(f"删除模型供应商成功 {id}")
    return SuccessResponse(msg="删除模型供应商成功")