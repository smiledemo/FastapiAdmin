"""Agent 组件按需导出，避免数据访问路径加载整个运行时。"""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "BaseAgent": "app.plugin.module_agents.base",
    "BaseContext": "app.plugin.module_agents.context",
    "BaseState": "app.plugin.module_agents.state",
    "load_chat_model": "app.models.chat",
    "resolve_chat_model_spec": "app.models.chat",
    "get_enabled_mcp_tools": "app.plugin.module_agents.mcp.service",
    "get_tool_info": "app.plugin.module_agents.toolkits.utils",
}


def __getattr__(name: str):
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    return getattr(import_module(module_name), name)


__all__ = list(_EXPORTS)
