"""用户私有的项目、对话导航及工作目录文件接口。"""
from __future__ import annotations

import os
import stat
import uuid
from pathlib import PurePosixPath

from fastapi import HTTPException
from sqlalchemy import func, select, update

from app.plugin.module_agents.agent.model.agent_run_model import AgentRun
from app.plugin.module_agents.conversation.crud import ConversationCRUD
from app.plugin.module_agents.conversation.model import AUDIT_MESSAGE_TYPES, Conversation, Message, ToolCall
from app.plugin.module_agents.conversation.project import Project, ProjectDetails
from app.plugin.module_agents.scheduled.time import format_utc_datetime
from app.utils.paths import open_directory_fd
from app.workspace.filesystem import Workspace
from app.workspace.paths import allocate_default_user_workdir_path, ensure_bound_user_workdir, normalize_workdir_path, user_workspace_dir

ACTIVE_RUNS = ("pending", "running", "cancel_requested")


async def owned_project(db, uid, project_id):
    project = await db.scalar(select(Project).where(Project.id == project_id, Project.uid == uid, Project.status == "active"))
    if not project:
        raise HTTPException(404, "项目不存在或不可访问")
    return project


async def owned_thread(db, uid, thread_id, *, lock=False):
    stmt = select(Conversation).where(Conversation.thread_id == thread_id, Conversation.uid == uid, Conversation.status == "active")
    thread = await db.scalar(stmt.with_for_update() if lock else stmt)
    if not thread:
        raise HTTPException(404, "对话不存在或不可访问")
    return thread


async def owned_run(db, uid, run_id, *, lock=False):
    stmt = select(AgentRun).where(AgentRun.id == run_id, AgentRun.uid == uid)
    run = await db.scalar(stmt.with_for_update() if lock else stmt)
    if not run:
        raise HTTPException(404, "运行不存在或不可访问")
    await owned_thread(db, uid, run.conversation_thread_id)
    return run


async def list_projects(db, uid):
    rows = (await db.execute(select(Project, ProjectDetails.name).outerjoin(ProjectDetails, ProjectDetails.project_id == Project.id).where(Project.uid == uid, Project.status == "active").order_by(Project.id))).all()
    return {"projects": [{"id": p.id, "name": name or p.workdir_path, "workdir_path": p.workdir_path, "directory_mode": p.directory_mode, "status": p.status, "selection_status": "selectable"} for p, name in rows]}


async def create_project(db, uid, name, request_id, mode="managed", path=None):
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"project:{uid}:{request_id}"))
    existing = await db.get(Project, project_id)
    if existing:
        details = await db.get(ProjectDetails, project_id)
        if existing.uid != uid or existing.status != "active" or not details or details.name != name or existing.directory_mode != mode or (mode == "linked" and existing.workdir_path != path):
            raise HTTPException(409, "请求 ID 已用于其他项目创建意图")
        return {"id": project_id, "name": details.name, "workdir_path": existing.workdir_path}
    if mode not in {"managed", "linked"}:
        raise HTTPException(422, "目录模式必须为 managed 或 linked")
    if mode == "linked":
        try:
            path = normalize_workdir_path(path)
            fd = open_directory_fd(user_workspace_dir(uid), tuple(PurePosixPath(path).parts))
            os.close(fd)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "关联目录必须是当前用户工作空间中已存在的目录") from exc
    else:
        path = allocate_default_user_workdir_path(uid, project_id=project_id)
        ensure_bound_user_workdir(uid, path)
    db.add(Project(id=project_id, uid=uid, workdir_path=path, directory_mode=mode, status="active"))
    db.add(ProjectDetails(project_id=project_id, name=name, creation_request_id=request_id))
    await db.commit()
    return {"id": project_id, "name": name, "workdir_path": path}


async def rename_project(db, uid, project_id, name):
    await owned_project(db, uid, project_id)
    details = await db.get(ProjectDetails, project_id)
    if details:
        details.name = name
    else:
        db.add(ProjectDetails(project_id=project_id, name=name))
    await db.commit()
    return {"id": project_id, "name": name}


async def delete_project(db, uid, project_id):
    project = await owned_project(db, uid, project_id)
    threads = select(Conversation.thread_id).where(Conversation.uid == uid, Conversation.project_id == project_id)
    if await db.scalar(select(AgentRun.id).where(AgentRun.uid == uid, AgentRun.conversation_thread_id.in_(threads), AgentRun.status.in_(ACTIVE_RUNS)).limit(1)):
        raise HTTPException(409, "项目中有正在执行的任务，请停止后再删除")
    project.status = "deleted"
    await db.execute(update(Conversation).where(Conversation.uid == uid, Conversation.project_id == project_id).values(status="deleted"))
    await db.commit()
    return {"success": True}


def thread_view(thread, run=None):
    metadata = thread.extra_metadata or {}
    finished = format_utc_datetime(run.finished_at) if run and run.finished_at else None
    unread = finished and finished != metadata.get("last_viewed_run_at")
    return {"id": thread.thread_id, "thread_id": thread.thread_id, "agent_id": thread.agent_id, "project_id": thread.project_id, "title": thread.title or "新的对话", "created_at": format_utc_datetime(thread.created_at), "is_pinned": bool(metadata.get("is_pinned")), "thread_status": "loading" if run and run.status in ACTIVE_RUNS else "ready" if unread else "done"}


