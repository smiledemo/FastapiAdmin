"""Exercise persisted schedule -> request -> AgentRun -> history without Redis/models."""

from importlib import import_module
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.ai_services import scheduled_agent_service as service
from app.plugin.module_agents.agent.model.agent_model import Agent
from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.agent.user import AgentUser
from app.plugin.module_agents.conversation.model import Conversation, Message
from app.plugin.module_agents.conversation.project import Project
from app.plugin.module_agents.request import AgentRunRequest
from app.plugin.module_agents.scheduled import execution
from app.plugin.module_agents.scheduled.model import ScheduledAgentJob, ScheduledAgentRun


@compiles(JSONB, "sqlite")
def sqlite_jsonb(_type, _compiler, **_kw):
    return "JSON"


@pytest.mark.asyncio
async def test_schedule_snapshot_idempotency_overlap_and_worker_history(monkeypatch):
    import_module("app.scripts.initialize")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    models = [Project, Agent, Conversation, Message, AgentRun, AgentRunRequest, ScheduledAgentJob, ScheduledAgentRun]
    async with engine.begin() as connection:
        for model in models:
            await connection.run_sync(model.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(service, "async_db_session", factory)
    monkeypatch.setattr(execution, "async_db_session", factory)
    user = AgentUser("17", "admin", 3)
    monkeypatch.setattr(service, "get_agent_user", AsyncMock(return_value=user))
    monkeypatch.setattr(execution, "get_agent_user", AsyncMock(return_value=user))
    async with factory() as db:
        db.add(Project(id="project-1", uid="17", directory_mode="managed", workdir_path="projects/test", status="active"))
        db.add(
            Agent(
                slug="test-agent",
                name="Test",
                backend_id="ChatbotAgent",
                config_json={},
                share_config={"version": 2, "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []}, "manage_scope": None},
                created_by="17",
            )
        )
        await db.commit()
        payload = {
            "request_id": "create-request-1",
            "project_id": "project-1",
            "agent_slug": "test-agent",
            "name": "Daily",
            "prompt": "original prompt",
            "cron_expression": "0 9 * * *",
            "timezone": "Asia/Shanghai",
        }
        job = await service.create_scheduled_job(user=user, db=db, data=payload)
        replay = await service.create_scheduled_job(user=user, db=db, data=payload)
        assert replay["id"] == job["id"]
        assert (await service.list_scheduled_jobs(user=AgentUser("99", "user", None), db=db))["jobs"] == []
        first = await service.run_scheduled_job_now(job_id=job["id"], request_id="manual-request-1", user=user, db=db)
        assert first["status"] == "pending"
        await service.update_scheduled_job(job_id=job["id"], user=user, db=db, data={"prompt": "modified prompt"})
        second = await service.run_scheduled_job_now(job_id=job["id"], request_id="manual-request-2", user=user, db=db)
        assert second["status"] == "skipped"
        first_again = await service.run_scheduled_job_now(job_id=job["id"], request_id="manual-request-1", user=user, db=db)
        assert first_again["id"] == first["id"]
        snapshot = await db.get(ScheduledAgentRun, first["id"])
        assert snapshot.prompt == "original prompt"
        rows = list(await db.scalars(select(AgentRun)))
        assert len(rows) == 1
        run_id = rows[0].id

    from app.plugin.module_agents import buildin, context
    from app.workspace import paths

    backend = buildin.get_agent_backend("ChatbotAgent")
    from langchain.messages import AIMessage

    backend.invoke_messages = AsyncMock(return_value={"messages": [AIMessage(content="result", id="answer-1")]})
    monkeypatch.setattr(buildin, "get_agent_backend", lambda _: backend)
    monkeypatch.setattr(context, "prepare_agent_runtime_context", AsyncMock(side_effect=lambda c: c))
    monkeypatch.setattr(context, "normalize_agent_context_config", AsyncMock(return_value={}))
    monkeypatch.setattr(paths, "ensure_bound_user_workdir", lambda *_: None)
    await execution.process_scheduled_agent_run({}, run_id)
    async with factory() as db:
        run = await db.get(AgentRun, run_id)
        assert run.status == "completed"
        messages = list(await db.scalars(select(Message).order_by(Message.id)))
        assert [m.content for m in messages] == ["original prompt", "result"]
        listed = await service.list_scheduled_jobs(user=user, db=db)
        completed = next(r for r in listed["jobs"][0]["runs"] if r["id"] == first["id"])
        assert completed["status"] == "completed"
        assert completed["conversation_available"] is True
        # Tool review must be owned, idempotent, and resume the same graph thread.
        from types import SimpleNamespace

        from fastapi import HTTPException

        from app.plugin.module_agents.scheduled.controller import ResumeInput, resume_run

        run.status = "interrupted"
        run.input_payload = {
            **run.input_payload,
            "interrupts": [{"action_requests": [{"name": "write_file", "args": {"path": "notes.txt"}}], "review_configs": [{"action_name": "write_file", "allowed_decisions": ["approve", "reject"]}]}],
        }
        await db.commit()
        review = ResumeInput(request_id="approve-request-1", decisions=[{"type": "approve"}])
        with pytest.raises(HTTPException) as denied:
            await resume_run(run.id, review, AgentUser("99", "user", None), db)
        assert denied.value.status_code == 404
        resumed = await resume_run(run.id, review, user, db)
        assert (await resume_run(run.id, review, user, db))["run_id"] == resumed["run_id"]
        graph = SimpleNamespace(ainvoke=AsyncMock(return_value={"messages": [AIMessage(content="result", id="answer-1"), AIMessage(content="approved result", id="answer-2")]}))
        backend.get_graph = AsyncMock(return_value=graph)
    await execution.process_scheduled_agent_run({}, resumed["run_id"])
    async with factory() as db:
        resumed_run = await db.get(AgentRun, resumed["run_id"])
        assert resumed_run.status == "completed"
        assert resumed_run.run_type == "resume"
        assert resumed_run.conversation_thread_id == first["thread_id"]
        assert graph.ainvoke.call_args.args[0].resume == {"decisions": [{"type": "approve"}]}
        messages = list(await db.scalars(select(Message).order_by(Message.id)))
        assert [m.content for m in messages] == ["original prompt", "result", "approved result"]
        run = await db.get(AgentRun, run_id)
        await service.delete_scheduled_job(job_id=job["id"], user=user, db=db)
        assert await db.get(AgentRun, run_id) is not None
        assert await db.get(Conversation, run.conversation_id) is not None
    await engine.dispose()


def test_migration_creates_constraints_and_preserves_existing_runs():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text

    migration = import_module("app.alembic.versions.20261118_scheduled_agents")
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE projects (id VARCHAR(64) PRIMARY KEY, uid VARCHAR(64) NOT NULL)"))
        connection.execute(text("CREATE TABLE agent_runs (id VARCHAR(64) PRIMARY KEY)"))
        connection.execute(text("INSERT INTO agent_runs(id) VALUES ('existing')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        inspector = inspect(connection)
        assert {"scheduled_agent_jobs", "scheduled_agent_runs"} <= set(inspector.get_table_names())
        assert "error_message" in {c["name"] for c in inspector.get_columns("agent_runs")}
        assert "fk_scheduled_agent_jobs_project_uid" in {c["name"] for c in inspector.get_foreign_keys("scheduled_agent_jobs")}
        assert "ix_scheduled_agent_runs_dispatching" in {c["name"] for c in inspector.get_indexes("scheduled_agent_runs")}
        assert connection.scalar(text("SELECT id FROM agent_runs")) == "existing"
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        assert connection.scalar(text("SELECT id FROM agent_runs")) == "existing"
    engine.dispose()
