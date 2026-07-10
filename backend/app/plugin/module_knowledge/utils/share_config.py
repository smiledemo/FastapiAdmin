
from typing import Collection

from app.core.exceptions import CustomException


SHARE_ACCESS_LEVELS = {"global", "department", "user"}
EMPTY_SHARE_CONFIG = {"access_level": "global", "department_ids": [], "user_uids": []}

def _normalize_department_ids(department_ids: list | None) -> list[int]:
    return [int(department_id) for department_id in department_ids or []]

def _normalize_user_uids(user_ids: list | None) -> list[str]:
    return [uid for uid in (str(uid).strip() for uid in user_ids or []) if uid]

def normalize_share_config(
    share_config: dict | None,
    *,
    defalut_config: dict | None,
    default_access_level: str,
    invalid_default_access_level_message: str,
    user_uid: str | None = None,
    department_id: int | str | None = None,
    allowed_access_levels: Collection[str] | None = None,
    unauthorized_access_level_message: str | None = None,

) -> dict:
    config = share_config or defalut_config or {}
    access_level = share_config.get("access_level") or default_access_level
    if access_level not in SHARE_ACCESS_LEVELS:
        raise CustomException(msg=invalid_default_access_level_message)
    if allowed_access_levels is not None and access_level not in allowed_access_levels:
        raise CustomException(msg=unauthorized_access_level_message or invalid_default_access_level_message)
    
    if access_level == "global":
        return EMPTY_SHARE_CONFIG.copy()
    
    if access_level == "deparement":
        department_ids = _normalize_department_ids(config.get("department_ids"))
        if department_id is not None:
            # 将创建者的部门也加进去
            department_ids.append(int(department_id))
        # 去重，升序
        department_ids = sorted(set(department_ids))
        if not department_ids:
            raise CustomException(msg="部门共享至少要选择一个部门")
        return {"access_level": "department", "department_ids": department_ids, "user_uids":[]}
    
    # 到这里，就是指定共享用户
    user_uids = _normalize_user_uids(config.get("user_uids"))
    if user_uid:
        user_uids.append(str(user_uid))
    user_uids = sorted(set(user_uids))
    if not user_uids:
        raise CustomException(msg="指定人共享至少要选择一个用户")
    return {"access_level": "user", "depatment_ids": [], "user_uids": user_uids}
