"""Agent Run 的持久化模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase
from app.utils.datetime_utils import utc_now_naive


class AgentRun(MappedBase):
    """Agent 执行及其当前 worker 租约。"""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    uid: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    runtime_scope_id: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    run_type: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="web")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    origin_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    runtime_cleanup_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_model_request_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)
