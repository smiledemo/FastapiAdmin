"""Agent 线程请求队列记录。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase
from app.utils.datetime_utils import format_utc_datetime, utc_now_naive


class AgentRunRequest(MappedBase):
    __tablename__ = "agent_run_requests"
    __table_args__ = (
        Index(
            "ix_agent_run_requests_queue",
            "uid", "agent_slug", "conversation_thread_id", "status", "created_at", "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    uid: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="web")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    origin_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    queue_policy: Mapped[str] = mapped_column(String(16), nullable=False, default="enqueue")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    input_message_id: Mapped[int] = mapped_column(Integer, ForeignKey("messages.id"), nullable=False)
    dispatched_run_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("agent_runs.id"), nullable=True)
    input_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "uid": self.uid,
            "agent_slug": self.agent_slug,
            "thread_id": self.conversation_thread_id,
            "source": self.source,
            "channel": self.channel,
            "external_id": self.external_id,
            "origin_metadata": self.origin_metadata or {},
            "queue_policy": self.queue_policy,
            "status": self.status,
            "input_message_id": self.input_message_id,
            "dispatched_run_id": self.dispatched_run_id,
            "error_message": self.error_message,
            "created_at": format_utc_datetime(self.created_at),
            "dispatched_at": format_utc_datetime(self.dispatched_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }
