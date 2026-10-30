"""Agent Run 数据访问。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_services.model.models_business import AGENT_RUN_TERMINAL_STATUSES
from app.core.database import async_db_session
from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.conversation.model import AUDIT_MESSAGE_TYPES as AUDIT_MESSAGE_TYPES
from app.plugin.module_agents.conversation.model import TOOL_AUDIT_MESSAGE_TYPE as TOOL_AUDIT_MESSAGE_TYPE
from app.utils.datetime_utils import utc_now_naive

TERMINAL_RUN_STATUSES = set(AGENT_RUN_TERMINAL_STATUSES)  # Run 的全部终态，用于判断是否仍占用执行作用域。
LEASED_RUN_STATUSES = {"running", "cancel_requested"}  # 当前 worker 可持有执行租约的状态。
RUN_STATUS_TO_DELIVERY_STATUS = {  # Run 终态到输入消息投递状态的映射。
    "completed": "complete",
    "failed": "failed",
    "cancelled": "cancelled",
}
TOP_LEVEL_RUN_TYPES = ("chat", "resume")  # 允许操作用户 Memory 和参与顶层队列的 Run 类型。


class AgentRunCRUD:
    def __init__(self, db_session: AsyncSession | None = None):
        self.db = db_session

    def _require_session(self) -> AsyncSession:
        if self.db is None:
            raise ValueError("此操作需要调用方提供数据库会话")
        return self.db

    async def get_run(self, run_id: str) -> AgentRun | None:
        return await self._require_session().scalar(select(AgentRun).where(AgentRun.id == run_id))

    async def get_active_run_by_thread_for_user(
        self, *, uid: str, agent_slug: str, conversation_thread_id: str
    ) -> AgentRun | None:
        return await self._require_session().scalar(
            select(AgentRun).where(
                AgentRun.uid == str(uid), AgentRun.agent_slug == agent_slug,
                AgentRun.conversation_thread_id == conversation_thread_id,
                or_(AgentRun.status.notin_(TERMINAL_RUN_STATUSES), AgentRun.runtime_cleanup_pending.is_(True)),
            ).order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(1)
        )

    async def get_active_run_by_runtime_scope_for_user(self, *, uid: str, runtime_scope_id: str) -> AgentRun | None:
        return await self._require_session().scalar(
            select(AgentRun).where(
                AgentRun.uid == str(uid), AgentRun.runtime_scope_id == runtime_scope_id,
                or_(AgentRun.status.notin_(TERMINAL_RUN_STATUSES), AgentRun.runtime_cleanup_pending.is_(True)),
            ).order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(1)
        )

    async def get_latest_chat_or_resume_run(
        self, *, uid: str, agent_slug: str, conversation_thread_id: str
    ) -> AgentRun | None:
        return await self._require_session().scalar(
            select(AgentRun).where(
                AgentRun.uid == str(uid), AgentRun.agent_slug == agent_slug,
                AgentRun.conversation_thread_id == conversation_thread_id,
                AgentRun.run_type.in_(TOP_LEVEL_RUN_TYPES),
            ).order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(1)
        )

    async def create_run(
        self, *, run_id: str, conversation_thread_id: str, agent_slug: str,
        uid: str, request_id: str, input_payload: dict,
        runtime_scope_id: str | None = None, source: str = "chat",
        channel: str = "web", external_id: str | None = None,
        origin_metadata: dict | None = None, conversation_id: int | None = None,
        run_type: str = "chat", input_message_id: int | None = None,
    ) -> AgentRun:
        run = AgentRun(
            id=run_id, conversation_thread_id=conversation_thread_id,
            runtime_scope_id=runtime_scope_id or conversation_thread_id,
            agent_slug=agent_slug, uid=str(uid), request_id=request_id,
            input_payload=input_payload or {}, source=source, channel=channel,
            external_id=external_id, origin_metadata=origin_metadata or {},
            conversation_id=conversation_id, run_type=run_type,
            input_message_id=input_message_id, status="pending",
            runtime_cleanup_pending=False,
        )
        session = self._require_session()
        session.add(run)
        await session.flush()
        return run

    async def lock_memory_write(
        self,
        run_id: str,
        *,
        uid: str,
        worker_id: str,
        conversation_thread_id: str,
        request_id: str,
    ) -> AgentRun | None:
        """在调用方事务中锁定并验证当前顶层 Run 的 Memory 写权限。"""
        if self.db is None:
            raise ValueError("Memory 写入需要调用方提供数据库会话")
        if not worker_id.strip():
            raise ValueError("worker_id 不能为空")
        run = await self.db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
        if run is None:
            return None
        if (
            run.status != "running"
            or run.worker_id != worker_id
            or run.lease_expires_at is None
            or run.lease_expires_at <= utc_now_naive()
        ):
            raise ValueError("只有当前有效 AgentRun lease owner 可以写入 Memory")
        if (
            run.uid != uid
            or run.conversation_thread_id != conversation_thread_id
            or run.request_id != request_id
            or run.run_type not in TOP_LEVEL_RUN_TYPES
        ):
            raise ValueError("Memory 写入必须属于当前用户的同一顶层 Run、thread 和 request")
        return run

    async def record_first_model_request(
        self,
        run_id: str,
        *,
        worker_id: str,
        observed_at: datetime,
    ) -> bool:
        """仅当前有效租约 owner 可首次写入模型请求时间。"""
        if not worker_id.strip():
            raise ValueError("worker_id 不能为空")

        async with async_db_session.begin() as session:
            run = await session.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if run is None:
                return False
            if run.first_model_request_at is not None:
                return True

            now = utc_now_naive()
            if (
                run.status not in LEASED_RUN_STATUSES
                or run.worker_id != worker_id
                or run.lease_expires_at is None
                or run.lease_expires_at <= now
            ):
                raise ValueError("只有当前有效 AgentRun lease owner 可以记录首次模型请求时间")
            if observed_at < run.created_at:
                raise ValueError("AgentRun 首次模型请求时间不能早于创建时间")

            run.first_model_request_at = observed_at
            run.updated_at = now
            await session.flush()
            return True
