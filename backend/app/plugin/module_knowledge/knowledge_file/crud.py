from types import SimpleNamespace
from typing import Any

from sqlalchemy import DateTime, String, case, cast, func, literal, or_, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_services.model.models_business import TaskRecord
from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema, PageResultSchema
from app.core.database import async_db_session
from app.utils.datetime_utils import utc_now

from .model import KnowledgeFilesModel
from .schema import KnowledgeFilesCreateSchema, KnowledgeFilesUpdateSchema


class KnowledgeFilesCRUD(CRUDBase[KnowledgeFilesModel, KnowledgeFilesCreateSchema, KnowledgeFilesUpdateSchema]):
    """知识文件数据层"""

    def __init__(self, auth: AuthSchema) -> None:
        """
        初始化CRUD数据层

        参数:
        - auth (AuthSchema): 认证信息模型
        """
        super().__init__(model=KnowledgeFilesModel, auth=auth)


    async def list_same_name_files(self, kb_id: str, filename: str) -> list[KnowledgeFilesModel]:
        normalized_filename = filename.strip()
        if not normalized_filename:
            return []

        result = await self.db.execute(
            select(KnowledgeFilesModel)
            .where(
                KnowledgeFilesModel.kb_id == kb_id,
                KnowledgeFilesModel.is_folder.is_(False),
                func.lower(KnowledgeFilesModel.filename) == normalized_filename.lower(),
                or_(KnowledgeFilesModel.status.is_(None), KnowledgeFilesModel.status != "failed"),
            )
            .order_by(KnowledgeFilesModel.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_by_file_id_for_kb(self, kb_id: str, file_id: str) -> KnowledgeFilesModel | None:
        """在已完成知识库授权后，按知识库范围查询文件。"""
        stmt = select(KnowledgeFilesModel).where(
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.file_id == file_id,
            KnowledgeFilesModel.is_deleted.is_(False),
        )
        if self.auth.user and not self.auth.user.is_superuser and self.auth.tenant_id is not None:
            stmt = stmt.where(KnowledgeFilesModel.tenant_id == self.auth.tenant_id)
        result = await self.db.execute(stmt)
        return result.scalars().first()

    async def page_by_kb_crud(
        self,
        *,
        kb_id: str,
        offset: int,
        limit: int,
        parent_id: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
    ) -> PageResultSchema:
        """在已完成知识库授权后分页查询文件，不再叠加通用数据范围。"""
        conditions = [
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.is_deleted.is_(False),
        ]
        if parent_id is not None:
            conditions.append(KnowledgeFilesModel.parent_id == parent_id)
        if status:
            conditions.append(KnowledgeFilesModel.status == status)
        if keyword:
            conditions.append(KnowledgeFilesModel.filename.like(f"%{keyword}%"))
        if self.auth.user and not self.auth.user.is_superuser and self.auth.tenant_id is not None:
            conditions.append(KnowledgeFilesModel.tenant_id == self.auth.tenant_id)

        total = (await self.db.execute(
            select(func.count()).select_from(KnowledgeFilesModel).where(*conditions)
        )).scalar() or 0
        result = await self.db.execute(
            select(KnowledgeFilesModel)
            .where(*conditions)
            .order_by(KnowledgeFilesModel.file_type.asc(), KnowledgeFilesModel.id.asc())
            .offset(offset)
            .limit(limit)
        )
        return PageResultSchema(
            page_no=offset // limit + 1 if limit else 1,
            page_size=limit,
            total=total,
            has_next=offset + limit < total,
            items=list(result.scalars().all()),
        )


class KnowledgeFilesMapper:
    """ 无auth操作kb_file"""

    _writable_fields = {
        "kb_id",
        "parent_id",
        "filename",
        "original_filename",
        "file_type",
        "path",
        "minio_url",
        "markdown_file",
        "status",
        "content_hash",
        "file_size",
        "chunk_count",
        "token_count",
        "content_type",
        "processing_params",
        "is_folder",
        "error_message",
        "processing_task_id",
        "processing_owner",
        "created_by",
        "updated_by",
    }

    @staticmethod
    async def fail_task_processing_in_session(
        session: AsyncSession,
        *,
        task_id: str,
        error: str,
    ) -> int:
        """仅收敛仍由指定 Durable Task 持有的文件处理中间态。

        解析和索引状态通过一条 ``CASE UPDATE`` 分别转换为对应错误状态，
        同时清理任务与 worker 租约。方法复用调用方传入的 session，不自行
        提交事务，从而可以和 Durable Task 的失败终态原子提交。

        Args:
            session: Durable Task 当前事务使用的异步数据库会话。
            task_id: 持有文件处理租约的任务 ID。
            error: 写入文件记录的失败原因。

        Returns:
            实际更新的知识文件记录数量。
        """
        result = await session.execute(
            update(KnowledgeFilesModel)
            .where(
                KnowledgeFilesModel.processing_task_id == str(task_id),
                KnowledgeFilesModel.status.in_(["parsing", "indexing"]),
            )
            .values(
                status=case(
                    (KnowledgeFilesModel.status == "parsing", "error_parsing"),
                    else_="error_indexing",
                ),
                error_message=error,
                processing_task_id=None,
                processing_owner=None,
                updated_at=func.now(),
            )
        )
        return int(result.rowcount or 0)

    @classmethod
    def _sanitize_data(cls, data: dict[str, Any]) -> dict[str, Any]:
        sanitized = {key: value for key, value in data.items() if key in cls._writable_fields}
        if sanitized:
            sanitized["updated_at"] = utc_now()
        return sanitized

    async def upsert_for_kb_crud(
            self, file_id: str, data: dict
        ) -> KnowledgeFilesModel:
            """在已完成知识库管理授权后写入文件元数据。
    
            此方法刻意不调用基类 ``get/update``，因为共享管理员通常不满足
            文件记录的通用数据范围；访问范围已由调用方的知识库授权确认。
            """
            sanitized_data = self._sanitize_data(data)
            async with async_db_session() as session:
                async with session.begin():
                    result = await session.execute(select(KnowledgeFilesModel).where(KnowledgeFilesModel.file_id == file_id))
                    existing = result.scalar_one_or_none()
                    if existing is None:
                        record = KnowledgeFilesModel(file_id=file_id, **sanitized_data)
                        session.add(record)
                        return record
                    for key, value in sanitized_data.items():
                        setattr(existing, key, value)
                    return existing

    async def query_kb_file_stats(self, kb_id: str, *, session: AsyncSession) -> dict[str, int]:
        """在调用方事务中直接聚合文件统计，绕过读取缓存。"""
        non_folder = KnowledgeFilesModel.is_folder.is_(False)
        result = await session.execute(
            select(
                func.count(KnowledgeFilesModel.file_id).label("row_count"),
                func.sum(case((non_folder, 1), else_=0)).label("file_count"),
                func.sum(case((KnowledgeFilesModel.is_folder.is_(True), 1), else_=0)).label("folder_count"),
                func.coalesce(func.sum(case((non_folder, KnowledgeFilesModel.file_size), else_=0)), 0).label("total_size"),
                func.coalesce(func.sum(case((non_folder, KnowledgeFilesModel.chunk_count), else_=0)), 0).label("chunk_count"),
                func.coalesce(func.sum(case((non_folder, KnowledgeFilesModel.token_count), else_=0)), 0).label("token_count"),
                func.sum(case((non_folder & (KnowledgeFilesModel.status == "uploaded"), 1), else_=0)).label(
                    "pending_parse_count"
                ),
                func.sum(case((non_folder & KnowledgeFilesModel.status.in_(["parsed", "error_indexing"]), 1), else_=0)).label(
                    "pending_index_count"
                ),
                func.sum(
                    case(
                        (
                            non_folder & KnowledgeFilesModel.status.in_(["processing", "waiting", "parsing", "indexing"]),
                            1,
                        ),
                        else_=0,
                    )
                ).label("processing_count"),
            ).where(KnowledgeFilesModel.kb_id == kb_id)
        )
        row = result.one()

        return {
            "row_count": int(row.row_count or 0),
            "file_count": int(row.file_count or 0),
            "folder_count": int(row.folder_count or 0),
            "total_size": int(row.total_size or 0),
            "chunk_count": int(row.chunk_count or 0),
            "token_count": int(row.token_count or 0),
            "pending_parse_count": int(row.pending_parse_count or 0),
            "pending_index_count": int(row.pending_index_count or 0),
            "processing_count": int(row.processing_count or 0),
        }

    async def get_by_file_id(self, file_id: str) -> KnowledgeFilesModel | None:
        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeFilesModel).where(KnowledgeFilesModel.file_id == file_id)
            )
            return result.scalar_one_or_none()

    async def get_filenames_by_file_ids(self, *, kb_id: str, file_ids: list[str]) -> dict[str, str]:
        normalized_ids = [file_id for file_id in file_ids if file_id]
        if not normalized_ids:
            return {}
        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeFilesModel.file_id, KnowledgeFilesModel.filename).where(
                    KnowledgeFilesModel.kb_id == kb_id,
                    KnowledgeFilesModel.file_id.in_(normalized_ids),
                )
            )
            return {str(file_id): str(filename or "") for file_id, filename in result.all()}

    async def list_file_ids_by_filename_contains(
        self, *, kb_id: str, filename_pattern: str, limit: int = 10_000
    ) -> list[str]:
        normalized_pattern = filename_pattern.replace("%", "").strip().lower()
        if not normalized_pattern:
            return []
        escaped_pattern = normalized_pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeFilesModel.file_id)
                .where(
                    KnowledgeFilesModel.kb_id == kb_id,
                    KnowledgeFilesModel.is_folder.is_(False),
                    func.lower(KnowledgeFilesModel.filename).like(f"%{escaped_pattern}%", escape="\\"),
                )
                .order_by(KnowledgeFilesModel.file_id.asc())
                .limit(min(max(int(limit or 100), 1), 10_000))
            )
            return [str(file_id) for file_id in result.scalars().all()]

    async def update_fields_if_status(
        self,
        *,
        kb_id: str,
        file_id: str,
        allowed_statuses: set[str],
        data: dict[str, Any],
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
    ) -> KnowledgeFilesModel | None:
        lease_task_id = processing_task_id or data.get("processing_task_id")
        lease_owner = processing_owner or data.get("processing_owner")
        sanitized_data = self._sanitize_data(data)
        if not sanitized_data:
            return await self.get_by_file_id(file_id)

        filters = [
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.file_id == file_id,
            KnowledgeFilesModel.status.in_(sorted(allowed_statuses)),
        ]
        if processing_task_id is not None:
            filters.append(KnowledgeFilesModel.processing_task_id == processing_task_id)
        if processing_owner is not None:
            filters.append(KnowledgeFilesModel.processing_owner == processing_owner)
        async with async_db_session() as session:
            async with session.begin():
                if lease_task_id is not None and lease_owner is not None:
                    task_record = await session.scalar(
                        select(TaskRecord)
                        .where(
                            TaskRecord.id == lease_task_id,
                            TaskRecord.status == "running",
                            TaskRecord.worker_id == lease_owner,
                        )
                        .with_for_update()
                    )
                    if task_record is None:
                        return None
                    file_record = await session.scalar(select(KnowledgeFilesModel).where(*filters).with_for_update())
                    if file_record is None:
                        return None
                    database_now = await session.scalar(select(func.timezone("utc", func.clock_timestamp())))
                    if task_record.lease_expires_at is None or task_record.lease_expires_at <= database_now:
                        return None
                    for key, value in sanitized_data.items():
                        setattr(file_record, key, value)
                    await session.flush()
                    return file_record

                result = await session.execute(
                    update(KnowledgeFilesModel).where(*filters).values(**sanitized_data).returning(KnowledgeFilesModel)
                )
                return result.scalar_one_or_none()

    async def update_fields(
        self,
        *,
        file_id: str,
        data: dict[str, Any],
        kb_id: str | None = None,
    ) -> KnowledgeFilesModel | None:
        sanitized_data = self._sanitize_data(data)
        if not sanitized_data:
            return await self.get_by_file_id(file_id)

        filters = [KnowledgeFilesModel.file_id == file_id]
        if kb_id:
            filters.append(KnowledgeFilesModel.kb_id == kb_id)

        async with async_db_session() as session:
            result = await session.execute(select(KnowledgeFilesModel).where(*filters))
            record = result.scalar_one_or_none()
            if record is None:
                return None
            for key, value in sanitized_data.items():
                setattr(record, key, value)
            return record

    async def list_file_ids_by_exact_statuses(
        self,
        *,
        kb_id: str,
        statuses: list[str],
        after_file_id: str | None = None,
        limit: int = 500,
    ) -> list[str]:
        normalized_statuses = [status for status in statuses if status]
        if not normalized_statuses:
            return []

        normalized_limit = min(max(int(limit or 100), 1), 500)
        filters = [
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.is_folder.is_(False),
            KnowledgeFilesModel.status.in_(normalized_statuses),
        ]
        if after_file_id:
            filters.append(KnowledgeFilesModel.file_id > after_file_id)

        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeFilesModel.file_id)
                .where(*filters)
                .order_by(KnowledgeFilesModel.file_id.asc())
                .limit(normalized_limit)
            )
            return [str(file_id) for file_id in result.scalars().all()]

    async def detect_virtual_folder_data(self, kb_id: str) -> dict[str, int | bool]:
        """检测仍以相对路径保存的历史文件记录。"""
        path_record = KnowledgeFilesModel.filename.contains("/")
        async with async_db_session() as session:
            result = await session.execute(
                select(
                    func.count(KnowledgeFilesModel.file_id),
                    func.coalesce(
                        func.sum(
                            func.length(KnowledgeFilesModel.filename)
                            - func.length(func.replace(KnowledgeFilesModel.filename, "/", ""))
                        ),
                        0,
                    ),
                ).where(
                    KnowledgeFilesModel.kb_id == kb_id,
                    or_(KnowledgeFilesModel.is_folder.is_(False), KnowledgeFilesModel.is_folder.is_(None)),
                    path_record,
                )
            )
            file_count, remaining_steps = result.one()
        count = int(file_count or 0)
        return {
            "has_virtual_folders": count > 0,
            "file_count": count,
            "remaining_steps": int(remaining_steps or 0),
        }

    @staticmethod
    def _status_condition(status: str | None):
        # 构造状态对应的数据库过滤条件
        if not status or status == "all":
            return None
        if status == "indexed":
            return KnowledgeFilesModel.status.in_(["indexed", "done"])
        if status == "error_indexing":
            return KnowledgeFilesModel.status.in_(["error_indexing", "failed"])
        return KnowledgeFilesModel.status == status

    @staticmethod
    def _normalize_path_prefix(path_prefix: str | None) -> str:
        # 规范化路径前缀，返回以 "/" 结尾的相对路径字符串（根目录返回空字符串）
        if not path_prefix:
            return ""
        normalized = path_prefix.strip().replace("\\", "/")
        while normalized.startswith("./"):
            normalized = normalized[2:]
        if normalized.startswith("/"):
            raise ValueError("path_prefix must be relative")

        parts = [part for part in normalized.split("/") if part and part != "."]
        if any(part == ".." for part in parts):
            raise ValueError("path_prefix must not contain parent directory references")
        if not parts:
            return ""
        return "/".join(parts) + "/"

    @staticmethod
    def _parent_condition(parent_id: str | None):
        # 构造父目录过滤条件
        if parent_id:
            return KnowledgeFilesModel.parent_id == parent_id
        return KnowledgeFilesModel.parent_id.is_(None)

    def _document_filters(
        self,
        *,
        kb_id: str,
        parent_id: str | None,
        status: str | None,
        recursive: bool,
        files_only: bool,
    ) -> list:
    # 根据各种参数构造文档查询的过滤条件列表
        filters = [KnowledgeFilesModel.kb_id == kb_id]
        if not recursive:
            filters.append(self._parent_condition(parent_id))
        if files_only:
            filters.append(KnowledgeFilesModel.is_folder.is_(False))

        status_condition = self._status_condition(status)
        if status_condition is not None:
            filters.append(KnowledgeFilesModel.is_folder.is_(False))
            filters.append(status_condition)

        return filters

    async def _list_directory_documents(
        self,
        *,
        kb_id: str,
        parent_id: str | None,
        path_prefix: str,
        page: int,
        page_size: int,
        files_only: bool,
    ) -> tuple[list[Any], int]:
    # 异步实例方法：列出某个目录下的文档（含虚拟文件夹），支持分页
        offset = (page - 1) * page_size
        parent_condition = self._parent_condition(parent_id)
        base_filters = [KnowledgeFilesModel.kb_id == kb_id, parent_condition, KnowledgeFilesModel.filename.is_not(None)]
        if path_prefix:
            base_filters.append(KnowledgeFilesModel.filename.like(self._like_prefix(path_prefix), escape="\\"))
            remainder = func.substr(KnowledgeFilesModel.filename, len(path_prefix) + 1)
        else:
            # 根目录直接使用 filename 表达式，匹配部分索引 idx_kf_kb_parent_segment/idx_kf_kb_parent_flat
            remainder = KnowledgeFilesModel.filename
        immediate_name = remainder.label("filename")
        segment = func.split_part(remainder, "/", 1)
        virtual_path_prefix = (literal(path_prefix) + segment + literal("/")).label("path_prefix")
        virtual_file_id = (
            literal("__virtual_folder__:") + literal(parent_id or "root") + literal(":") + virtual_path_prefix
        ).label(
            "file_id",
        )

        real_select = select(
            KnowledgeFilesModel.file_id.label("file_id"),
            immediate_name,
            KnowledgeFilesModel.file_type.label("file_type"),
            KnowledgeFilesModel.status.label("status"),
            KnowledgeFilesModel.created_at.label("created_at"),
            KnowledgeFilesModel.updated_at.label("updated_at"),
            KnowledgeFilesModel.file_size.label("file_size"),
            KnowledgeFilesModel.chunk_count.label("chunk_count"),
            KnowledgeFilesModel.token_count.label("token_count"),
            KnowledgeFilesModel.created_by.label("created_by"),
            KnowledgeFilesModel.is_folder.label("is_folder"),
            KnowledgeFilesModel.parent_id.label("parent_id"),
            KnowledgeFilesModel.path.label("path"),
            KnowledgeFilesModel.minio_url.label("minio_url"),
            KnowledgeFilesModel.markdown_file.label("markdown_file"),
            literal(False).label("is_virtual_folder"),
            cast(literal(None), String).label("path_prefix"),
            literal(0).label("virtual_children_count"),
        ).where(*base_filters, remainder != "", func.strpos(remainder, "/") == 0)

        virtual_select = (
            select(
                virtual_file_id,
                segment.label("filename"),
                literal("folder").label("file_type"),
                literal("done").label("status"),
                cast(literal(None), DateTime).label("created_at"),
                cast(literal(None), DateTime).label("updated_at"),
                literal(0).label("file_size"),
                literal(0).label("chunk_count"),
                literal(0).label("token_count"),
                cast(literal(None), String).label("created_by"),
                literal(True).label("is_folder"),
                cast(literal(parent_id), String).label("parent_id"),
                cast(literal(None), String).label("path"),
                cast(literal(None), String).label("minio_url"),
                cast(literal(None), String).label("markdown_file"),
                literal(True).label("is_virtual_folder"),
                virtual_path_prefix,
                func.count().label("virtual_children_count"),
            )
            .where(*base_filters, remainder != "", func.strpos(remainder, "/") > 0)
            .group_by(segment)
        )

        if files_only:
            directory_query = real_select.where(KnowledgeFilesModel.is_folder.is_(False)).subquery()
        else:
            directory_query = union_all(real_select, virtual_select).subquery()

        async with async_db_session() as session:
            total_result = await session.execute(select(func.count()).select_from(directory_query))
            total = int(total_result.scalar_one() or 0)
            result = await session.execute(
                select(directory_query)
                .order_by(
                    directory_query.c.is_folder.desc(),
                    func.lower(directory_query.c.filename).asc(),
                    directory_query.c.created_at.desc().nullslast(),
                    directory_query.c.file_id.asc(),
                )
                .offset(offset)
                .limit(page_size)
            )
            return [SimpleNamespace(**dict(row)) for row in result.mappings().all()], total

    async def list_documents(
        self,
        *,
        kb_id: str,
        parent_id: str | None = None,
        path_prefix: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 100,
        recursive: bool = False,
        files_only: bool = False,
    ) -> tuple[list[KnowledgeFilesModel], int]:
        #文档列表查询接口，支持分页、路径前缀、状态过滤、递归等
        page = max(int(page or 1), 1)
        page_size = min(max(int(page_size or 100), 1), 500)
        offset = (page - 1) * page_size
        normalized_path_prefix = self._normalize_path_prefix(path_prefix)
        has_status_filter = self._status_condition(status) is not None
        effective_recursive = recursive and has_status_filter
        if not effective_recursive and not has_status_filter:
            return await self._list_directory_documents(
                kb_id=kb_id,
                parent_id=parent_id,
                path_prefix=normalized_path_prefix,
                page=page,
                page_size=page_size,
                files_only=files_only,
            )

        filters = self._document_filters(
            kb_id=kb_id,
            parent_id=parent_id,
            status=status,
            recursive=effective_recursive,
            files_only=files_only,
        )

        async with async_db_session() as session:
            total_result = await session.execute(select(func.count()).select_from(KnowledgeFilesModel).where(*filters))
            total = int(total_result.scalar_one() or 0)

            result = await session.execute(
                select(KnowledgeFilesModel)
                .where(*filters)
                .order_by(
                    KnowledgeFilesModel.is_folder.desc(),
                    func.lower(KnowledgeFilesModel.filename).asc(),
                    KnowledgeFilesModel.created_at.desc(),
                    KnowledgeFilesModel.file_id.asc(),
                )
                .offset(offset)
                .limit(page_size)
            )
            return list(result.scalars().all()), total
    async def search_document_files(
        self, knowledge_bases: list[dict], *, query: str | None = None,
        offset: int = 0, limit: int = 300, status: str | None = None,
        include_is_folder: bool = False, include_parent_id: bool = False,
    ) -> dict:
        """在指定知识库中按文件名搜索，统一排序并在数据库中分页。"""
        from sqlalchemy import func
        from sqlalchemy.orm import raiseload

        offset = max(int(offset or 0), 0)
        limit = min(max(int(limit or 300), 1), 5000)
        names = {kb["kb_id"]: kb.get("name") for kb in knowledge_bases}
        conditions = [
            KnowledgeFilesModel.kb_id.in_(names),
            KnowledgeFilesModel.is_deleted.is_(False),
            KnowledgeFilesModel.is_folder.is_(False),
        ]
        if query and query.strip():
            conditions.append(KnowledgeFilesModel.filename.icontains(query.strip(), autoescape=True))
        if status and status != "all":
            statuses = {"indexed": ["indexed", "done"], "error_indexing": ["error_indexing", "failed"]}
            conditions.append(KnowledgeFilesModel.status.in_(statuses.get(status, [status])))
        async with async_db_session() as session:
            total = int((await session.execute(
                select(func.count()).select_from(KnowledgeFilesModel).where(*conditions)
            )).scalar_one())
            rows = (await session.execute(
                select(KnowledgeFilesModel).options(raiseload("*")).where(*conditions)
                .order_by(KnowledgeFilesModel.updated_at.desc(), KnowledgeFilesModel.file_id)
                .offset(offset).limit(limit)
            )).scalars().all()
            files = []
            for row in rows:
                item = {field: getattr(row, field) for field in (
                    "kb_id", "file_id", "filename", "file_type", "status", "file_size",
                )}
                item.update(kb_name=names[row.kb_id],
                            created_at=str(row.created_at) if row.created_at else None,
                            updated_at=str(row.updated_at) if row.updated_at else None)
                if include_is_folder:
                    item["is_folder"] = bool(row.is_folder)
                if include_parent_id:
                    item["parent_id"] = row.parent_id
                files.append(item)
        return {"files": files, "total": total, "offset": offset, "limit": limit,
                "has_more": offset + limit < total}
