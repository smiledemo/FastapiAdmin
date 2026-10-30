"""将系统用户转换为 Agent 权限和运行时使用的用户快照。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from app.api.v1.module_system.user.model import UserModel


@dataclass(frozen=True, slots=True)
class AgentUser:
    """Agent 所需字段；uid 使用系统用户主键的字符串形式。"""

    uid: str
    role: Literal["user", "admin", "superadmin"]
    department_id: int | None


def to_agent_user(user: UserModel) -> AgentUser:
    """在进入 Agent 业务前，将系统用户转换为 Agent 用户快照。"""
    if user.id is None:
        raise ValueError("Agent 用户必须具有已持久化的系统用户 ID")

    role: Literal["user", "admin", "superadmin"]
    if user.is_superuser:
        role = "superadmin"
    else:
        # 系统的超管权限以 is_superuser 为准，角色编码只授予 Agent 管理员权限。
        admin_role = any(
            item.code.upper() in {"ADMIN", "SUPER_ADMIN"}
            and item.status == 0
            and not item.is_deleted
            for item in user.roles
        )
        role = "admin" if admin_role else "user"

    return AgentUser(uid=str(user.id), role=role, department_id=user.dept_id)
