"""菜单授权控制管理接口，技能查看也需要菜单授权。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user
from app.core.exceptions import handle_exception
from app.plugin.module_agents.agent import controller as agents
from app.plugin.module_agents.mcp import controller as mcp
from app.plugin.module_agents.scheduled import controller as schedules
from app.plugin.module_agents.skills import controller as skills
from app.plugin.module_agents.toolkits import controller as tools


@pytest.fixture
def permission_client():
    user = SimpleNamespace(id=17, username="tester", is_superuser=False, dept_id=3, roles=[])
    app = FastAPI()
    handle_exception(app)
    for router in (agents.agent_router, schedules.scheduled_agents, mcp.mcp, tools.tools, skills.user_skills):
        app.include_router(router, prefix="/agents")
    app.dependency_overrides[get_current_user] = lambda: AuthSchema(user=user)
    return TestClient(app), user


def grant(user, *permissions):
    if any(p in {"module_ai:skills:query", "module_ai:tools:query", "module_ai:mcp:query"} for p in permissions):
        permissions = (*permissions, "module_ai:extensions:query")
    user.roles = [SimpleNamespace(code="USER", status=0, is_deleted=False, menus=[
        SimpleNamespace(id=i + 1, status=0, permission=p) for i, p in enumerate(permissions)
    ])]


@pytest.mark.parametrize("path", ["/agent", "/scheduled-tasks", "/system/tools", "/system/mcp-servers", "/skills"])
def test_missing_menu_denies_management(permission_client, path):
    client, _ = permission_client
    assert client.get("/agents" + path).status_code == 403


def test_granted_user_can_list_skills(permission_client):
    client, user = permission_client
    grant(user, "module_ai:skills:query")
    with patch.object(skills, "list_skill_cards_for_user", AsyncMock(return_value=[])):
        response = client.get("/agents/skills")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_tools_and_mcp_use_granted_menu_instead_of_role_code(permission_client):
    client, user = permission_client
    grant(user, "module_ai:tools:query", "module_ai:mcp:query")
    with patch.object(tools, "get_tool_metadata", return_value=[]):
        assert client.get("/agents/system/tools").status_code == 200
    with patch.object(mcp, "get_all_mcp_servers", AsyncMock(return_value=[])):
        assert client.get("/agents/system/mcp-servers").status_code == 200


def test_schedule_grant_does_not_grant_agent_writes(permission_client):
    client, user = permission_client
    grant(user, "module_ai:scheduled_agents:query")
    with patch.object(schedules, "list_scheduled_jobs", AsyncMock(return_value={"jobs": []})):
        assert client.get("/agents/scheduled-tasks").status_code == 200
    assert client.delete("/agents/agent/demo").status_code == 403
    assert client.get("/agents/system/tools").status_code == 403


def test_admin_role_without_menu_does_not_bypass_permission(permission_client):
    client, user = permission_client
    grant(user)
    user.roles[0].code = "ADMIN"
    assert client.get("/agents/system/mcp-servers").status_code == 403


def test_agent_grant_allows_shared_chat_but_not_schedules(permission_client):
    client, user = permission_client
    grant(user, "module_ai:agents:query")
    # 参数校验表明共用会话接口已通过菜单授权，不会被任务菜单拦截。
    assert client.post("/agents/scheduled-tasks/chat", json={}).status_code == 422
    assert client.get("/agents/scheduled-tasks").status_code == 403


def test_child_permission_requires_extensions_menu(permission_client):
    client, user = permission_client
    grant(user, "module_ai:skills:query")
    user.roles[0].menus = [m for m in user.roles[0].menus if m.permission != "module_ai:extensions:query"]
    assert client.get("/agents/skills").status_code == 403
