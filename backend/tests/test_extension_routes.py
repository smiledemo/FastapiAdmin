"""通过真实 HTTP 校验扩展路由协议与权限边界，服务使用隔离替身。"""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user
from app.core.exceptions import handle_exception
from app.plugin.module_agents.mcp import controller as mcp
from app.plugin.module_agents.skills import controller as skills
from app.plugin.module_agents.toolkits import controller as tools


class ExtensionRoutesTest(unittest.TestCase):
    """验证当前认证、响应协议和参考项目的业务限制。"""

    def setUp(self):
        self.user = SimpleNamespace(id=17, username="tester", is_superuser=True, dept_id=3, roles=[])
        app = FastAPI()
        handle_exception(app)
        for router in (mcp.mcp, tools.tools, skills.skills, skills.user_skills):
            app.include_router(router, prefix="/agents")
        app.dependency_overrides[get_current_user] = lambda: AuthSchema(user=self.user)
        self.client = TestClient(app)
        self.server = SimpleNamespace(
            slug="demo",
            name="Demo",
            transport="streamable_http",
            disabled_tools=[],
            enabled=True,
            description="demo",
            icon=None,
            tags=[],
            to_dict=lambda: {"slug": "demo", "name": "Demo", "transport": "streamable_http", "headers": {"Authorization": "secret"}},
        )

    def test_tools_protocol_and_category(self):
        with patch.object(tools, "get_tool_metadata", return_value=[{"slug": "search"}]) as service:
            response = self.client.get("/agents/system/tools?category=knowledge")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], 0)
        self.assertEqual(response.json()["data"], [{"slug": "search"}])
        service.assert_called_once_with("knowledge")

    def test_mcp_detail_and_menu_denial(self):
        with patch.object(mcp, "get_mcp_server", AsyncMock(return_value=self.server)):
            response = self.client.get("/agents/system/mcp-servers/demo")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["data"]["requires_migration"])
        self.user.is_superuser = False
        with patch.object(mcp, "get_all_mcp_servers", AsyncMock(return_value=[self.server])):
            response = self.client.get("/agents/system/mcp-servers")
        self.assertEqual(response.status_code, 403)

    def test_ordinary_user_cannot_manage_mcp_or_shared_install(self):
        self.user.is_superuser = False
        for method, path, data in [
            ("get", "/agents/system/mcp-servers/demo", None),
            ("post", "/agents/system/mcp-servers/demo/test", {}),
            ("post", "/agents/skills/install-drafts/draft/confirm", {"slugs": ["demo"]}),
            ("post", "/agents/system/skills/builtin/sync", {}),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method, path, json=data).status_code, 403)

    def test_stdio_rejected_without_connecting_or_creating(self):
        with patch.object(mcp, "create_mcp_server", AsyncMock()) as create:
            response = self.client.post("/agents/system/mcp-servers", json={"slug": "demo", "name": "Demo", "transport": "stdio"})
        self.assertEqual(response.status_code, 400)
        create.assert_not_awaited()
        self.server.transport = "stdio"
        with patch.object(mcp, "get_mcp_server", AsyncMock(return_value=self.server)), patch.object(mcp, "inspect_mcp_server_tools", AsyncMock()) as inspect:
            response = self.client.post("/agents/system/mcp-servers/demo/test")
        self.assertEqual(response.status_code, 400)
        inspect.assert_not_awaited()

    def test_personal_install_keeps_partial_results_and_current_user(self):
        self.user.is_superuser = False
        self.user.roles = [SimpleNamespace(code="USER", status=0, is_deleted=False, menus=[
            SimpleNamespace(id=1, status=0, permission="module_ai:skills:query"),
            SimpleNamespace(id=2, status=0, permission="module_ai:extensions:query"),
        ])]
        results = [{"slug": "demo", "success": True}, {"slug": "bad", "success": False, "error": "失败"}]
        with patch.object(skills, "confirm_personal_skill_install_draft", AsyncMock(return_value=results)) as install:
            response = self.client.post("/agents/skills/personal/install-drafts/draft/confirm", json={"slugs": ["demo", "bad"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["summary"], {"total": 2, "success": 1, "failed": 1})
        self.assertEqual(install.await_args.kwargs["operator"].uid, "17")

    def test_tool_toggle_keeps_top_level_enabled(self):
        with patch.object(mcp, "toggle_tool_enabled", AsyncMock(return_value=(False, self.server))):
            response = self.client.put("/agents/system/mcp-servers/demo/tools/search/toggle")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], 0)
        self.assertIs(response.json()["enabled"], False)


if __name__ == "__main__":
    unittest.main()
