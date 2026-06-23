# -*- coding: utf-8 -*-

import io
import pandas as pd
from fastapi import UploadFile

from app.api.v1.module_system.auth.schema import AuthSchema
from app.core.base_schema import BatchSetAvailable
from app.core.exceptions import CustomException
from app.core.logger import log
from app.utils.excel_util import ExcelUtil

from .crud import KnowledgeBasesCRUD
from .schema import (
    KnowledgeBasesCreateSchema,
    KnowledgeBasesUpdateSchema,
    KnowledgeBasesOutSchema,
    KnowledgeBasesQueryParam
)


class KnowledgeBasesService:
    """
    knowledge_bases服务层
    """
    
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
        order_by_list = order_by or [{'id': 'asc'}]
        offset = (page_no - 1) * page_size
        result = await KnowledgeBasesCRUD(auth).page_knowledge_bases_crud(
            offset=offset,
            limit=page_size,
            order_by=order_by_list,
            search=search_dict
        )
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
        obj = await KnowledgeBasesCRUD(auth).create_knowledge_bases_crud(data=data)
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
            raise CustomException(msg='更新失败，该数据不存在')
        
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
            raise CustomException(msg='删除失败，删除对象不能为空')
        for id in ids:
            obj = await KnowledgeBasesCRUD(auth).get_by_id_knowledge_bases_crud(id=id)
            if not obj:
                raise CustomException(msg=f'删除失败，ID为{id}的数据不存在')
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
            'id': '',
            'kb_id': '',
            'name': '',
            'description': '',
            'kb_type': '',
            'embedding_model_spec': '',
            'llm_model_spec': '',
            'query_params': '',
            'additional_params': '',
            'share_config': '',
            'mindmap': '',
            'mindmap_file_ids': '',
            'mindmap_metadata': '',
            'sample_questions': '',
            'created_by': '',
            'created_at': '',
            'updated_at': '',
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
            '': 'id',
            '': 'kb_id',
            '': 'name',
            '': 'description',
            '': 'kb_type',
            '': 'embedding_model_spec',
            '': 'llm_model_spec',
            '': 'query_params',
            '': 'additional_params',
            '': 'share_config',
            '': 'mindmap',
            '': 'mindmap_file_ids',
            '': 'mindmap_metadata',
            '': 'sample_questions',
            '': 'created_by',
            '': 'created_at',
            '': 'updated_at',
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
                        "id": row['id'],
                        "kb_id": row['kb_id'],
                        "name": row['name'],
                        "description": row['description'],
                        "kb_type": row['kb_type'],
                        "embedding_model_spec": row['embedding_model_spec'],
                        "llm_model_spec": row['llm_model_spec'],
                        "query_params": row['query_params'],
                        "additional_params": row['additional_params'],
                        "share_config": row['share_config'],
                        "mindmap": row['mindmap'],
                        "mindmap_file_ids": row['mindmap_file_ids'],
                        "mindmap_metadata": row['mindmap_metadata'],
                        "sample_questions": row['sample_questions'],
                        "created_by": row['created_by'],
                        "created_at": row['created_at'],
                        "updated_at": row['updated_at'],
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
            log.error(f"批量导入失败: {str(e)}")
            raise CustomException(msg=f"导入失败: {str(e)}")
    
    @classmethod
    async def import_template_download_knowledge_bases_service(cls) -> bytes:
        """
        下载导入模板
        
        返回:
        - bytes - Excel文件的二进制数据
        """
        header_list = [
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
            '',
        ]
        selector_header_list = []
        option_list = []
        
        
        return ExcelUtil.get_excel_template(
            header_list=header_list,
            selector_header_list=selector_header_list,
            option_list=option_list
        )