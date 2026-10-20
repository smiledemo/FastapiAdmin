
from app.plugin.module_knowledge.knowledge_base.crud import KnowledgeBasesMapper
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper
from app.plugin.module_knowledge.read_models import KnowledgeBaseDetail
from app.utils.datetime_utils import utc_isoformat


class KnowledgeGraphService:
    """
    knowledge_graph服务层
    """

    async def get_database_info(self, kb_id: str, include_files: bool = False) -> KnowledgeBaseDetail | None:
        """获取知识库详情。"""

        kb_repo = KnowledgeBasesMapper()
        kb = await kb_repo.get_by_kb_id(kb_id)
        if kb is None:
            return None

        files = None
        files_truncated = False
        files_page_size = None
        if include_files:

            repo = KnowledgeFilesMapper()
            records, total = await repo.list_documents(kb_id=kb_id, page=1, page_size=500)
            files = {
                record.file_id: {
                    "file_id": record.file_id,
                    "filename": record.filename,
                    "path": getattr(record, "path", "") or "",
                    "markdown_file": getattr(record, "markdown_file", "") or "",
                    "type": getattr(record, "file_type", "") or "",
                    "status": getattr(record, "status", None) or "uploaded",
                    "created_at": utc_isoformat(record.created_at) if getattr(record, "created_at", None) else None,
                    "is_folder": bool(getattr(record, "is_folder", False)),
                    "parent_id": getattr(record, "parent_id", None),
                    "chunk_count": int(getattr(record, "chunk_count", 0) or 0),
                    "token_count": int(getattr(record, "token_count", 0) or 0),
                }
                for record in records
            }
            files_truncated = total > len(records)
            files_page_size = 500

        file_stats = await self._get_database_file_stats(kb_id)
        return KnowledgeBaseDetail(
            **self._database_read_fields(kb, stats=file_stats),
            mindmap=kb.mindmap,
            sample_questions=tuple(kb.sample_questions or []),
            files=files,
            files_truncated=files_truncated,
            files_page_size=files_page_size,
        )