# -*- coding: utf-8 -*-

from fastapi import APIRouter, Depends, UploadFile, Body, Path, Query
from fastapi.responses import StreamingResponse, JSONResponse

from app.common.response import SuccessResponse, StreamResponse
from app.core.dependencies import AuthPermission
from app.core.base_schema import AuthSchema
from app.core.base_params import PaginationQueryParam
from app.utils.common_util import bytes2file_response
from app.core.logger import logger
from app.core.base_schema import BatchSetAvailable

from .service import KnowledgeBasesService
from .schema import KnowledgeBasesCreateSchema, KnowledgeBasesUpdateSchema, KnowledgeBasesQueryParam

# 动态路由容器前缀由 module_xxx 决定（discover: module_xxx -> /xxx）
# 对齐 module_example/demo：业务路由前缀固定为 /{module_name}
KnowledgeBasesRouter = APIRouter(prefix="/knowledge_bases", tags=["knowledge_bases模块"])


@KnowledgeBasesRouter.get("/detail/{id}", summary="获取knowledge_bases详情", description="获取knowledge_bases详情")
async def get_knowledge_bases_detail_controller(id: int = Path(..., description="ID"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:query"]))) -> JSONResponse:
    """
    获取knowledge_bases详情接口

    参数:
    - id: int - 数据ID
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含knowledge_bases详情的JSON响应
    """
    result_dict = await KnowledgeBasesService.detail_knowledge_bases_service(auth=auth, id=id)
    logger.info(f"获取knowledge_bases详情成功 {id}")
    return SuccessResponse(data=result_dict, msg="获取knowledge_bases详情成功")


@KnowledgeBasesRouter.get("/list", summary="查询knowledge_bases列表", description="查询knowledge_bases列表")
async def get_knowledge_bases_list_controller(
    page: PaginationQueryParam = Depends(), search: KnowledgeBasesQueryParam = Depends(), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:query"]))
) -> JSONResponse:
    """
    查询knowledge_bases列表接口（数据库分页）

    参数:
    - page: PaginationQueryParam - 分页参数
    - search: KnowledgeBasesQueryParam - 查询参数
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含knowledge_bases列表的JSON响应
    """
    result_dict = await KnowledgeBasesService.page_knowledge_bases_service(
        auth=auth, page_no=page.page_no if page.page_no is not None else 1, page_size=page.page_size if page.page_size is not None else 10, search=search, order_by=page.order_by
    )
    logger.info("查询knowledge_bases列表成功")
    return SuccessResponse(data=result_dict, msg="查询knowledge_bases列表成功")


@KnowledgeBasesRouter.post("/create", summary="创建knowledge_bases", description="创建knowledge_bases")
async def create_knowledge_bases_controller(data: KnowledgeBasesCreateSchema, auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:create"]))) -> JSONResponse:
    """
    创建knowledge_bases接口

    参数:
    - data: KnowledgeBasesCreateSchema - 创建数据
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含创建knowledge_bases结果的JSON响应
    """
    result_dict = await KnowledgeBasesService.create_knowledge_bases_service(auth=auth, data=data)
    logger.info("创建knowledge_bases成功")
    return SuccessResponse(data=result_dict, msg="创建knowledge_bases成功")


@KnowledgeBasesRouter.put("/update/{id}", summary="修改knowledge_bases", description="修改knowledge_bases")
async def update_knowledge_bases_controller(
    data: KnowledgeBasesUpdateSchema, id: int = Path(..., description="ID"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:update"]))
) -> JSONResponse:
    """
    修改knowledge_bases接口

    参数:
    - id: int - 数据ID
    - data: KnowledgeBasesUpdateSchema - 更新数据
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含修改knowledge_bases结果的JSON响应
    """
    result_dict = await KnowledgeBasesService.update_knowledge_bases_service(auth=auth, id=id, data=data)
    logger.info("修改knowledge_bases成功")
    return SuccessResponse(data=result_dict, msg="修改knowledge_bases成功")


@KnowledgeBasesRouter.delete("/delete", summary="删除knowledge_bases", description="删除knowledge_bases")
async def delete_knowledge_bases_controller(
    ids: list[int] = Body(..., description="ID列表"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:delete"]))
) -> JSONResponse:
    """
    删除knowledge_bases接口

    参数:
    - ids: list[int] - 数据ID列表
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含删除knowledge_bases结果的JSON响应
    """
    await KnowledgeBasesService.delete_knowledge_bases_service(auth=auth, ids=ids)
    logger.info(f"删除knowledge_bases成功: {ids}")
    return SuccessResponse(msg="删除knowledge_bases成功")


@KnowledgeBasesRouter.patch("/available/setting", summary="批量修改knowledge_bases状态", description="批量修改knowledge_bases状态")
async def batch_set_available_knowledge_bases_controller(data: BatchSetAvailable, auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:patch"]))) -> JSONResponse:
    """
    批量修改knowledge_bases状态接口

    参数:
    - data: BatchSetAvailable - 批量修改状态数据
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含批量修改knowledge_bases状态结果的JSON响应
    """
    await KnowledgeBasesService.set_available_knowledge_bases_service(auth=auth, data=data)
    logger.info(f"批量修改knowledge_bases状态成功: {data.ids}")
    return SuccessResponse(msg="批量修改knowledge_bases状态成功")


@KnowledgeBasesRouter.post("/export", summary="导出knowledge_bases", description="导出knowledge_bases")
async def export_knowledge_bases_list_controller(
    search: KnowledgeBasesQueryParam = Depends(), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:export"]))
) -> StreamingResponse:
    """
    导出knowledge_bases接口

    参数:
    - search: KnowledgeBasesQueryParam - 查询参数
    - auth: AuthSchema - 认证信息

    返回:
    - StreamingResponse - 包含导出knowledge_bases数据的流式响应
    """
    result_dict_list = await KnowledgeBasesService.list_knowledge_bases_service(search=search, auth=auth)
    export_result = await KnowledgeBasesService.batch_export_knowledge_bases_service(obj_list=result_dict_list)
    logger.info("导出knowledge_bases成功")
    return StreamResponse(
        data=bytes2file_response(export_result),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=knowledge_bases.xlsx"},
    )


@KnowledgeBasesRouter.post("/import", summary="导入knowledge_bases", description="导入knowledge_bases")
async def import_knowledge_bases_list_controller(file: UploadFile, auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:import"]))) -> JSONResponse:
    """
    导入knowledge_bases接口

    参数:
    - file: UploadFile - 上传的Excel文件
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含导入knowledge_bases结果的JSON响应
    """
    batch_import_result = await KnowledgeBasesService.batch_import_knowledge_bases_service(file=file, auth=auth, update_support=True)
    logger.info("导入knowledge_bases成功")
    return SuccessResponse(data=batch_import_result, msg="导入knowledge_bases成功")


@KnowledgeBasesRouter.post(
    "/download/template", summary="获取knowledge_bases导入模板", description="获取knowledge_bases导入模板", dependencies=[Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:download"]))]
)
async def export_knowledge_bases_template_controller() -> StreamingResponse:
    """
    获取knowledge_bases导入模板接口

    返回:
    - StreamingResponse - 包含knowledge_bases导入模板的流式响应
    """
    import_template_result = await KnowledgeBasesService.import_template_download_knowledge_bases_service()
    logger.info("获取knowledge_bases导入模板成功")
    return StreamResponse(
        data=bytes2file_response(import_template_result),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=knowledge_bases_template.xlsx"},
    )


@KnowledgeBasesRouter.get(
    "/chunk-presets", summary="获取预设的分块策略列表", description="获取预设的分块策略列表", dependencies=[Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:chunk_presets"]))]
)
async def get_knowledge_chunk_presets() -> JSONResponse:
    """
    获取预设的分块策略

    返回:
    - StreamingResponse - 包含knowledge_bases导入模板的流式响应
    """
    result_dict = await KnowledgeBasesService.get_knowledge_chunk_presets()
    logger.info("获取预设的分块策略列表成功")
    return SuccessResponse(data=result_dict, msg="获取预设的分块策略列表成功")
