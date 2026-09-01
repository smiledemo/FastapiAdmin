# -*- coding: utf-8 -*-

from pydantic import BaseModel, Field
from app.core.base_schema import BaseSchema, UserBySchema


class KnowledgeShareScopeSchema(BaseModel):
    """单个 scope 的共享配置（对外聚合形式，存储层已规范化为逐行）"""

    access_level: str = Field(default="global", description="共享等级: global/custom/department/user/mixed")
    department_ids: list[int] = Field(default_factory=list, description="部门ID列表")
    user_uids: list[str] = Field(default_factory=list, description="用户标识列表")


class KnowledgeShareSaveSchema(BaseModel):
    """保存知识库共享配置（读 + 管理）"""

    read: KnowledgeShareScopeSchema = Field(default_factory=KnowledgeShareScopeSchema, description="读权限范围")
    manage: KnowledgeShareScopeSchema = Field(default_factory=KnowledgeShareScopeSchema, description="管理权限范围")


class KnowledgeShareRowOutSchema(BaseSchema, UserBySchema):
    """单行共享权限响应模型（规范化存储的逐行记录）"""

    model_config = dict(BaseSchema.model_config, from_attributes=True)

    kb_id: int = Field(..., description="知识库主键ID")
    scope: str = Field(..., description="权限范围: read/manage")
    access_level: str = Field(default="global", description="共享等级")
    dept_id: int | None = Field(default=None, description="共享部门ID")
    user_uid: str | None = Field(default=None, description="共享用户标识")
