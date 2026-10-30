"""按 UID 列举知识库时的权限与摘要回归测试。"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.plugin.module_knowledge.knowledge_base import service
from app.plugin.module_knowledge.permissions.resource_permission import ResourcePermission


class QueryResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value


class FakeSession:
    def __init__(self, user, databases, shares):
        self.results = iter((user, databases, shares))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def execute(self, _statement):
        return QueryResult(next(self.results))


def database(id, *, owner_id=99):
    return SimpleNamespace(
        id=id,
        kb_id=f"kb_{id}",
        name=f"Knowledge {id}",
        description="Sample",
        kb_type="milvus",
        embedding_model_spec="example:embed",
        llm_model_spec=None,
        query_params={},
        additional_params={"api_key": "secret", "stats": {"file_count": 2}},
        created_by=None,
        created_id=owner_id,
        created_time=datetime(2026, 1, 1),
        tenant_id=7,
    )


@pytest.mark.asyncio
async def test_get_databases_by_uid_filters_and_redacts(monkeypatch):
    user = SimpleNamespace(id=12, uuid="user-12", tenant_id=7, dept_id=3, is_superuser=False, roles=[])
    rows = [database(1, owner_id=12), database(2), database(3), database(4)]
    shares = [
        SimpleNamespace(kb_id=2, tenant_id=7, scope="read", access_level="department", dept_id=3, user_uid=None),
        SimpleNamespace(kb_id=3, tenant_id=7, scope="read", access_level="user", dept_id=None, user_uid="other"),
        SimpleNamespace(kb_id=4, tenant_id=8, scope="read", access_level="global", dept_id=None, user_uid=None),
    ]
    monkeypatch.setattr(service, "async_db_session", lambda: FakeSession(user, rows, shares))

    visible = await service.KnowledgeBasesService.get_databases_by_uid("user-12")

    assert [item.kb_id for item in visible] == ["kb_1", "kb_2"]
    assert [item.effective_permission for item in visible] == [ResourcePermission.MANAGE, ResourcePermission.READ]
    assert "api_key" in visible[0].additional_params
    assert "api_key" not in visible[1].additional_params
    assert visible[1].file_count == 2

    accessible = await service.KnowledgeBasesService.get_accessible_database_info_by_uid("user-12", " kb_2 ")
    assert accessible is not None
    assert accessible.kb_id == "kb_2"
    assert accessible.effective_permission == ResourcePermission.READ
    assert await service.KnowledgeBasesService.get_accessible_database_info_by_uid("user-12", "kb_3") is None
    assert await service.KnowledgeBasesService.get_accessible_database_info_by_uid("user-12", " ") is None


@pytest.mark.asyncio
async def test_get_databases_by_uid_missing_user(monkeypatch):
    monkeypatch.setattr(service, "async_db_session", lambda: FakeSession(None, [], []))
    assert await service.KnowledgeBasesService.get_databases_by_uid("missing") == []


@pytest.mark.asyncio
async def test_get_databases_by_uid_manage_share_for_admin(monkeypatch):
    user = SimpleNamespace(
        id=12,
        uuid="user-12",
        tenant_id=7,
        dept_id=None,
        is_superuser=False,
        roles=[SimpleNamespace(code="admin")],
    )
    share = SimpleNamespace(
        kb_id=5,
        tenant_id=7,
        scope="manage",
        access_level="user",
        dept_id=None,
        user_uid="12",
    )
    monkeypatch.setattr(service, "async_db_session", lambda: FakeSession(user, [database(5)], [share]))

    visible = await service.KnowledgeBasesService.get_databases_by_uid("user-12")

    assert len(visible) == 1
    assert visible[0].effective_permission == ResourcePermission.MANAGE
