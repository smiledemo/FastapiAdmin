from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from app.ai_services.task_service import tasker
from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.logger import logger
from app.plugin.module_knowledge.graphs.milvus_graph_service import GRAPH_TASK_TYPE, MilvusGraphService
from app.plugin.module_knowledge.permissions.knowledge_access import KnowledgeBaseAccessService
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission

KnowledgeGraphRouter = APIRouter(prefix="/knowledge_graph", tags=["knowledge_graph模块"])


async def _require_graph_service(
    auth: AuthSchema,
    kb_id: str,
    permission: ResourcePermission = ResourcePermission.READ,
) -> tuple[MilvusGraphService, Any]:
    """校验知识库访问权限并返回 Milvus 图谱服务。"""
    database = await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, permission)
    if (database.kb_type or "").lower() != "milvus":
        raise HTTPException(status_code=400, detail="知识图谱仅支持 Milvus 知识库")
    return MilvusGraphService(kb_id=kb_id), database


async def _has_running_graph_task(kb_id: str) -> bool:
    task = await tasker.find_task_by_payload(
        task_type=GRAPH_TASK_TYPE,
        payload_match={"kb_id": kb_id},
        statuses={"pending", "running"},
    )
    return task is not None


@KnowledgeGraphRouter.get("/subgraph")
async def get_subgraph(
    kb_id: Annotated[str, Query(description="Milvus 知识库 ID")],
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    node_label: Annotated[str, Query(description="节点标签或查询关键词")] = "*",
    max_depth: Annotated[int, Query(description="最大深度", ge=1, le=5)] = 2,
    max_nodes: Annotated[int, Query(description="最大节点数", ge=1, le=1000)] = 100,
    exclude_chunk: Annotated[bool, Query(description="是否排除 Chunk 节点")] = False,
) -> JSONResponse:
    """查询知识库图谱子图。"""
    try:
        service, _ = await _require_graph_service(auth, kb_id)
        result = await service.query_nodes(
            keyword=node_label,
            max_depth=max_depth,
            max_nodes=max_nodes,
            exclude_chunk=exclude_chunk,
        )
        return SuccessResponse(data=result)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"查询知识图谱失败: {exc}")
        raise HTTPException(status_code=500, detail=f"查询知识图谱失败: {exc}") from exc


@KnowledgeGraphRouter.get("/databases/{kb_id}/graph-build/status")
async def get_graph_build_status(
    kb_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
) -> JSONResponse:
    """获取图谱构建状态。"""
    service, _ = await _require_graph_service(auth, kb_id)
    try:
        return SuccessResponse(data=await service.get_status(kb_id, tasker=tasker))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeGraphRouter.post("/databases/{kb_id}/graph-build/config")
async def configure_graph_build(
    kb_id: str,
    data: Annotated[dict[str, Any], Body()],
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
) -> JSONResponse:
    """保存并锁定图谱抽取配置。"""
    service, _ = await _require_graph_service(auth, kb_id, ResourcePermission.MANAGE)
    try:
        config = await service.configure(
            kb_id,
            extractor_type=data.get("extractor_type"),
            extractor_options=data.get("extractor_options") or {},
            created_by=str(auth.get_user().id),
        )
        return SuccessResponse(data={"status": "success", "config": config}, msg="图谱抽取配置已锁定")
    except ValueError as exc:
        status_code = 409 if "已锁定" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@KnowledgeGraphRouter.post("/databases/{kb_id}/graph-build/index")
async def index_graph_build(
    kb_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
) -> JSONResponse:
    """提交图谱构建任务。"""
    service, database = await _require_graph_service(auth, kb_id, ResourcePermission.MANAGE)
    if await _has_running_graph_task(kb_id):
        raise HTTPException(status_code=409, detail="该知识库已有正在运行的图谱构建任务")
    try:
        graph_status = await service.get_status(kb_id)
        if not graph_status.get("locked"):
            raise HTTPException(status_code=400, detail="请先确认并锁定图谱抽取配置")
        task, created = await tasker.enqueue_unique_by_payload(
            name=f"图谱构建 ({database.name})",
            task_type=GRAPH_TASK_TYPE,
            payload={"kb_id": kb_id, "action": "build"},
            payload_match={"kb_id": kb_id},
        )
        if not created:
            raise HTTPException(status_code=409, detail="该知识库已有正在运行的图谱构建任务")
        return SuccessResponse(data={"status": "queued", "task_id": task.id}, msg="图谱构建任务已提交")
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeGraphRouter.get("/databases/{kb_id}/graph-build/failed-chunks")
async def get_graph_build_failed_chunks(
    kb_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    limit: Annotated[int, Query(ge=1, le=10)] = 10,
) -> JSONResponse:
    """获取图谱抽取失败的 Chunk 样例。"""
    service, _ = await _require_graph_service(auth, kb_id)
    return SuccessResponse(data=await service.get_failed_chunk_samples(kb_id, limit))


@KnowledgeGraphRouter.post("/databases/{kb_id}/graph-build/reset")
async def reset_graph_build(
    kb_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    data: Annotated[dict[str, Any] | None, Body()] = None,
) -> JSONResponse:
    """重置知识库图谱及构建状态。"""
    service, _ = await _require_graph_service(auth, kb_id, ResourcePermission.MANAGE)
    if await _has_running_graph_task(kb_id):
        raise HTTPException(status_code=409, detail="该知识库存在正在运行的图谱构建任务，无法重置")
    data = data or {}
    result = await service.reset(
        kb_id,
        clear_extraction_result=bool(data.get("clear_extraction_result", True)),
        clear_config=bool(data.get("clear_config", False)),
    )
    return SuccessResponse(data=result, msg=result.get("message", "图谱构建状态已重置"))


@KnowledgeGraphRouter.post("/databases/{kb_id}/graph-build/reconcile")
async def reconcile_graph_build(
    kb_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    data: Annotated[dict[str, Any] | None, Body()] = None,
) -> JSONResponse:
    """提交图谱向量索引修复任务。"""
    _, database = await _require_graph_service(auth, kb_id, ResourcePermission.MANAGE)
    data = data or {}
    mode = data.get("mode") or "failed"
    if mode not in {"failed", "all_vectors"}:
        raise HTTPException(status_code=400, detail="mode 必须是 failed 或 all_vectors")
    if await _has_running_graph_task(kb_id):
        raise HTTPException(status_code=409, detail="该知识库已有正在运行的图谱构建任务")
    task, created = await tasker.enqueue_unique_by_payload(
        name=f"图谱向量索引修复 ({database.name})",
        task_type=GRAPH_TASK_TYPE,
        payload={"kb_id": kb_id, "action": "reconcile", "reconcile_mode": mode},
        payload_match={"kb_id": kb_id},
    )
    if not created:
        raise HTTPException(status_code=409, detail="该知识库已有正在运行的图谱构建任务")
    return SuccessResponse(
        data={"status": "queued", "task_id": task.id, "mode": mode},
        msg="图谱向量索引修复任务已提交",
    )
