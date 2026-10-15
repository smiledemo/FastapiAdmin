
import os
import time
import traceback
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, HTTPException, Path, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from redis.asyncio.client import Redis

from app.ai_services.ocr_service import check_all_ocr_health, get_ocr_options
from app.ai_services.task_service import tasker
from app.common.response import StreamResponse, SuccessResponse
from app.core.base_params import PaginationQueryParam
from app.core.base_schema import AuthSchema, BatchSetAvailable
from app.core.dependencies import AuthPermission, redis_getter
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_knowledge.knowledge_file.service import KnowledgeFilesService
from app.plugin.module_knowledge.parser.capabilities import SUPPORTED_FILE_EXTENSIONS, is_supported_file_extension
from app.plugin.module_knowledge.permissions.knowledge_access import KnowledgeBaseAccessService
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission
from app.plugin.module_knowledge.utils.kb_utils import calculate_content_hash, is_minio_url, params_for_uploaded_document
from app.plugin.module_knowledge.utils.knowledge_response import serialize_knowledge_base
from app.utils.common_util import bytes2file_response
from app.utils.minio_util import minio_client
from app.utils.upload_utils import MAX_UPLOAD_SIZE_BYTES, read_upload_with_limit

from .schema import (
    KnowledgeBaseDetail,
    KnowledgeBasesCreateSchema,
    KnowledgeBasesQueryParam,
    KnowledgeBasesUpdateSchema,
    KnowledgeQueryRequest,
    ManualIndexConfigUpdateSchema,
)
from .service import KnowledgeBasesService

# 动态路由容器前缀由 module_xxx 决定（discover: module_xxx -> /xxx）
# 对齐 module_example/demo：业务路由前缀固定为 /{module_name}
KnowledgeBasesRouter = APIRouter(prefix="/knowledge_bases", tags=["knowledge_bases模块"])

MAX_DIRECT_DOCUMENT_ACTION_FILE_IDS = 1000
PENDING_PARSE_STATUSES = ["uploaded"]
PENDING_INDEX_STATUSES = ["parsed", "error_indexing"]


class AddUploadedDocumentsRequest(BaseModel):
    """已上传文件的批量添加请求。"""

    items: list[str]
    params: dict | None = None


class PendingParseDocumentsRequest(BaseModel):
    """按状态全量解析的请求。"""

    params: dict | None = None


class PendingIndexDocumentsRequest(BaseModel):
    """按状态全量入库的请求。"""

    params: dict | None = None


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
async def get_knowledge_bases_detail_by_kb_id_controller(
    kb_id: str = Path(..., description="kb_id"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:query"]))
) -> JSONResponse:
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
    """获取当前支持的文件类型"""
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
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:documents:get"])),
) -> JSONResponse:
    result_dict = await KnowledgeFilesService.list_document_files(
        auth=auth,
        kb_id=kb_id,
        parent_id=parent_id,
        status=status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )

    return SuccessResponse(data=result_dict, msg="知识库文件列表查询成功")


@KnowledgeBasesRouter.get("/databases/{kb_id}")
async def get_kb_database_info(redis: Annotated[Redis, Depends(redis_getter)], kb_id: str = Path(..., description="kb_id"), auth: AuthSchema = Depends(AuthPermission())) -> JSONResponse:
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
    return SuccessResponse(
        data=serialize_knowledge_base(
            database,
            permission=None,
            redact_secrets=True,
        ),
        msg="",
    )


@KnowledgeBasesRouter.put("/databases/{kb_id}/manual-index-config")
async def update_manual_index_config(
    kb_id: str,
    payload: ManualIndexConfigUpdateSchema,
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """保存当前知识库后续手动入库使用的统一分块配置。"""
    config = (
        payload.manual_index_config.model_dump()
        if payload.manual_index_config is not None
        else None
    )
    result = await KnowledgeBasesService.update_manual_index_config(auth, kb_id, config)
    return SuccessResponse(data=result, msg="手动入库配置已保存" if config else "手动入库配置已清空")


@KnowledgeBasesRouter.get("/databases/{kb_id}/query-params")
async def get_knowledge_base_query_params(kb_id: str = Path(..., description="kb_id"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))) -> JSONResponse:
    """获取知识库类型特定的查询参数"""

    result = await KnowledgeBasesService.get_kb_query_params_config(auth=auth, kb_id=kb_id)
    return SuccessResponse(data=result, msg="查询成功")


