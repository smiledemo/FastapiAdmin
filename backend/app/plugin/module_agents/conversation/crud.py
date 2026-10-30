"""Memory 可见的主 Agent 历史查询。"""

from __future__ import annotations

import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.plugin.module_agents.conversation.model import AUDIT_MESSAGE_TYPES, Conversation, Message, SubagentThread, ToolCall
from app.utils.string_util import truncate_utf8

MAX_CONVERSATION_TITLE_LENGTH = 255  # Conversation 标题允许的最大字符数。
MESSAGE_SEARCH_SNIPPET_RADIUS = 72  # 搜索命中词前后各保留的字符数。
MESSAGE_SEARCH_SNIPPET_MAX_LENGTH = 180  # 搜索摘要最终允许的最大字符数。
MESSAGE_SEARCH_SNIPPETS_PER_THREAD = 2  # 普通会话搜索中每个线程最多展示的摘要数。
MESSAGE_SEARCH_ROLES = ("user", "assistant")  # 历史检索只展示用户和助手消息。
MESSAGE_SEARCH_EXCLUDED_TYPES = ("tool_call", "tool_result", *AUDIT_MESSAGE_TYPES)  # 排除工具和模型审计消息。
INVOCATION_CONVERSATION_SOURCES = ("agent_call", "agent_evaluation")  # 排除内部调用和评测产生的会话。

# ==== 历史对话检索参数 ====
MEMORY_HISTORY_SEARCH_MAX_LIMIT = 10  # 单次历史搜索最多返回的消息条数。
MEMORY_HISTORY_SEARCH_QUERY_MAX_CHARS = 256  # 历史搜索关键词允许的最大字符数。
MEMORY_HISTORY_SEARCH_SNIPPET_MAX_BYTES = 512  # 单条搜索结果摘要的最大 UTF-8 字节数。
MEMORY_HISTORY_SEARCH_RESPONSE_MAX_BYTES = 16 * 1024  # 历史搜索完整 JSON 响应的最大字节数。
MEMORY_HISTORY_READ_MAX_LIMIT = 20  # 单次历史读取最多返回的消息条数。
MEMORY_HISTORY_MESSAGE_MAX_BYTES = 8 * 1024  # 单条历史消息正文的最大 UTF-8 字节数。
MEMORY_HISTORY_MESSAGES_MAX_BYTES = 32 * 1024  # 一次历史读取中全部消息正文的合计字节上限。
MEMORY_HISTORY_TOOL_CALL_MAX_COUNT = 10  # 显式读取工具调用时最多返回的记录数。
MEMORY_HISTORY_TOOL_CALL_MAX_BYTES = 4 * 1024  # 单条工具调用序列化后的最大字节数。
MEMORY_HISTORY_TOOL_CALLS_MAX_BYTES = 16 * 1024  # 一次历史读取中全部工具调用的合计字节上限。
MEMORY_HISTORY_READ_RESPONSE_MAX_BYTES = 64 * 1024  # 历史读取完整 JSON 响应的最大字节数。

def _json_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))


