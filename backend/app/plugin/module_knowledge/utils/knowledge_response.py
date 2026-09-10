
from typing import Any

from app.plugin.module_knowledge.knowledge_base.schema import KnowledgeBaseDetail, KnowledgeBaseSummary
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission
from app.plugin.module_knowledge.utils.security import redact_sensitive_params
from app.utils.datetime_utils import utc_isoformat


def _knowledge_base_stats(database: KnowledgeBaseSummary) -> dict[str, int]:
    """组装兼容现有接口的嵌套统计字段。"""
    return {
        "file_count": database.file_count,
        "folder_count": database.folder_count,
        "row_count": database.row_count,
        "total_size": database.total_size,
        "chunk_count": database.chunk_count,
        "token_count": database.token_count,
        "pending_parse_count": database.pending_parse_count,
        "pending_index_count": database.pending_index_count,
        "processing_count": database.processing_count,
    }

def serialize_knowledge_base(
    database: KnowledgeBaseSummary,
    *,
    permission: ResourcePermission | None = None,
    redact_secrets: bool = False,
    row_count_fallback: bool = False,
) -> dict[str, Any]:
    """转换单个知识库读取模型，并保留现有 HTTP 字段兼容性。"""
    stats = _knowledge_base_stats(database)
    additional_params = dict(database.additional_params)
    if redact_secrets:
        additional_params = redact_sensitive_params(additional_params)
    additional_params["stats"] = stats

    response = {
        "kb_id": database.kb_id,
        "name": database.name,
        "description": database.description,
        "kb_type": database.kb_type,
        "embedding_model_spec": database.embedding_model_spec,
        "llm_model_spec": database.llm_model_spec,
        "query_params": dict(database.query_params),
        "metadata": dict(additional_params),
        "created_by": database.created_by,
        "created_time": utc_isoformat(database.created_time) if database.created_time else None,
        "status": "已连接",
        "stats": stats,
        "row_count": (database.row_count or database.file_count) if row_count_fallback else database.row_count,
        "share_config": database.share_config,
        "additional_params": additional_params,
    }

    effective_permission = permission or database.effective_permission
    if effective_permission is not None:
        response["effective_permission"] = effective_permission.value
        response["can_manage"] = effective_permission == ResourcePermission.MANAGE

    if isinstance(database, KnowledgeBaseDetail):
        response["mindmap"] = database.mindmap
        response["sample_questions"] = list(database.sample_questions)
        if database.files is not None:
            response["files"] = database.files
            response["files_truncated"] = database.files_truncated
            response["files_page_size"] = database.files_page_size

    return response


def serialize_knowledge_base_list(databases: list[KnowledgeBaseSummary]) -> dict[str, list[dict[str, Any]]]:
    """转换知识库摘要列表为现有列表接口响应。"""
    return {"databases": [serialize_knowledge_base(database, row_count_fallback=True) for database in databases]}


def serialize_kb_config(row: Any) -> dict[str, Any]:
    """将知识库记录转换为最小运行配置快照。"""
    additional_params = dict(row.additional_params or {})
    additional_params.pop("stats", None)
    return {
        "kb_id": row.kb_id,
        "kb_type": row.kb_type or "milvus",
        "embedding_model_spec": row.embedding_model_spec,
        "query_params": row.query_params,
        "additional_params": additional_params,
    }