"""PostgreSQL 业务数据模型 - 用户、部门、对话等相关表"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, Mapped, mapped_column

from app.core.base_model import ModelMixin, TenantMixin, UserMixin
from app.utils.datetime_utils import format_utc_datetime, utc_now_naive


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")

MAX_LOGIN_FAILED_ATTEMPTS = 5
LOGIN_LOCK_DURATION_SECONDS = 300
AGENT_RUN_TERMINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted")


class TaskRecord(ModelMixin, UserMixin, TenantMixin):
    """
    tasks表
    """

    __tablename__: str = "tasks"
    __table_args__: dict[str, str] = {"comment": "tasks"}

    id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="任务唯一 ID")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="任务名称")
    type: Mapped[str] = mapped_column(String(64), nullable=False, index=True, comment="任务类型")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True, comment="任务状态")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, comment="任务进度")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="任务消息")
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="任务载荷")
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="任务结果")
    error: Mapped[str | None] = mapped_column(Text, nullable=True, comment="错误信息")
    cancel_requested: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="是否请求取消")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="开始时间")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="完成时间")
    handler_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, comment="任务处理器版本"
    )
    dedupe_key: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="任务去重键")
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, comment="任务执行尝试次数"
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="执行任务的工作节点 ID")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="最近心跳时间")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="任务租约过期时间")
    timeout_seconds: Mapped[float] = mapped_column(
        Float, nullable=False, default=21600.0, comment="任务超时时间（秒）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive, index=True, comment="任务创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now_naive,
        onupdate=utc_now_naive,
        comment="任务更新时间",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
            "started_at": format_utc_datetime(self.started_at),
            "completed_at": format_utc_datetime(self.completed_at),
            "payload": self.payload or {},
            "result": self.result,
            "error": self.error,
            "cancel_requested": bool(self.cancel_requested),
        }

    def to_summary_dict(self) -> dict[str, Any]:
        data = self.to_dict()
        data.pop("payload", None)
        data.pop("result", None)
        return data

class ConfigOption(ModelMixin, UserMixin, TenantMixin):
    """系统定义、管理员维护值的通用配置项。"""

    __tablename__ = "config_options"

    id = Column(Integer, primary_key=True, autoincrement=True)
    key = Column(String(100), nullable=False, unique=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=False, default="")
    params = Column(JSON, nullable=False, default=dict)
    value = Column(JSON, nullable=False, default=dict)
    created_by = Column(String(100), nullable=True)
    updated_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

