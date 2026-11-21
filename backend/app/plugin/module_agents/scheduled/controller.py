"""用户 Agent 定时任务 HTTP 适配层。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_services.scheduled_agent_service import (
    create_scheduled_job,
    delete_scheduled_job,
    list_scheduled_jobs,
    run_scheduled_job_now,
    update_scheduled_job,
)
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.agent.user import AgentUser as User
from app.plugin.module_agents.agent.user import to_agent_user
from app.plugin.module_agents.conversation.model import Conversation, Message
from app.plugin.module_agents.conversation.project import Project
from app.plugin.module_agents.menu_permissions import require_agent_options, require_schedule_menu
from app.plugin.module_agents.scheduled.time import format_utc_datetime


async def get_required_user(auth: Annotated[AuthSchema, Depends(AuthPermission())]):
    return to_agent_user(auth.user)


async def get_db(auth: Annotated[AuthSchema, Depends(AuthPermission())]):
    return auth.db


class ManagementResponse(JSONResponse):
    def render(self, content):
        return super().render({"code": 0, "msg": "操作成功", "data": content})


scheduled_agents = APIRouter(prefix="/scheduled-tasks", tags=["scheduled-tasks"], default_response_class=ManagementResponse)


class ScheduledAgentCreate(BaseModel):
    """创建定时 Agent 请求。"""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    name: str = Field(..., max_length=255)
    project_id: str = Field(..., max_length=64)
    agent_slug: str = Field(..., max_length=64)
    prompt: str = Field(..., max_length=32_000)
    cron_expression: str = Field(..., max_length=100)
    timezone: str = Field(..., max_length=64)
    tool_approval_mode: str = Field("default", max_length=32)
    model_spec: str | None = Field(None, max_length=512)
    enabled: bool = True


class ScheduledAgentUpdate(BaseModel):
    """更新定时 Agent 请求。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=255)
    project_id: str | None = Field(None, max_length=64)
    agent_slug: str | None = Field(None, max_length=64)
    prompt: str | None = Field(None, max_length=32_000)
    cron_expression: str | None = Field(None, max_length=100)
    timezone: str | None = Field(None, max_length=64)
    tool_approval_mode: str | None = Field(None, max_length=32)
    model_spec: str | None = Field(None, max_length=512)
    enabled: bool | None = None

    @field_validator("enabled", mode="before")
    @classmethod
    def reject_null_enabled(cls, value):
        """拒绝把显式 null 静默解释为停用任务。"""
        if value is None:
            raise ValueError("enabled 不得为 null")
        return value


class ScheduledAgentRunNow(BaseModel):
    """立即运行的幂等请求。"""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")


