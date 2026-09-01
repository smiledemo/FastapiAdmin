# -*- coding: utf-8 -*-

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.core.logger import logger

from .crud import KnowledgeShareCRUD
from .schema import KnowledgeShareSaveSchema, KnowledgeShareScopeSchema


SHARE_ACCESS_LEVELS = {"global", "department", "user", "mixed", "custom"}


def _normalize_scope(scope: KnowledgeShareScopeSchema) -> KnowledgeShareScopeSchema:
    """校验并规整单个 scope 的共享配置"""
    access_level = scope.access_level or "global"
    if access_level not in SHARE_ACCESS_LEVELS:
        raise CustomException(msg=f"无效的共享权限等级: {access_level}")

    department_ids = sorted({int(d) for d in (scope.department_ids or []) if d is not None})
    user_uids = sorted({str(u).strip() for u in (scope.user_uids or []) if str(u).strip()})

    # global 模式下忽略具体目标
    if access_level == "global":
        department_ids = []
        user_uids = []
    elif not department_ids and not user_uids:
        raise CustomException(msg="自定义共享范围至少需要选择一个部门或人员")
    elif department_ids and user_uids:
        # mixed 仅是聚合响应标识；实际存储仍为部门/人员两类规范化行。
        access_level = "mixed"
    elif department_ids:
        access_level = "department"
    else:
        access_level = "user"

    return KnowledgeShareScopeSchema(
        access_level=access_level,
        department_ids=department_ids,
        user_uids=user_uids,
    )


class KnowledgeShareService:
    """知识库共享权限服务层

    存储采用规范化设计（每个部门/用户一行），但对外契约仍为聚合形式：
    {read: {access_level, department_ids, user_uids}, manage: {...}}。
    """

    @classmethod
    async def get_share_service(cls, auth: AuthSchema, kb_id: int) -> dict:
        """
        获取知识库的共享配置（读 + 管理）

        参数:
        - auth: 认证信息
        - kb_id: 知识库主键ID

        返回:
        - dict: {read: {access_level, department_ids, user_uids}, manage: {...}}
        """
        rows = await KnowledgeShareCRUD(auth).list_by_kb_crud(kb_id=kb_id)

        def build(scope: str) -> dict:
            scope_rows = [r for r in rows if r.scope == scope]
            if not scope_rows:
                return {"access_level": "global", "department_ids": [], "user_uids": []}
            department_ids = sorted({r.dept_id for r in scope_rows if r.dept_id is not None})
            user_uids = sorted({r.user_uid for r in scope_rows if r.user_uid is not None})
            if any(r.access_level == "global" for r in scope_rows):
                access_level = "global"
                department_ids = []
                user_uids = []
            elif department_ids and user_uids:
                access_level = "mixed"
            elif department_ids:
                access_level = "department"
            else:
                access_level = "user"
            return {
                "access_level": access_level,
                "department_ids": department_ids,
                "user_uids": user_uids,
            }

        return {"read": build("read"), "manage": build("manage")}

    @classmethod
    async def save_share_service(cls, auth: AuthSchema, kb_id: int, data: KnowledgeShareSaveSchema) -> dict:
        """
        保存知识库的共享配置（读 + 管理）

        采用全量替换语义：每个 scope 先清除旧行，再按新配置逐条写入。

        参数:
        - auth: 认证信息
        - kb_id: 知识库主键ID
        - data: 共享配置（read + manage）

        返回:
        - dict: 保存后的共享配置（聚合形式）
        """
        crud = KnowledgeShareCRUD(auth)
        read_scope = _normalize_scope(data.read)
        manage_scope = _normalize_scope(data.manage)

        await crud.replace_scope_crud(
            kb_id=kb_id,
            scope="read",
            access_level=read_scope.access_level,
            dept_ids=read_scope.department_ids,
            user_uids=read_scope.user_uids,
            auth=auth,
        )
        await crud.replace_scope_crud(
            kb_id=kb_id,
            scope="manage",
            access_level=manage_scope.access_level,
            dept_ids=manage_scope.department_ids,
            user_uids=manage_scope.user_uids,
            auth=auth,
        )

        logger.info(f"保存知识库共享配置成功 kb_id={kb_id}")
        return {
            "read": read_scope.model_dump(),
            "manage": manage_scope.model_dump(),
        }
