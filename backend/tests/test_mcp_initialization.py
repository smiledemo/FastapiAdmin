"""MCP 初始化与当前 ORM 审计字段的兼容性回归。"""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects.postgresql.asyncpg import dialect

from app.plugin.module_agents.mcp import service
from app.plugin.module_agents.mcp.model import MCPServer


@pytest.mark.asyncio
async def test_initialize_real_orm_servers(monkeypatch):
    legacy = MCPServer(slug="legacy", name="Legacy", transport="stdio", enabled=True)
    existing = MCPServer(slug="existing", name="Existing", transport="sse", created_id=17)
    retired = MCPServer(slug="retired", name="Retired", transport="sse")
    session = MagicMock()
    results = []
    first = MagicMock()
    first.scalars.return_value.all.return_value = [legacy]
    results.append(first)
    for value in (retired, existing, None):
        result = MagicMock()
        result.scalar_one_or_none.return_value = value
        results.append(result)
    statements = []

    async def execute(statement):
        statements.append(str(statement.compile(dialect=dialect())))
        return results.pop(0)

    session.execute = AsyncMock(side_effect=execute)
    session.commit = AsyncMock()
    session.delete = AsyncMock()

    @asynccontextmanager
    async def session_scope():
        yield session

    monkeypatch.setattr(service, "async_db_session", session_scope)
    monkeypatch.setattr(service, "_RETIRED_BUILTIN_MCP_SERVER_SLUGS", ("retired",))
    monkeypatch.setattr(service, "BUILTIN_MCP_SERVERS", {
        "existing": {"transport": "streamable_http", "url": "https://example.test/mcp"},
        "new": {"transport": "sse", "url": "https://example.test/sse"},
    })
    await service.ensure_builtin_mcp_servers_in_db()

    assert legacy.enabled is False
    assert legacy.updated_id is None
    assert existing.transport == "streamable_http"
    assert existing.created_id == 17
    new = session.add.call_args.args[0]
    assert isinstance(new, MCPServer)
    assert new.created_id is None
    assert new.enabled is False
    assert "enabled IS true" in statements[0]
    assert "created_id IS NULL" in statements[1]
    session.delete.assert_awaited_once_with(retired)
    session.commit.assert_awaited_once()
    # API 仍保留原来的字段名，但使用当前模型的时间字段。
    data = new.to_dict()
    assert data["created_by"] == "system"
    assert data["created_at"] == new.created_time


@pytest.mark.asyncio
async def test_crud_uses_user_ids(monkeypatch):
    db = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "get_mcp_server", lookup)
    server = await service.create_mcp_server(
        db, "custom", "Custom", "sse", url="https://example.test/sse", created_id=17,
    )
    assert server.created_id == server.updated_id == 17
    lookup.return_value = server
    await service.update_mcp_server(db, "custom", name="Changed", updated_id=18)
    assert server.updated_id == 18
    await service.set_server_enabled(db, "custom", False, updated_id=19)
    assert server.enabled is False
    assert server.updated_id == 19
    await service.toggle_tool_enabled(db, "custom", "search", updated_id=20)
    assert server.disabled_tools == ["search"]
    assert server.updated_id == 20
