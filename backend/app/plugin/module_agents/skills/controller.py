from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.logger import logger
from app.plugin.module_agents.agent.user import AgentUser, to_agent_user
from app.plugin.module_agents.extension_auth import require_extension_admin
from app.plugin.module_agents.extension_response import ExtensionResponse
from app.plugin.module_agents.menu_permissions import require_skills_menu
from app.plugin.module_agents.skills.remote_install import list_remote_skills, search_remote_skills
from app.plugin.module_agents.skills.service import (
    confirm_personal_skill_install_draft,
    confirm_skill_install_draft,
    create_skill_node,
    delete_personal_skill,
    delete_skill,
    delete_skill_node,
    delete_skills_batch,
    discard_skill_install_draft,
    export_skill_zip,
    get_allowed_skill_access_levels,
    get_manageable_skill_or_raise,
    get_skill_dependency_options,
    get_skill_tree,
    init_builtin_skills,
    is_builtin_skill,
    list_accessible_skills,
    list_skill_cards_for_user,
    list_skills,
    list_visible_skills_for_management,
    prepare_remote_skill_install,
    prepare_skill_upload,
    read_personal_skill_file,
    read_skill_file,
    update_skill_dependencies,
    update_skill_enabled,
    update_skill_file,
    update_skill_share_config,
    user_can_manage_skill,
)
from app.plugin.module_knowledge.permissions.resource_permission import resolve_skill_permission

user_skills = APIRouter(dependencies=[Depends(require_skills_menu)], prefix="/skills", tags=["用户技能"], default_response_class=ExtensionResponse)
skills = APIRouter(dependencies=[Depends(require_skills_menu)], prefix="/system/skills", tags=["系统技能"], default_response_class=ExtensionResponse)

# skills = APIRouter(dependencies=[Depends(require_skills_menu)], prefix="/system/skills", tags=["skills"])
# user_skills = APIRouter(dependencies=[Depends(require_skills_menu)], prefix="/skills", tags=["skills"])


class ShareConfigPayload(BaseModel):
    share_config: dict | None = Field(None, description="共享权限配置")


class SkillEnabledUpdateRequest(BaseModel):
    enabled: bool = Field(..., description="是否启用")


class SkillNodeCreateRequest(BaseModel):
    path: str = Field(..., description="相对 skill 根目录的路径")
    is_dir: bool = Field(False, description="是否创建目录")
    content: str | None = Field("", description="文件内容（仅文件创建时生效）")


class SkillFileUpdateRequest(BaseModel):
    path: str = Field(..., description="相对 skill 根目录的路径")
    content: str = Field(..., description="文件内容")


class SkillDependenciesUpdateRequest(BaseModel):
    tool_dependencies: list[str] = Field(default_factory=list, description="依赖的内置工具列表")
    mcp_dependencies: list[str] = Field(default_factory=list, description="依赖的 MCP 服务列表")
    skill_dependencies: list[str] = Field(default_factory=list, description="依赖的其他 skill slug 列表")


class RemoteSkillSourceRequest(BaseModel):
    source: str = Field(..., description="远程 Skill 来源，如 owner/repo 或允许的 HTTPS URL")


class RemoteSkillPrepareRequest(RemoteSkillSourceRequest):
    skills: list[str] = Field(..., description="需要安装的 skill 名称列表")


class RemoteSkillSearchRequest(BaseModel):
    query: str = Field(..., description="搜索关键字")


class SkillBatchDeleteRequest(BaseModel):
    slugs: list[str] = Field(..., max_length=50, description="需要批量删除的 skill slug 列表，最多支持 50 个")


class _DraftConfirmRequestBase(BaseModel):
    slugs: list[str] | None = Field(None, description="本次确认安装的 Skill slug")


class SkillDraftConfirmRequest(_DraftConfirmRequestBase):
    share_config: dict | None = Field(None, description="共享权限配置")


class PersonalSkillDraftConfirmRequest(_DraftConfirmRequestBase):
    pass


def _raise_from_value_error(e: ValueError) -> None:
    message = str(e)
    status_code = 404 if "不存在" in message or "无权" in message else 400
    raise HTTPException(status_code=status_code, detail=message)


def _cleanup_export_file(path: str) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except Exception as e:
        logger.warning(f"Failed to cleanup exported skill archive '{path}': {e}")


def _summarize_results(results: list[dict]) -> dict[str, int]:
    return {
        "total": len(results),
        "success": sum(1 for item in results if item.get("success")),
        "failed": sum(1 for item in results if not item.get("success")),
    }