async def list_threads(db, uid, *, query="", offset=0, limit=30):
    conditions = list(ConversationCRUD._visible_conditions(uid))
    if query:
        term = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(Conversation.title.ilike(f"%{term}%", escape="\\"))
    total = await db.scalar(select(func.count()).select_from(Conversation).where(*conditions))
    # 先排序置顶，再按创建时间，保证分页稳定。
    stmt = select(Conversation).where(*conditions).order_by(func.coalesce(Conversation.extra_metadata["is_pinned"].as_boolean(), False).desc(), Conversation.created_at.desc(), Conversation.id.desc()).offset(offset).limit(limit)
    threads = list(await db.scalars(stmt))
    runs = list(await db.scalars(select(AgentRun).where(AgentRun.uid == uid, AgentRun.conversation_thread_id.in_([t.thread_id for t in threads])).order_by(AgentRun.created_at.desc(), AgentRun.id.desc()))) if threads else []
    latest = {}
    for run in runs:
        latest.setdefault(run.conversation_thread_id, run)
    return {"threads": [thread_view(t, latest.get(t.thread_id)) for t in threads], "total": total, "has_more": offset + len(threads) < total}


async def update_thread(db, uid, thread_id, data):
    thread = await owned_thread(db, uid, thread_id, lock=True)
    if "title" in data:
        thread.title = data["title"]
    if "is_pinned" in data:
        thread.extra_metadata = {**(thread.extra_metadata or {}), "is_pinned": data["is_pinned"]}
    if data.get("viewed"):
        latest = await db.scalar(select(AgentRun).where(AgentRun.uid == uid, AgentRun.conversation_thread_id == thread_id).order_by(AgentRun.created_at.desc()).limit(1))
        if latest and latest.finished_at:
            thread.extra_metadata = {**(thread.extra_metadata or {}), "last_viewed_run_at": format_utc_datetime(latest.finished_at)}
    await db.commit()
    return thread_view(thread)


async def delete_thread(db, uid, thread_id):
    thread = await owned_thread(db, uid, thread_id, lock=True)
    if await db.scalar(select(AgentRun.id).where(AgentRun.uid == uid, AgentRun.conversation_thread_id == thread_id, AgentRun.status.in_(ACTIVE_RUNS)).limit(1)):
        raise HTTPException(409, "对话正在执行，请停止后再删除")
    thread.status = "deleted"
    await db.commit()
    return {"success": True}


def run_view(run):
    payload = run.input_payload or {}
    return {"id": run.id, "run_id": run.id, "request_id": run.request_id, "status": run.status, "error_message": run.error_message, "interrupts": payload.get("interrupts", []), "resumed_by_run_id": payload.get("resumed_by_run_id"), "resumed_from_run_id": payload.get("resumed_from_run_id"), "created_at": format_utc_datetime(run.created_at), "finished_at": format_utc_datetime(run.finished_at) if run.finished_at else None, "model_spec": payload.get("model_spec"), "state": payload.get("state", {}), "trace": payload.get("trace", [])}


async def history(db, uid, thread_id):
    thread = await owned_thread(db, uid, thread_id)
    messages = list(await db.scalars(select(Message).where(Message.conversation_id == thread.id, Message.message_type.not_in(AUDIT_MESSAGE_TYPES) | Message.message_type.is_(None)).order_by(Message.id)))
    calls = list(await db.scalars(select(ToolCall).where(ToolCall.message_id.in_([m.id for m in messages])))) if messages else []
    grouped = {}
    for call in calls:
        grouped.setdefault(call.message_id, []).append({"id": call.langgraph_tool_call_id or str(call.id), "name": call.tool_name, "args": call.tool_input, "output": call.tool_output, "status": call.status, "error": call.error_message})
    runs = list(await db.scalars(select(AgentRun).where(AgentRun.uid == uid, AgentRun.conversation_thread_id == thread_id).order_by(AgentRun.created_at, AgentRun.id)))
    return {"thread": thread_view(thread), "runs": [run_view(r) for r in runs], "history": [{"id": m.id, "role": m.role, "content": m.content, "run_id": m.run_id, "delivery_status": m.delivery_status, "created_at": format_utc_datetime(m.created_at), "tool_calls": grouped.get(m.id, [])} for m in messages]}


def relative_file_path(project, path):
    pure = PurePosixPath(path or ".")
    if pure.is_absolute() or ".." in pure.parts or "\\" in str(path):
        raise HTTPException(422, "文件路径必须位于项目目录内")
    return "/" + str(PurePosixPath(normalize_workdir_path(project.workdir_path)) / pure)


async def list_files(db, uid, thread_id, path=""):
    thread = await owned_thread(db, uid, thread_id)
    project = await owned_project(db, uid, thread.project_id)
    full = relative_file_path(project, path)
    try:
        fd = open_directory_fd(user_workspace_dir(uid), tuple(PurePosixPath(full).parts[1:]))
        try:
            entries = []
            for name in sorted(os.listdir(fd))[:500]:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    continue
                entries.append({"name": name, "path": str(PurePosixPath(path) / name), "is_dir": stat.S_ISDIR(info.st_mode), "size": info.st_size})
            return {"entries": entries, "path": path}
        finally:
            os.close(fd)
    except OSError as exc:
        raise HTTPException(404, "目录不存在或不可访问") from exc


async def read_file(db, uid, thread_id, path, *, max_bytes=2 * 1024 * 1024):
    thread = await owned_thread(db, uid, thread_id)
    project = await owned_project(db, uid, thread.project_id)
    try:
        data, truncated = Workspace(uid).read_authorized_file_prefix(relative_file_path(project, path), max_bytes)
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "文件不存在或不可访问") from exc
    return data, truncated
