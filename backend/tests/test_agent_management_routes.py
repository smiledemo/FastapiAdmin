"""HTTP contract and authorization tests for the migrated management panels."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user
from app.plugin.module_agents.agent import controller as agents
from app.plugin.module_agents.agent.user import AgentUser
from app.plugin.module_agents.scheduled import controller as schedules


@pytest.fixture
def client():
    app = FastAPI()
    app.dependency_overrides[get_current_user] = lambda: AuthSchema(user=SimpleNamespace(is_superuser=True))
    app.include_router(agents.agent_router, prefix="/agents")
    app.include_router(schedules.scheduled_agents, prefix="/agents")
    app.dependency_overrides[schedules.get_required_user] = lambda: AgentUser("17", "user", 3)
    app.dependency_overrides[schedules.get_db] = lambda: object()
    return TestClient(app)


def test_schedule_list_uses_authenticated_owner_and_response_envelope(client):
    with patch.object(schedules, "list_scheduled_jobs", AsyncMock(return_value={"jobs": []})) as service:
        response = client.get("/agents/scheduled-tasks")
    assert response.json() == {"code": 0, "msg": "操作成功", "data": {"jobs": []}}
    assert service.call_args.kwargs["user"].uid == "17"


@pytest.mark.parametrize("payload", [{"enabled": None}, {"uid": "another-user"}, {"agent_slug": "x", "unexpected": True}])
def test_schedule_updates_reject_null_enabled_or_unknown_fields(client, payload):
    with patch.object(schedules, "update_scheduled_job", AsyncMock()) as service:
        assert client.patch("/agents/scheduled-tasks/job-1", json=payload).status_code == 422
    service.assert_not_called()


def test_run_now_retains_stable_request_id_and_user_scope(client):
    with patch.object(schedules, "run_scheduled_job_now", AsyncMock(return_value={"status": "skipped"})) as service:
        response = client.post("/agents/scheduled-tasks/job-1/run-now", json={"request_id": "stable-request-123"})
    assert response.json()["data"]["status"] == "skipped"
    assert service.call_args.kwargs["request_id"] == "stable-request-123"
    assert service.call_args.kwargs["user"].uid == "17"


def test_schedule_removal_missing_or_other_owner_returns_404(client):
    with patch.object(schedules, "delete_scheduled_job", AsyncMock(return_value=False)):
        assert client.delete("/agents/scheduled-tasks/other-job").status_code == 404


def test_builtin_agent_delete_still_forbidden_even_for_manager(client):
    item = SimpleNamespace(slug="default-chatbot")
    repo = SimpleNamespace(get_visible_by_slug=AsyncMock(return_value=item), delete=AsyncMock())
    with patch.object(agents, "AgentRepository", return_value=repo), patch.object(agents, "user_can_manage_agent", return_value=True):
        response = client.delete("/agents/agent/default-chatbot")
    assert response.status_code == 409
    repo.delete.assert_not_called()


def test_readonly_agent_cannot_be_updated_or_deleted(client):
    item = SimpleNamespace(slug="shared")
    repo = SimpleNamespace(get_visible_by_slug=AsyncMock(return_value=item), delete=AsyncMock(), update=AsyncMock())
    with patch.object(agents, "AgentRepository", return_value=repo), patch.object(agents, "user_can_manage_agent", return_value=False):
        assert client.put("/agents/agent/shared", json={"name": "changed"}).status_code == 403
        assert client.delete("/agents/agent/shared").status_code == 403
    repo.update.assert_not_called()
    repo.delete.assert_not_called()


def test_agent_listing_includes_subagents_only_on_request(client):
    repo = SimpleNamespace(ensure_default_agent=AsyncMock(), list_visible=AsyncMock(return_value=[]))
    with patch.object(agents, "AgentRepository", return_value=repo):
        response = client.get("/agents/agent?include_subagents=true")
    assert response.json()["data"]["agents"] == []
    assert repo.list_visible.call_args.kwargs["include_subagent_definitions"] is True