def _serialize_skill_for_user(item, user: AgentUser) -> dict:
    data = item.to_dict()
    data["can_manage"] = user_can_manage_skill(user, item)
    data["effective_permission"] = resolve_skill_permission(user, item).value
    data["is_builtin"] = is_builtin_skill(item)
    return data


@user_skills.get("")
async def list_skill_cards_route(auth: AuthSchema = Depends(AuthPermission())):
    try:
        items = await list_skill_cards_for_user(auth.db, to_agent_user(auth.user))
        return {
            "success": True,
            "data": [_serialize_skill_for_user(item, to_agent_user(auth.user)) for item in items],
            "allowed_access_levels": get_allowed_skill_access_levels(to_agent_user(auth.user)),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list Skill cards: {e}")
        raise HTTPException(status_code=500, detail="获取 Skill 列表失败")


@user_skills.get("/accessible")
async def list_accessible_skills_route(
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        items = await list_accessible_skills(auth.db, to_agent_user(auth.user))
        return {"success": True, "data": [_serialize_skill_for_user(item, to_agent_user(auth.user)) for item in items]}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list accessible skills: {e}")
        raise HTTPException(status_code=500, detail="获取可访问 Skills 失败")


@user_skills.post("/import/prepare")
async def prepare_skill_upload_route(
    file: UploadFile = File(...),
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        data = await prepare_skill_upload(
            auth.db,
            filename=file.filename or "",
            file_bytes=await file.read(),
            operator=to_agent_user(auth.user),
        )
        return {"success": True, "data": data}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to prepare skill upload: {e}")
        raise HTTPException(status_code=500, detail="解析上传 Skill 失败")


@user_skills.post("/remote/list")
async def list_remote_skills_route(
    payload: RemoteSkillSourceRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        return {"success": True, "data": await list_remote_skills(payload.source)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list remote skills from '{payload.source}': {e}")
        raise HTTPException(status_code=500, detail="获取远程 skills 列表失败")


@user_skills.post("/remote/search")
async def search_remote_skills_route(payload: RemoteSkillSearchRequest, auth: AuthSchema = Depends(AuthPermission())):
    try:
        return {"success": True, "data": await search_remote_skills(payload.query)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to search remote skills with query '{payload.query}': {e}")
        raise HTTPException(status_code=500, detail="搜索远程 skills 失败")


@user_skills.post("/remote/prepare")
async def prepare_remote_skills_route(
    payload: RemoteSkillPrepareRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        data = await prepare_remote_skill_install(
            auth.db,
            source=payload.source,
            skills=payload.skills,
            operator=to_agent_user(auth.user),
        )
        return {"success": True, "data": data}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to prepare remote skills from '{payload.source}': {e}")
        raise HTTPException(status_code=500, detail="解析远程 Skills 失败")


@user_skills.post("/install-drafts/{draft_id}/confirm")
async def confirm_skill_install_draft_route(
    draft_id: str,
    payload: SkillDraftConfirmRequest,
    auth: AuthSchema = Depends(require_extension_admin),
):
    try:
        results = await confirm_skill_install_draft(
            auth.db,
            draft_id=draft_id,
            share_config=payload.share_config,
            slugs=payload.slugs,
            operator=to_agent_user(auth.user),
        )
        return {"success": True, "data": results, "summary": _summarize_results(results)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to confirm skill install draft '{draft_id}': {e}")
        raise HTTPException(status_code=500, detail="确认安装 Skill 失败")


@user_skills.post("/personal/install-drafts/{draft_id}/confirm")
async def confirm_personal_skill_install_draft_route(
    draft_id: str,
    payload: PersonalSkillDraftConfirmRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        results = await confirm_personal_skill_install_draft(
            draft_id=draft_id,
            slugs=payload.slugs,
            operator=to_agent_user(auth.user),
        )
        return {"success": True, "data": results, "summary": _summarize_results(results)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to confirm personal Skill draft '{draft_id}': {e}")
        raise HTTPException(status_code=500, detail="确认安装个人 Skill 失败")


@user_skills.get("/personal/{slug}/file")
async def read_personal_skill_file_route(
    slug: str,
    path: str = Query(..., description="相对 Skill 根目录的文件路径"),
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        return {
            "success": True,
            "data": await read_personal_skill_file(str(to_agent_user(auth.user).uid), slug, path),
        }
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to read personal Skill file '{slug}/{path}': {e}")
        raise HTTPException(status_code=500, detail="读取个人 Skill 文件失败")


@user_skills.delete("/personal/{slug}")
async def delete_personal_skill_route(
    slug: str,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        await delete_personal_skill(str(to_agent_user(auth.user).uid), slug)
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete personal Skill '{slug}': {e}")
        raise HTTPException(status_code=500, detail="删除个人 Skill 失败")


@user_skills.delete("/install-drafts/{draft_id}")
async def discard_skill_install_draft_route(draft_id: str, auth: AuthSchema = Depends(AuthPermission())):
    try:
        await discard_skill_install_draft(draft_id=draft_id, operator=to_agent_user(auth.user))
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to discard skill install draft '{draft_id}': {e}")
        raise HTTPException(status_code=500, detail="取消安装 Skill 失败")


@skills.get("")
async def list_skills_route(
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        items = await list_visible_skills_for_management(auth.db, to_agent_user(auth.user))
        return {
            "success": True,
            "data": [_serialize_skill_for_user(item, to_agent_user(auth.user)) for item in items],
            "allowed_access_levels": get_allowed_skill_access_levels(to_agent_user(auth.user)),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list manageable skills: {e}")
        raise HTTPException(status_code=500, detail="获取技能列表失败")


@skills.get("/access-options")
async def get_skill_access_options(auth: AuthSchema = Depends(require_extension_admin)):
    """返回可共享的部门与人员，普通管理员仅获取本部门人员。"""
    from sqlalchemy import select

    from app.api.v1.module_system.dept.model import DeptModel
    from app.api.v1.module_system.user.model import UserModel

    statement = select(UserModel.id, UserModel.username, UserModel.dept_id, DeptModel.name).outerjoin(
        DeptModel, UserModel.dept_id == DeptModel.id
    ).where(UserModel.is_deleted.is_(False), UserModel.status == 0)
    departments = select(DeptModel.id, DeptModel.name).where(DeptModel.is_deleted.is_(False), DeptModel.status == 0)
    if auth.tenant_id is not None:
        statement = statement.where(UserModel.tenant_id == auth.tenant_id)
        departments = departments.where(DeptModel.tenant_id == auth.tenant_id)
    if to_agent_user(auth.user).role != "superadmin":
        statement = statement.where(UserModel.dept_id == auth.user.dept_id)
    users = (await auth.db.execute(statement)).all()
    depts = (await auth.db.execute(departments)).all()
    return {"success": True, "data": {
        "users": [{"uid": str(uid), "username": name, "department_id": dept_id, "department_name": dept_name}
                  for uid, name, dept_id, dept_name in users],
        "departments": [{"id": dept_id, "name": name} for dept_id, name in depts],
    }}


@skills.get("/dependency-options")
async def get_skill_dependency_options_route(
    slug: str | None = Query(None, description="当前 Skill slug"),
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        if slug:
            await get_manageable_skill_or_raise(auth.db, to_agent_user(auth.user), slug)
        return {"success": True, "data": await get_skill_dependency_options(auth.db, to_agent_user(auth.user), slug)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get skill dependency options: {e}")
        raise HTTPException(status_code=500, detail="获取 skill 依赖选项失败")


@skills.get("/builtin")
async def list_builtin_skills_route(
    auth: AuthSchema = Depends(require_extension_admin),
):
    try:
        items = [item for item in await list_skills(auth.db) if item.source_type == "builtin"]
        return {"success": True, "data": [item.to_dict() for item in items]}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list builtin skills: {e}")
        raise HTTPException(status_code=500, detail="获取内置 skill 列表失败")


@skills.post("/builtin/sync")
async def sync_builtin_skills_route(
    auth: AuthSchema = Depends(require_extension_admin),
):
    try:
        items = await init_builtin_skills(auth.db, created_by=to_agent_user(auth.user).uid)
        return {"success": True, "data": [item.to_dict() for item in items]}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to sync builtin skills: {e}")
        raise HTTPException(status_code=500, detail="同步内置 skill 失败")


@skills.put("/{slug}/share-config")
async def update_skill_share_config_route(
    slug: str,
    payload: ShareConfigPayload,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        item = await update_skill_share_config(auth.db, slug=slug, share_config=payload.share_config, operator=to_agent_user(auth.user))
        return {"success": True, "data": _serialize_skill_for_user(item, to_agent_user(auth.user))}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update skill share config '{slug}': {e}")
        raise HTTPException(status_code=500, detail="更新 Skill 共享范围失败")


@skills.put("/{slug}/enabled")
async def update_skill_enabled_route(
    slug: str,
    payload: SkillEnabledUpdateRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        item = await update_skill_enabled(auth.db, slug=slug, enabled=payload.enabled, operator=to_agent_user(auth.user))
        return {"success": True, "data": _serialize_skill_for_user(item, to_agent_user(auth.user))}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update skill enabled '{slug}': {e}")
        raise HTTPException(status_code=500, detail="更新 Skill 启用状态失败")


@skills.get("/{slug}/tree")
async def get_skill_tree_route(
    slug: str,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        return {"success": True, "data": await get_skill_tree(auth.db, slug=slug, operator=to_agent_user(auth.user))}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get skill tree '{slug}': {e}")
        raise HTTPException(status_code=500, detail="获取技能目录树失败")


@skills.get("/{slug}/file")
async def get_skill_file_route(
    slug: str,
    path: str = Query(..., description="相对 skill 根目录路径"),
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        return {
            "success": True,
            "data": await read_skill_file(auth.db, slug=slug, relative_path=path, operator=to_agent_user(auth.user)),
        }
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to read skill file '{slug}/{path}': {e}")
        raise HTTPException(status_code=500, detail="读取技能文件失败")


@skills.post("/{slug}/file")
async def create_skill_file_route(
    slug: str,
    payload: SkillNodeCreateRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        await create_skill_node(
            auth.db,
            slug=slug,
            relative_path=payload.path,
            is_dir=payload.is_dir,
            content=payload.content,
            updated_by=to_agent_user(auth.user).uid,
            operator=to_agent_user(auth.user),
        )
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create skill node '{slug}/{payload.path}': {e}")
        raise HTTPException(status_code=500, detail="创建技能文件失败")


@skills.put("/{slug}/file")
async def update_skill_file_route(
    slug: str,
    payload: SkillFileUpdateRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        await update_skill_file(
            auth.db,
            slug=slug,
            relative_path=payload.path,
            content=payload.content,
            updated_by=to_agent_user(auth.user).uid,
            operator=to_agent_user(auth.user),
        )
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update skill file '{slug}/{payload.path}': {e}")
        raise HTTPException(status_code=500, detail="更新技能文件失败")


@skills.put("/{slug}/dependencies")
async def update_skill_dependencies_route(
    slug: str,
    payload: SkillDependenciesUpdateRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        item = await update_skill_dependencies(
            auth.db,
            slug=slug,
            tool_dependencies=payload.tool_dependencies,
            mcp_dependencies=payload.mcp_dependencies,
            skill_dependencies=payload.skill_dependencies,
            operator=to_agent_user(auth.user),
        )
        return {"success": True, "data": _serialize_skill_for_user(item, to_agent_user(auth.user))}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update skill dependencies '{slug}': {e}")
        raise HTTPException(status_code=500, detail="更新 skill 依赖失败")


@skills.delete("/{slug}/file")
async def delete_skill_file_route(
    slug: str,
    path: str = Query(..., description="相对 skill 根目录路径"),
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        await delete_skill_node(auth.db, slug=slug, relative_path=path, operator=to_agent_user(auth.user))
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete skill file '{slug}/{path}': {e}")
        raise HTTPException(status_code=500, detail="删除技能文件失败")


@skills.get("/{slug}/export")
async def export_skill_route(
    slug: str,
    background_tasks: BackgroundTasks,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        export_path, download_name = await export_skill_zip(auth.db, slug=slug, operator=to_agent_user(auth.user))
        background_tasks.add_task(_cleanup_export_file, export_path)
        return FileResponse(path=export_path, media_type="application/zip", filename=download_name)
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to export skill '{slug}': {e}")
        raise HTTPException(status_code=500, detail="导出技能失败")


@skills.delete("/{slug}")
async def delete_skill_route(
    slug: str,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        await delete_skill(auth.db, slug=slug, operator=to_agent_user(auth.user))
        return {"success": True}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete skill '{slug}': {e}")
        raise HTTPException(status_code=500, detail="删除技能失败")


@skills.post("/delete-batch")
async def delete_skills_batch_route(
    payload: SkillBatchDeleteRequest,
    auth: AuthSchema = Depends(AuthPermission()),
):
    try:
        results = await delete_skills_batch(auth.db, slugs=payload.slugs, operator=to_agent_user(auth.user))
        return {"success": True, "data": results, "summary": _summarize_results(results)}
    except ValueError as e:
        _raise_from_value_error(e)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete skills batch: {e}")
        raise HTTPException(status_code=500, detail="批量删除技能失败")
