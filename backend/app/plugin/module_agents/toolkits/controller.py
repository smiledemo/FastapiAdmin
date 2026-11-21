from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.plugin.module_agents.extension_response import ExtensionResponse
from app.plugin.module_agents.menu_permissions import require_tools_menu
from app.plugin.module_agents.toolkits.service import get_tool_metadata

tools = APIRouter(prefix="/system/tools", tags=["tools"], default_response_class=ExtensionResponse)


@tools.get("")
async def list_tools(
    auth: Annotated[AuthSchema, Depends(require_tools_menu)],
    category: str | None = None,
):
    """获取工具列表"""
    return {"success": True, "data": get_tool_metadata(category)}


@tools.get("/options")
async def get_tool_options(
    auth: Annotated[AuthSchema, Depends(AuthPermission())],
):
    """获取工具选项（前端下拉框用）"""
    all_tools = get_tool_metadata()
    return {"success": True, "data": [{"label": t["name"], "value": t["slug"]} for t in all_tools]}
