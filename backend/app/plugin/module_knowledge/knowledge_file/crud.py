# -*- coding: utf-8 -*-

from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema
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
