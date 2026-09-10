# -*- coding: utf-8 -*-

from tkinter import N
from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile, Body, Path, Query
from fastapi.responses import StreamingResponse, JSONResponse
from redis.asyncio.client import Redis

from app.ai_services.ocr_service import check_all_ocr_health, get_ocr_options
from app.common.response import SuccessResponse, StreamResponse
from app.core.dependencies import AuthPermission, redis_getter
from app.core.base_schema import AuthSchema
from app.core.base_params import PaginationQueryParam
from app.core.exceptions import CustomException
from app.plugin.module_knowledge.knowledge_file.service import KnowledgeFilesService
from app.plugin.module_knowledge.parser.unified import SUPPORTED_FILE_EXTENSIONS
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission
from app.plugin.module_knowledge.utils.knowledge_response import serialize_knowledge_base
from app.utils.common_util import bytes2file_response
from app.core.logger import logger
from app.core.base_schema import BatchSetAvailable

from .service import KnowledgeBasesService
from .schema import KnowledgeBasesCreateSchema, KnowledgeBasesUpdateSchema, KnowledgeBasesQueryParam
from ..knowledge_share.crud import KnowledgeShareCRUD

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
    print(result_dict)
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

# =============================================================================
# === 知识库文档管理分组 ===
# =============================================================================

@KnowledgeBasesRouter.get("/detailByKbId/{kb_id}", summary="通过kb_id获取knowledge_bases详情", description="通过kb_id获取knowledge_bases详情")
async def get_knowledge_bases_detail_by_kb_id_controller(kb_id: str = Path(..., description="kb_id"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:query"]))) -> JSONResponse:
    """
    通过kb_id获取knowledge_bases详情接口

    参数:
    - kb_id: str - kb_id
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含knowledge_bases详情的JSON响应
    """
    result_dict = await KnowledgeBasesService.detail_knowledge_bases_by_kb_id_service(auth=auth, kb_id=kb_id)
    logger.info(f"获取knowledge_bases详情成功 {id}")
    return SuccessResponse(data=result_dict, msg="获取knowledge_bases详情成功")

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


@KnowledgeBasesRouter.get(
    "/files/supported-types",
    summary="获取当前支持的文件类型",
    description="获取当前支持的文件类型",
)
async def get_supported_file_types() -> JSONResponse:
    """ 获取当前支持的文件类型 """
    return SuccessResponse(data=SUPPORTED_FILE_EXTENSIONS, msg="获取当前支持的文件类型成功")

@KnowledgeBasesRouter.get("/databases/{kb_id}/documents")
async def list_documents(
    kb_id: str = Path(..., description="kb_id"),
    parent_id: str | None = Query(None, description="父文件夹 ID，空值表示根目录"),
    path_prefix: str | None = Query(None, description="路径型目录前缀，用于懒加载 source_path 形成的虚拟目录"),
    status: str | None = Query("all", description="文件状态筛选"),
    keyword: str | None = Query(None, description="按文件名搜索"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=500, description="每页数量"),
    recursive: bool | None = Query(False, description="是否跨目录筛选"),
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:documents:get"]))
) -> JSONResponse:
    # 校验知识库是否存在
    result_dict = await KnowledgeBasesService.detail_knowledge_bases_by_kb_id_service(auth=auth, kb_id=kb_id)
    if not result_dict:
        raise CustomException(msg=f"知识库 {kb_id} 不存在")
    # 校验当前用户是否有当前知识库的权限（创建人和被授权管理的人员knowledge_base_share）
    current_user = auth.get_user()
    current_user_id = current_user.id if current_user else None
    is_creator = current_user_id is not None and result_dict.get("created_id") == current_user_id
    manage_shares = await KnowledgeShareCRUD(auth).list_by_kb_crud(kb_id=result_dict["id"])
    has_manage_permission = any(
        share.scope == "manage"
        and (
            share.access_level == "global"
            or (share.access_level == "department" and share.dept_id == getattr(current_user, "dept_id", None))
            or (share.access_level == "user" and current_user_id is not None and share.user_uid == str(current_user_id))
        )
        for share in manage_shares
    )
    if not is_creator and not has_manage_permission:
        raise CustomException(msg="您没有当前知识库的管理权限")

    result_dict = await KnowledgeFilesService.list_document_files(
        auth=auth, kb_id=kb_id, parent_id=parent_id, status=status,
        keyword=keyword, page=page, page_size=page_size,
    )

    return SuccessResponse(data=result_dict, msg="知识库文件列表查询成功")

@KnowledgeBasesRouter.get("/databases/{kb_id}")
async def get_kb_database_info(
    redis: Annotated[Redis, Depends(redis_getter)],
    kb_id: str = Path(..., description="kb_id"),
    auth: AuthSchema = Depends(AuthPermission())
) -> JSONResponse:
    """查询知识库基本信息和文件统计信息"""
    database = await KnowledgeBasesService.get_kb_database_info(auth=auth, redis=redis, kb_id=kb_id)
    if not database:
        raise CustomException(msg=f"{kb_id}知识库不存在")
    # permission = resolve_knowledge_base_permission(current_user, database)
    # return serialize_knowledge_base(
    #     database,
    #     permission=permission,
    #     redact_secrets=permission != ResourcePermission.MANAGE,
    # )
    return SuccessResponse(data=serialize_knowledge_base(
            database,
            permission=None,
            redact_secrets=True,
        ),msg="")

@KnowledgeBasesRouter.get("/databases/{kb_id}/query-params")
async def get_knowledge_base_query_params(
    kb_id: str = Path(..., description="kb_id"),
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))
) -> JSONResponse:
    """获取知识库类型特定的查询参数"""

    result = await KnowledgeBasesService.get_kb_query_params_config(auth=auth, kb_id=kb_id)
    return SuccessResponse(data=result, msg="查询成功")

@KnowledgeBasesRouter.get("/databases/{kb_id}/sample-questions")
async def get_sample_questions(
    kb_id: str = Path(..., description="kb_id"),
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))
        ) -> JSONResponse:
    """获取知识库的测试问题。"""
    result = await KnowledgeBasesService.get_database_sample_questions(kb_id)
    return SuccessResponse(data=result)

@KnowledgeBasesRouter.get("/ocr/options")
async def get_ocr_engine_options(
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))
) -> JSONResponse:
    """返回所有代码支持的 OCR 方法和默认项。"""

    return SuccessResponse(data=get_ocr_options())

@KnowledgeBasesRouter.get("/ocr/health")
async def get_ocr_health(
    auth: AuthSchema = Depends(AuthPermission())
    ) -> JSONResponse:
    """供登录用户使用当前有效配置检查全部 OCR 方法。"""

    return SuccessResponse(data={"health": await check_all_ocr_health()})
