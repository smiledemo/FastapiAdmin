"""将现有 LangGraph 流转换为可重放的浏览器消息和工具事件。"""
from __future__ import annotations

import asyncio
from contextlib import aclosing, suppress

from app.ai_services.run_queue_service import append_run_stream_event, wait_for_cancel_signal
from app.plugin.module_agents.base import _json_safe


class InteractiveRunCancelled(asyncio.CancelledError):
    def __init__(self, messages, trace):
        super().__init__()
        self.partial_messages = list(messages.values())
        self.partial_message_ids = list(messages)
        self.trace = trace


async def interactive_result(backend, context, run, input_message):
    trace = []
    partials = {}

    async def collect():
        from langgraph.types import Command

        result = {}
        stream = backend.stream_resume_with_state(Command(resume=run.input_payload["resume"]), context=context) if run.run_type == "resume" else backend.stream_messages_with_state([input_message], context=context)
        async with aclosing(stream):
            async for kind, data in stream:
                if kind == "messages":
                    message, metadata = data
                    chunk = {
                        "message_id": getattr(message, "id", None),
                        "content": _json_safe(getattr(message, "content", "")),
                        "role": getattr(message, "type", "ai"),
                        "thread_id": metadata.get("thread_id", context.thread_id),
                        "tool_calls": _json_safe(getattr(message, "tool_call_chunks", [])),
                    }
                    if chunk["role"] == "ai" and chunk["thread_id"] == context.thread_id:
                        content = chunk["content"]
                        text = content if isinstance(content, str) else "".join(part.get("text", "") for part in content if isinstance(part, dict)) if isinstance(content, list) else ""
                        key = chunk["message_id"] or run.id
                        partials[key] = partials.get(key, "") + text
                    await append_run_stream_event(run.id, "token", chunk, thread_id=context.thread_id)
                elif kind == "stream_event":
                    chunk = _json_safe(data)
                    trace.append(chunk)
                    if len(trace) > 200:
                        trace.pop(0)
                    await append_run_stream_event(run.id, "activity", chunk, thread_id=context.thread_id)
                elif kind == "values":
                    result = data
                    state = {key: _json_safe(value) for key, value in data.items() if key in {"todos", "context_usage", "artifacts", "usage_metadata"}}
                    if state:
                        await append_run_stream_event(run.id, "state", state, thread_id=context.thread_id)
                elif kind == "checkpoint":
                    result = dict(data.values or {})
                    interrupts = getattr(data, "interrupts", ())
                    if interrupts:
                        result["__interrupt__"] = list(interrupts)
        result["_chat_trace"] = trace
        return result

    task = asyncio.create_task(collect())
    cancel = asyncio.create_task(wait_for_cancel_signal(run.id))
    try:
        done, _ = await asyncio.wait({task, cancel}, return_when=asyncio.FIRST_COMPLETED)
        if cancel in done:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            raise asyncio.CancelledError
        return await task
    except asyncio.CancelledError:
        raise InteractiveRunCancelled(partials, trace) from None
    finally:
        for pending in (task, cancel):
            if not pending.done():
                pending.cancel()
            with suppress(asyncio.CancelledError):
                await pending


async def cancel_when_requested(awaitable, run_id, session_factory):
    """所有运行（包括旧的非流式运行）都遵守持久化的取消状态。"""
    from sqlalchemy import select

    from app.plugin.module_agents.agent.model.agent_run_model import AgentRun

    async def read_status():
        async with session_factory() as db:
            return await db.scalar(select(AgentRun.status).where(AgentRun.id == run_id))

    async def monitor():
        while True:
            await asyncio.sleep(0.5)
            lookup = asyncio.create_task(read_status())
            try:
                status = await asyncio.shield(lookup)
            except asyncio.CancelledError:
                # 等待短事务完整关闭，再撤销 watcher，避免中断数据库驱动 I/O。
                await lookup
                raise
            if status in {"cancel_requested", "cancelled"}:
                return

    task = asyncio.create_task(awaitable)
    watcher = asyncio.create_task(monitor())
    try:
        done, _ = await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if watcher in done:
            # 监视器异常不能被当作正常的取消信号。
            await watcher
            task.cancel()
            try:
                await task
            except asyncio.CancelledError as exc:
                raise exc
            raise asyncio.CancelledError
        return await task
    finally:
        for pending in (task, watcher):
            if not pending.done():
                pending.cancel()
            with suppress(asyncio.CancelledError):
                await pending
