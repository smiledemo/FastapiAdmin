

from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.logger import logger
from app.plugin.module_knowledge.eval.benchmark_generation import DEFAULT_BENCHMARK_GENERATION_CONCURRENCY, MAX_BENCHMARK_GENERATION_CONCURRENCY
from app.plugin.module_knowledge.knowledge_eval.crud import EvaluationMapper
from app.plugin.module_knowledge.permissions.knowledge_access import KnowledgeBaseAccessService
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission

from .service import EvaluationService

KnowledgeEvaluationRouter = APIRouter(prefix="/knowledge_evaluation", tags=["knowledge_evaluation模块"])

class GenerateDatasetRequest(BaseModel):
    name: str = Field(default="自动生成评估数据集", min_length=1, max_length=100)
    description: str = ""
    count: int = Field(default=10, ge=1, le=100)
    neighbors_count: int = Field(default=1, ge=0, le=10)
    concurrency_count: int = Field(
        default=DEFAULT_BENCHMARK_GENERATION_CONCURRENCY,
        ge=1,
        le=MAX_BENCHMARK_GENERATION_CONCURRENCY,
    )
    llm_model_spec: str = Field(..., min_length=1)
    generation_mode: Literal["vector", "graph_enhanced"] = "vector"
    graph_expand_top_k: int = Field(default=1, ge=1, le=3)


class RunEvaluationRequest(BaseModel):
    dataset_id: str = Field(..., min_length=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    retrieval_config: dict[str, Any] = Field(default_factory=dict, alias="model_config")


async def _get_evaluation_dataset_or_raise(dataset_id: str) -> Any:
    """加载评估数据集，不存在时返回统一的 404。"""

    dataset = await EvaluationMapper().get_dataset(dataset_id)
    if dataset is None:
        raise HTTPException(status_code=404, detail="评估数据集不存在")
    return dataset

@KnowledgeEvaluationRouter.post("/databases/{kb_id}/datasets/upload")
async def upload_evaluation_dataset(
    kb_id: str,
    auth: Annotated[
                AuthSchema,
                Depends(AuthPermission([])),
            ],
    file: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form(""),
):
    """上传评估数据集"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    try:
        if not file.filename.endswith(".jsonl"):
            raise HTTPException(status_code=400, detail="仅支持JSONL格式文件")

        service = EvaluationService()
        result = await service.upload_dataset(
            kb_id=kb_id,
            file_content=await file.read(),
            filename=file.filename,
            name=name,
            description=description,
            created_by=auth.get_user().id,
        )
        return SuccessResponse(data=result)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"上传评估数据集失败: {e}")
        raise HTTPException(status_code=500, detail=f"上传评估数据集失败: {str(e)}")

@KnowledgeEvaluationRouter.get("/databases/{kb_id}/datasets")
async def list_evaluation_datasets(
    kb_id: str,
    auth: Annotated[
        AuthSchema,
        Depends(AuthPermission([])),
    ],
) -> JSONResponse:
    """获取知识库的评估数据集列表。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.READ)
    try:
        datasets = await EvaluationService().list_datasets(kb_id)
        return SuccessResponse(data=datasets)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"获取评估数据集列表失败: {exc}")
        raise HTTPException(status_code=500, detail=f"获取评估数据集列表失败: {exc}") from exc


@KnowledgeEvaluationRouter.get("/databases/{kb_id}/runs")
async def list_evaluation_runs(
    kb_id: str,
    auth: Annotated[
            AuthSchema,
            Depends(AuthPermission([])),
        ]
):
    """获取知识库评估运行历史"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.READ)
    try:
        runs = await EvaluationService().list_runs(kb_id)
        return SuccessResponse(data=runs)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取评估运行历史失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取评估运行历史失败: {str(e)}")


@KnowledgeEvaluationRouter.get("/databases/{kb_id}/datasets/{dataset_id}")
async def get_evaluation_dataset(
    kb_id: str,
    dataset_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
):
    """分页获取评估基准及题目。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.READ)
    try:
        return SuccessResponse(
            data=await EvaluationService().get_dataset_detail(kb_id, dataset_id, page, page_size)
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.get("/datasets/{dataset_id}/download")
async def download_evaluation_dataset(
    dataset_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """下载 JSONL 格式的评估基准。"""
    dataset = await _get_evaluation_dataset_or_raise(dataset_id)
    await KnowledgeBaseAccessService.require_by_kb_id(auth, dataset.kb_id, ResourcePermission.READ)
    try:
        exported = await EvaluationService().export_dataset_jsonl(dataset_id)
        filename = exported["filename"]
        return Response(
            content=exported["content"].encode("utf-8"),
            media_type="application/x-ndjson; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.delete("/datasets/{dataset_id}")
async def delete_evaluation_dataset(
    dataset_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """删除评估基准及其题目。"""
    dataset = await _get_evaluation_dataset_or_raise(dataset_id)
    await KnowledgeBaseAccessService.require_by_kb_id(auth, dataset.kb_id, ResourcePermission.MANAGE)
    await EvaluationService().delete_dataset(dataset_id)
    return SuccessResponse(msg="评估基准已删除")


@KnowledgeEvaluationRouter.post("/databases/{kb_id}/datasets/generate")
async def generate_evaluation_dataset(
    kb_id: str,
    data: GenerateDatasetRequest,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """提交自动生成评估基准任务。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    try:
        result = await EvaluationService().generate_dataset(
            kb_id=kb_id,
            created_by=str(auth.get_user().id),
            **data.model_dump(),
        )
        return SuccessResponse(data=result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.post("/databases/{kb_id}/datasets/{dataset_id}/resume")
async def resume_evaluation_dataset(
    kb_id: str,
    dataset_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """继续生成失败的评估基准。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    try:
        result = await EvaluationService().resume_dataset_generation(
            kb_id, dataset_id, str(auth.get_user().id)
        )
        return SuccessResponse(data=result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.post("/databases/{kb_id}/runs")
async def run_evaluation(
    kb_id: str,
    data: RunEvaluationRequest,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """提交 RAG 评估任务。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    try:
        run_id = await EvaluationService().run_evaluation(
            kb_id=kb_id,
            dataset_id=data.dataset_id,
            name=data.name,
            model_config=data.retrieval_config,
            created_by=str(auth.get_user().id),
        )
        return SuccessResponse(data={"run_id": run_id})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.get("/databases/{kb_id}/runs/{run_id}")
async def get_evaluation_run_results(
    kb_id: str,
    run_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    result_filter: str = Query(default="all"),
):
    """分页获取逐题评估结果。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.READ)
    try:
        result = await EvaluationService().get_run_results(
            kb_id, run_id, page, page_size, result_filter
        )
        return SuccessResponse(data=result)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@KnowledgeEvaluationRouter.delete("/databases/{kb_id}/runs/{run_id}")
async def delete_evaluation_run(
    kb_id: str,
    run_id: str,
    auth: Annotated[AuthSchema, Depends(AuthPermission([]))],
):
    """删除一条评估运行记录。"""
    await KnowledgeBaseAccessService.require_by_kb_id(auth, kb_id, ResourcePermission.MANAGE)
    try:
        await EvaluationService().delete_run(kb_id, run_id)
        return SuccessResponse(msg="评估记录已删除")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

