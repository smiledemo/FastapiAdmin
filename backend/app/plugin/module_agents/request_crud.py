"""Agent Run 请求队列的数据访问。"""

from __future__ import annotations

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.plugin.module_agents.request import AgentRunRequest
from app.utils.datetime_utils import utc_now_naive


class AgentRunRequestCRUD:
    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def get_by_request_id(self, request_id: str) -> AgentRunRequest | None:
        return await self.db.scalar(select(AgentRunRequest).where(AgentRunRequest.request_id == request_id))

    async def lock_by_request_id(self, request_id: str) -> AgentRunRequest | None:
        return await self.db.scalar(select(AgentRunRequest).where(AgentRunRequest.request_id == request_id).with_for_update())

    async def create(
        self,
        *,
        request_id: str,
        uid: str,
        agent_slug: str,
        conversation_thread_id: str,
        source: str = "chat",
        channel: str = "web",
        external_id: str | None = None,
        origin_metadata: dict | None = None,
        queue_policy: str = "enqueue",
        input_message_id: int,
        input_payload: dict | None = None,
        status: str = "queued",
    ) -> AgentRunRequest:
        request = AgentRunRequest(
            request_id=request_id, uid=str(uid), agent_slug=agent_slug,
            conversation_thread_id=conversation_thread_id, source=source,
            channel=channel, external_id=external_id,
            origin_metadata=origin_metadata or {}, queue_policy=queue_policy,
            status=status, input_message_id=input_message_id,
            input_payload=input_payload or {},
        )
        self.db.add(request)
        await self.db.flush()
        return request

    @staticmethod
    def _scope(uid: str, agent_slug: str, conversation_thread_id: str):
        return (
            AgentRunRequest.uid == str(uid),
            AgentRunRequest.agent_slug == agent_slug,
            AgentRunRequest.conversation_thread_id == conversation_thread_id,
            AgentRunRequest.status == "queued",
        )

    async def get_pending_steer(self, *, uid: str, agent_slug: str, conversation_thread_id: str) -> AgentRunRequest | None:
        return await self.db.scalar(
            select(AgentRunRequest).where(
                *self._scope(uid, agent_slug, conversation_thread_id),
                AgentRunRequest.queue_policy == "steer",
            )
        )

    def _queued_query(self, *, uid: str, agent_slug: str, conversation_thread_id: str):
        return select(AgentRunRequest).where(
            *self._scope(uid, agent_slug, conversation_thread_id)
        ).order_by(
            (AgentRunRequest.queue_policy != "steer").asc(),
            AgentRunRequest.created_at.asc(),
            AgentRunRequest.id.asc(),
        )

    async def get_queue_head(self, *, uid: str, agent_slug: str, conversation_thread_id: str) -> AgentRunRequest | None:
        return await self.db.scalar(
            self._queued_query(uid=uid, agent_slug=agent_slug, conversation_thread_id=conversation_thread_id)
            .limit(1).with_for_update()
        )

    async def list_queued(self, *, uid: str, agent_slug: str, conversation_thread_id: str) -> list[AgentRunRequest]:
        result = await self.db.scalars(self._queued_query(uid=uid, agent_slug=agent_slug, conversation_thread_id=conversation_thread_id))
        return list(result.all())

    async def get_queue_position_for(self, request: AgentRunRequest) -> int:
        if request.status != "queued":
            return 0
        if request.queue_policy == "steer":
            return 1
        preceding = or_(
            AgentRunRequest.queue_policy == "steer",
            and_(
                AgentRunRequest.queue_policy != "steer",
                or_(
                    AgentRunRequest.created_at < request.created_at,
                    and_(AgentRunRequest.created_at == request.created_at, AgentRunRequest.id < request.id),
                ),
            ),
        )
        count = await self.db.scalar(
            select(func.count()).select_from(AgentRunRequest).where(
                *self._scope(request.uid, request.agent_slug, request.conversation_thread_id), preceding
            )
        )
        return int(count or 0) + 1

    async def get_queue_position(self, request_id: str) -> int:
        request = await self.get_by_request_id(request_id)
        return await self.get_queue_position_for(request) if request else 0

    async def mark_dispatched(self, request_id: str, *, run_id: str) -> AgentRunRequest | None:
        request = await self.lock_by_request_id(request_id)
        if request is None or request.status != "queued":
            return None
        now = utc_now_naive()
        request.status = "dispatched"
        request.dispatched_run_id = run_id
        request.dispatched_at = now
        request.updated_at = now
        await self.db.flush()
        return request
