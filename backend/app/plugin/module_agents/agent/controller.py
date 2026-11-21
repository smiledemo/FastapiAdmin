from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_services.agent_config_service import prepare_agent_config_write
from app.plugin.module_agents.agent.crud.agent_crud import (
    AgentCRUD as AgentRepository,
)
from app.plugin.module_agents.agent.crud.agent_crud import (
    is_builtin_agent,
    user_can_access_agent,
    user_can_manage_agent,
)
from app.plugin.module_agents.agent.user import AgentUser as User
from app.plugin.module_agents.buildin import AgentBackendNotFoundError, get_agent_backend, list_agent_backend_info
from app.plugin.module_agents.context import filter_declared_config
from app.plugin.module_agents.menu_permissions import require_agent_menu, require_agent_options
from app.plugin.module_agents.scheduled.controller import ManagementResponse, get_db, get_required_user

agent_router = APIRouter(prefix="/agent", tags=["agent"], default_response_class=ManagementResponse)


class AgentCreate(BaseModel):
    name: str
    backend_id: str = "ChatbotAgent"
    slug: str | None = None
    description: str | None = None
    icon: str | None = None
    pics: list[str] | None = None
    config_json: dict | None = None
    share_config: dict | None = None
    is_subagent: bool | None = None
    set_default: bool = False


class AgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    icon: str | None = None
    pics: list[str] | None = None
    config_json: dict | None = None
    share_config: dict | None = None
    is_subagent: bool | None = None


class AgentRunCreate(BaseModel):
    query: str | None = Field(None, description="用户输入的问题")
    agent_slug: str = Field(..., description="智能体 slug")
    thread_id: str = Field(..., description="会话线程 ID")
    meta: dict = Field(default_factory=dict, description="可选，请求追踪信息，例如 request_id")
    image_content: str | None = Field(None, description="可选，base64 图片内容")
    model_spec: str | None = Field(None, description="可选，对话级模型覆盖，优先级高于智能体配置")
    tool_approval_mode: str | None = Field(None, description="可选，本次运行的工具审批模式覆盖")
    resume: Any | None = Field(None, description="可选，恢复时传给 LangGraph 的输入载荷，非布尔值")
    created_by_run_id: str | None = Field(None, description="可选，创建本 run 的父 run ID；resume 时为被恢复的 run ID")
    queue_policy: str = Field(
        "enqueue",
        description="排队策略：enqueue（默认排队）、reject（运行中拒绝）或 steer（优先接替）",
    )


def _filter_agent_config_json(backend_id: str, config_json: dict | None) -> dict:
    backend = get_agent_backend(backend_id)
    context_schema = backend.context_schema
    return filter_declared_config(config_json or {}, context_schema=context_schema)


async def _serialize_agent(
    repo: AgentRepository,
    item,
    user: User,
    *,
    include_configurable_items: bool = False,
    backend_info_cache: dict[tuple[str, bool, str], dict] | None = None,
) -> dict:
    try:
        data = await repo.serialize(
            item,
            user=user,
            include_configurable_items=include_configurable_items,
            backend_info_cache=backend_info_cache,
        )
        data["config_json"] = _filter_agent_config_json(item.backend_id, data.get("config_json"))
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return data


@agent_router.get("/backends", dependencies=[Depends(require_agent_options)])
async def list_agent_backends(current_user: Annotated[User, Depends(get_required_user)]):
    infos = await list_agent_backend_info()
    return {"backends": [{**info, "type": "agent_backend"} for info in infos]}


