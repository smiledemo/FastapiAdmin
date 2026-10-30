"""Conversation 与持久 Project Workdir 的绑定。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.plugin.module_agents.conversation.model import Conversation
from app.plugin.module_agents.conversation.project import Project
from app.workspace.paths import normalize_workdir_path


@dataclass(frozen=True, slots=True)
class WorkdirBinding:
    conversation_id: int
    thread_id: str
    uid: str
    project_id: str
    workdir_path: str
    directory_mode: str

    @property
    def materialize_managed(self) -> bool:
        return self.directory_mode == "managed"


async def resolve_conversation_workdir_binding(
    *, conversation: Conversation, uid: str, db: AsyncSession
) -> WorkdirBinding:
    project = await db.scalar(select(Project).where(Project.id == conversation.project_id, Project.uid == str(uid)))
    if project is None:
        raise RuntimeError("Conversation 绑定的 Project 不存在或不属于当前用户")
    if conversation.uid != str(uid) or str(conversation.project_id) != str(project.id):
        raise RuntimeError("Conversation 与 Project 绑定不一致")
    if project.directory_mode not in {"managed", "linked"}:
        raise RuntimeError("Project Workdir 绑定无效")
    return WorkdirBinding(
        conversation_id=conversation.id,
        thread_id=conversation.thread_id,
        uid=str(uid),
        project_id=project.id,
        workdir_path=normalize_workdir_path(project.workdir_path),
        directory_mode=project.directory_mode,
    )
