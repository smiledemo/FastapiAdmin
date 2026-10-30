
import asyncio
import io
import os
import secrets
import string
from collections.abc import Awaitable
from dataclasses import replace
from typing import Any

import pandas as pd
from fastapi import UploadFile
from redis.asyncio.client import Redis
from sqlalchemy import or_, select

from app.api.v1.module_system.user.model import UserModel
from app.config.path_conf import BASE_DIR
from app.core.base_schema import AuthSchema, BatchSetAvailable
from app.core.database import async_db_session
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_knowledge.chunking.ragflow_like.presets import CHUNK_PRESETS, ensure_chunk_defaults_in_additidional_params
from app.plugin.module_knowledge.constants.knowledge_constants import KB_TYPES
from app.plugin.module_knowledge.implementations.milvus import MilvusKB
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper
from app.plugin.module_knowledge.knowledge_file.service import KnowledgeFilesService
from app.plugin.module_knowledge.knowledge_share.model import KnowledgeShareModel
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission, normalize_permission_config
from app.plugin.module_knowledge.read_models import KnowledgeBaseConfig, KnowledgeBaseSummary
from app.plugin.module_knowledge.utils.knowledge_response import serialize_kb_config
from app.plugin.module_knowledge.utils.security import redact_sensitive_params
from app.plugin.module_model_provider.model_provider.crud import ModelsManagerCRUD
from app.utils.excel_util import ExcelUtil

from ..knowledge_share.crud import KnowledgeShareCRUD
from .crud import KnowledgeBasesCRUD, KnowledgeBasesMapper
from .model import KnowledgeBasesModel
from .schema import KnowledgeBaseDetail, KnowledgeBasesCreateSchema, KnowledgeBasesOutSchema, KnowledgeBasesQueryParam, KnowledgeBasesUpdateSchema


