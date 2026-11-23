"""迁移的对话导航、私有文件和请求流的集成回归。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user
from app.core.exceptions import handle_exception
from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.conversation import service
from app.plugin.module_agents.conversation.controller import workspace_chat
from app.plugin.module_agents.conversation.model import Conversation, Message, SubagentThread, ToolCall
from app.plugin.module_agents.conversation.project import Project, ProjectDetails
from app.plugin.module_agents.request import AgentRunRequest


@pytest.fixture
async def workspace_db(monkeypatch, tmp_path):
    from app.workspace import filesystem, paths

    def root(uid):
        result = tmp_path / uid
        result.mkdir(exist_ok=True)
        return result

    def ensure(uid, path):
        (root(uid) / path).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(service, "user_workspace_dir", root)
    monkeypatch.setattr(filesystem, "user_workspace_dir", root)
    monkeypatch.setattr(paths, "user_workspace_dir", root)
    monkeypatch.setattr(service, "ensure_bound_user_workdir", ensure)
    monkeypatch.setattr(service, "allocate_default_user_workdir_path", lambda uid, project_id: f"projects/{project_id}")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for model in (Project, ProjectDetails, Conversation, Message, SubagentThread, ToolCall, AgentRun, AgentRunRequest):
            await conn.run_sync(model.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db, factory, root
    await engine.dispose()


@pytest.mark.asyncio
async def test_projects_names_replay_ownership_and_soft_delete(workspace_db):
    db, _, root = workspace_db
    project = await service.create_project(db, "17", "研究项目", "create-project-1")
    assert (await service.list_projects(db, "17"))["projects"][0]["name"] == "研究项目"
    assert (await service.create_project(db, "17", "研究项目", "create-project-1"))["id"] == project["id"]
    with pytest.raises(HTTPException) as conflict:
        await service.create_project(db, "17", "不同意图", "create-project-1")
    assert conflict.value.status_code == 409
    assert (await service.list_projects(db, "99"))["projects"] == []
    with pytest.raises(HTTPException) as denied:
        await service.rename_project(db, "99", project["id"], "wrong")
    assert denied.value.status_code == 404
    await service.rename_project(db, "17", project["id"], "改名")
    assert (await service.list_projects(db, "17"))["projects"][0]["name"] == "改名"
    db.add(Conversation(thread_id="thread-1", uid="17", agent_id="agent", project_id=project["id"]))
    await db.commit()
    await service.delete_project(db, "17", project["id"])
    assert (await service.list_threads(db, "17"))["total"] == 0
    assert (root("17") / project["workdir_path"]).exists()


@pytest.mark.asyncio
async def test_navigation_pinning_audit_filter_and_private_files(workspace_db):
    db, _, root = workspace_db
    p = await service.create_project(db, "17", "项目", "project-nav-1")
    for i in range(3):
        db.add(Conversation(thread_id=f"thread-{i}", uid="17", agent_id="agent", project_id=p["id"], title=f"标题{i}", extra_metadata={}))
    db.add(Conversation(thread_id="other", uid="99", agent_id="agent", project_id="other-project"))
    await db.commit()
    await service.update_thread(db, "17", "thread-0", {"is_pinned": True, "title": "置顶标题"})
    page = await service.list_threads(db, "17", limit=2)
    assert page["threads"][0]["id"] == "thread-0"
    assert page["total"] == 3 and page["has_more"]
    assert (await service.list_threads(db, "17", query="置顶"))["total"] == 1
    thread = await service.owned_thread(db, "17", "thread-0")
    db.add_all([Message(conversation_id=thread.id, role="assistant", content="answer", message_type="text"), Message(conversation_id=thread.id, role="assistant", content="secret audit", message_type="model_audit")])
    await db.commit()
    assert [m["content"] for m in (await service.history(db, "17", "thread-0"))["history"]] == ["answer"]
    folder = root("17") / p["workdir_path"]
    (folder / "notes.md").write_text("# 测试")
    (folder / "escape").symlink_to(root("99"), target_is_directory=True)
    assert [f["name"] for f in (await service.list_files(db, "17", "thread-0"))["entries"]] == ["notes.md"]
    assert (await service.read_file(db, "17", "thread-0", "notes.md"))[0].decode() == "# 测试"
    for path in ("../secret", "/etc/passwd", "escape/secret"):
        with pytest.raises(HTTPException):
            await service.read_file(db, "17", "thread-0", path)
    with pytest.raises(HTTPException):
        await service.read_file(db, "99", "thread-0", "notes.md")


@pytest.mark.asyncio
async def test_http_permission_and_project_round_trip(workspace_db):
    db, _, _ = workspace_db
    user = SimpleNamespace(id=17, is_superuser=False, roles=[])
    app = FastAPI()
    handle_exception(app)
    app.include_router(workspace_chat, prefix="/agents")
    app.dependency_overrides[get_current_user] = lambda: AuthSchema(user=user, db=db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/agents/chat-workspace/projects")).status_code == 403
        user.roles = [SimpleNamespace(status=0, menus=[SimpleNamespace(id=1, permission="module_ai:chat:query", status=0)])]
        response = await client.post("/agents/chat-workspace/projects", json={"name": "HTTP项目", "request_id": "http-project-1"})
        assert response.status_code == 200
        assert (await client.get("/agents/chat-workspace/projects")).json()["data"]["projects"][0]["name"] == "HTTP项目"
        assert (await client.put("/agents/chat-workspace/projects/missing", json={"name": "x"})).status_code == 404


@pytest.mark.asyncio
async def test_interactive_queue_only_dispatches_thread_head(workspace_db, monkeypatch):
    from app.plugin.module_agents.scheduled import execution

    db, factory, _ = workspace_db
    monkeypatch.setattr(execution, "async_db_session", factory)
    monkeypatch.setattr(execution.AgentCRUD, "get_visible_by_slug", AsyncMock(return_value=SimpleNamespace(slug="agent")))
    from app.ai_services.input_message_service import build_chat_input_message
    from app.plugin.module_agents.agent.user import AgentUser

    p = await service.create_project(db, "17", "队列", "queue-project-1")
    user = AgentUser("17", "user", None)
    for i in range(2):
        await execution.submit_agent_request(request_input=execution.AgentRequestInput(
            agent_slug="agent", thread_id="queue-thread", request_id=f"queue-request-{i}", input_message=build_chat_input_message(f"question-{i}"),
            origin=execution.RunOrigin(source="managed_agent", channel="web", metadata={"interactive_stream": True}), conversation_project_id=p["id"],
        ), current_user=user, db=db)
        await db.commit()
    from app.ai_services import run_queue_service

    queue = SimpleNamespace(enqueue_job=AsyncMock())
    monkeypatch.setattr(run_queue_service, "get_arq_pool", AsyncMock(return_value=queue))
    await execution.publish_pending_runs()
    assert queue.enqueue_job.await_count == 1
    first = await db.scalar(select(AgentRun).order_by(AgentRun.created_at, AgentRun.id))
    assert queue.enqueue_job.call_args.args[1] == first.id
    first.status = "running"
    await db.commit()
    queue.enqueue_job.reset_mock()
    await execution.publish_pending_runs()
    queue.enqueue_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_streaming_maps_tokens_tools_checkpoint_and_interrupts(monkeypatch):
    from app.plugin.module_agents.conversation import streaming

    published = []

    async def publish(run_id, kind, payload, **kwargs):
        published.append((kind, payload))

    async def wait(_):
        import asyncio
        await asyncio.Future()

    async def chunks(*args, **kwargs):
        yield "messages", (SimpleNamespace(id="m1", type="ai", content="你好"), {"thread_id": "thread"})
        yield "stream_event", {"method": "tools", "data": {"name": "search", "event": "tool-started"}}
        yield "checkpoint", SimpleNamespace(values={"messages": [], "todos": []}, interrupts=[SimpleNamespace(value={"action_requests": []})])

    monkeypatch.setattr(streaming, "append_run_stream_event", publish)
    monkeypatch.setattr(streaming, "wait_for_cancel_signal", wait)
    result = await streaming.interactive_result(SimpleNamespace(stream_messages_with_state=chunks), SimpleNamespace(thread_id="thread"), SimpleNamespace(id="run", run_type="chat", input_payload={}), "question")
    assert [kind for kind, _ in published] == ["token", "activity"]
    assert published[0][1]["content"] == "你好"
    assert result["__interrupt__"] and len(result["_chat_trace"]) == 1


@pytest.mark.asyncio
async def test_cancel_waiter_stops_graph_without_dropping_database(workspace_db):
    import asyncio

    from app.plugin.module_agents.agent.crud.agent_run_crud import AgentRunCRUD
    from app.plugin.module_agents.conversation.streaming import cancel_when_requested

    db, factory, _ = workspace_db
    run = await AgentRunCRUD(db).create_run(run_id="cancel-run", conversation_thread_id="thread", agent_slug="agent", uid="17", request_id="request", input_payload={})
    run.status = "running"
    await db.commit()
    stopped = []

    async def graph():
        try:
            await asyncio.Future()
        finally:
            stopped.append(True)

    async def request_cancel():
        await asyncio.sleep(0.05)
        async with factory() as session:
            item = await session.get(AgentRun, "cancel-run")
            item.status = "cancel_requested"
            await session.commit()

    cancellation = asyncio.create_task(request_cancel())
    with pytest.raises(asyncio.CancelledError):
        await cancel_when_requested(graph(), "cancel-run", factory)
    await cancellation
    assert stopped == [True]
    db.expire_all()
    assert (await db.get(AgentRun, "cancel-run")).status == "cancel_requested"
