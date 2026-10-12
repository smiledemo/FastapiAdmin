# -*- coding: utf-8 -*-

import asyncio
import io
import json
from unittest import result
import pandas as pd
from fastapi import UploadFile
from redis.asyncio.client import Redis
from sqlalchemy import case, func, or_, select

from app.core.base_schema import AuthSchema, BatchSetAvailable
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.redis_crud import RedisCURD
from app.utils.datetime_utils import utc_isoformat
from app.utils.excel_util import ExcelUtil
from app.plugin.module_knowledge.permissions.knowledge_access import KnowledgeBaseAccessService
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission

from .crud import KnowledgeFilesCRUD
from .model import KnowledgeFilesModel
from .schema import (
    KnowledgeFilesCreateSchema,
    KnowledgeFilesUpdateSchema,
    KnowledgeFilesOutSchema,
    KnowledgeFilesQueryParam
)

class KnowledgeFilesService:
    """
    知识文件服务层
    """

    @classmethod
    async def list_document_files(cls, auth: AuthSchema, 
        *, 
        kb_id: str,
        parent_id: str | None = None,
        path_prefix: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 100,
        recursive: bool = False,
        files_only: bool = False,
        include_stats: bool = True,) -> dict:
        """ 按目录和筛选条件分页获取轻量文件列表。 """

        # 文件元数据会暴露文档结构和处理状态，因此沿用接口原有语义：
        # 仅知识库创建者、数据权限用户或被授予 manage 的共享用户可访问。
        await KnowledgeBaseAccessService.require_by_kb_id(
            auth, kb_id, ResourcePermission.MANAGE
        )

        if parent_id:
            parent_record = await KnowledgeFilesCRUD(auth).get_by_file_id_for_kb(kb_id, parent_id)
            if not parent_record:
                raise CustomException("Parent folder not found")
            if not parent_record.is_folder:
                raise CustomException("Parent is not a folder")
        normalized_page = max(int(page or 1), 1)
        normalized_page_size = min(max(int(page_size or 100), 1), 500)
        effective_recursive = recursive and bool(status and status != "all")
        offset = (normalized_page - 1) * normalized_page_size
        result = await KnowledgeFilesCRUD(auth).page_by_kb_crud(
            kb_id=kb_id,
            offset=offset,
            limit=normalized_page_size,
            parent_id=parent_id,
            status=None if status in (None, "", "all") else status,
            keyword=keyword,
        )
        return result.model_copy(
            update={
                "items": [
                    KnowledgeFilesOutSchema.model_validate(item).model_dump()
                    for item in result.items
                ]
            }
        )

    @classmethod
    async def get_kb_file_stats(cls, auth: AuthSchema, redis: Redis, kb_id: str) -> dict[str, int]:
        """ 获取知识库对应文件统计；结果带短 TTL 缓存，避免高频列表请求反复全表聚合。 """
        redis_key = f"mq:kb_file_stats:{kb_id}"
        cache_info = await RedisCURD(redis).get(redis_key)
        if cache_info:
            return json.loads(cache_info)

        # 统计文件信息
        non_folder = KnowledgeFilesModel.is_folder.is_(False)
        stmt = select(
            func.count(KnowledgeFilesModel.file_id).label("row_count"),
            func.sum(case((non_folder, 1), else_=0)).label("file_count"),
            func.sum(case((KnowledgeFilesModel.is_folder.is_(True), 1), else_=0)).label("folder_count"),
            func.coalesce(
                func.sum(case((non_folder, KnowledgeFilesModel.file_size), else_=0)),
                0,
            ).label("total_size"),
            func.coalesce(
                func.sum(case((non_folder, KnowledgeFilesModel.chunk_count), else_=0)),
                0,
            ).label("chunk_count"),
            func.coalesce(
                func.sum(case((non_folder, KnowledgeFilesModel.token_count), else_=0)),
                0,
            ).label("token_count"),
            func.sum(
                case((non_folder & (KnowledgeFilesModel.status == "uploaded"), 1), else_=0)
            ).label("pending_parse_count"),
            func.sum(
                case(
                    (non_folder & KnowledgeFilesModel.status.in_(["parsed", "error_indexing"]), 1),
                    else_=0,
                )
            ).label("pending_index_count"),
            func.sum(
                case(
                    (
                        non_folder
                        & KnowledgeFilesModel.status.in_(["processing", "waiting", "parsing", "indexing"]),
                        1,
                    ),
                    else_=0,
                )
            ).label("processing_count"),
        ).where(
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.is_deleted.is_(False),
        )
        if auth.user and not auth.user.is_superuser and auth.tenant_id is not None:
            stmt = stmt.where(KnowledgeFilesModel.tenant_id == auth.tenant_id)

        if auth.db is None:
            raise CustomException(msg="数据库会话未初始化")
        row = (await auth.db.execute(stmt)).one()
        stats = {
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
        await RedisCURD(redis).set(redis_key, stats, expire=30)
        return stats



    @classmethod
    async def detail_service(cls, auth: AuthSchema, id: int) -> dict:
        """
        详情

        参数:
        - auth: AuthSchema - 认证信息
        - id: int - 数据ID

        返回:
        - dict - 数据详情
        """
        obj = await KnowledgeFilesCRUD(auth).get(id=id)
        if not obj:
            raise CustomException(msg="该数据不存在")
        return KnowledgeFilesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def file_existed_in_db(cls, auth: AuthSchema, kb_id: str | None, content_hash: str | None) -> bool:
        """检查指定数据库中是否存在相同内容哈希的文件"""

        if not kb_id or not content_hash:
            return False

        normalized_hash = content_hash.strip()
        if not normalized_hash:
            return False

        stmt = select(KnowledgeFilesModel.file_id).where(
                    KnowledgeFilesModel.kb_id == kb_id, 
                    KnowledgeFilesModel.is_folder.is_(False),
                    KnowledgeFilesModel.content_hash == normalized_hash,
                    or_(KnowledgeFilesModel.status.is_(None), KnowledgeFilesModel.status != "failed"), ).limit(1)

        if auth.user and not auth.user.is_superuser and auth.tenant_id is not None:
            stmt = stmt.where(KnowledgeFilesModel.tenant_id == auth.tenant_id)

        result = await auth.db.execute(stmt)
    
        return result.scalar_one_or_none() is not None

    @classmethod
    async def get_same_name_files(cls, auth: AuthSchema, kb_id: str, filename: str) -> list[dict]:
        """获取同一知识库中同名文件列表
        基于原始文件名直接比较
        返回基础信息：文件名、大小、上传时间

        Args:
            kb_id: 数据库ID
            filename: 要检测的文件名（原始文件名）

        Returns:
            同名文件列表，每项包含：
            - filename: 文件名
            - size: 文件大小
            - created_at: 上传时间
            - file_id: 文件ID（用于下载）
        """
        if not kb_id or not filename:
            return []

        records = await KnowledgeFilesCRUD(auth).list_same_name_files(kb_id=kb_id, filename=filename)
        return [
            {
                "file_id": record.file_id,
                "filename": record.filename,
                "size": int(record.file_size or 0),
                "created_at": utc_isoformat(record.created_at) if record.created_at else "",
                "content_hash": record.content_hash or "",
            }
            for record in records
        ]

    @classmethod
    async def list_service(cls, auth: AuthSchema, search: KnowledgeFilesQueryParam | None = None, order_by: list[dict] | None = None) -> list[dict]:
        """
        列表查询

        参数:
        - auth: AuthSchema - 认证信息
        - search: KnowledgeFilesQueryParam | None - 查询参数
        - order_by: list[dict] | None - 排序参数

        返回:
        - list[dict] - 数据列表
        """
        search_dict = search.__dict__ if search else None
        obj_list = await KnowledgeFilesCRUD(auth).list(search=search_dict, order_by=order_by)
        return [KnowledgeFilesOutSchema.model_validate(obj).model_dump() for obj in obj_list]

    @classmethod
    async def page_service(cls, auth: AuthSchema, page_no: int, page_size: int, search: KnowledgeFilesQueryParam | None = None, order_by: list[dict] | None = None) -> dict:
        """
        分页查询（数据库分页）

        参数:
        - auth: AuthSchema - 认证信息
        - page_no: int - 页码
        - page_size: int - 每页数量
        - search: KnowledgeFilesQueryParam | None - 查询参数
        - order_by: list[dict] | None - 排序参数

        返回:
        - dict - 分页查询结果
        """
        search_dict = search.__dict__ if search else {}
        order_by_list = order_by or [{'id': 'asc'}]
        offset = (page_no - 1) * page_size
        result = await KnowledgeFilesCRUD(auth).page(
            offset=offset,
            limit=page_size,
            order_by=order_by_list,
            search=search_dict,
            out_schema=KnowledgeFilesOutSchema
        )
        return result

    @classmethod
    async def create_service(cls, auth: AuthSchema, data: KnowledgeFilesCreateSchema) -> dict:
        """
        创建

        参数:
        - auth: AuthSchema - 认证信息
        - data: KnowledgeFilesCreateSchema - 创建数据

        返回:
        - dict - 创建结果
        """
        obj = await KnowledgeFilesCRUD(auth).get(file_id=data.file_id)
        if obj:
            raise CustomException(msg='创建失败，文件唯一 ID已存在')
        obj = await KnowledgeFilesCRUD(auth).create(data=data)
        return KnowledgeFilesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def update_service(cls, auth: AuthSchema, id: int, data: KnowledgeFilesUpdateSchema) -> dict:
        """
        更新

        参数:
        - auth: AuthSchema - 认证信息
        - id: int - 数据ID
        - data: KnowledgeFilesUpdateSchema - 更新数据

        返回:
        - dict - 更新结果
        """
        # 检查数据是否存在
        obj = await KnowledgeFilesCRUD(auth).get(id=id)
        if not obj:
            raise CustomException(msg='更新失败，该数据不存在')

        # 检查唯一性约束
        exist_obj = await KnowledgeFilesCRUD(auth).get(file_id=data.file_id)
        if exist_obj and getattr(exist_obj, 'id') != id:
            raise CustomException(msg='更新失败，文件唯一 ID重复')

        obj = await KnowledgeFilesCRUD(auth).update(id=id, data=data)
        return KnowledgeFilesOutSchema.model_validate(obj).model_dump()

    @classmethod
    async def delete_service(cls, auth: AuthSchema, ids: list[int]) -> None:
        """
        删除

        参数:
        - auth: AuthSchema - 认证信息
        - ids: list[int] - 数据ID列表

        返回:
        - None
        """
        if len(ids) < 1:
            raise CustomException(msg='删除失败，删除对象不能为空')
        for id in ids:
            obj = await KnowledgeFilesCRUD(auth).get(id=id)
            if not obj:
                raise CustomException(msg=f'删除失败，ID为{id}的数据不存在')
        await KnowledgeFilesCRUD(auth).delete(ids=ids)

    @classmethod
    async def set_available_service(cls, auth: AuthSchema, data: BatchSetAvailable) -> None:
        """
        批量设置状态

        参数:
        - auth: AuthSchema - 认证信息
        - data: BatchSetAvailable - 批量设置状态数据

        返回:
        - None
        """
        await KnowledgeFilesCRUD(auth).set(ids=data.ids, status=data.status)

    @staticmethod
    def batch_export_service(obj_list: list[dict]) -> bytes:
        """
        批量导出

        参数:
        - obj_list: list[dict] - 数据列表

        返回:
        - bytes - 导出的Excel文件内容
        """
        mapping_dict = {
            'id': '',
            'file_id': '文件唯一 ID',
            'kb_id': '所属知识库 ID',
            'parent_id': '父级文件 ID',
            'filename': '文件名',
            'original_filename': '原始文件名',
            'file_type': '文件类型',
            'path': '文件存储路径',
            'minio_url': 'MinIO 文件地址',
            'markdown_file': 'Markdown 文件路径',
            'status': '文件处理状态',
            'content_hash': '文件内容哈希',
            'file_size': '文件大小（字节）',
            'chunk_count': '分块数量',
            'token_count': 'Token 数量',
            'content_type': '内容类型',
            'processing_params': '处理参数',
            'is_folder': '是否为文件夹',
            'error_message': '处理错误信息',
            'uuid': 'UUID全局唯一标识',
            'is_deleted': '是否已删除(0:未删除 1:已删除)',
            'created_time': '创建时间',
            'updated_time': '更新时间',
            'deleted_time': '删除时间',
            'created_id': '创建人ID',
            'updated_id': '更新人ID',
            'deleted_id': '删除人ID',
            'tenant_id': '租户ID',
        }
        # 复制数据并转换状态
        data = obj_list.copy()
        for item in data:
            # 处理状态
            item["status"] = "启用" if item.get("status") == 0 else "停用"
            # 处理创建者
            creator_info = item.get("created_id")
            if isinstance(creator_info, dict):
                item["created_id"] = creator_info.get("name", "未知")
            else:
                item["created_id"] = "未知"

        return ExcelUtil.export_list2excel(list_data=data, mapping_dict=mapping_dict)

    @classmethod
    async def batch_import_service(cls, auth: AuthSchema, file: UploadFile, update_support: bool = False) -> str:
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
            '': 'id',
            '文件唯一 ID': 'file_id',
            '所属知识库 ID': 'kb_id',
            '父级文件 ID': 'parent_id',
            '文件名': 'filename',
            '原始文件名': 'original_filename',
            '文件类型': 'file_type',
            '文件存储路径': 'path',
            'MinIO 文件地址': 'minio_url',
            'Markdown 文件路径': 'markdown_file',
            '文件处理状态': 'status',
            '文件内容哈希': 'content_hash',
            '文件大小（字节）': 'file_size',
            '分块数量': 'chunk_count',
            'Token 数量': 'token_count',
            '内容类型': 'content_type',
            '处理参数': 'processing_params',
            '是否为文件夹': 'is_folder',
            '处理错误信息': 'error_message',
            'UUID全局唯一标识': 'uuid',
            '是否已删除(0:未删除 1:已删除)': 'is_deleted',
            '创建时间': 'created_time',
            '更新时间': 'updated_time',
            '删除时间': 'deleted_time',
            '创建人ID': 'created_id',
            '更新人ID': 'updated_id',
            '删除人ID': 'deleted_id',
            '租户ID': 'tenant_id',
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

            # 验证必填字段（非主键且不允许为空的列）
            errors = []
            missing_rows = df[df['file_id'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'file_id'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['kb_id'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'kb_id'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['filename'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'filename'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['uuid'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'uuid'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['is_deleted'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'is_deleted'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['created_time'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'created_time'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['updated_time'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'updated_time'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")
            errors = []
            missing_rows = df[df['tenant_id'].isnull()].index.tolist()
            if missing_rows:
                field_name = [k for k,v in header_dict.items() if v == 'tenant_id'][0]
                rows_str = "、".join([str(i+1) for i in missing_rows])
                errors.append(f"{field_name}不能为空，第{rows_str}行")
            if errors:
                raise CustomException(msg=f"导入失败，以下行缺少必要字段：\n{'; '.join(errors)}")

            error_msgs = []
            success_count = 0
            count = 0

            for _index, row in df.iterrows():
                count += 1
                try:
                    data = {
                        "id": row['id'],
                        "file_id": row['file_id'],
                        "kb_id": row['kb_id'],
                        "parent_id": row['parent_id'],
                        "filename": row['filename'],
                        "original_filename": row['original_filename'],
                        "file_type": row['file_type'],
                        "path": row['path'],
                        "minio_url": row['minio_url'],
                        "markdown_file": row['markdown_file'],
                        "status": row['status'],
                        "content_hash": row['content_hash'],
                        "file_size": row['file_size'],
                        "chunk_count": row['chunk_count'],
                        "token_count": row['token_count'],
                        "content_type": row['content_type'],
                        "processing_params": row['processing_params'],
                        "is_folder": row['is_folder'],
                        "error_message": row['error_message'],
                        "uuid": row['uuid'],
                        "is_deleted": row['is_deleted'],
                        "created_time": row['created_time'],
                        "updated_time": row['updated_time'],
                        "deleted_time": row['deleted_time'],
                        "created_id": row['created_id'],
                        "updated_id": row['updated_id'],
                        "deleted_id": row['deleted_id'],
                        "tenant_id": row['tenant_id'],
                    }
                    # 使用CreateSchema做校验后入库
                    create_schema = KnowledgeFilesCreateSchema.model_validate(data)

                    # 检查唯一性约束
                    exists_obj = await KnowledgeFilesCRUD(auth).get(file_id=create_schema.file_id)
                    if exists_obj:
                        if update_support:
                            await KnowledgeFilesCRUD(auth).update(id=getattr(exists_obj, 'id'), data=create_schema)
                            success_count += 1
                        else:
                            error_msgs.append(f"第{count}行: 文件唯一 ID {create_schema.file_id} 已存在")
                        continue

                    await KnowledgeFilesCRUD(auth).create(data=create_schema)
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

    @staticmethod
    def import_template_download_service() -> bytes:
        """
        下载导入模板

        返回:
        - bytes - Excel文件的二进制数据
        """
        header_list = [
            '',
            '文件唯一 ID',
            '所属知识库 ID',
            '父级文件 ID',
            '文件名',
            '原始文件名',
            '文件类型',
            '文件存储路径',
            'MinIO 文件地址',
            'Markdown 文件路径',
            '文件处理状态',
            '文件内容哈希',
            '文件大小（字节）',
            '分块数量',
            'Token 数量',
            '内容类型',
            '处理参数',
            '是否为文件夹',
            '处理错误信息',
            'UUID全局唯一标识',
            '是否已删除(0:未删除 1:已删除)',
            '创建时间',
            '更新时间',
            '删除时间',
            '创建人ID',
            '更新人ID',
            '删除人ID',
            '租户ID',
        ]
        selector_header_list = []
        option_list = []


        return ExcelUtil.get_excel_template(
            header_list=header_list,
            selector_header_list=selector_header_list,
            option_list=option_list
        )
