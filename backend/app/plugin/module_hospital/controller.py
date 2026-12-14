from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AwareDatetime, PositiveInt
from sqlalchemy import select

from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user

from .access import AUDIT, BUSINESS_ACTIONS, MANAGE
from .archive.model import ArchiveVersion
from .model import Appointment, Grant, Resource
from .schema import AppointmentInput, CampusInput, DepartmentInput, DepartmentUpdate, GrantDecisionInput, GrantInput, GrantRequestInput, RevocationInput, UnitInput
from .service import FoundationService, public

FoundationRouter = APIRouter(prefix="/foundation", tags=["医院组织与权限"])


async def current_service(
    request: Request,
    auth: Annotated[AuthSchema, Depends(get_current_user)],
) -> FoundationService:
    user = auth.get_user()
    session = request.state.ctx.session_info or {}
    if auth.db is None or user is None or auth.tenant_id is None or auth.tenant_id <= 1 or user.id != session.get("user_id") or user.tenant_id != auth.tenant_id:
        raise HTTPException(403, "请使用有效的医院租户账号")
    return FoundationService(auth.db, auth.tenant_id, user.id)


Service = Annotated[FoundationService, Depends(current_service)]
Offset = Annotated[int, Query(ge=0)]


@FoundationRouter.get("/capabilities")
async def capabilities(service: Service):
    return SuccessResponse(data={"manage": await service.can_manage(MANAGE), "audit": await service.can_manage(AUDIT)})


@FoundationRouter.get("/overview")
async def overview(service: Service):
    return SuccessResponse(data=await service.overview())


@FoundationRouter.get("/people")
async def people(service: Service, keyword: Annotated[str, Query(max_length=64)] = "", offset: Offset = 0):
    return SuccessResponse(data=await service.people(keyword, offset))


@FoundationRouter.get("/people/{user_id}/appointments")
async def appointments(user_id: int, service: Service):
    return SuccessResponse(data=await service.appointments(user_id))


@FoundationRouter.get("/people/{user_id}/grants")
async def bindings(user_id: int, service: Service):
    return SuccessResponse(data=await service.bindings(user_id))


@FoundationRouter.post("/campuses")
async def create_campus(data: CampusInput, service: Service):
    return SuccessResponse(data={"id": await service.create_campus(data)})


@FoundationRouter.post("/departments")
async def create_department(data: DepartmentInput, service: Service):
    return SuccessResponse(data={"id": await service.create_department(data)})


@FoundationRouter.patch("/departments/{dept_id}")
async def update_department(dept_id: int, data: DepartmentUpdate, service: Service):
    await service.update_department(dept_id, data)
    return SuccessResponse()


@FoundationRouter.post("/units")
async def create_unit(data: UnitInput, service: Service):
    return SuccessResponse(data={"id": await service.create_unit(data)})


@FoundationRouter.post("/appointments")
async def create_appointment(data: AppointmentInput, service: Service):
    return SuccessResponse(data={"id": await service.create_appointment(data)})


@FoundationRouter.post("/grants")
async def create_grant(data: GrantInput, service: Service):
    return SuccessResponse(data={"id": await service.create_grant(data)})


@FoundationRouter.patch("/appointments/{row_id}/revoke")
async def revoke_appointment(row_id: int, data: RevocationInput, service: Service):
    await service.revoke(Appointment, row_id, data.reason)
    return SuccessResponse()


@FoundationRouter.get("/grant-requests")
async def grant_requests(service: Service, offset: Offset = 0):
    return SuccessResponse(data=await service.grant_requests(offset))


@FoundationRouter.post("/grant-requests")
async def submit_grant_request(data: GrantRequestInput, service: Service):
    return SuccessResponse(data={"id": await service.submit_grant_request(data)})


@FoundationRouter.post("/grant-requests/{request_id}/decision")
async def decide_grant_request(request_id: int, data: GrantDecisionInput, service: Service):
    return SuccessResponse(data={"grant_id": await service.decide_grant_request(request_id, data)})


@FoundationRouter.patch("/grants/{row_id}/revoke")
async def revoke_grant(row_id: int, data: RevocationInput, service: Service):
    await service.revoke(Grant, row_id, data.reason)
    return SuccessResponse()


@FoundationRouter.get("/audit")
async def audit_log(
    service: Service,
    offset: Offset = 0,
    action: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    actor_id: PositiveInt | None = None,
    target_id: PositiveInt | None = None,
    from_at: AwareDatetime | None = None,
    until_at: AwareDatetime | None = None,
):
    rows = await service.audit_log(offset, action=action, actor_id=actor_id, target_id=target_id, from_at=from_at, until_at=until_at)
    response = SuccessResponse(data=rows)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@FoundationRouter.get("/audit/page")
async def audit_page(
    service: Service,
    before_id: PositiveInt | None = None,
    action: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    actor_id: PositiveInt | None = None,
    target_id: PositiveInt | None = None,
    from_at: AwareDatetime | None = None,
    until_at: AwareDatetime | None = None,
):
    rows = await service.audit_log(
        0, action=action, actor_id=actor_id, target_id=target_id, from_at=from_at, until_at=until_at,
        before_id=before_id, limit=51,
    )
    response = SuccessResponse(data={"items": rows[:50], "next_before_id": rows[49]["id"] if len(rows) > 50 else None})
    response.headers["Cache-Control"] = "private, no-store"
    return response


@FoundationRouter.get("/resources")
async def resources(service: Service, action: str = "archive:view", offset: Offset = 0):
    if action not in BUSINESS_ACTIONS:
        raise HTTPException(422, "无法识别的业务操作")
    query = (
        select(Resource, ArchiveVersion.id)
        .outerjoin(ArchiveVersion, (ArchiveVersion.tenant_id == Resource.tenant_id) & (ArchiveVersion.resource_id == Resource.id))
        .where(await service.scope_query(action))
    )
    if action in {"metric:summary", "metric:detail", "metric:export"}:
        query = query.where(Resource.state == "published")
    rows = (await service.db.execute(query.order_by(Resource.id).offset(offset).limit(50))).all()
    data = [
        dict(public(resource, "id", "kind", "name", "owner_dept_id", "campus_id", "classification", "state"), version_id=version_id)
        for resource, version_id in rows
    ]
    service.audit("resource.list", None, operation=action, returned_count=len(data))
    response = SuccessResponse(data=data)
    response.headers["Cache-Control"] = "private, no-store"
    return response