@KnowledgeBasesRouter.post("/databases/{kb_id}/query-test")
async def query_test(
    kb_id: str,
    payload: KnowledgeQueryRequest,
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """测试查询知识库。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.READ)
    result = await KnowledgeBasesService.query_test(kb_id, payload.query.strip(), payload.meta)
    return SuccessResponse(data=result, msg="检索成功")


@KnowledgeBasesRouter.get("/databases/{kb_id}/sample-questions")
async def get_sample_questions(kb_id: str = Path(..., description="kb_id"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))) -> JSONResponse:
    """获取知识库的测试问题。"""
    result = await KnowledgeBasesService.get_database_sample_questions(auth, kb_id)
    return SuccessResponse(data=result)


@KnowledgeBasesRouter.get("/ocr/options")
async def get_ocr_engine_options(auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:kb_databases_info:get"]))) -> JSONResponse:
    """返回所有代码支持的 OCR 方法和默认项。"""

    # get_ocr_options 会异步读取系统配置，必须先等待结果再交给响应模型序列化；
    # 否则 FastAPI 会尝试序列化 coroutine，并抛出 "coroutine object is not iterable"。
    return SuccessResponse(data=await get_ocr_options(auth.db))


@KnowledgeBasesRouter.get("/ocr/health")
async def get_ocr_health(auth: AuthSchema = Depends(AuthPermission())) -> JSONResponse:
    """供登录用户使用当前有效配置检查全部 OCR 方法。"""

    return SuccessResponse(data={"health": await check_all_ocr_health()})


@KnowledgeBasesRouter.post("/files/upload")
async def upload_file(file: UploadFile = File(...), kb_id: str | None = Query(None, description="kb_id"), auth: AuthSchema = Depends(AuthPermission())) -> JSONResponse:
    """上传文件"""
    if not file.filename:
        raise CustomException(status_code=400, msg="No selected file")
    if not kb_id:
        raise CustomException(status_code=400, msg="kb_id is required")
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    ext = os.path.splitext(file.filename)[1].lower()

    if not is_supported_file_extension(file.filename):
        raise CustomException(status_code=400, msg=f"Unsupported file type: {ext}")

    basename, ext = os.path.splitext(file.filename)
    # 直接使用原始文件名（小写）
    filename = f"{basename}{ext}".lower()

    try:
        file_bytes = await read_upload_with_limit(
            file,
            max_size_bytes=MAX_UPLOAD_SIZE_BYTES,
            too_large_message="文件过大，当前仅支持 100 MB 以内的文件",
        )
    except ValueError as e:
        raise CustomException(status_code=400, msg=str(e))

    content_hash = await calculate_content_hash(file_bytes)

    file_exists = await KnowledgeFilesService.file_existed_in_db(auth=auth, kb_id=kb_id, content_hash=content_hash)
    if file_exists:
        raise CustomException(
            status_code=409,
            msg="数据库中已经存在了相同内容文件，File with the same content already exists in this database",
        )

    # 直接上传到MinIO，添加时间戳区分版本
    timestamp = int(time.time() * 1000)
    minio_filename = f"{basename}_{timestamp}{ext}"

    bucket_name = minio_client.KB_BUCKETS["documents"]
    folder = kb_id if kb_id else "unknown"
    object_name = f"{folder}/upload/{minio_filename}"

    minio_result = await minio_client.aupload_file(bucket_name=bucket_name, object_name=object_name, data=file_bytes)

    # 检测同名文件（基于原始文件名）
    same_name_files = await KnowledgeFilesService.get_same_name_files(auth, kb_id, filename)
    has_same_name = len(same_name_files) > 0

    return SuccessResponse(
        data={
            "message": "File successfully uploaded",
            "file_path": minio_result.url,  # MinIO路径作为主要路径
            "minio_path": minio_result.url,  # MinIO路径
            "kb_id": kb_id,
            "content_hash": content_hash,
            "filename": filename,  # 原始文件名（小写）
            "original_filename": basename,  # 原始文件名（去掉后缀）
            "size": len(file_bytes),
            "minio_filename": minio_filename,  # MinIO中的文件名（带时间戳）
            "object_name": object_name,
            "bucket_name": bucket_name,  # MinIO存储桶名称
            "same_name_files": same_name_files,  # 同名文件列表
            "has_same_name": has_same_name,  # 是否包含同名文件标志
        }
    )


def _ensure_document_params(params: dict | None) -> dict:
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise CustomException(status_code=400, detail="params must be an object")
    return params


def _validate_uploaded_document_items(items: list[str], params: dict) -> None:
    """校验参数的完整性"""
    if not items:
        raise CustomException(status_code=400, msg="items must not be empty")

    content_hashes = params.get("content_hashes")
    if content_hashes is not None and not isinstance(content_hashes, dict):
        raise CustomException(status_code=400, msg="params.content_hashes must be an object")

    file_sizes = params.get("file_sizes")
    if file_sizes is not None and not isinstance(file_sizes, dict):
        raise CustomException(status_code=400, msg="params.file_sizes must be an object")

    preprocessed_map = params.get("_preprocessed_map")
    if preprocessed_map is not None and not isinstance(preprocessed_map, dict):
        raise CustomException(status_code=400, msg="params._preprocessed_map must be an object")

    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise CustomException(status_code=400, msg="items must only contain non-empty strings")
        if not is_minio_url(item):
            raise CustomException(status_code=400, msg="File source must be a MinIO URL")

        has_content_hash = isinstance(content_hashes, dict) and bool(content_hashes.get(item))
        preprocessed = preprocessed_map.get(item) if isinstance(preprocessed_map, dict) else None
        has_preprocessed_hash = isinstance(preprocessed, dict) and bool(preprocessed.get("content_hash"))
        if not has_content_hash and not has_preprocessed_hash:
            raise CustomException(status_code=400, msg=f"Missing content_hash for file: {item}")


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents")
async def add_documents(
    redis: Annotated[Redis, Depends(redis_getter)], kb_id: str = Path(..., description="kb_id"), items: list[str] = Body(...), params: dict = Body(...), auth: AuthSchema = Depends(AuthPermission([]))
) -> JSONResponse:
    """添加文档到知识库（上传 -> 解析 -> 可选入库）

    参数：
    - items: 上传的文件url列表
    - params:
        - content_hashes(key:文件名, value: 哈希值)
        - file_sizes(key: 文件名, value: 文件大小)
        - ocr_engine
        - auto_index
        - chunk_parser_config: chunk_token_num、delimiter(分隔符)、overlapped_percent(重叠比例)

    """

    logger.debug(f"Add documents for kb_id {kb_id}: {items} {params=}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)

    params = _ensure_document_params(params)
    content_type = params.get("content_type", "file")

    if content_type == "url":
        raise CustomException(status_code=400, msg="URL 处理方式已变更，请使用 fetch-url 接口先获取内容")
    if content_type != "file":
        raise CustomException(status_code=400, msg=f"Unsupported content_type: {content_type}")

    _validate_uploaded_document_items(items, params)

    try:
        task = await tasker.enqueue(
            name=f"知识库文档处理 ({base_info.name})",
            task_type="knowledge_ingest",
            payload={
                "kb_id": kb_id,
                "items": items,
                "params": params,
                "content_type": content_type,
                "operator_id": auth.get_user().id,
            },
        )
        return SuccessResponse(
            data={
                "message": "任务已提交，请在任务中心查看进度",
                "status": "queued",
                "task_id": task.id,
            }
        )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Failed to enqueue {content_type}s: {e}, {traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=f"Failed to enqueue task: {e}")


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents/add")
async def add_uploaded_documents(
    kb_id: str = Path(..., description="kb_id"),
    payload: AddUploadedDocumentsRequest = Body(...),
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """将已上传的 MinIO 文件同步添加为知识库文档记录，不解析、不入库。"""
    logger.debug(f"Add uploaded documents for kb_id {kb_id}: {payload.items} params={payload.params}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)

    params = _ensure_document_params(payload.params)
    content_type = params.get("content_type", "file")
    if content_type == "url":
        raise CustomException(status_code=400, msg="URL 处理方式已变更，请使用 fetch-url 接口先获取内容")
    if content_type != "file":
        raise CustomException(status_code=400, msg=f"Unsupported content_type: {content_type}")

    _validate_uploaded_document_items(payload.items, params)

    added_items: list[dict] = []
    failed_items: list[dict] = []
    for index, item in enumerate(payload.items):
        try:
            file_meta = await KnowledgeBasesService.add_file_record(
                kb_id,
                item,
                params=params_for_uploaded_document(item, params),
                operator_id=auth.get_user().id,
            )
            added_items.append(
                {
                    "index": index,
                    "item": item,
                    "file_id": file_meta["file_id"],
                    "status": file_meta.get("status"),
                    "file_meta": file_meta,
                }
            )
        except Exception as add_error:  # noqa: BLE001
            logger.error(f"添加文件记录失败 {item}: {add_error}")
            failed_items.append(
                {
                    "index": index,
                    "item": item,
                    "status": "failed",
                    "error": f"添加记录失败: {str(add_error)}",
                    "error_type": "add_failed",
                }
            )

    failed_count = len(failed_items)
    added_count = len(added_items)
    if failed_count == 0:
        status = "success"
        message = f"已添加 {added_count} 个文件"
    elif added_count == 0:
        status = "failed"
        message = f"文件添加失败，失败 {failed_count} 个"
    else:
        status = "partial_failed"
        message = f"已添加 {added_count} 个文件，失败 {failed_count} 个"

    return SuccessResponse(
        data={
            "message": message,
            "status": status,
            "items": added_items,
            "failed_items": failed_items,
            "added": added_count,
            "failed": failed_count,
        }
    )


def _validate_direct_document_action_file_ids(file_ids: list[str]) -> list[str]:
    """校验直接操作文件 ID 列表，过滤空值并限制单次数量。"""
    normalized_file_ids = [file_id for file_id in file_ids if file_id]
    if not normalized_file_ids:
        raise CustomException(status_code=400, msg="请选择至少一个文件")
    if len(normalized_file_ids) > MAX_DIRECT_DOCUMENT_ACTION_FILE_IDS:
        raise CustomException(
            status_code=400,
            msg=(f"单次最多支持 {MAX_DIRECT_DOCUMENT_ACTION_FILE_IDS} 个文件，请使用待处理状态入口提交全量后台任务"),
        )
    return normalized_file_ids


async def _enqueue_document_action_task(
    *,
    kb_id: str,
    file_ids: list[str],
    params: dict,
    operator_id: str,
    db_name: str,
    action: str,
) -> dict:
    """提交管理端指定文件的解析或入库任务。"""
    label = "解析" if action == "parse" else "入库"
    try:
        task = await tasker.enqueue(
            name=f"文档{label} ({db_name})",
            task_type=f"knowledge_{action}",
            payload={
                "kb_id": kb_id,
                "file_ids": file_ids,
                "params": params,
                "operator_id": operator_id,
            },
        )
        return {"message": f"{label}任务已提交", "status": "queued", "task_id": task.id}
    except HTTPException:
        raise
    except Exception as e:
        return {"message": f"提交失败: {e}", "status": "failed"}


async def _enqueue_pending_document_action_task(
    *,
    kb_id: str,
    params: dict,
    operator_id: str,
    db_name: str,
    db_detail: KnowledgeBaseDetail,
    action: str,
) -> dict:
    """提交管理端按状态全量解析或入库任务。"""
    if action == "parse":
        label = "解析"
        pending_count = db_detail.pending_parse_count
        statuses = PENDING_PARSE_STATUSES
    else:
        label = "入库"
        pending_count = db_detail.pending_index_count
        statuses = PENDING_INDEX_STATUSES

    if pending_count <= 0:
        return {"message": f"没有待{label}文档", "status": "success", "queued_count": 0}

    try:
        task, created = await tasker.enqueue_unique_by_payload(
            name=f"待{label}文档{label} ({db_name})",
            task_type=f"knowledge_{action}",
            payload={
                "kb_id": kb_id,
                "scope": "pending",
                "action": action,
                "statuses": statuses,
                "count": pending_count,
                "params": params,
                "operator_id": operator_id,
            },
            payload_match={"kb_id": kb_id, "scope": "pending", "action": action},
        )
        return {
            "message": f"{label}任务已提交" if created else f"已有待{label}任务正在执行",
            "status": "queued",
            "task_id": task.id,
            "queued_count": pending_count,
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"message": f"提交失败: {e}", "status": "failed"}


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents/parse")
async def parse_documents(
    kb_id: str = Path(..., description="kb_id"),
    file_ids: list[str] = Body(...),
    params: dict | None = Body(None),
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """手动触发文档解析"""
    file_ids = _validate_direct_document_action_file_ids(file_ids)
    params = params or {}
    logger.debug(f"Parse documents for kb_id {kb_id}: {file_ids} {params=}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    result = await _enqueue_document_action_task(
        kb_id=kb_id,
        file_ids=file_ids,
        params=params,
        operator_id=auth.get_user().id,
        db_name=base_info.name,
        action="parse",
    )
    return SuccessResponse(data=result, msg=result.get("message", ""))


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents/parse-pending")
async def parse_pending_documents(
    redis: Annotated[Redis, Depends(redis_getter)],
    kb_id: str = Path(..., description="kb_id"),
    payload: PendingParseDocumentsRequest | None = Body(default=None),
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """按状态手动触发全部待解析文档解析。"""
    params = (payload.params if payload else None) or {}
    logger.debug(f"Parse pending documents for kb_id {kb_id}: {params=}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    db_detail = await KnowledgeBasesService.get_kb_database_info(auth=auth, redis=redis, kb_id=kb_id)
    if db_detail is None:
        raise CustomException(msg=f"知识库 {kb_id} 不存在")
    result = await _enqueue_pending_document_action_task(
        kb_id=kb_id,
        params=params,
        operator_id=auth.get_user().id,
        db_name=base_info.name,
        db_detail=db_detail,
        action="parse",
    )
    return SuccessResponse(data=result, msg=result.get("message", ""))


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents/index")
async def index_documents(
    kb_id: str = Path(..., description="kb_id"),
    file_ids: list[str] = Body(...),
    params: dict | None = Body(None),
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """手动触发文档入库（Indexing），支持更新参数"""
    file_ids = _validate_direct_document_action_file_ids(file_ids)
    params = params or {}
    logger.debug(f"Index documents for kb_id {kb_id}: {file_ids} {params=}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    result = await _enqueue_document_action_task(
        kb_id=kb_id,
        file_ids=file_ids,
        params=params,
        operator_id=auth.get_user().id,
        db_name=base_info.name,
        action="index",
    )
    return SuccessResponse(data=result, msg=result.get("message", ""))


@KnowledgeBasesRouter.post("/databases/{kb_id}/documents/index-pending")
async def index_pending_documents(
    redis: Annotated[Redis, Depends(redis_getter)],
    kb_id: str = Path(..., description="kb_id"),
    payload: PendingIndexDocumentsRequest | None = Body(default=None),
    auth: AuthSchema = Depends(AuthPermission([])),
) -> JSONResponse:
    """按状态手动触发全部待入库文档入库。"""
    params = (payload.params if payload else None) or {}
    logger.debug(f"Index pending documents for kb_id {kb_id}: {params=}")
    base_info = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    db_detail = await KnowledgeBasesService.get_kb_database_info(auth=auth, redis=redis, kb_id=kb_id)
    if db_detail is None:
        raise CustomException(msg=f"知识库 {kb_id} 不存在")
    result = await _enqueue_pending_document_action_task(
        kb_id=kb_id,
        params=params,
        operator_id=auth.get_user().id,
        db_name=base_info.name,
        db_detail=db_detail,
        action="index",
    )
    return SuccessResponse(data=result, msg=result.get("message", ""))


@KnowledgeBasesRouter.get("/databases/{kb_id}/tasks/{task_id}")
async def get_document_task(
    kb_id: Annotated[str, Path(description="知识库 ID")],
    task_id: Annotated[str, Path(description="任务 ID")],
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
) -> JSONResponse:
    """查询当前知识库的文档处理任务状态。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    task = await tasker.get_task(task_id)
    payload = task.get("payload") or {}
    if payload.get("kb_id") != kb_id:
        raise CustomException(status_code=404, msg="文档处理任务不存在")
    return SuccessResponse(data=task, msg="文档处理任务查询成功")