class ConversationCRUD:
    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def get_conversation_by_thread_id(self, thread_id: str) -> Conversation | None:
        return await self.db.scalar(select(Conversation).where(Conversation.thread_id == thread_id))

    async def lock_conversation_by_thread_id(self, thread_id: str) -> Conversation | None:
        return await self.db.scalar(select(Conversation).where(Conversation.thread_id == thread_id).with_for_update())

    @staticmethod
    def _visible_conditions(uid: str) -> tuple:
        source = Conversation.extra_metadata["source"].as_string()
        child_exists = select(SubagentThread.id).where(SubagentThread.child_conversation_id == Conversation.id)
        return (
            Conversation.uid == uid,
            Conversation.status == "active",
            or_(Conversation.extra_metadata.is_(None), source.is_(None), source.notin_(INVOCATION_CONVERSATION_SOURCES)),
            ~child_exists.exists(),
        )

    async def search_memory_messages(self, *, uid: str, query: str, limit: int = 5) -> dict:
        normalized = str(query or "").strip()
        if not normalized:
            raise ValueError("query 不能为空")
        if len(normalized) > MEMORY_HISTORY_SEARCH_QUERY_MAX_CHARS:
            raise ValueError(f"query 最多 {MEMORY_HISTORY_SEARCH_QUERY_MAX_CHARS} 个字符")
        bounded_limit = max(1, min(int(limit), MEMORY_HISTORY_SEARCH_MAX_LIMIT))
        escaped = normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        result = await self.db.execute(
            select(Conversation.thread_id, Conversation.title, Message.id, Message.role, Message.content)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                *self._visible_conditions(str(uid)),
                Message.role.in_(MESSAGE_SEARCH_ROLES),
                or_(Message.message_type.is_(None), Message.message_type.notin_(MESSAGE_SEARCH_EXCLUDED_TYPES)),
                Message.content.ilike(f"%{escaped}%", escape="\\"),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(bounded_limit)
        )
        items: list[dict] = []
        response: dict = {"items": items}
        for row in result.all():
            plain = " ".join(row.content.split())
            index = plain.lower().find(normalized.lower())
            start = max(0, index - MESSAGE_SEARCH_SNIPPET_RADIUS) if index >= 0 else 0
            end = min(len(plain), index + len(normalized) + MESSAGE_SEARCH_SNIPPET_RADIUS) if index >= 0 else MESSAGE_SEARCH_SNIPPET_MAX_LENGTH
            snippet = ("..." if start else "") + plain[start:end].strip() + ("..." if end < len(plain) else "")
            snippet, truncated = truncate_utf8(
                snippet[:MESSAGE_SEARCH_SNIPPET_MAX_LENGTH], MEMORY_HISTORY_SEARCH_SNIPPET_MAX_BYTES
            )
            item = {"thread_id": row.thread_id, "title": row.title, "message_id": row.id, "role": row.role, "content": snippet}
            if truncated:
                item["truncated"] = True
            items.append(item)
            if _json_size(response) > MEMORY_HISTORY_SEARCH_RESPONSE_MAX_BYTES:
                items.pop()
                response["truncated"] = True
                break
        return response

    async def read_memory_messages(
        self,
        *,
        uid: str,
        thread_id: str,
        message_id: int | None = None,
        limit: int = MEMORY_HISTORY_READ_MAX_LIMIT,
        include_tools: bool = False,
    ) -> dict:
        conversation = await self.db.execute(
            select(Conversation.id, Conversation.thread_id, Conversation.title).where(
                Conversation.thread_id == str(thread_id), *self._visible_conditions(str(uid))
            )
        )
        owner = conversation.one_or_none()
        if owner is None:
            raise ValueError("历史线程不存在或不可见")
        conditions = (
            Message.conversation_id == owner.id,
            Message.role.in_(MESSAGE_SEARCH_ROLES),
            or_(Message.message_type.is_(None), Message.message_type.notin_(MESSAGE_SEARCH_EXCLUDED_TYPES)),
        )
        bounded_limit = max(1, min(int(limit), MEMORY_HISTORY_READ_MAX_LIMIT))
        columns = (Message.id, Message.role, Message.content)
        if message_id is None:
            result = await self.db.execute(
                select(*columns).where(*conditions).order_by(Message.created_at.desc(), Message.id.desc()).limit(bounded_limit)
            )
            rows = list(reversed(result.all()))
        else:
            anchor_id = int(message_id)
            exists = await self.db.scalar(select(Message.id).where(Message.id == anchor_id, *conditions))
            if exists is None:
                raise ValueError("历史消息不存在或不属于该线程")
            before_result = await self.db.execute(
                select(*columns).where(*conditions, Message.id <= anchor_id).order_by(Message.id.desc()).limit((bounded_limit + 1) // 2)
            )
            before = list(reversed(before_result.all()))
            after_result = await self.db.execute(
                select(*columns).where(*conditions, Message.id > anchor_id).order_by(Message.id.asc()).limit(bounded_limit - len(before))
            )
            rows = before + list(after_result.all())

        messages: list[dict] = []
        remaining = MEMORY_HISTORY_MESSAGES_MAX_BYTES
        truncated = False
        for row in rows:
            content, item_truncated = truncate_utf8(row.content, min(MEMORY_HISTORY_MESSAGE_MAX_BYTES, remaining))
            remaining -= len(content.encode("utf-8"))
            item = {"message_id": row.id, "role": row.role, "content": content}
            if item_truncated:
                item["truncated"] = True
                truncated = True
            messages.append(item)

        tool_calls: list[dict] = []
        if include_tools and messages:
            result = await self.db.execute(
                select(ToolCall)
                .where(ToolCall.message_id.in_([item["message_id"] for item in messages]))
                .order_by(ToolCall.created_at.asc(), ToolCall.id.asc())
                .limit(MEMORY_HISTORY_TOOL_CALL_MAX_COUNT + 1)
            )
            tools = result.scalars().all()
            truncated |= len(tools) > MEMORY_HISTORY_TOOL_CALL_MAX_COUNT
            used = 0
            for tool in tools[:MEMORY_HISTORY_TOOL_CALL_MAX_COUNT]:
                tool_input, input_truncated = truncate_utf8(json.dumps(tool.tool_input or {}, ensure_ascii=False), 1024)
                output, output_truncated = truncate_utf8(tool.tool_output, 2048)
                error, error_truncated = truncate_utf8(tool.error_message, MEMORY_HISTORY_SEARCH_SNIPPET_MAX_BYTES)
                item = {"tool_call_id": tool.langgraph_tool_call_id, "name": tool.tool_name, "input": tool_input, "output": output, "status": tool.status, "error": error}
                if input_truncated or output_truncated or error_truncated:
                    item["truncated"] = True
                size = _json_size(item)
                if size > MEMORY_HISTORY_TOOL_CALL_MAX_BYTES or used + size > MEMORY_HISTORY_TOOL_CALLS_MAX_BYTES:
                    truncated = True
                    break
                used += size
                tool_calls.append(item)

        payload: dict = {"thread_id": owner.thread_id, "title": owner.title, "messages": messages, "tool_calls": tool_calls}
        if truncated:
            payload["truncated"] = True
        while _json_size(payload) > MEMORY_HISTORY_READ_RESPONSE_MAX_BYTES and (tool_calls or messages):
            if tool_calls:
                tool_calls.pop()
            else:
                messages.pop(0)
            payload["truncated"] = True
        return payload