@agent_router.get("/backends/{backend_id}", dependencies=[Depends(require_agent_options)])
async def get_agent_backend_detail(
    backend_id: str,
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        backend = get_agent_backend(backend_id)
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    info = await backend.get_info(user_role=current_user.role, db=db, user=current_user)
    return {**info, "backend_id": backend_id, "type": "agent_backend"}


@agent_router.get("", dependencies=[Depends(require_agent_options)])
async def list_agents(
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    include_subagents: Annotated[bool, Query()] = False,
):
    repo = AgentRepository(db)
    await repo.ensure_default_agent()
    items = await repo.list_visible(user=current_user, include_subagent_definitions=include_subagents)
    backend_info_cache: dict[tuple[str, bool, str], dict] = {}
    agents = [await _serialize_agent(repo, item, current_user, backend_info_cache=backend_info_cache) for item in items]
    return {"agents": agents}


@agent_router.get("/default", dependencies=[Depends(require_agent_options)])
async def get_default_agent(current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    repo = AgentRepository(db)
    item = await repo.ensure_default_agent()
    if not item or not user_can_access_agent(current_user, item):
        raise HTTPException(status_code=404, detail="默认智能体不可访问")
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


@agent_router.post("", dependencies=[Depends(require_agent_menu)])
async def create_agent(payload: AgentCreate, current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    try:
        backend = get_agent_backend(payload.backend_id)
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if payload.set_default:
        raise HTTPException(status_code=422, detail="默认智能体已固定为内置智能助手")

    repo = AgentRepository(db)
    try:
        config_json, config_resource_access = await prepare_agent_config_write(
            payload.config_json or {},
            context_schema=backend.context_schema,
            db=db,
            user=current_user,
        )
        item = await repo.create(
            name=payload.name,
            slug=payload.slug,
            backend_id=payload.backend_id,
            description=payload.description,
            icon=payload.icon,
            pics=payload.pics,
            config_json=config_json,
            config_resource_access=config_resource_access,
            share_config=payload.share_config,
            is_default=payload.set_default,
            is_subagent=payload.is_subagent,
            created_by=str(current_user.uid),
            creator=current_user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


@agent_router.get("/models", dependencies=[Depends(require_agent_options)])
async def available_models(current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper

    options = await ModelProviderMapper.get_all_specs("chat")
    return {"models": [{"value": item.spec, "label": item.spec} for item in options]}


@agent_router.get("/{agent_id}", dependencies=[Depends(require_agent_options)])
async def get_agent(agent_id: str, current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(slug=agent_slug, user=current_user, kind="any")
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


@agent_router.put("/{agent_id}", dependencies=[Depends(require_agent_menu)])
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    current_user: Annotated[User, Depends(get_required_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(slug=agent_slug, user=current_user, kind="any")
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if not user_can_manage_agent(current_user, item):
        raise HTTPException(status_code=403, detail="不能编辑非自己创建的智能体")

    try:
        backend = get_agent_backend(item.backend_id)
        fields_set = payload.model_fields_set
        if "description" in fields_set and payload.description is None:
            item.description = None
        if "icon" in fields_set and payload.icon is None:
            item.icon = None

        config_json = None
        config_resource_access = None
        if payload.config_json is not None:
            config_json, config_resource_access = await prepare_agent_config_write(
                payload.config_json,
                context_schema=backend.context_schema,
                db=db,
                user=current_user,
            )

        updated = await repo.update(
            item,
            name=payload.name,
            description=payload.description,
            icon=payload.icon,
            pics=payload.pics,
            config_json=config_json,
            config_resource_access=config_resource_access,
            share_config=payload.share_config,
            is_subagent=payload.is_subagent,
            updated_by=str(current_user.uid),
            updater=current_user,
        )
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"agent": await _serialize_agent(repo, updated, current_user, include_configurable_items=True)}


@agent_router.delete("/{agent_id}", dependencies=[Depends(require_agent_menu)])
async def delete_agent(agent_id: str, current_user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(slug=agent_slug, user=current_user, kind="any")
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if not user_can_manage_agent(current_user, item):
        raise HTTPException(status_code=403, detail="不能删除非自己创建的智能体")
    if is_builtin_agent(item):
        raise HTTPException(status_code=409, detail="内置智能体不能删除")
    await repo.delete(agent=item)
    return {"success": True}
