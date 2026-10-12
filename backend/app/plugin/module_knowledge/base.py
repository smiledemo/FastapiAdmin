
from abc import ABC, abstractmethod
import asyncio
import os
from typing import Any

from app.ai_services.ocr_service import parse_document
from app.core.logger import logger
from redis.asyncio.client import Redis
from app.utils.datetime_utils import utc_isoformat
from app.utils.minio_util import minio_client
from app.core.base_schema import AuthSchema
from app.plugin.module_knowledge.chunking.ragflow_like.presets import ensure_chunk_defaults_in_additional_params
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper
from app.plugin.module_knowledge.utils.kb_utils import is_minio_url, parse_minio_url, prepare_item_metadata, resolve_processing_params, sanitize_processing_params


class FileStatus:
    # 类属性 UPLOADED，值 "uploaded"，表示文件已上传
    UPLOADED = "uploaded"
    # 类属性 PARSING，值 "parsing"，表示文件解析中
    PARSING = "parsing"
    # 类属性 PARSED，值 "parsed"，表示文件已解析完成
    PARSED = "parsed"
    # 类属性 ERROR_PARSING，值 "error_parsing"，表示文件解析失败
    ERROR_PARSING = "error_parsing"
    # 类属性 INDEXING，值 "indexing"，表示文件入库中
    INDEXING = "indexing"
    # 类属性 INDEXED，值 "indexed"，表示文件已入库完成
    INDEXED = "indexed"
    # 类属性 ERROR_INDEXING，值 "error_indexing"，表示文件入库失败
    ERROR_INDEXING = "error_indexing"

