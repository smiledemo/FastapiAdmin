# -*- coding: utf-8 -*-

from typing import Sequence

from sqlalchemy import select, delete

from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema
from .model import KnowledgeShareModel
from .schema import KnowledgeShareSaveSchema


class KnowledgeShareCRUD(CRUDBase[KnowledgeShareModel, KnowledgeShareSaveSchema, KnowledgeShareSaveSchema]):
    """知识库共享权限数据层（规范化存储：每个授权目标一行）"""

    def __init__(self, auth: AuthSchema) -> None:
        super().__init__(model=KnowledgeShareModel, auth=auth)

    async def list_by_kb_crud(self, kb_id: int) -> Sequence[KnowledgeShareModel]:
        """查询某知识库下的所有共享配置行"""
        objs = await self.get_list(search={"kb_id": kb_id}, order_by=[{"id": "asc"}])
        return list(objs)

    async def _existing_ids(self, kb_id: int, scope: str) -> list[int]:
        """查询某 (kb_id, scope) 下已存在的行主键"""
        sql = select(KnowledgeShareModel.id).where(
            KnowledgeShareModel.kb_id == kb_id,
            KnowledgeShareModel.scope == scope,
        )
        result = await self.db.execute(sql)
        return [row[0] for row in result.all()]

    async def replace_scope_crud(
        self,
        kb_id: int,
        scope: str,
        access_level: str,
        dept_ids: list[int],
        user_uids: list[str],
        auth: AuthSchema,
    ) -> list[KnowledgeShareModel]:
        """
        全量替换某 scope 的共享配置：先删除该 (kb_id, scope) 的所有行，再按新配置逐条插入。

        - global：插入 1 行（dept_id/user_uid 均为空）
        - department/user：分别写入对应授权目标
        - mixed：同时写入部门和用户授权目标
        """
        # 1. 删除旧数据（复用基类软删除 + 租户隔离逻辑）
        exist_ids = await self._existing_ids(kb_id, scope)
        if exist_ids:
            await self.delete(exist_ids)

        # 2. 构造新行
        rows: list[KnowledgeShareModel] = []
        if access_level == "global":
            rows.append(KnowledgeShareModel(kb_id=kb_id, scope=scope, access_level="global"))
        if access_level in {"department", "mixed"}:
            for dept_id in dept_ids:
                rows.append(KnowledgeShareModel(kb_id=kb_id, scope=scope, access_level="department", dept_id=int(dept_id)))
        if access_level in {"user", "mixed"}:
            for uid in user_uids:
                rows.append(KnowledgeShareModel(kb_id=kb_id, scope=scope, access_level="user", user_uid=str(uid)))

        # 3. 写入新行（填充审计/租户字段）
        created: list[KnowledgeShareModel] = []
        for row in rows:
            if auth and auth.user:
                if hasattr(row, "tenant_id"):
                    setattr(row, "tenant_id", auth.tenant_id or auth.user.tenant_id)
                setattr(row, "created_id", auth.user.id)
                setattr(row, "updated_id", auth.user.id)
            self.db.add(row)
            created.append(row)
        if created:
            await self.db.flush()
            for row in created:
                await self.db.refresh(row)
        return created

    async def delete_by_kb_crud(self, kb_id: int) -> None:
        """删除某知识库下的所有共享配置（知识库删除时级联清理）"""
        read_ids = await self._existing_ids(kb_id, scope="read")
        manage_ids = await self._existing_ids(kb_id, scope="manage")
        exist_ids = list(set(read_ids + manage_ids))
        if exist_ids:
            await self.delete(exist_ids)
