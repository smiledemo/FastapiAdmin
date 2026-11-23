"""Bridge immutable schedule snapshots to the local durable AgentRun runtime."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from app.ai_services.input_message_service import AgentRunInputMessage
from app.core.database import async_db_session
from app.core.logger import logger
from app.plugin.module_agents.agent.crud.agent_crud import AgentCRUD
from app.plugin.module_agents.agent.crud.agent_run_crud import AgentRunCRUD
from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.agent.user import get_agent_user
from app.plugin.module_agents.conversation.model import Conversation, Message
from app.plugin.module_agents.conversation.project import Project
from app.plugin.module_agents.request import AgentRunRequest
from app.utils.datetime_utils import utc_now_naive


@dataclass(frozen=True)
class RunOrigin:
    source: str
    channel: str
    external_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentRequestInput:
    agent_slug: str
    thread_id: str
    request_id: str
    input_message: AgentRunInputMessage
    origin: RunOrigin
    request_metadata: dict = field(default_factory=dict)
    tool_approval_mode: str = "default"
    model_spec: str | None = None
    queue_policy: str = "enqueue"
    create_conversation: bool = True
    conversation_title: str | None = None
    conversation_project_id: str | None = None


async def submit_agent_request(*, request_input: AgentRequestInput, current_user, db):
    """Persist one independent conversation, input, request and run atomically.

    Dispatch is an outbox operation: the worker only enqueues committed pending runs.
    The schedule service owns the surrounding commit and idempotency lock.
    """
    data = request_input
    existing = await db.scalar(select(AgentRunRequest).where(AgentRunRequest.request_id == data.request_id))
    if existing:
        if existing.uid != current_user.uid or existing.conversation_thread_id != data.thread_id or existing.agent_slug != data.agent_slug or (data.origin.metadata.get("intent_hash") and (existing.origin_metadata or {}).get("intent_hash") != data.origin.metadata["intent_hash"]):
            raise HTTPException(409, "请求 ID 已用于其他运行")
        return existing.to_dict()
    agent = await AgentCRUD(db).get_visible_by_slug(slug=data.agent_slug, user=current_user, kind="main")
    project = await db.get(Project, data.conversation_project_id)
    if not agent or not project or project.uid != current_user.uid or project.status != "active":
        raise HTTPException(404, "智能体或 Project 不存在或不可访问")
    conversation = await db.scalar(select(Conversation).where(Conversation.thread_id == data.thread_id).with_for_update())
    if conversation:
        if conversation.uid != current_user.uid or conversation.agent_id != agent.slug or conversation.status != "active":
            raise HTTPException(404, "对话不存在或不可访问")
        interrupted = await db.scalar(select(AgentRun.id).where(AgentRun.conversation_thread_id == data.thread_id, AgentRun.status == "interrupted", AgentRun.input_payload["resumed_by_run_id"].as_string().is_(None)).limit(1))
        if interrupted:
            raise HTTPException(409, "请先处理当前对话的工具审批")
        active = await db.scalar(select(AgentRun.id).where(AgentRun.conversation_thread_id == data.thread_id, AgentRun.status.in_(["pending", "running"])).limit(1))
        if active and (not data.origin.metadata.get("interactive_stream") or data.queue_policy == "reject"):
            raise HTTPException(409, "当前对话正在运行，请稍后重试")
        if conversation.project_id != project.id:
            raise HTTPException(409, "对话已绑定其他项目")
    else:
        conversation = Conversation(
            thread_id=data.thread_id,
            uid=current_user.uid,
            agent_id=data.agent_slug,
            project_id=project.id,
            title=data.conversation_title,
            status="active",
            extra_metadata={"source": data.origin.source, **data.request_metadata},
        )
        db.add(conversation)
        await db.flush()
    message = Message(conversation_id=conversation.id, role="user", content=data.input_message.content, message_type=data.input_message.message_type, delivery_status="dispatched")
    db.add(message)
    await db.flush()
    run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, data.request_id))
    run = await AgentRunCRUD(db).create_run(
        run_id=run_id,
        conversation_thread_id=data.thread_id,
        agent_slug=agent.slug,
        uid=current_user.uid,
        request_id=data.request_id,
        conversation_id=conversation.id,
        input_message_id=message.id,
        source=data.origin.source,
        channel=data.origin.channel,
        external_id=data.origin.external_id,
        origin_metadata=data.origin.metadata,
        input_payload={"query": data.input_message.content, "image_content": data.input_message.image_content, "model_spec": data.model_spec, "tool_approval_mode": data.tool_approval_mode},
    )
    message.run_id = run.id
    request = AgentRunRequest(
        request_id=data.request_id,
        uid=current_user.uid,
        agent_slug=agent.slug,
        conversation_thread_id=data.thread_id,
        source=data.origin.source,
        channel=data.origin.channel,
        external_id=data.origin.external_id,
        origin_metadata=data.origin.metadata,
        input_message_id=message.id,
        dispatched_run_id=run.id,
        status="dispatched",
        dispatched_at=utc_now_naive(),
        input_payload=run.input_payload,
        queue_policy=data.queue_policy,
    )
    db.add(request)
    await db.flush()
    return request.to_dict()


async def publish_pending_runs():
    """只投递每个会话队首，避免并发执行同一 checkpoint。"""
    from app.ai_services.run_queue_service import get_arq_pool

    async with async_db_session() as db:
        heads = select(
            AgentRun.id.label("run_id"),
            func.row_number().over(partition_by=AgentRun.conversation_thread_id, order_by=[(AgentRun.run_type == "resume").desc(), AgentRun.created_at, AgentRun.id]).label("position"),
        ).where(AgentRun.source.in_(["scheduled_agent", "managed_agent"]), AgentRun.status == "pending").subquery()
        candidates = list(await db.scalars(select(AgentRun).join(heads, AgentRun.id == heads.c.run_id).where(heads.c.position == 1).order_by(AgentRun.created_at, AgentRun.id).limit(100)))
        ready = []
        seen = set()
        for run in candidates:
            if run.conversation_thread_id in seen:
                continue
            seen.add(run.conversation_thread_id)
            blockers = list(await db.scalars(select(AgentRun.id).where(
                AgentRun.conversation_thread_id == run.conversation_thread_id,
                or_(AgentRun.status.in_(["running", "cancel_requested"]), and_(AgentRun.status == "interrupted", AgentRun.input_payload["resumed_by_run_id"].as_string().is_(None))),
            )))
            if any(value != run.input_payload.get("resumed_from_run_id") for value in blockers):
                continue
            ready.append(run)
    if ready:
        queue = await get_arq_pool()
        for run in ready:
            await queue.enqueue_job("process_scheduled_agent_run", run.id, _job_id=f"scheduled-agent:{run.id}")


async def process_scheduled_agent_run(ctx, run_id: str):
    """Execute an independent scheduled conversation using the registered backend."""
    from langchain.messages import HumanMessage

    from app.plugin.module_agents.buildin import get_agent_backend
    from app.plugin.module_agents.context import normalize_agent_context_config, prepare_agent_runtime_context
    from app.workspace.paths import ensure_bound_user_workdir

    worker_id = str(uuid.uuid4())
    async with async_db_session() as db:
        run = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
        if run is None or run.source not in {"scheduled_agent", "managed_agent"} or run.status != "pending":
            return
        # 同一会话持有行锁后，只执行队首；其他 pending 由 outbox 下一轮投递。
        await db.scalar(select(Conversation).where(Conversation.thread_id == run.conversation_thread_id).with_for_update())
        blocked = await db.scalar(select(AgentRun.id).where(
            AgentRun.conversation_thread_id == run.conversation_thread_id,
            AgentRun.id != run.id,
            or_(AgentRun.status.in_(["running", "cancel_requested"]), and_(AgentRun.status == "interrupted", AgentRun.input_payload["resumed_by_run_id"].as_string().is_(None))),
        ).limit(1))
        if blocked:
            # 已审批的 interrupted 运行不再阻塞 resume。
            parent_id = run.input_payload.get("resumed_from_run_id")
            if blocked != parent_id:
                return
        first = await db.scalar(select(AgentRun.id).where(AgentRun.conversation_thread_id == run.conversation_thread_id, AgentRun.status == "pending").order_by((AgentRun.run_type == "resume").desc(), AgentRun.created_at, AgentRun.id).limit(1))
        if first != run.id and run.run_type != "resume":
            return
        run.status = "running"
        run.worker_id = worker_id
        run.lease_expires_at = utc_now_naive() + timedelta(seconds=90)
        await db.commit()

    async def heartbeat():
        while True:
            await asyncio.sleep(20)
            async with async_db_session() as db:
                item = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
                if item is None or item.worker_id != worker_id or item.status != "running":
                    return
                item.lease_expires_at = utc_now_naive() + timedelta(seconds=90)
                await db.commit()

    pulse = asyncio.create_task(heartbeat())
    try:
        async with async_db_session() as db:
            run = await db.get(AgentRun, run_id)
            user = await get_agent_user(db, run.uid)
            agent = await AgentCRUD(db).get_visible_by_slug(slug=run.agent_slug, user=user, kind="main") if user else None
            conversation = await db.get(Conversation, run.conversation_id)
            project = await db.get(Project, conversation.project_id) if conversation else None
            if not agent or not project or project.uid != run.uid or project.status != "active":
                raise ValueError("用户、智能体或 Project 不存在或不可访问")
            backend = get_agent_backend(agent.backend_id)
            config = await normalize_agent_context_config((agent.config_json or {}).get("context"), db=db, user=user, context_schema=backend.context_schema)
            context = backend.context_schema()
            context.update_config(config)
            context.update(
                {
                    "uid": run.uid,
                    "thread_id": run.conversation_thread_id,
                    "runtime_scope_id": run.runtime_scope_id,
                    "run_id": run.id,
                    "worker_id": worker_id,
                    "request_id": run.request_id,
                    "workdir_relative_path": project.workdir_path,
                    "workdir_path": f"/workspace/{project.workdir_path}",
                    "tool_approval_mode": run.input_payload["tool_approval_mode"],
                }
            )
            if run.input_payload.get("model_spec"):
                context.model = run.input_payload["model_spec"]
            ensure_bound_user_workdir(run.uid, project.workdir_path)
            prompt = run.input_payload["query"]
            previous_payloads = await db.scalars(select(AgentRun.input_payload).where(AgentRun.conversation_thread_id == run.conversation_thread_id, AgentRun.uid == run.uid))
            known_message_ids = {message_id for payload in previous_payloads for message_id in payload.get("output_message_ids", [])}
        context = await prepare_agent_runtime_context(context)
        async def execute():
            if run.origin_metadata.get("interactive_stream"):
                from app.ai_services.input_message_service import build_chat_input_message
                from app.plugin.module_agents.conversation.streaming import interactive_result

                input_message = build_chat_input_message(prompt, run.input_payload.get("image_content")).require_langchain_message()
                result = await interactive_result(backend, context, run, input_message)
            elif run.run_type == "resume":
                from langgraph.types import Command

                graph = await backend.get_graph(context=context)
                result = await graph.ainvoke(
                    Command(resume=run.input_payload["resume"]),
                    context=context,
                    config={"configurable": {"thread_id": context.thread_id, "uid": context.uid}, "recursion_limit": getattr(context, "max_execution_steps", 300)},
                )
            else:
                result = await backend.invoke_messages([HumanMessage(content=prompt)], context=context)
            return result

        from app.plugin.module_agents.conversation.streaming import cancel_when_requested

        result = await cancel_when_requested(execute(), run_id, async_db_session)
        async with async_db_session() as db:
            run = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if run.worker_id != worker_id or run.status not in {"running", "cancel_requested"}:
                return
            output_ids = []
            for message in result.get("messages", []):
                if getattr(message, "type", None) != "ai" or not message.content:
                    continue
                message_id = getattr(message, "id", None)
                if message_id and message_id in known_message_ids:
                    continue
                if message_id:
                    output_ids.append(message_id)
                content = message.content if isinstance(message.content, str) else str(message.content)
                db.add(Message(conversation_id=run.conversation_id, role="assistant", content=content, message_type="text", run_id=run.id, delivery_status="complete"))
            from fastapi.encoders import jsonable_encoder

            from app.plugin.module_agents.base import _json_safe

            state = {key: _json_safe(value) for key, value in result.items() if key in {"todos", "context_usage", "artifacts", "usage_metadata"}}
            run.input_payload = {**run.input_payload, "state": state, "trace": result.get("_chat_trace", []), "output_message_ids": output_ids, "interrupts": jsonable_encoder([getattr(item, "value", item) for item in result.get("__interrupt__", [])])}
            run.status = "cancelled" if run.status == "cancel_requested" else "interrupted" if result.get("__interrupt__") else "completed"
            run.finished_at = utc_now_naive()
            run.lease_expires_at = None
            await db.commit()
    except asyncio.CancelledError as exc:
        async with async_db_session() as db:
            item = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if item and item.worker_id == worker_id:
                for content in getattr(exc, "partial_messages", []):
                    if content:
                        db.add(Message(conversation_id=item.conversation_id, role="assistant", content=content, message_type="text", run_id=item.id, delivery_status="cancelled"))
                item.input_payload = {**item.input_payload, "trace": getattr(exc, "trace", []), "output_message_ids": getattr(exc, "partial_message_ids", [])}
                item.status = "cancelled"
                item.finished_at = utc_now_naive()
                item.lease_expires_at = None
                await db.commit()
        raise
    except Exception as exc:
        logger.exception("Scheduled AgentRun failed: {}", run_id)
        async with async_db_session() as db:
            run = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if run and run.worker_id == worker_id and run.status == "running":
                run.status = "failed"
                run.error_message = str(exc)
                run.finished_at = utc_now_naive()
                run.lease_expires_at = None
                await db.commit()
    finally:
        pulse.cancel()
        with suppress(asyncio.CancelledError):
            await pulse


async def reconcile_scheduled_runs():
    """Release crashed executions so future occurrences are not blocked forever."""
    async with async_db_session() as db:
        runs = await db.scalars(
            select(AgentRun)
            .where(AgentRun.source.in_(["scheduled_agent", "managed_agent"]), AgentRun.status.in_(["running", "cancel_requested"]), AgentRun.lease_expires_at < utc_now_naive())
            .with_for_update(skip_locked=True)
        )
        for run in runs:
            run.status = "failed"
            run.error_message = "Worker 执行租约已过期"
            run.finished_at = utc_now_naive()
        await db.commit()
    await publish_pending_runs()
