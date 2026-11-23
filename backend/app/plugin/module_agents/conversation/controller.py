"""ConversationNavSection 与 AgentChatComponent 的本地 HTTP 适配。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from pathlib import PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.base_schema import AuthSchema
from app.core.database import async_db_session
from app.plugin.module_agents.agent.crud.agent_crud import AgentCRUD
from app.plugin.module_agents.agent.user import to_agent_user
from app.plugin.module_agents.conversation import service
from app.plugin.module_agents.conversation.model import Conversation
from app.plugin.module_agents.menu_permissions import require_agent_options
from app.plugin.module_agents.scheduled.controller import ManagementResponse, ResumeInput, resume_run
from app.utils.paths import open_directory_fd
from app.workspace.filesystem import Workspace
from app.workspace.paths import user_workspace_dir

workspace_chat = APIRouter(prefix="/chat-workspace", tags=["Agent对话工作台"], default_response_class=ManagementResponse)
Auth = Annotated[AuthSchema, Depends(require_agent_options)]


class NameInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("名称不能为空")
        return value.strip()


class ProjectInput(NameInput):
    request_id: str = Field(..., min_length=8, max_length=128)
    mode: Literal["managed", "linked"] = "managed"
    path: str | None = None


class ThreadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: str = Field(..., min_length=1, max_length=64)
    agent_slug: str = Field(..., min_length=1, max_length=64)
    project_id: str


class ThreadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(None, min_length=1, max_length=255)
    is_pinned: bool | None = None
    viewed: bool = False

    @field_validator("title")
    @classmethod
    def clean_title(cls, value):
        if value is not None and not value.strip():
            raise ValueError("标题不能为空")
        return value.strip() if value else value


class ChatInput(ThreadInput):
    request_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    prompt: str = Field(..., min_length=1, max_length=32000)
    model_spec: str | None = Field(None, max_length=512)
    tool_approval_mode: Literal["default", "always_trust"] = "default"
    image_content: str | None = Field(None, max_length=16_000_000)
    attachments: list[str] = Field(default_factory=list, max_length=20)
    queue_policy: Literal["enqueue", "reject"] = "enqueue"


@workspace_chat.get("/projects")
async def projects(auth: Auth):
    return await service.list_projects(auth.db, str(auth.user.id))


@workspace_chat.post("/projects")
async def create_project(payload: ProjectInput, auth: Auth):
    return await service.create_project(auth.db, str(auth.user.id), payload.name, payload.request_id, payload.mode, payload.path)


@workspace_chat.put("/projects/{project_id}")
async def rename_project(project_id: str, payload: NameInput, auth: Auth):
    return await service.rename_project(auth.db, str(auth.user.id), project_id, payload.name)


@workspace_chat.delete("/projects/{project_id}")
async def delete_project(project_id: str, auth: Auth):
    return await service.delete_project(auth.db, str(auth.user.id), project_id)


@workspace_chat.get("/threads")
async def threads(auth: Auth, q: Annotated[str, Query(max_length=200)] = "", offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 30):
    return await service.list_threads(auth.db, str(auth.user.id), query=q, offset=offset, limit=limit)


@workspace_chat.post("/threads")
async def create_thread(payload: ThreadInput, auth: Auth):
    uid = str(auth.user.id)
    await service.owned_project(auth.db, uid, payload.project_id)
    agent = await AgentCRUD(auth.db).get_visible_by_slug(slug=payload.agent_slug, user=to_agent_user(auth.user), kind="main")
    if not agent:
        raise HTTPException(404, "智能体不存在或不可访问")
    from sqlalchemy import select

    existing = await auth.db.scalar(select(Conversation).where(Conversation.thread_id == payload.thread_id))
    if existing:
        if existing.uid != uid or existing.agent_id != payload.agent_slug or existing.project_id != payload.project_id or existing.status != "active":
            raise HTTPException(409, "对话 ID 已被使用")
        return service.thread_view(existing)
    thread = Conversation(thread_id=payload.thread_id, uid=uid, agent_id=payload.agent_slug, project_id=payload.project_id, title="新的对话", extra_metadata={"source": "managed_agent"})
    auth.db.add(thread)
    await auth.db.commit()
    return service.thread_view(thread)


@workspace_chat.put("/threads/{thread_id}")
async def update_thread(thread_id: str, payload: ThreadUpdate, auth: Auth):
    return await service.update_thread(auth.db, str(auth.user.id), thread_id, payload.model_dump(exclude_none=True, exclude_unset=True))


@workspace_chat.delete("/threads/{thread_id}")
async def delete_thread(thread_id: str, auth: Auth):
    return await service.delete_thread(auth.db, str(auth.user.id), thread_id)


@workspace_chat.get("/threads/{thread_id}/history")
async def history(thread_id: str, auth: Auth):
    return await service.history(auth.db, str(auth.user.id), thread_id)


@workspace_chat.post("/send")
async def send(payload: ChatInput, auth: Auth):
    from app.ai_services.input_message_service import build_chat_input_message
    from app.plugin.module_agents.scheduled.execution import AgentRequestInput, RunOrigin, submit_agent_request

    uid = str(auth.user.id)
    project = await service.owned_project(auth.db, uid, payload.project_id)
    # 附件只允许引用此用户当前项目内已存在的普通文件。
    paths = []
    for path in payload.attachments:
        full = service.relative_file_path(project, path)
        try:
            Workspace(uid).read_authorized_file_prefix(full, 1)
        except (OSError, ValueError) as exc:
            raise HTTPException(422, "附件不存在或不属于当前项目") from exc
        paths.append(f"/workspace{full}")
    text = payload.prompt.strip()
    if not text:
        raise HTTPException(422, "消息不能为空")
    if paths:
        text += "\n\n附件位于当前项目工作目录：\n" + "\n".join(paths)
    result = await submit_agent_request(
        request_input=AgentRequestInput(
            agent_slug=payload.agent_slug, thread_id=payload.thread_id, request_id=payload.request_id,
            input_message=build_chat_input_message(text, payload.image_content),
            origin=RunOrigin(source="managed_agent", channel="web", metadata={"interactive_stream": True, "intent_hash": hashlib.sha256(payload.model_dump_json().encode()).hexdigest()}),
            conversation_project_id=project.id, conversation_title=payload.prompt[:60],
            model_spec=payload.model_spec, tool_approval_mode=payload.tool_approval_mode, queue_policy=payload.queue_policy,
        ), current_user=to_agent_user(auth.user), db=auth.db,
    )
    thread = await service.owned_thread(auth.db, uid, payload.thread_id)
    if not thread.title or thread.title == "新的对话":
        thread.title = payload.prompt[:60]
    await auth.db.commit()
    return result


@workspace_chat.post("/runs/{run_id}/resume")
async def resume(run_id: str, payload: ResumeInput, auth: Auth):
    await service.owned_run(auth.db, str(auth.user.id), run_id)
    return await resume_run(run_id, payload, to_agent_user(auth.user), auth.db)


@workspace_chat.post("/runs/{run_id}/cancel")
async def cancel(run_id: str, auth: Auth):
    from app.ai_services.run_queue_service import publish_cancel_signal
    from app.utils.datetime_utils import utc_now_naive

    run = await service.owned_run(auth.db, str(auth.user.id), run_id, lock=True)
    if run.status in service.ACTIVE_RUNS:
        if run.status == "pending":
            run.status = "cancelled"
            run.finished_at = utc_now_naive()
        else:
            run.status = "cancel_requested"
        await auth.db.commit()
        await publish_cancel_signal(run.id)
    return service.run_view(run)


@workspace_chat.get("/runs/{run_id}/events")
async def events(run_id: str, request: Request, auth: Auth, after_seq: str = "0-0"):
    from app.ai_services.run_queue_service import list_run_stream_events, normalize_after_seq

    uid = str(auth.user.id)
    await service.owned_run(auth.db, uid, run_id)
    await auth.db.rollback()  # SSE 不占用请求事务的数据库连接。

    async def stream():
        cursor = normalize_after_seq(after_seq)
        while not await request.is_disconnected():
            rows = await list_run_stream_events(run_id, after_seq=cursor)
            for row in rows:
                cursor = row["seq"]
                yield f"id: {cursor}\nevent: chunk\ndata: {json.dumps(row['payload'], ensure_ascii=False)}\n\n"
            async with async_db_session() as db:
                run = await service.owned_run(db, uid, run_id)
                status = run.status
            if status not in service.ACTIVE_RUNS and len(rows) < 200:
                yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                return
            yield ": heartbeat\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@workspace_chat.get("/threads/{thread_id}/files")
async def files(thread_id: str, auth: Auth, path: str = ""):
    return await service.list_files(auth.db, str(auth.user.id), thread_id, path)


@workspace_chat.get("/threads/{thread_id}/file")
async def file(thread_id: str, auth: Auth, path: str, download: bool = False):
    data, truncated = await service.read_file(auth.db, str(auth.user.id), thread_id, path, max_bytes=20 * 1024 * 1024 if download else 2 * 1024 * 1024)
    if download:
        if truncated:
            raise HTTPException(413, "文件超过 20MB 下载限制")
        from urllib.parse import quote
        return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(PurePosixPath(path).name)}"})
    return {"path": path, "content": data.decode("utf-8", errors="replace"), "truncated": truncated}


@workspace_chat.post("/projects/{project_id}/attachments")
async def upload(project_id: str, auth: Auth, file: Annotated[UploadFile, File()]):
    uid = str(auth.user.id)
    project = await service.owned_project(auth.db, uid, project_id)
    content = await file.read(10 * 1024 * 1024 + 1)
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "单个附件不能超过 10MB")
    name = PurePosixPath((file.filename or "file").replace("\\", "/")).name[:150]
    path = f"attachments/{uuid.uuid4().hex}_{name}"
    full = service.relative_file_path(project, path)
    fd = open_directory_fd(user_workspace_dir(uid), tuple(PurePosixPath(full).parts[1:-1]), create=True)
    os.close(fd)
    Workspace(uid).replace_authorized_file(full, content)
    result = {"path": path, "name": name, "size": len(content)}
    if file.content_type in {"image/jpeg", "image/png", "image/webp"}:
        import base64
        from io import BytesIO

        from PIL import Image

        try:
            with Image.open(BytesIO(content)) as image:
                if image.width * image.height > 16_000_000:
                    raise ValueError("图片像素过大")
                image.thumbnail((2048, 2048))
                output = BytesIO()
                image.convert("RGB").save(output, format="JPEG", quality=85)
                result["image_content"] = base64.b64encode(output.getvalue()).decode("ascii")
        except (OSError, ValueError) as exc:
            raise HTTPException(422, "图片格式无效或像素过大") from exc
    return result
