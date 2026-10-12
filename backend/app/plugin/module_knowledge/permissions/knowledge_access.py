"""知识库及其文件的领域权限校验。"""

from __future__ import annotations

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_knowledge.knowledge_base.crud import KnowledgeBasesCRUD
from app.plugin.module_knowledge.knowledge_base.model import KnowledgeBasesModel

from .resource_permission import ResourcePermission


class KnowledgeBaseAccessService:
    """解析当前用户对知识库的读取或管理权限。"""

    @classmethod
    async def get_by_kb_id(
        cls,
        auth: AuthSchema,
        kb_id: str,
        required: ResourcePermission = ResourcePermission.READ,
    ) -> KnowledgeBasesModel | None:
        """返回满足所需权限的知识库；未授权时返回 ``None``。

        数据权限和共享 scope 的 SQL 由 ``KnowledgeBasesCRUD`` 统一构造；
        此处只负责将领域权限映射为可访问的共享 scope。
        """
        scopes = ["manage"] if required == ResourcePermission.MANAGE else ["read", "manage"]
        return await KnowledgeBasesCRUD(auth).get_by_kb_id_with_permission(
            kb_id=kb_id, scopes=scopes
        )

    @classmethod
    async def require_by_kb_id(
        cls,
        auth: AuthSchema,
        kb_id: str,
        required: ResourcePermission = ResourcePermission.READ,
    ) -> KnowledgeBasesModel:
        """确认权限，不存在或无权限时抛出统一业务异常。"""
        database = await cls.get_by_kb_id(auth, kb_id, required)
        if not database:
            action = "管理" if required == ResourcePermission.MANAGE else "查看"
            raise CustomException(msg=f"您没有当前知识库的{action}权限")
        return database