@scheduled_agents.get("", dependencies=[Depends(require_schedule_menu)])
async def list_jobs(current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    """列出当前用户的定时 Agent。"""
    return await list_scheduled_jobs(user=current_user, db=db)


@scheduled_agents.post("", dependencies=[Depends(require_schedule_menu)])
async def create_job(
    payload: ScheduledAgentCreate,
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """创建一个用户自有的定时 Agent。"""
    return await create_scheduled_job(user=current_user, db=db, data=payload.model_dump())


@scheduled_agents.patch("/{job_id}", dependencies=[Depends(require_schedule_menu)])
async def update_job(
    job_id: str,
    payload: ScheduledAgentUpdate,
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """更新定时 Agent。"""
    result = await update_scheduled_job(
        job_id=job_id,
        user=current_user,
        db=db,
        data=payload.model_dump(exclude_unset=True),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return result


@scheduled_agents.post("/{job_id}/run-now", dependencies=[Depends(require_schedule_menu)])
async def run_now(
    job_id: str,
    payload: ScheduledAgentRunNow,
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """立即按任务快照创建一次独立 Conversation 和 AgentRun。"""
    result = await run_scheduled_job_now(
        job_id=job_id,
        request_id=payload.request_id,
        user=current_user,
        db=db,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return result


@scheduled_agents.delete("/{job_id}", dependencies=[Depends(require_schedule_menu)])
async def delete_job(job_id: str, current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    """删除定时 Agent 定义。"""
    if not await delete_scheduled_job(job_id=job_id, user=current_user, db=db):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return {"deleted": True, "job_id": job_id}


# Static paths are declared independently of the parameterized mutation endpoints.


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


@scheduled_agents.get("/projects", dependencies=[Depends(require_agent_options)])
async def list_projects(user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    projects = await db.scalars(select(Project).where(Project.uid == user.uid, Project.status == "active"))
    return {"projects": [{"id": p.id, "name": p.workdir_path, "workdir_path": p.workdir_path} for p in projects]}


@scheduled_agents.post("/projects", dependencies=[Depends(require_agent_options)])
async def create_project(payload: ProjectCreate, user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    import uuid

    from app.workspace.paths import allocate_default_user_workdir_path, ensure_bound_user_workdir

    path = allocate_default_user_workdir_path(user.uid)
    project = Project(id=str(uuid.uuid4()), uid=user.uid, workdir_path=path, directory_mode="managed", status="active")
    db.add(project)
    await db.commit()
    ensure_bound_user_workdir(user.uid, path)
    return {"id": project.id, "name": payload.name, "workdir_path": path}


@scheduled_agents.get("/conversations/{thread_id}", dependencies=[Depends(require_agent_options)])
async def conversation_history(thread_id: str, user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    conversation = await db.scalar(select(Conversation).where(Conversation.thread_id == thread_id, Conversation.uid == user.uid, Conversation.status == "active"))
    if not conversation:
        raise HTTPException(404, "对话不存在或不可访问")
    messages = await db.scalars(select(Message).where(Message.conversation_id == conversation.id).order_by(Message.id))
    return {
        "thread": {"thread_id": thread_id, "title": conversation.title, "agent_id": conversation.agent_id, "project_id": conversation.project_id},
        "runs": [
            {"id": r.id, "status": r.status, "error_message": r.error_message, "interrupts": r.input_payload.get("interrupts", []), "resumed_by_run_id": r.input_payload.get("resumed_by_run_id")}
            for r in await db.scalars(select(AgentRun).where(AgentRun.conversation_thread_id == thread_id, AgentRun.uid == user.uid).order_by(AgentRun.created_at))
        ],
        "history": [{"id": m.id, "role": m.role, "content": m.content, "created_at": format_utc_datetime(m.created_at)} for m in messages],
    }


class ChatInput(BaseModel):
    request_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    agent_slug: str = Field(..., max_length=64)
    project_id: str = Field(..., max_length=64)
    thread_id: str = Field(..., min_length=1, max_length=64)
    prompt: str = Field(..., min_length=1, max_length=32000)


@scheduled_agents.post("/chat", dependencies=[Depends(require_agent_options)])
async def chat(payload: ChatInput, user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    from app.ai_services.input_message_service import build_chat_input_message
    from app.plugin.module_agents.scheduled.execution import AgentRequestInput, RunOrigin, submit_agent_request

    result = await submit_agent_request(
        request_input=AgentRequestInput(
            agent_slug=payload.agent_slug,
            thread_id=payload.thread_id,
            request_id=payload.request_id,
            input_message=build_chat_input_message(payload.prompt),
            origin=RunOrigin(source="managed_agent", channel="web"),
            conversation_project_id=payload.project_id,
            conversation_title=payload.prompt[:60],
        ),
        current_user=user,
        db=db,
    )
    await db.commit()
    return result


class ResumeDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(..., pattern="^(approve|reject)$")
    message: str | None = Field(None, max_length=2000)


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    decisions: list[ResumeDecision] = Field(..., min_length=1, max_length=100)


@scheduled_agents.post("/runs/{run_id}/resume", dependencies=[Depends(require_agent_options)])
async def resume_run(run_id: str, payload: ResumeInput, user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    """Continue this user's interrupted graph after explicit tool review."""
    import uuid

    from app.plugin.module_agents.agent.crud.agent_run_crud import AgentRunCRUD
    from app.plugin.module_agents.request import AgentRunRequest

    parent = await db.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.uid == user.uid).with_for_update())
    if not parent or parent.source not in {"scheduled_agent", "managed_agent"}:
        raise HTTPException(404, "运行不存在或不可访问")
    resume_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{user.uid}:resume:{payload.request_id}"))
    replay = await db.get(AgentRun, resume_id)
    if replay:
        if replay.input_payload.get("resumed_from_run_id") != parent.id or replay.input_payload.get("resume") != {"decisions": [item.model_dump(exclude_none=True) for item in payload.decisions]}:
            raise HTTPException(409, "请求 ID 已用于其他恢复意图")
        return {"run_id": replay.id, "status": replay.status}
    if parent.status != "interrupted" or parent.input_payload.get("resumed_by_run_id"):
        raise HTTPException(409, "该运行已恢复或不处于等待审批状态")
    interrupts = parent.input_payload.get("interrupts", [])
    if len(interrupts) != 1 or not isinstance(interrupts[0], dict):
        raise HTTPException(422, "该中断不支持工具审批恢复")
    review = interrupts[0]
    actions = review.get("action_requests", [])
    if not actions or len(payload.decisions) != len(actions):
        raise HTTPException(422, "审批决策数量与工具请求不一致")
    configs = {item["action_name"]: item for item in review.get("review_configs", [])}
    for action, decision in zip(actions, payload.decisions, strict=True):
        if decision.type not in configs.get(action.get("name"), {}).get("allowed_decisions", []):
            raise HTTPException(422, "该工具不允许此审批决策")
    active = await db.scalar(
        select(AgentRun.id).where(AgentRun.uid == user.uid, AgentRun.conversation_thread_id == parent.conversation_thread_id, AgentRun.status.in_(["pending", "running"])).limit(1)
    )
    if active:
        raise HTTPException(409, "当前对话正在执行其他运行")
    data = {**parent.input_payload, "resume": {"decisions": [item.model_dump(exclude_none=True) for item in payload.decisions]}, "resumed_from_run_id": parent.id}
    data.pop("interrupts", None)
    data.pop("output_message_ids", None)
    resumed = await AgentRunCRUD(db).create_run(
        run_id=resume_id,
        conversation_thread_id=parent.conversation_thread_id,
        agent_slug=parent.agent_slug,
        uid=user.uid,
        request_id=parent.request_id,
        input_payload=data,
        runtime_scope_id=parent.runtime_scope_id,
        source=parent.source,
        channel=parent.channel,
        external_id=parent.external_id,
        origin_metadata=parent.origin_metadata,
        conversation_id=parent.conversation_id,
        run_type="resume",
        input_message_id=parent.input_message_id,
    )
    parent.input_payload = {**parent.input_payload, "resumed_by_run_id": resumed.id}
    request = await db.scalar(select(AgentRunRequest).where(AgentRunRequest.request_id == parent.request_id))
    if request:
        request.dispatched_run_id = resumed.id
    await db.commit()
    return {"run_id": resumed.id, "status": resumed.status}
