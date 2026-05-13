from fastapi import APIRouter

from app.core.router_class import OperationLogRoute
from app.common.response import ResponseSchema, SuccessResponse


ModelProviderRouter = APIRouter(route_class=OperationLogRoute, prefix="/model-provider", tags=["模型管理"])

@ModelProviderRouter.get(
    "/list",
    summary="查询模型提供商列表",
    description="查询模型提供商列表，分页",
    response_model=ResponseSchema[dict]
)