class KnowledgeBasesService:
    """
    knowledge_bases服务层
    """

    @staticmethod
    def _milvus_kb() -> MilvusKB:
        """使用项目统一工作目录创建 Milvus 知识库执行器。

        所有解析、参数更新和索引入口都通过该工厂构造实例，避免调用方遗漏
        ``work_dir``，也确保连接 alias 的生成依据保持一致。
        """
        return MilvusKB(work_dir=str(BASE_DIR / "saves" / "knowledge_base_data" / "milvus_data"))

    @classmethod
    async def get_databases_by_uid(cls, uid: str) -> list[KnowledgeBaseSummary]:
        """按用户标识查询当前租户中有权访问的知识库摘要。"""
        normalized_uid = str(uid or "").strip()
        if not normalized_uid:
            return []

        user_condition = UserModel.uuid == normalized_uid
        if normalized_uid.isdecimal():
            user_condition = or_(user_condition, UserModel.id == int(normalized_uid))

        async with async_db_session() as session:
            user = (await session.execute(
                select(UserModel).where(user_condition, UserModel.is_deleted.is_(False))
            )).scalar_one_or_none()
            if user is None:
                logger.warning(f"User not found: {normalized_uid}")
                return []

            all_tenants = user.is_superuser and user.tenant_id == 1
            kb_query = select(KnowledgeBasesModel).where(KnowledgeBasesModel.is_deleted.is_(False))
            if not all_tenants:
                kb_query = kb_query.where(KnowledgeBasesModel.tenant_id == user.tenant_id)
            rows = (await session.execute(kb_query.order_by(KnowledgeBasesModel.id))).scalars().all()
            if not rows:
                return []

            shares = (await session.execute(
                select(KnowledgeShareModel).where(
                    KnowledgeShareModel.kb_id.in_([row.id for row in rows]),
                    KnowledgeShareModel.is_deleted.is_(False),
                )
            )).scalars().all()
            shares_by_kb: dict[int, list[KnowledgeShareModel]] = {}
            for share in shares:
                shares_by_kb.setdefault(share.kb_id, []).append(share)

            is_admin = user.is_superuser or any(role.code == "admin" for role in user.roles)
            visible: list[KnowledgeBaseSummary] = []
            for row in rows:
                if (row.kb_type or "milvus") not in KB_TYPES:
                    logger.warning(f"Skip unsupported database: kb_id={row.kb_id}, kb_type={row.kb_type}")
                    continue

                permission = ResourcePermission.NONE
                if user.is_superuser or row.created_id == user.id:
                    permission = ResourcePermission.MANAGE
                else:
                    for share in shares_by_kb.get(row.id, []):
                        if share.tenant_id != row.tenant_id:
                            continue
                        matches = (
                            share.access_level == "global"
                            or (share.access_level == "department" and share.dept_id == user.dept_id)
                            or (share.access_level == "user" and share.user_uid in {user.uuid, str(user.id)})
                        )
                        if matches and share.scope == "manage" and is_admin:
                            permission = ResourcePermission.MANAGE
                            break
                        if matches and share.scope in {"read", "manage"}:
                            permission = ResourcePermission.READ
                if permission == ResourcePermission.NONE:
                    continue

                try:
                    fields = cls._database_read_fields(row)
                    fields["created_by"] = str(row.created_id) if row.created_id is not None else None
                    fields["created_at"] = fields.pop("created_time")
                    fields["share_config"] = {}
                    database = KnowledgeBaseSummary(**fields, effective_permission=permission)
                except Exception as exc:
                    logger.warning(f"Skip database with invalid metadata: kb_id={row.kb_id}: {exc}")
                    continue
                if permission == ResourcePermission.READ:
                    database = replace(database, additional_params=redact_sensitive_params(database.additional_params))
                visible.append(database)
            return visible

    @classmethod
    async def get_accessible_database_info_by_uid(cls, uid: str, kb_id: str) -> KnowledgeBaseSummary | None:
        """按 UID 获取可访问的知识库摘要，未找到或无权访问时返回 None。"""
        normalized_kb_id = str(kb_id or "").strip()
        if not normalized_kb_id:
            return None

        databases = await cls.get_databases_by_uid(uid)
        for database in databases:
            if database.kb_id == normalized_kb_id:
                return database
        return None

    @classmethod
    async def aquery(cls, query_text: str, kb_id: str, **kwargs) -> str:
        """异步查询知识库"""
        config = await cls.get_kb_config(kb_id)
        return await cls._milvus_kb().aquery(
            query_text,
            kb_id,
            config=config,
            **kwargs,
        )

    @classmethod
    async def parse_file(
        cls,
        kb_id: str,
        file_id: str,
        operator_id: str | None = None,
        *,
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
    ) -> dict:
        """Parse file to Markdown"""

        config = await cls.get_kb_config(kb_id)
        return await cls._run_with_stats_refresh(
            kb_id,
            cls._milvus_kb().parse_file(
                kb_id,
                file_id,
                operator_id,
                additional_params=config.additional_params,
                processing_task_id=processing_task_id,
                processing_owner=processing_owner,
            ),
        )

    @classmethod
    async def update_file_params(cls, kb_id: str, file_id: str, params: dict, operator_id: str | None = None) -> None:
        """Update file processing params"""
        config = await cls.get_kb_config(kb_id)
        await cls._milvus_kb().update_file_params(
            kb_id,
            file_id,
            params,
            operator_id,
            additional_params=config.additional_params,
        )

    @classmethod
    async def index_file(
        cls,
        kb_id: str,
        file_id: str,
        operator_id: str | None = None,
        params: dict | None = None,
        *,
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
        use_manual_index_config: bool = False,
    ) -> dict:
        """Index parsed file"""
        config = await cls.get_kb_config(kb_id)
        effective_params = params
        if use_manual_index_config:
            manual_config = config.additional_params.get("manual_index_config")
            if isinstance(manual_config, dict):
                effective_params = manual_config
        return await cls._run_with_stats_refresh(
            kb_id,
            cls._milvus_kb().index_file(
                kb_id,
                file_id,
                operator_id,
                params=effective_params,
                embedding_model_spec=config.embedding_model_spec,
                additional_params=config.additional_params,
                processing_task_id=processing_task_id,
                processing_owner=processing_owner,
            ),
        )

    @classmethod
    async def update_manual_index_config(
        cls,
        auth: AuthSchema,
        kb_id: str,
        manual_index_config: dict | None,
    ) -> dict | None:
        """保存或清空知识库级手动入库配置。"""
        row = await KnowledgeBasesCRUD(auth).update_manual_index_config_crud(
            kb_id, manual_index_config
        )
        if row is None:
            raise CustomException(status_code=404, msg=f"知识库 {kb_id} 不存在或无管理权限")
        return dict((row.additional_params or {}).get("manual_index_config") or {}) or None

    @classmethod
    async def add_file_record(cls, kb_id: str, item: str, params: dict | None = None, operator_id: str | None = None
    ) -> dict:
        """添加文件记录到文件表，即补充相关字段信息"""
        
        config = await cls.get_kb_config(kb_id=kb_id)
        return await cls._run_with_stats_refresh(
            kb_id,
            MilvusKB.add_file_record(
                kb_id,
                item,
                params,
                operator_id,
                additional_params=config.additional_params,
            ),
        )

    @classmethod
    async def get_kb_config(cls, kb_id: str) -> KnowledgeBaseConfig:
        """读取知识库运行配置，Redis 未命中时回源 PostgreSQL。

        Args:
            kb_id: 数据库ID

        Returns:
            规范化后的知识库运行配置

        Raises:
            KBNotFoundError: 数据库不存在或知识库类型不支持
        """
        
        kb = await KnowledgeBasesMapper().get_kb_info_by_kb_id(kb_id=kb_id)
        if kb is None:
            raise CustomException(msg=f"Database {kb_id} not found")
        snapshot = serialize_kb_config(kb)
        kb_type = snapshot.get("kb_type") or "milvus"
        additional_params = MilvusKB.normalize_additional_params(snapshot.get("additional_params"))
        additional_params.pop("stats", None)
        return KnowledgeBaseConfig(
            kb_id=kb_id,
            kb_type=kb_type,
            embedding_model_spec=snapshot.get("embedding_model_spec"),
            query_params=snapshot.get("query_params") or MilvusKB.get_default_query_params(kb_id),
            additional_params=additional_params,
        )


    @classmethod
    async def _run_with_stats_refresh(cls, kb_id: str, operation: Awaitable[Any]) -> Any:
        """执行文件操作并刷新统计，同时保留原始操作异常。"""
        try:
            result = await operation
        except (Exception, asyncio.CancelledError):
            try:
                await cls._refresh_database_stats(kb_id)
            except (Exception, asyncio.CancelledError) as refresh_error:
                logger.error(f"Refresh database stats after failed operation: kb_id={kb_id}: {refresh_error}")
            raise

        await cls._refresh_database_stats(kb_id)
        return result

    @classmethod
    async def _refresh_database_stats(
        cls,
        kb_id: str,
    ) -> dict[str, int]:
        """刷新并持久化知识库聚合统计。"""

        kb = await KnowledgeBasesMapper().refresh_stats(kb_id)
        if kb is None:
            raise CustomException(f"Database {kb_id} not found")
        return cls._normalize_database_stats(kb.additional_params["stats"])

    async def list_document_file_ids_by_statuses(
        self,
        kb_id: str,
        *,
        statuses: list[str],
        after_file_id: str | None = None,
        limit: int = 500,
    ) -> list[str]:
        """按文件状态游标分页获取文件 ID，用于后台批量处理任务。"""

        return await KnowledgeFilesMapper().list_file_ids_by_exact_statuses(
            kb_id=kb_id,
            statuses=statuses,
            after_file_id=after_file_id,
            limit=limit,
        )

    @classmethod
    async def detail_knowledge_bases_by_kb_id_service(cls, auth: AuthSchema, kb_id: str) -> dict:
        """
        详情

        参数:
        - auth: AuthSchema - 认证信息
        - kb_id: str - kb_id

        返回:
        - dict - 数据详情
        """
        obj = await KnowledgeBasesCRUD(auth).get(kb_id=kb_id)
        if not obj:
            raise CustomException(msg="该数据不存在")
        return KnowledgeBasesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def detail_knowledge_bases_service(cls, auth: AuthSchema, id: int) -> dict:
        """
        详情

        参数:
        - auth: AuthSchema - 认证信息
        - id: int - 数据ID

        返回:
        - dict - 数据详情
        """
        obj = await KnowledgeBasesCRUD(auth).get_by_id_knowledge_bases_crud(id=id)
        if not obj:
            raise CustomException(msg="该数据不存在")
        return KnowledgeBasesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def list_knowledge_bases_service(cls, auth: AuthSchema, search: KnowledgeBasesQueryParam | None = None, order_by: list[dict] | None = None) -> list[dict]:
        """
        列表查询

        参数:
        - auth: AuthSchema - 认证信息
        - search: KnowledgeBasesQueryParam | None - 查询参数
        - order_by: list[dict] | None - 排序参数

        返回:
        - list[dict] - 数据列表
        """
        search_dict = search.__dict__ if search else None
        obj_list = await KnowledgeBasesCRUD(auth).list_knowledge_bases_crud(search=search_dict, order_by=order_by)
        return [KnowledgeBasesOutSchema.model_validate(obj).model_dump() for obj in obj_list]

    @classmethod
    async def page_knowledge_bases_service(cls, auth: AuthSchema, page_no: int, page_size: int, search: KnowledgeBasesQueryParam | None = None, order_by: list[dict] | None = None) -> dict:
        """
        分页查询（数据库分页）

        参数:
        - auth: AuthSchema - 认证信息
        - page_no: int - 页码
        - page_size: int - 每页数量
        - search: KnowledgeBasesQueryParam | None - 查询参数
        - order_by: list[dict] | None - 排序参数

        返回:
        - dict - 分页查询结果
        """
        search_dict = search.__dict__ if search else {}
        order_by_list = order_by or [{"id": "asc"}]
        offset = (page_no - 1) * page_size
        result = await KnowledgeBasesCRUD(auth).page_knowledge_bases_crud(offset=offset, limit=page_size, order_by=order_by_list, search=search_dict)
        return result

    @classmethod
    async def create_knowledge_bases_service(cls, auth: AuthSchema, data: KnowledgeBasesCreateSchema) -> dict:
        """
        创建

        参数:
        - auth: AuthSchema - 认证信息
        - data: KnowledgeBasesCreateSchema - 创建数据

        返回:
        - dict - 创建结果
        """
        # 校验知识库名称是否存在
        obj_exist = await KnowledgeBasesCRUD(auth).get(name=data.name)
        if obj_exist:
            raise CustomException(msg="知识库名称已存在")

        # 校验知识库类型
        if data.kb_type not in KB_TYPES:
            raise CustomException(msg="不支持的知识库类型")

        # 补充参数里，默认不生成问题
        data.additional_params["auto_generate_questions"] = False

        # 标准化补充参数
        data.additional_params = ensure_chunk_defaults_in_additidional_params(data.additional_params)
        data.additional_params["stats"] = {"file_count": 0, "chunk_count": 0, "token_count": 0}

        # 获取向量化模型
        if not data.embedding_model_spec:
            raise CustomException(msg="向量化模型不能为空")

        # 查询模型供应商中对应的向量化模型配置
        model_provider_id, model_id = data.embedding_model_spec.split(":", maxsplit=1)
        info = await ModelsManagerCRUD(auth).get(model_provider_id=model_provider_id, model_id=model_id)
        if not info or info.model_type != "embedding":
            raise CustomException(msg=f"不支持的 embedding 模型: {data.embedding_model_spec}")

        # 获取已存在的知识库kb_id集合
        kb_list = await KnowledgeBasesCRUD(auth).get_list()
        exist_kb_ids = [kb.kb_id for kb in kb_list or []]

        # 生成唯一kb_id，存在一个问题，并发高的情况下，极小概率会生成重复kb_id，后续优化
        alphabet = string.ascii_lowercase + string.digits
        while True:
            kb_id = "kb_" + "".join(secrets.choice(alphabet) for _ in range(10))
            if kb_id not in exist_kb_ids:
                break
        data.kb_id = kb_id

        # 初始化检索配置
        milvus_kb = MilvusKB(work_dir=str(BASE_DIR / "saves" / "knowledge_base_data" / "milvus_data"))
        data.query_params = milvus_kb.get_default_query_params(kb_id=kb_id)
        # TODO 查询重排模型，放入检索配置中
        query_options = data.query_params.get("options", {})
        if query_options.get("use_reranker"):
            if not query_options.get("reranker_model"):
                raise CustomException(msg="启用重排时，重排模型不允许为空")

        exist = await KnowledgeBasesCRUD(auth).get(kb_id=kb_id)

        if not exist:
            obj = await KnowledgeBasesCRUD(auth).create_knowledge_bases_crud(data=data)
        else:
            obj = await KnowledgeBasesCRUD(auth).update_knowledge_bases_crud(id=exist.id, data=data)

        os.makedirs(os.path.join(milvus_kb.work_dir, kb_id), exist_ok=True)


        # TODO 需要重新加载所有智能体，因为工具刷新了,后续到了智能体的代码，再回来处理
        return KnowledgeBasesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def update_knowledge_bases_service(cls, auth: AuthSchema, id: int, data: KnowledgeBasesUpdateSchema) -> dict:
        """
        更新

        参数:
        - auth: AuthSchema - 认证信息
        - id: int - 数据ID
        - data: KnowledgeBasesUpdateSchema - 更新数据

        返回:
        - dict - 更新结果
        """
        # 检查数据是否存在
        obj = await KnowledgeBasesCRUD(auth).get_by_id_knowledge_bases_crud(id=id)
        if not obj:
            raise CustomException(msg="更新失败，该数据不存在")

        # 检查唯一性约束

        obj = await KnowledgeBasesCRUD(auth).update_knowledge_bases_crud(id=id, data=data)
        return KnowledgeBasesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def delete_knowledge_bases_service(cls, auth: AuthSchema, ids: list[int]) -> None:
        """
        删除

        参数:
        - auth: AuthSchema - 认证信息
        - ids: list[int] - 数据ID列表

        返回:
        - None
        """
        if len(ids) < 1:
            raise CustomException(msg="删除失败，删除对象不能为空")
        share_crud = KnowledgeShareCRUD(auth)
        for id in ids:
            obj = await KnowledgeBasesCRUD(auth).get_by_id_knowledge_bases_crud(id=id)
            if not obj:
                raise CustomException(msg=f"删除失败，ID为{id}的数据不存在")
            # 级联清理该知识库的共享权限记录
            await share_crud.delete_by_kb_crud(kb_id=id)
        await KnowledgeBasesCRUD(auth).delete_knowledge_bases_crud(ids=ids)

    @classmethod
    async def set_available_knowledge_bases_service(cls, auth: AuthSchema, data: BatchSetAvailable) -> None:
        """
        批量设置状态

        参数:
        - auth: AuthSchema - 认证信息
        - data: BatchSetAvailable - 批量设置状态数据

        返回:
        - None
        """
        await KnowledgeBasesCRUD(auth).set_available_knowledge_bases_crud(ids=data.ids, status=data.status)

    @classmethod
    async def batch_export_knowledge_bases_service(cls, obj_list: list[dict]) -> bytes:
        """
        批量导出

        参数:
        - obj_list: list[dict] - 数据列表

        返回:
        - bytes - 导出的Excel文件内容
        """
        mapping_dict = {
            "id": "",
            "kb_id": "",
            "name": "",
            "description": "",
            "kb_type": "",
            "embedding_model_spec": "",
            "llm_model_spec": "",
            "query_params": "",
            "additional_params": "",
            "is_published": "",
            "mindmap": "",
            "mindmap_file_ids": "",
            "mindmap_metadata": "",
            "sample_questions": "",
            "created_by": "",
            "created_at": "",
            "updated_at": "",
        }
        # 复制数据并转换状态
        data = obj_list.copy()
        for item in data:
            # 处理状态
            item["status"] = "启用" if item.get("status") == "0" else "停用"
            # 处理创建者
            creator_info = item.get("created_id")
            if isinstance(creator_info, dict):
                item["created_id"] = creator_info.get("name", "未知")
            else:
                item["created_id"] = "未知"

        return ExcelUtil.export_list2excel(list_data=data, mapping_dict=mapping_dict)

    @classmethod
    async def batch_import_knowledge_bases_service(cls, auth: AuthSchema, file: UploadFile, update_support: bool = False) -> str:
        """
        批量导入

        参数:
        - auth: AuthSchema - 认证信息
        - file: UploadFile - 上传的Excel文件
        - update_support: bool - 是否支持更新存在数据

        返回:
        - str - 导入结果信息
        """
        header_dict = {
            "": "id",
            "": "kb_id",
            "": "name",
            "": "description",
            "": "kb_type",
            "": "embedding_model_spec",
            "": "llm_model_spec",
            "": "query_params",
            "": "additional_params",
            "": "is_published",
            "": "mindmap",
            "": "mindmap_file_ids",
            "": "mindmap_metadata",
            "": "sample_questions",
            "": "created_by",
            "": "created_at",
            "": "updated_at",
        }

        try:
            # 读取Excel文件
            contents = await file.read()
            df = pd.read_excel(io.BytesIO(contents))
            await file.close()

            if df.empty:
                raise CustomException(msg="导入文件为空")

            # 检查表头是否完整
            missing_headers = [header for header in header_dict.keys() if header not in df.columns]
            if missing_headers:
                raise CustomException(msg=f"导入文件缺少必要的列: {', '.join(missing_headers)}")

            # 重命名列名
            df.rename(columns=header_dict, inplace=True)

            # 验证必填字段

            error_msgs = []
            success_count = 0
            count = 0

            for _index, row in df.iterrows():
                count += 1
                try:
                    data = {
                        "id": row["id"],
                        "kb_id": row["kb_id"],
                        "name": row["name"],
                        "description": row["description"],
                        "kb_type": row["kb_type"],
                        "embedding_model_spec": row["embedding_model_spec"],
                        "llm_model_spec": row["llm_model_spec"],
                        "query_params": row["query_params"],
                        "additional_params": row["additional_params"],
                        "is_published": str(row.get("is_published")).strip().lower() in ("1", "true", "是"),
                        "mindmap": row["mindmap"],
                        "mindmap_file_ids": row["mindmap_file_ids"],
                        "mindmap_metadata": row["mindmap_metadata"],
                        "sample_questions": row["sample_questions"],
                        "created_by": row["created_by"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                    }
                    # 使用CreateSchema做校验后入库
                    create_schema = KnowledgeBasesCreateSchema.model_validate(data)

                    # 检查唯一性约束

                    await KnowledgeBasesCRUD(auth).create_knowledge_bases_crud(data=create_schema)
                    success_count += 1
                except Exception as e:
                    error_msgs.append(f"第{count}行: {str(e)}")
                    continue

            result = f"成功导入 {success_count} 条数据"
            if error_msgs:
                result += "\n错误信息:\n" + "\n".join(error_msgs)
            return result

        except Exception as e:
            logger.error(f"批量导入失败: {str(e)}")
            raise CustomException(msg=f"导入失败: {str(e)}")

    @classmethod
    async def import_template_download_knowledge_bases_service(cls) -> bytes:
        """
        下载导入模板

        返回:
        - bytes - Excel文件的二进制数据
        """
        header_list = [
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ]
        selector_header_list = []
        option_list = []

        return ExcelUtil.get_excel_template(header_list=header_list, selector_header_list=selector_header_list, option_list=option_list)

    @classmethod
    async def get_knowledge_chunk_presets(cls) -> list[dict]:
        """ 获取当前支持的文件类型 """
        return [{"value": preset_id, "label": preset["label"], "description": preset["description"]} for preset_id, preset in CHUNK_PRESETS.items()]

    @classmethod
    async def get_kb_database_info(cls, auth: AuthSchema, redis: Redis, kb_id: str) -> dict:
        """ 查询知识库基本信息和文件统计信息 """

        # 知识库基本信息
        kb_info = await KnowledgeBasesCRUD(auth).get(kb_id=kb_id)
        if kb_info is None:
            return None

        # 知识库对应的文件统计信息
        file_stats = await KnowledgeFilesService.get_kb_file_stats(auth=auth, redis=redis, kb_id=kb_id)
        
        return KnowledgeBaseDetail(
            **cls._database_read_fields(kb_info, stats=file_stats),
            mindmap=kb_info.mindmap,
            sample_questions=tuple(kb_info.sample_questions or []),
            files=None,
            files_truncated=None,
            files_page_size=None,
        )

    @classmethod
    def _normalize_database_stats(cls,stats: dict | None) -> dict[str, int]:
        """规范化知识库聚合统计字段。"""
        normalized = {
            "file_count": 0,
            "folder_count": 0,
            "row_count": 0,
            "total_size": 0,
            "chunk_count": 0,
            "token_count": 0,
            "pending_parse_count": 0,
            "pending_index_count": 0,
            "processing_count": 0,
        }
        if not isinstance(stats, dict):
            return normalized

        for key in normalized:
            try:
                normalized[key] = max(int(stats.get(key) or 0), 0)
            except (TypeError, ValueError):
                normalized[key] = 0
        return normalized

    def _normalize_share_config(
            self,
            share_config: dict | None,
            *,
            user_uid: str | None = None,
            department_id: int | str | None = None,
        ) -> dict:
            if share_config is None:
                return {
                    "version": 2,
                    "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
                    "manage_scope": None,
                }

            if share_config and share_config.get("version") == 2:
                normalized = normalize_permission_config(
                    share_config,
                    strict=user_uid is not None or department_id is not None,
                )
                if normalized["read_scope"] is None and (user_uid is not None or department_id is not None):
                    raise ValueError("知识库必须设置读取范围")
                read_scope = normalized["read_scope"]
                if read_scope and read_scope["access_level"] == "department" and department_id is not None:
                    read_scope["department_ids"] = sorted({*read_scope["department_ids"], int(department_id)})
                elif read_scope and read_scope["access_level"] == "user" and user_uid:
                    read_scope["user_uids"] = sorted({*read_scope["user_uids"], str(user_uid)})
                return normalized

            raise ValueError("知识库共享配置必须使用 version 2")

    @classmethod
    def _database_read_fields(
        cls,
        row: Any,
        *,
        stats: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """将知识库记录转换为 Summary 与 Detail 共用的规范字段。"""
        kb_type = row.kb_type or "milvus"
        additional_params = (
            MilvusKB.normalize_additional_params(row.additional_params)
        )
        persisted_stats = additional_params.pop("stats", None)
        normalized_stats = cls._normalize_database_stats(stats if stats is not None else persisted_stats)

        return {
            "kb_id": row.kb_id,
            "name": row.name,
            "description": row.description,
            "kb_type": kb_type,
            "embedding_model_spec": row.embedding_model_spec,
            "llm_model_spec": row.llm_model_spec,
            "query_params": dict(row.query_params or {}),
            "additional_params": additional_params,
            # "share_config": cls._normalize_share_config(row.share_config),
            "share_config": None,
            "created_by": row.created_by,
            "created_time": row.created_time,
            **normalized_stats,
        }

    @classmethod
    async def get_kb_query_params_config(cls, auth: AuthSchema, kb_id: str) -> dict:
        """获取知识库查询参数定义，并合并当前保存值。"""

        # 获取数据库中的配置
        kb_info = await KnowledgeBasesCRUD(auth).get(kb_id=kb_id)
        kb_type = kb_info.get("kb_type") or "milvus"
        kb_info = serialize_kb_config(kb_info)
        additional_params = MilvusKB.normalize_additional_params(kb_info.get("additional_params"))
        additional_params.pop("stats", None)
        return KnowledgeBaseConfig(
            kb_id=kb_id,
            kb_type=kb_type,
            embedding_model_spec=kb_info.get("embedding_model_spec"),
            query_params=kb_info.get("query_params"),
            additional_params=additional_params,
        )

    @classmethod
    async def query_test(cls, kb_id: str, query: str, meta: dict[str, Any] | None = None) -> list[dict]:
        """使用知识库持久化检索配置执行一次测试查询。"""
        config = await cls.get_kb_config(kb_id)
        return await cls._milvus_kb().aquery(query, kb_id=kb_id, config=config, **(meta or {}))

    @classmethod
    async def get_database_sample_questions(cls, auth: AuthSchema, kb_id: str) -> dict:
        """获取知识库的测试问题。"""
        kb_info = await KnowledgeBasesCRUD(auth).get(kb_id=kb_id)

        questions = kb_info.sample_questions or []
        return {
            "message": "success",
            "questions": questions,
            "count": len(questions),
            "kb_id": kb_id,
        }
