from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import ModelMixin, TenantMixin, UserMixin


class MCPServer(ModelMixin, TenantMixin, UserMixin):
    """
    MCP 服务器配置实体类
    """

    __tablename__: str = "mcp_servers"
    __table_args__: dict[str, str] = {"comment": "MCP 服务器配置表"}

    slug: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, index=True, comment="稳定标识"
    )
    name: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="展示名称"
    )
    description: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="描述"
    )

    # 连接配置
    transport: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="传输类型：sse/streamable_http"
    )
    url: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="服务器 URL（sse/streamable_http）"
    )
    # 历史 stdio 字段仅供管理员迁移旧配置，不参与运行时连接。
    command: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="历史 stdio 命令"
    )
    args: Mapped[list | None] = mapped_column(
        JSON, nullable=True, comment="命令参数数组（stdio）"
    )
    env: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, comment="环境变量（stdio）"
    )
    headers: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, comment="HTTP 请求头"
    )
    timeout: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="HTTP 超时时间（秒）"
    )
    sse_read_timeout: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="SSE 读取超时（秒）"
    )

    # UI 增强字段
    tags: Mapped[list | None] = mapped_column(
        JSON, nullable=True, comment="标签数组"
    )
    icon: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="图标（emoji）"
    )

    # 状态字段
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True, comment="是否启用"
    )
    disabled_tools: Mapped[list | None] = mapped_column(
        JSON, nullable=True, comment="禁用的工具名称列表"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "transport": self.transport,
            "url": self.url,
            "command": self.command,
            "args": self.args or [],
            "env": self.env or {},
            "headers": self.headers or {},
            "timeout": self.timeout,
            "sse_read_timeout": self.sse_read_timeout,
            "tags": self.tags or [],
            "icon": self.icon,
            "enabled": bool(self.enabled),
            "disabled_tools": self.disabled_tools or [],
            "created_by": self.created_by.username if self.created_by else "system",
            "updated_by": self.updated_by.username if self.updated_by else "system",
            "created_at": self.created_time,
            "updated_at": self.updated_time,
        }

    def to_mcp_config(self) -> dict[str, Any]:
        """生成远程 MCP 连接配置。"""
        import json

        if self.transport not in ("sse", "streamable_http"):
            raise ValueError(
                "MCP 仅支持 sse 或 streamable_http，不支持 stdio 等其他 transport"
            )

        config: dict[str, Any] = {"transport": self.transport}
        if self.url:
            config["url"] = self.url

        # headers 只用于 sse/streamable_http 传输类型
        if self.headers:
            if isinstance(self.headers, dict):
                config["headers"] = self.headers
            elif isinstance(self.headers, str):
                try:
                    config["headers"] = json.loads(self.headers)
                except json.JSONDecodeError:
                    pass

        if self.timeout is not None:
            config["timeout"] = self.timeout
        if self.sse_read_timeout is not None:
            config["sse_read_timeout"] = self.sse_read_timeout
        if self.disabled_tools:
            config["disabled_tools"] = self.disabled_tools

        return config