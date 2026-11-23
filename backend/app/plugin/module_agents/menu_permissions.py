"""智能体管理和扩展标签使用系统菜单授权。"""

from typing import Annotated

from fastapi import Depends

from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission

EXTENSIONS_PERMISSION = "module_ai:extensions:query"
AGENTS_PERMISSION = "module_ai:agents:query"
CHAT_PERMISSION = "module_ai:chat:query"
SCHEDULES_PERMISSION = "module_ai:scheduled_agents:query"
SKILLS_PERMISSION = "module_ai:skills:query"
TOOLS_PERMISSION = "module_ai:tools:query"
MCP_PERMISSION = "module_ai:mcp:query"


async def require_agent_menu(auth: Annotated[AuthSchema, Depends(AuthPermission([AGENTS_PERMISSION]))]):
    return auth


async def require_agent_options(auth: Annotated[AuthSchema, Depends(AuthPermission([AGENTS_PERMISSION, SCHEDULES_PERMISSION, CHAT_PERMISSION]))]):
    """对话工作台和任务编辑器也需要读取智能体和模型选项。"""
    return auth


async def require_schedule_menu(auth: Annotated[AuthSchema, Depends(AuthPermission([SCHEDULES_PERMISSION]))]):
    return auth


async def require_extensions_menu(auth: Annotated[AuthSchema, Depends(AuthPermission([EXTENSIONS_PERMISSION]))]):
    return auth


async def require_skills_menu(
    auth: Annotated[AuthSchema, Depends(AuthPermission([SKILLS_PERMISSION]))],
    _extensions: Annotated[AuthSchema, Depends(require_extensions_menu)],
):
    return auth


async def require_tools_menu(
    auth: Annotated[AuthSchema, Depends(AuthPermission([TOOLS_PERMISSION]))],
    _extensions: Annotated[AuthSchema, Depends(require_extensions_menu)],
):
    return auth


async def require_mcp_menu(
    auth: Annotated[AuthSchema, Depends(AuthPermission([MCP_PERMISSION]))],
    _extensions: Annotated[AuthSchema, Depends(require_extensions_menu)],
):
    return auth

