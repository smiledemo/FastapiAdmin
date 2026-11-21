"""Agent 用户边界与知识库运行时回归测试。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.plugin.module_agents.agent.user import AgentUser, get_agent_user
from app.plugin.module_knowledge.factory import KnowledgeBaseFactory
from app.plugin.module_knowledge.manager import KnowledgeBaseManager
from app.plugin.module_knowledge.runtime import knowledge_base


@pytest.mark.asyncio
async def test_agent_user_uses_system_id_and_roles():
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        scalar_one_or_none=lambda: SimpleNamespace(
            id=17, dept_id=3, is_superuser=False,
            roles=[SimpleNamespace(code="ADMIN", status=0, is_deleted=False)],
        ),
    )))
    assert await get_agent_user(db, "17") == AgentUser("17", "admin", 3)
    assert "sys_user.id" in str(db.execute.call_args.args[0])
    assert "sys_user.status" in str(db.execute.call_args.args[0])
    db.execute.reset_mock()
    assert await get_agent_user(db, "external-uuid") is None
    db.execute.assert_not_called()
    db.execute.return_value.scalar_one_or_none = lambda: None
    assert await get_agent_user(db, "17") is None


def test_factory_and_manager_share_milvus(tmp_path):
    manager = KnowledgeBaseManager(str(tmp_path))
    first = manager.get_instance()
    assert first is manager.get_instance("milvus")
    assert first.work_dir == str(tmp_path / "milvus_data")
    assert first._connection_initialized is False
    assert KnowledgeBaseFactory.get_available_types()["milvus"]["supports_documents"]
    with pytest.raises(ValueError, match="Unknown knowledge base type"):
        manager.get_instance("unknown")
    with pytest.raises(ValueError, match="inherit"):
        KnowledgeBaseFactory.register(object)


@pytest.mark.asyncio
async def test_runtime_preserves_permission_service(monkeypatch):
    from app.plugin.module_knowledge.knowledge_base.service import KnowledgeBasesService

    permitted = [SimpleNamespace(kb_id="allowed")]
    lookup = AsyncMock(return_value=permitted)
    monkeypatch.setattr(KnowledgeBasesService, "get_databases_by_uid", lookup)
    assert await knowledge_base.get_databases_by_user(AgentUser("17", "user", 3)) is permitted
    lookup.assert_awaited_once_with("17")


@pytest.mark.asyncio
async def test_retrieve_loads_current_config_and_formats_result(monkeypatch, tmp_path):
    manager = KnowledgeBaseManager(str(tmp_path))
    executor = manager.get_instance()
    config = SimpleNamespace(kb_type="milvus", query_params={"top_k": 2})
    monkeypatch.setattr(manager, "get_kb_config", AsyncMock(return_value=config))
    query = AsyncMock(return_value=[{
        "chunk_id": "chunk-1", "file_id": "file-1", "content": "answer",
        "metadata": {"path": "private", "chunk_index": 4}, "score": 0.9,
    }])
    monkeypatch.setattr(executor, "aquery", query)
    result = await manager.retrieve("kb_1", "question")
    query.assert_awaited_once_with("question", "kb_1", config=config, agent_call=True)
    assert result["results"][0]["file_id"] == "file-1"
    assert result["results"][0]["content"] == "answer"
    assert result["results"][0]["metadata"] == {"chunk_index": 4, "score": 0.9}


@pytest.mark.asyncio
async def test_document_cannot_read_file_from_other_kb(monkeypatch, tmp_path):
    from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper

    executor = KnowledgeBaseManager(str(tmp_path)).get_instance()
    monkeypatch.setattr(KnowledgeFilesMapper, "get_by_file_id", AsyncMock(
        return_value=SimpleNamespace(kb_id="other", file_id="file-1"),
    ))
    read = AsyncMock()
    monkeypatch.setattr(executor, "_read_markdown_from_minio", read)
    with pytest.raises(Exception, match="文件不存在"):
        await executor.open_file_content("allowed", "file-1")
    read.assert_not_awaited()
    with pytest.raises(ValueError, match="not found"):
        await executor.get_file_download("allowed", "file-1")


def test_document_windows(tmp_path):
    executor = KnowledgeBaseManager(str(tmp_path)).get_instance()
    content = "first\nNeedle\nlast"
    opened = executor._build_open_file_window(content, offset=1, limit=1)
    assert opened["start_line"] == 2
    assert opened["next_offset"] == 2
    assert "Needle" in opened["content"]
    found = executor._build_find_file_windows(content, patterns=["needle"])
    assert found["total_matches"] == 1
    assert found["windows"][0]["matched_lines"] == [2]


@pytest.mark.asyncio
async def test_checkpoint_rejects_non_postgres(monkeypatch):
    from app.plugin.module_agents import checkpoint

    monkeypatch.setattr(checkpoint.settings, "DATABASE_TYPE", "sqlite")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        await checkpoint.get_checkpointer()


@pytest.mark.asyncio
async def test_file_search_filters_kb_deleted_and_literal_query(monkeypatch):
    from datetime import datetime

    from sqlalchemy import insert
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.plugin.module_knowledge.knowledge_file import crud
    from app.plugin.module_knowledge.knowledge_file.model import KnowledgeFilesModel

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    table = KnowledgeFilesModel.__table__
    async with engine.begin() as connection:
        await connection.run_sync(table.create)
        for index, kb_id, filename, deleted in [
            (1, "allowed", "100% match", False),
            (2, "other", "100% match", False),
            (3, "allowed", "100% deleted", True),
            (4, "allowed", "100X match", False),
        ]:
            await connection.execute(insert(table).values(
                id=index, file_id=f"f{index}", kb_id=kb_id, filename=filename,
                is_deleted=deleted, is_folder=False, updated_at=datetime(2026, 1, 1),
            ))
    monkeypatch.setattr(crud, "async_db_session", async_sessionmaker(engine))
    try:
        result = await crud.KnowledgeFilesMapper().search_document_files(
            [{"kb_id": "allowed", "name": "Allowed"}], query="100%", limit=1,
        )
        assert result["total"] == 1
        assert [item["file_id"] for item in result["files"]] == ["f1"]
        assert result["has_more"] is False
        empty = await crud.KnowledgeFilesMapper().search_document_files([])
        assert empty["total"] == 0
        assert empty["files"] == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_skill_projection_uses_agent_user_on_sqlite(monkeypatch, tmp_path):
    from app.plugin.module_agents.agent import user as user_module
    from app.plugin.module_agents.skills import service

    operator = AgentUser("17", "user", 3)
    db = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))

    class Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *_):
            pass

    monkeypatch.setattr(service, "get_skills_root_dir", lambda: tmp_path)
    monkeypatch.setattr("app.core.database.async_db_session", Session)
    monkeypatch.setattr(user_module, "get_agent_user", AsyncMock(return_value=operator))
    accessible = AsyncMock(return_value=[])
    monkeypatch.setattr(service, "_list_accessible_shared_skills", accessible)
    sync = AsyncMock()
    monkeypatch.setattr(service, "sync_user_accessible_skills_async", sync)
    assert await service.refresh_user_skill_projection_async("17") == {}
    accessible.assert_awaited_once_with(db, operator)
    sync.assert_awaited_once_with("17", {})


@pytest.mark.asyncio
async def test_context_knowledge_options_use_local_runtime(monkeypatch):
    from app.plugin.module_agents.context import resolve_agent_resource_options

    monkeypatch.setattr(knowledge_base, "get_databases_by_user", AsyncMock(return_value=[
        SimpleNamespace(kb_id="kb_1", name="Knowledge", description="Desc"),
    ]))
    result = await resolve_agent_resource_options(
        {"knowledges"}, db=None, user=AgentUser("17", "user", 3),
    )
    assert result["knowledges"][0]["key"] == "kb_1"


def test_target_agent_modules_import_without_yuxi():
    from importlib import import_module

    for name in (
        "app.plugin.module_agents.base",
        "app.plugin.module_agents.context",
        "app.plugin.module_agents.skills.service",
        "app.plugin.module_agents.toolkits.buildin.install_skill",
        "app.plugin.module_agents.toolkits.kbs.tools",
        "app.plugin.module_agents.middlewares.subagent_task",
    ):
        assert import_module(name) is not None
