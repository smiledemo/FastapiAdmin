
from collections.abc import Sequence
from typing import Any

from sqlalchemy import or_, select

from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session
from app.core.permission import Permission
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper

from ..knowledge_share.model import KnowledgeShareModel
from .model import KnowledgeBasesModel
from .schema import KnowledgeBasesCreateSchema, KnowledgeBasesOutSchema, KnowledgeBasesUpdateSchema


class KnowledgeBasesCRUD(CRUDBase[KnowledgeBasesModel, KnowledgeBasesCreateSchema, KnowledgeBasesUpdateSchema]):
    """knowledge_bases数据层"""

    def __init__(self, auth: AuthSchema) -> None:
        """
        初始化CRUD数据层
        
        参数:
        - auth (AuthSchema): 认证信息模型
        """
        super().__init__(model=KnowledgeBasesModel, auth=auth)

    async def get_by_id_knowledge_bases_crud(self, id: int, preload: list | None = None) -> KnowledgeBasesModel | None:
        """
        详情
        
        参数:
        - id (int): 对象ID
        - preload (list | None): 预加载关系，未提供时使用模型默认项
        
        返回:
        - KnowledgeBasesModel | None: 模型实例或None
        """
        return await self.get(id=id, preload=preload)

    async def get_by_kb_id_with_permission(
        self,
        kb_id: str,
        scopes: list[str],
        *,
        for_update: bool = False,
    ) -> KnowledgeBasesModel | None:
        """按数据权限或指定共享 scope 查询知识库。

        ``for_update=True`` 时在当前事务中锁定目标知识库行，供基于当前
        ``additional_params`` 的读改写操作使用。
        """
        if not scopes:
            return None

        direct_stmt = select(KnowledgeBasesModel).where(
            KnowledgeBasesModel.kb_id == kb_id,
            KnowledgeBasesModel.is_deleted.is_(False),
        )
        if self.auth.user and not self.auth.user.is_superuser and self.auth.tenant_id is not None:
            direct_stmt = direct_stmt.where(
                KnowledgeBasesModel.tenant_id == self.auth.tenant_id
            )
        direct_stmt = await Permission(
            model=KnowledgeBasesModel, auth=self.auth
        ).filter_query(direct_stmt)
        if for_update:
            direct_stmt = direct_stmt.with_for_update()
        result = await self.db.execute(direct_stmt)
        obj = result.scalars().first()
        if obj:
            return obj

        if not self.auth.user:
            return None

        user = self.auth.user
        share_conditions = [
            KnowledgeShareModel.access_level == "global",
            (
                KnowledgeShareModel.access_level == "department"
            )
            & (KnowledgeShareModel.dept_id == getattr(user, "dept_id", None)),
            (
                KnowledgeShareModel.access_level == "user"
            )
            & (KnowledgeShareModel.user_uid == str(user.id)),
        ]
        stmt = (
            select(KnowledgeBasesModel)
            .join(
                KnowledgeShareModel,
                KnowledgeShareModel.kb_id == KnowledgeBasesModel.id,
            )
            .where(
                KnowledgeBasesModel.kb_id == kb_id,
                KnowledgeBasesModel.is_deleted.is_(False),
                KnowledgeShareModel.is_deleted.is_(False),
                KnowledgeShareModel.scope.in_(scopes),
                or_(*share_conditions),
            )
        )

        # 共享关系不得突破基类为普通用户施加的租户隔离。
        if not user.is_superuser and self.auth.tenant_id is not None:
            stmt = stmt.where(
                KnowledgeBasesModel.tenant_id == self.auth.tenant_id,
                KnowledgeShareModel.tenant_id == self.auth.tenant_id,
            )
        if for_update:
            stmt = stmt.with_for_update()

        result = await self.db.execute(stmt)
        return result.scalars().first()

    async def update_stats_for_kb_crud(
        self, kb_id: str, stats: dict[str, int]
    ) -> KnowledgeBasesModel | None:
        """在已校验知识库管理权限后更新聚合统计。

        不能复用基类 ``update``：共享管理员可能没有知识库记录的通用
        数据范围权限，基类会再次过滤该记录。管理权限由本方法前置查询
        统一确认后，直接更新 ORM 实例并保留租户与软删除约束。
        """
        kb = await self.get_by_kb_id_with_permission(
            kb_id, scopes=["manage"], for_update=True
        )
        if not kb:
            return None

        additional_params = dict(kb.additional_params or {})
        additional_params["stats"] = dict(stats)
        kb.additional_params = additional_params
        if self.auth.user:
            kb.updated_id = self.auth.user.id
        await self.db.flush()
        await self.db.refresh(kb)
        return kb

    async def update_manual_index_config_crud(
        self, kb_id: str, manual_index_config: dict | None
    ) -> KnowledgeBasesModel | None:
        """更新知识库手动入库配置，同时保留统计等其他附加参数。"""
        kb = await self.get_by_kb_id_with_permission(
            kb_id, scopes=["manage"], for_update=True
        )
        if not kb:
            return None

        additional_params = dict(kb.additional_params or {})
        if manual_index_config is None:
            additional_params.pop("manual_index_config", None)
        else:
            additional_params["manual_index_config"] = dict(manual_index_config)
        kb.additional_params = additional_params
        if self.auth.user:
            kb.updated_id = self.auth.user.id
        await self.db.flush()
        await self.db.refresh(kb)
        return kb
    
    async def list_knowledge_bases_crud(self, search: dict | None = None, order_by: list[dict] | None = None, preload: list | None = None) -> Sequence[KnowledgeBasesModel]:
        """
        列表查询
        
        参数:
        - search (dict | None): 查询参数
        - order_by (list[dict] | None): 排序参数，未提供时使用模型默认项
        - preload (list | None): 预加载关系，未提供时使用模型默认项
        
        返回:
        - Sequence[KnowledgeBasesModel]: 模型实例序列
        """
        return await self.list(search=search, order_by=order_by, preload=preload)
    
    async def create_knowledge_bases_crud(self, data: KnowledgeBasesCreateSchema) -> KnowledgeBasesModel | None:
        """
        创建
        
        参数:
        - data (KnowledgeBasesCreateSchema): 创建模型
        
        返回:
        - KnowledgeBasesModel | None: 模型实例或None
        """
        return await self.create(data=data)
    
    async def update_knowledge_bases_crud(self, id: int, data: KnowledgeBasesUpdateSchema) -> KnowledgeBasesModel | None:
        """
        更新
        
        参数:
        - id (int): 对象ID
        - data (KnowledgeBasesUpdateSchema): 更新模型
        
        返回:
        - KnowledgeBasesModel | None: 模型实例或None
        """
        return await self.update(id=id, data=data)
    
    async def delete_knowledge_bases_crud(self, ids: list[int]) -> None:
        """
        批量删除
        
        参数:
        - ids (list[int]): 对象ID列表
        
        返回:
        - None
        """
        return await self.delete(ids=ids)
    
    async def set_available_knowledge_bases_crud(self, ids: list[int], status: str) -> None:
        """
        批量设置可用状态
        
        参数:
        - ids (list[int]): 对象ID列表
        - status (str): 可用状态
        
        返回:
        - None
        """
        return await self.set(ids=ids, status=status)
    
    async def page_knowledge_bases_crud(self, offset: int, limit: int, order_by: list[dict] | None = None, search: dict | None = None, preload: list | None = None) -> dict:
        """
        分页查询
        
        参数:
        - offset (int): 偏移量
        - limit (int): 每页数量
        - order_by (list[dict] | None): 排序参数，未提供时使用模型默认项
        - search (dict | None): 查询参数，未提供时查询所有
        - preload (list | None): 预加载关系，未提供时使用模型默认项
        
        返回:
        - Dict: 分页数据
        """
        order_by_list = order_by or [{'id': 'asc'}]
        search_dict = search or {}
        return await self.page(
            offset=offset,
            limit=limit,
            order_by=order_by_list,
            search=search_dict,
            out_schema=KnowledgeBasesOutSchema,
            preload=preload
        )