class KnowledgeBase(ABC):
    """知识库抽象基类，不能被直接实例化，只能被继承，定义统一接口"""

    kb_type = ""
    name = ""
    description = ""
    requires_embedding_model = True
    supports_documents = True
    apply_chunk_defaults = True

    def __init__(self, work_dir: str):
        """
        初始化知识库

        参数:
        work_dir: str - 工作目录
        """

        self.work_dir = work_dir
        self.databases_meta: dict[str, dict] = {}
        self.benchmarks_meta: dict[str, dict] = {}
        self._metadata_loaded = False # 标记元数据是否已加载

        # 暂时不先创建，后续真正实现milvus时，再开放
        # os.makedirs(work_dir, exist_ok=True)

    def _file_record_to_meta(self, record: Any) -> dict:
        return {
            "file_id": record.file_id,
            "kb_id": record.kb_id,
            "parent_id": record.parent_id,
            "filename": record.filename,
            "file_type": record.file_type,
            "path": record.path,
            "markdown_file": record.markdown_file,
            "status": record.status,
            "content_hash": record.content_hash,
            "size": record.file_size,
            "chunk_count": int(getattr(record, "chunk_count", 0) or 0),
            "token_count": int(getattr(record, "token_count", 0) or 0),
            "content_type": record.content_type,
            "processing_params": sanitize_processing_params(record.processing_params),
            "is_folder": record.is_folder,
            "error": record.error_message,
            "created_by": record.created_by,
            "updated_by": record.updated_by,
            "created_at": utc_isoformat(record.created_at) if record.created_at else None,
            "updated_at": utc_isoformat(record.updated_at) if record.updated_at else None,
            "original_filename": record.original_filename,
            "minio_url": record.minio_url,
        }

    async def _load_file_meta(self, kb_id: str, file_id: str, *, refresh: bool = False) -> dict:
        del refresh

        record = await KnowledgeFilesMapper().get_by_file_id(file_id)
        if record is None or record.kb_id != kb_id:
            raise ValueError(f"File {file_id} not found")

        return self._file_record_to_meta(record)

    @abstractmethod
    def get_query_params_config(self, kb_id: str, **kwargs) -> dict:
        """
        获取知识库类型的查询参数配置

        Args:
            kb_id: 数据库ID
            **kwargs: 额外参数

        Returns:
            dict: {
                "type": "kb_type",
                "options": [
                    {
                        "key": "param_name",
                        "label": "参数名称",
                        "type": "select|number|boolean",
                        "default": default_value,
                        "options": [...],  # 对于 select 类型
                        "description": "参数描述",
                        "min": 1,  # 对于 number 类型
                        "max": 100,
                        "step": 0.1
                    },
                    ...
                ]
            }
        """
        pass

    @classmethod
    def validate_additional_params(cls, additional_params: dict | None) -> dict:
        """校验并规范化类型特定配置。"""
        return dict(additional_params or {})

    @classmethod
    def normalize_additional_params(cls, additional_params: dict | None) -> dict:
        """规范化 additional_params，仅文档型知识库补充分块默认值。"""
        params = cls.validate_additional_params(additional_params)
        if cls.apply_chunk_defaults:
            return ensure_chunk_defaults_in_additional_params(params)
        return params

    @classmethod
    async def add_file_record(
        cls,
        kb_id: str,
        item: str,
        params: dict | None = None,
        operator_id: str | None = None,
        *,
        additional_params: dict[str, Any],
    ) -> dict:
        """
        Add a file record to metadata (Status: UPLOADED)

        Args:
            kb_id: Database ID
            item: File path or URL
            params: Parameters
            operator_id: Operator ID who created the file

        Returns:
            File metadata record
        """

        params = params or {}
        content_type = params.get("content_type", "file")

        # Prepare metadata
        metadata = await prepare_item_metadata(item, content_type, kb_id, params=params)
        file_id = metadata["file_id"]
        metadata["processing_params"] = resolve_processing_params(
            kb_additional_params=additional_params,
            file_processing_params=metadata.get("processing_params"),
        )

        # Fallback: fetch file size from MinIO if not provided
        if metadata.get("size") is None and content_type == "file":
            try:
                file_path = metadata.get("path") or item
                if is_minio_url(file_path):
                    bucket_name, obj_name = parse_minio_url(file_path)
                    file_size = await minio_client.astat_file(bucket_name, obj_name)
                    if file_size is not None:
                        metadata["size"] = file_size
            except Exception as exc:
                logger.warning(f"Failed to stat file size from MinIO for {item}: {exc}")

        # Initial status
        metadata["status"] = FileStatus.UPLOADED
        metadata["created_at"] = utc_isoformat()
        if operator_id:
            metadata["created_by"] = operator_id

        await cls._persist_file_meta(file_id, metadata)

        return metadata

    @classmethod
    def _file_meta_to_record_data(cls, meta: dict) -> dict[str, Any]:
        return {
            "kb_id": meta.get("kb_id"),
            "parent_id": meta.get("parent_id"),
            "filename": meta.get("filename") or "",
            "original_filename": meta.get("original_filename"),
            "file_type": meta.get("file_type"),
            "path": meta.get("path"),
            "minio_url": meta.get("minio_url"),
            "markdown_file": meta.get("markdown_file"),
            "status": meta.get("status"),
            "content_hash": meta.get("content_hash"),
            "file_size": meta.get("size"),
            "chunk_count": int(meta.get("chunk_count") or 0),
            "token_count": int(meta.get("token_count") or 0),
            "content_type": meta.get("content_type"),
            "processing_params": sanitize_processing_params(meta.get("processing_params")),
            "is_folder": meta.get("is_folder", False),
            "error_message": meta.get("error"),
            "created_id": cls._optional_int(meta.get("created_by")),
            "updated_id": cls._optional_int(meta.get("updated_by")),
        }

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        """将元数据中的用户 ID 规范化为模型审计字段所需的整数。"""
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    async def _persist_file_meta(cls, file_id: str, meta: dict) -> None:
        """Persist one file metadata record without storing it on the KB instance."""

        data = cls._file_meta_to_record_data(meta)
        if not data.get("kb_id"):
            return

        await KnowledgeFilesMapper().upsert_for_kb_crud(
            file_id=file_id, data=data
        )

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

    async def parse_file(
        self,
        kb_id: str,
        file_id: str,
        operator_id: str | None = None,
        *,
        additional_params: dict[str, Any],
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
    ) -> dict:
        """
        Parse file to Markdown and save to MinIO (Status: PARSING -> PARSED/ERROR_PARSING)

        Args:
            kb_id: Database ID
            file_id: File ID
            operator_id: ID of the user performing the operation

        Returns:
            Updated file metadata
        """
        # Validate current status - only allow parsing from these states
        allowed_statuses = {
            FileStatus.UPLOADED,
            FileStatus.ERROR_PARSING,
            "failed",  # Legacy status
        }


        file_repo = KnowledgeFilesMapper()
        owner_filter = (
            {"processing_task_id": processing_task_id, "processing_owner": processing_owner}
            if processing_task_id is not None and processing_owner is not None
            else {}
        )
        claim_data = {
            "status": FileStatus.PARSING,
            "error_message": None,
            "processing_task_id": processing_task_id,
            "processing_owner": processing_owner,
        }
        if operator_id:
            claim_data["updated_by"] = operator_id
        claimed_record = await file_repo.update_fields_if_status(
            kb_id=kb_id,
            file_id=file_id,
            allowed_statuses=allowed_statuses,
            data=claim_data,
        )
        if claimed_record is None:
            current_meta = await self._load_file_meta(kb_id, file_id)
            current_status = current_meta.get("status")
            raise ValueError(
                f"Cannot parse file with status '{current_status}'. "
                f"File must be in one of these states: {', '.join(allowed_statuses)}"
            )

        file_meta = self._file_record_to_meta(claimed_record)
        file_path = file_meta.get("path")
        if not file_path:
            message = f"File {file_id} has no valid path in metadata"
            update_data = {"status": FileStatus.ERROR_PARSING, "error_message": message}
            if operator_id:
                update_data["updated_by"] = operator_id
            update_data.update({"processing_task_id": None, "processing_owner": None})
            updated_record = await file_repo.update_fields_if_status(
                file_id=file_id,
                kb_id=kb_id,
                allowed_statuses={FileStatus.PARSING},
                data=update_data,
                **owner_filter,
            )
            if updated_record is None and processing_owner is not None:
                raise asyncio.CancelledError("File processing owner was lost")
            raise ValueError(message)

        try:

            # Prepare params
            # 合并文件、请求中的 OCR 和分块参数
            params = resolve_processing_params(
                kb_additional_params=additional_params,
                file_processing_params=file_meta.get("processing_params"),
            )

            params["image_bucket"] = minio_client.KB_BUCKETS["images"]
            params["image_prefix"] = f"{kb_id}/kb-images"

            markdown_content = await parse_document(
                source=file_path,
                params=params,
            )

            # Save Markdown to MinIO
            markdown_file_path = await self._save_markdown_to_minio(kb_id, file_id, markdown_content)

            # Update metadata
            file_meta["status"] = FileStatus.PARSED
            file_meta["markdown_file"] = markdown_file_path
            file_meta["error"] = None
            file_meta["updated_at"] = utc_isoformat()
            if operator_id:
                file_meta["updated_by"] = operator_id
            update_data = {
                "status": FileStatus.PARSED,
                "markdown_file": markdown_file_path,
                "error_message": None,
                "processing_task_id": None,
                "processing_owner": None,
            }
            if operator_id:
                update_data["updated_by"] = operator_id
            updated_record = await file_repo.update_fields_if_status(
                file_id=file_id,
                kb_id=kb_id,
                allowed_statuses={FileStatus.PARSING},
                data=update_data,
                **owner_filter,
            )
            if updated_record is None:
                raise asyncio.CancelledError("File processing owner was lost")

            return file_meta

        except (Exception, asyncio.CancelledError) as e:
            if isinstance(e, asyncio.CancelledError):
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling():
                    current_task.uncancel()
            error_msg = "File parsing was cancelled" if isinstance(e, asyncio.CancelledError) else str(e)
            logger.error(f"Failed to parse file {file_id}: {error_msg}")

            file_meta["status"] = FileStatus.ERROR_PARSING
            file_meta["error"] = error_msg
            file_meta["updated_at"] = utc_isoformat()
            if operator_id:
                file_meta["updated_by"] = operator_id
            update_data = {
                "status": FileStatus.ERROR_PARSING,
                "error_message": error_msg,
                "processing_task_id": None,
                "processing_owner": None,
            }
            if operator_id:
                update_data["updated_by"] = operator_id
            updated_record = await file_repo.update_fields_if_status(
                file_id=file_id,
                kb_id=kb_id,
                allowed_statuses={FileStatus.PARSING},
                data=update_data,
                **owner_filter,
            )
            if updated_record is None and processing_owner is not None:
                raise asyncio.CancelledError("File processing owner was lost")

            raise

    async def update_file_params(
        self,
        kb_id: str,
        file_id: str,
        params: dict,
        operator_id: str | None = None,
        *,
        additional_params: dict[str, Any],
    ) -> None:
        """Update file processing params"""
        # Skip if no params to update
        if not params:
            return

        file_meta = await self._load_file_meta(kb_id, file_id)
        current_params = file_meta.get("processing_params", {}) or {}
        logger.debug(f"[update_file_params] file_id={file_id}, current_params={current_params}, new_params={params}")

        current_params = resolve_processing_params(
            kb_additional_params=additional_params,
            file_processing_params=current_params,
            request_params=params,
        )

        file_meta["processing_params"] = current_params
        file_meta["updated_at"] = utc_isoformat()
        if operator_id:
            file_meta["updated_by"] = operator_id

        logger.debug(f"[update_file_params] file_id={file_id}, updated_params={current_params}")

        update_data = {"processing_params": sanitize_processing_params(current_params)}
        if operator_id:
            update_data["updated_by"] = operator_id
        record = await KnowledgeFilesMapper().update_fields(file_id=file_id, kb_id=kb_id, data=update_data)
        if record is None:
            raise ValueError(f"File {file_id} not found")

    async def _save_markdown_to_minio(self, kb_id: str, file_id: str, content: str) -> str:
        """Save markdown content to MinIO and return HTTP URL"""

        bucket_name = minio_client.KB_BUCKETS["parsed"]
        await asyncio.to_thread(minio_client.ensure_bucket, bucket_name=bucket_name)

        object_name = f"{kb_id}/parsed/{file_id}.md"
        data = content.encode("utf-8")

        # Return standard HTTP URL from UploadResult
        upload_result = await minio_client.aupload_file(
            bucket_name=bucket_name,
            object_name=object_name,
            data=data,
        )

        return upload_result.url

    async def _read_minio_bytes(self, file_path: str) -> bytes:

        if not file_path or not is_minio_url(file_path):
            raise ValueError(f"Invalid MinIO path format: {file_path}")

        bucket_name, object_name = parse_minio_url(file_path)
        return await minio_client.adownload_file(bucket_name, object_name)

    async def _read_markdown_from_minio(self, file_path: str) -> str:
        """Read markdown content from MinIO"""
        content_bytes = await self._read_minio_bytes(file_path)
        return content_bytes.decode("utf-8")

    @abstractmethod
    async def index_file(
        self,
        kb_id: str,
        file_id: str,
        operator_id: str | None = None,
        *,
        embedding_model_spec: str | None,
        additional_params: dict[str, Any],
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
    ) -> dict:
        """
        Index parsed file (Status: INDEXING -> INDEXED/ERROR_INDEXING)

        Args:
            kb_id: Database ID
            file_id: File ID
            operator_id: ID of the user performing the operation

        Returns:
            Updated file metadata
        """
        pass