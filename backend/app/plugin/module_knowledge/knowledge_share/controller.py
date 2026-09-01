# -*- coding: utf-8 -*-

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse

from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.logger import logger

from .service import KnowledgeShareService
from .schema import KnowledgeShareSaveSchema

KnowledgeShareRouter = APIRouter(prefix="/knowledge_share", tags=["知识库共享权限"])


@KnowledgeShareRouter.get(
    "/{kb_id}",
    summary="获取知识库共享配置",
    description="获取知识库共享配置（读 + 管理）",
)
async def get_knowledge_share_controller(
    kb_id: int = Path(..., description="知识库主键ID"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_share:knowledge_share:query"]))
) -> JSONResponse:
    """
    获取知识库共享配置接口

    参数:
    - kb_id: int - 知识库主键ID
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 包含读/管理两个 scope 的共享配置
    """
    result_dict = await KnowledgeShareService.get_share_service(auth=auth, kb_id=kb_id)
    logger.info(f"获取知识库共享配置成功 kb_id={kb_id}")
    return SuccessResponse(data=result_dict, msg="获取知识库共享配置成功")


@KnowledgeShareRouter.put(
    "/{kb_id}",
    summary="保存知识库共享配置",
    description="保存知识库共享配置（读 + 管理）",
)
async def save_knowledge_share_controller(
    data: KnowledgeShareSaveSchema, kb_id: int = Path(..., description="知识库主键ID"), auth: AuthSchema = Depends(AuthPermission(["module_knowledge_share:knowledge_share:update"]))
) -> JSONResponse:
    """
    保存知识库共享配置接口

    参数:
    - kb_id: int - 知识库主键ID
    - data: KnowledgeShareSaveSchema - 读/管理两个 scope 的共享配置
    - auth: AuthSchema - 认证信息

    返回:
    - JSONResponse - 保存后的共享配置
    """
    result_dict = await KnowledgeShareService.save_share_service(auth=auth, kb_id=kb_id, data=data)
    logger.info(f"保存知识库共享配置成功 kb_id={kb_id}")
    return SuccessResponse(data=result_dict, msg="保存知识库共享配置成功")