class KnowledgeBasesMapper:
    """
    非auth操作的数据查询，主要是用于支撑task的接口调用
    """

    async def get_kb_info_by_kb_id(self, kb_id: str) -> KnowledgeBasesModel | None:
        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeBasesModel).where(
                    KnowledgeBasesModel.kb_id == kb_id,
                    KnowledgeBasesModel.is_deleted.is_(False),
                )
            )
            return result.scalar_one_or_none()

    async def get_by_kb_id(self, kb_id: str) -> KnowledgeBasesModel | None:
        async with async_db_session() as session:
            result = await session.execute(
                select(KnowledgeBasesModel).where(
                    KnowledgeBasesModel.kb_id == kb_id,
                    KnowledgeBasesModel.is_deleted.is_(False),
                )
            )
            return result.scalar_one_or_none()

    async def update(self, kb_id: str, data: dict[str, Any]) -> KnowledgeBasesModel | None:
        """按知识库业务 ID 更新字段并返回更新后的知识库。"""
        async with async_db_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(KnowledgeBasesModel).where(
                        KnowledgeBasesModel.kb_id == kb_id,
                        KnowledgeBasesModel.is_deleted.is_(False),
                    )
                )
                kb = result.scalar_one_or_none()
                if kb is None:
                    return None
                for key, value in data.items():
                    setattr(kb, key, value)
            return kb

    async def refresh_stats(self, kb_id: str) -> KnowledgeBasesModel | None:
        """在行锁内从文件聚合刷新统计，保留其他附加参数。"""
        
        async with async_db_session() as session:
            async with session.begin():
                statement = select(KnowledgeBasesModel).where(
                    KnowledgeBasesModel.kb_id == kb_id,
                    KnowledgeBasesModel.is_deleted.is_(False),
                ).with_for_update()
                result = await session.execute(statement)
                kb = result.scalar_one_or_none()
                if kb is None:
                    return None

                # 聚合必须在取得行锁后执行，避免较早的快照晚写覆盖新结果。
                stats = await KnowledgeFilesMapper().query_kb_file_stats(kb_id, session=session)
                additional_params = dict(kb.additional_params or {})
                additional_params["stats"] = stats
                kb.additional_params = additional_params
                return kb
