"""智能体扩展沿用系统用户认证，并在管理操作处校验角色。"""

from fastapi import Depends, HTTPException

from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.plugin.module_agents.agent.user import to_agent_user


async def require_extension_admin(auth: AuthSchema = Depends(AuthPermission())) -> AuthSchema:
    """仅允许 Agent 管理员执行扩展管理操作。"""
    if to_agent_user(auth.user).role not in {"admin", "superadmin"}:
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")
    return auth
