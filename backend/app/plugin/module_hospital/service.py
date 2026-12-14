from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.role.model import RoleModel
from app.api.v1.module_system.user.model import UserModel, UserRolesModel
from app.core.request_context import get_correlation_id

from .access import AUDIT, MANAGE, MANAGEMENT_ACTIONS, NAVIGATION_ROLE, HospitalAccessService, active_hospital, utcnow
from .model import Appointment, Audit, BusinessUnit, Campus, Grant, GrantRequest, HospitalRole, Organisation, Resource, UnitDepartment
from .schema import AppointmentInput, CampusInput, DepartmentInput, DepartmentUpdate, EffectiveInput, GrantDecisionInput, GrantInput, GrantRequestInput, UnitInput


def public(row, *fields):
    values = {}
    for field in fields:
        value = getattr(row, field)
        values[field] = value.replace(tzinfo=UTC).isoformat() if isinstance(value, datetime) else value
    return values


def effective_window(data: EffectiveInput):
    now = utcnow()
    start = data.starts_at or now
    if data.ends_at is not None and data.ends_at <= max(start, now):
        raise HTTPException(422, "失效时间须晚于生效时间和当前时间")
    return start, data.ends_at


class FoundationService(HospitalAccessService):
    async def require(self, action):
        if not await self.can_manage(action):
            raise HTTPException(403, "缺少本医院对应的管理授权")

    async def scoped(self, model, row_id, *filters):
        row = await self.db.scalar(
            select(model).where(
                model.tenant_id == self.tenant_id,
                model.id == row_id,
                *filters,
            )
        )
        if row is None:
            raise HTTPException(404, "本医院范围内不存在该对象")
        return row

    async def department(self, dept_id):
        department = await self.scoped(DeptModel, dept_id, DeptModel.is_deleted.is_(False), DeptModel.status == 0)
        if not await self.db.scalar(
            select(Organisation.id).where(
                Organisation.tenant_id == self.tenant_id,
                Organisation.dept_id == dept_id,
            )
        ):
            raise HTTPException(404, "未登记为医院组织")
        return department

    async def user(self, user_id):
        return await self.scoped(UserModel, user_id, UserModel.is_deleted.is_(False), UserModel.status == 0)

    async def enable_workspace(self, user_id: int):
        await self.db.execute(
            select(UserModel.id)
            .where(
                UserModel.id == user_id,
                UserModel.tenant_id == self.tenant_id,
            )
            .with_for_update()
        )
        role_id = await self.db.scalar(
            select(RoleModel.id).where(
                RoleModel.tenant_id == self.tenant_id,
                RoleModel.code == NAVIGATION_ROLE,
                RoleModel.status == 0,
                RoleModel.is_deleted.is_(False),
            )
        )
        if role_id and await self.db.get(UserRolesModel, (user_id, role_id)) is None:
            self.db.add(UserRolesModel(user_id=user_id, role_id=role_id))

    def audit(self, action, target_id, **details):
        if correlation_id := get_correlation_id():
            details["request_id"] = correlation_id[:128]
        self.db.add(Audit(tenant_id=self.tenant_id, actor_id=self.user_id, action=action, target_id=target_id, details=details, occurred_at=utcnow()))

    async def flush(self):
        try:
            await self.db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "编码已存在或对象关系已变化") from exc

    async def overview(self):
        await self.require(MANAGE)
        campuses = await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id).order_by(Campus.id))
        departments = await self.db.execute(
            select(DeptModel, Organisation.kind)
            .join(Organisation, Organisation.dept_id == DeptModel.id)
            .where(DeptModel.tenant_id == self.tenant_id, Organisation.tenant_id == self.tenant_id, DeptModel.is_deleted.is_(False))
            .order_by(DeptModel.id)
        )
        units = await self.db.scalars(
            select(BusinessUnit)
            .where(
                BusinessUnit.tenant_id == self.tenant_id,
            )
            .order_by(BusinessUnit.id)
        )
        links = {}
        for link in await self.db.scalars(select(UnitDepartment).where(UnitDepartment.tenant_id == self.tenant_id)):
            links.setdefault(link.unit_id, []).append(link.dept_id)
        roles = await self.db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == self.tenant_id))
        return {
            "campuses": [public(r, "id", "code", "name", "active") for r in campuses],
            "departments": [dict(public(r, "id", "code", "name", "parent_id", "status"), kind=kind) for r, kind in departments],
            "units": [dict(public(r, "id", "code", "name", "kind", "campus_id"), department_ids=links.get(r.id, [])) for r in units],
            "roles": [public(r, "id", "code", "name", "actions") for r in roles],
        }

    async def people(self, keyword, offset):
        await self.require(MANAGE)
        return await self.eligible_people(keyword, offset)

    async def eligible_people(self, keyword, offset):
        rows = await self.db.scalars(
            select(UserModel)
            .where(
                UserModel.tenant_id == self.tenant_id,
                UserModel.is_deleted.is_(False),
                UserModel.status == 0,
                UserModel.username.contains(keyword, autoescape=True) | UserModel.name.contains(keyword, autoescape=True),
            )
            .order_by(UserModel.id)
            .offset(offset)
            .limit(30)
        )
        return [public(r, "id", "username", "name") for r in rows]

    async def appointments(self, user_id):
        await self.require(MANAGE)
        await self.scoped(UserModel, user_id)
        rows = await self.db.scalars(
            select(Appointment)
            .where(
                Appointment.tenant_id == self.tenant_id,
                Appointment.user_id == user_id,
            )
            .order_by(Appointment.id.desc())
        )
        return [public(r, "id", "dept_id", "campus_id", "post", "is_primary", "starts_at", "ends_at", "revoked_at") for r in rows]

    async def bindings(self, user_id):
        await self.require(MANAGE)
        await self.scoped(UserModel, user_id)
        rows = await self.db.scalars(
            select(Grant)
            .where(
                Grant.tenant_id == self.tenant_id,
                Grant.user_id == user_id,
            )
            .order_by(Grant.id.desc())
        )
        return [public(r, "id", "role_id", "action", "appointment_id", "scope", "scope_id", "effect", "max_classification", "reason", "starts_at", "ends_at", "revoked_at") for r in rows]

    async def create_campus(self, data: CampusInput):
        await self.require(MANAGE)
        row = Campus(tenant_id=self.tenant_id, **data.model_dump())
        self.db.add(row)
        await self.flush()
        self.audit("campus.create", row.id, code=row.code)
        return row.id

    async def create_department(self, data: DepartmentInput):
        await self.require(MANAGE)
        await self.lock_department_tree()
        if data.parent_id is not None:
            await self.department(data.parent_id)
        elif data.kind != "hospital":
            raise HTTPException(422, "科室须指定上级组织")
        if data.kind == "hospital" and (
            data.parent_id is not None or await self.db.scalar(select(Organisation.id).where(Organisation.tenant_id == self.tenant_id, Organisation.kind == "hospital").limit(1))
        ):
            raise HTTPException(422, "一个租户只能有一个医院根组织")
        dept = DeptModel(tenant_id=self.tenant_id, created_id=self.user_id, status=0, **data.model_dump(exclude={"kind"}))
        self.db.add(dept)
        await self.flush()
        self.db.add(Organisation(tenant_id=self.tenant_id, dept_id=dept.id, kind=data.kind))
        self.audit("department.create", dept.id, after=public(dept, "code", "name", "parent_id"), kind=data.kind)
        return dept.id

    async def lock_department_tree(self):
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())

    async def update_department(self, dept_id: int, data: DepartmentUpdate):
        await self.require(MANAGE)
        await self.lock_department_tree()
        dept = await self.department(dept_id)
        kind = await self.db.scalar(
            select(Organisation.kind).where(
                Organisation.tenant_id == self.tenant_id,
                Organisation.dept_id == dept_id,
            )
        )
        if (kind == "hospital") != (data.parent_id is None):
            raise HTTPException(422, "根组织不设上级，其他组织必须指定上级")
        visited = {dept_id}
        parent_id = data.parent_id
        while parent_id is not None:
            if parent_id in visited:
                raise HTTPException(422, "组织关系不能形成环路")
            visited.add(parent_id)
            parent_id = (await self.department(parent_id)).parent_id
        before = public(dept, "code", "name", "parent_id")
        dept.name = data.name
        dept.parent_id = data.parent_id
        dept.updated_id = self.user_id
        after = public(dept, "code", "name", "parent_id")
        if before != after:
            self.audit("department.update", dept_id, before=before, after=after, kind=kind)

    async def create_unit(self, data: UnitInput):
        await self.require(MANAGE)
        if data.campus_id is not None:
            await self.scoped(Campus, data.campus_id, Campus.active.is_(True))
        department_ids = sorted(set(data.department_ids))
        for dept_id in department_ids:
            await self.department(dept_id)
        row = BusinessUnit(tenant_id=self.tenant_id, **data.model_dump(exclude={"department_ids"}))
        self.db.add(row)
        await self.flush()
        self.db.add_all(UnitDepartment(tenant_id=self.tenant_id, unit_id=row.id, dept_id=dept_id) for dept_id in department_ids)
        self.audit("unit.create", row.id, code=row.code, department_ids=department_ids)
        return row.id

    async def create_appointment(self, data: AppointmentInput):
        await self.require(MANAGE)
        await self.user(data.user_id)
        await self.department(data.dept_id)
        if data.campus_id is not None:
            await self.scoped(Campus, data.campus_id, Campus.active.is_(True))
        start, end = effective_window(data)
        if data.is_primary:
            await self.db.execute(
                select(UserModel.id)
                .where(
                    UserModel.id == data.user_id,
                    UserModel.tenant_id == self.tenant_id,
                )
                .with_for_update()
            )
            primary = select(Appointment.id).where(
                Appointment.tenant_id == self.tenant_id,
                Appointment.user_id == data.user_id,
                Appointment.is_primary.is_(True),
                Appointment.revoked_at.is_(None),
                or_(Appointment.ends_at.is_(None), Appointment.ends_at > start),
            )
            if end is not None:
                primary = primary.where(Appointment.starts_at < end)
            if await self.db.scalar(primary.limit(1)):
                raise HTTPException(409, "当前时段已有主职，请先结束原主职")
        row = Appointment(tenant_id=self.tenant_id, starts_at=start, ends_at=end, **data.model_dump(exclude={"starts_at", "ends_at"}))
        self.db.add(row)
        await self.flush()
        self.audit("appointment.create", row.id, user_id=row.user_id, dept_id=row.dept_id)
        await self.enable_workspace(row.user_id)
        return row.id

    async def create_grant(self, data: GrantInput, *, action: str | None = None):
        await self.require(MANAGE)
        await self.user(data.user_id)
        if data.user_id == self.user_id:
            raise HTTPException(403, "不能为自己新增授权")
        role = await self.scoped(HospitalRole, data.role_id)
        if action is not None and action not in role.actions:
            raise HTTPException(409, "角色未配置申请的操作")
        if set(role.actions) & {MANAGE, AUDIT}:
            raise HTTPException(403, "权限管理与审计岗位由部署管理员单独初始化")
        if MANAGEMENT_ACTIONS.intersection(role.actions) and data.scope != "hospital":
            raise HTTPException(422, "院级管理岗位须使用全院范围授权")
        if role.code == "external_expert" and data.effect == "allow" and (data.scope != "resource" or data.ends_at is None):
            raise HTTPException(422, "评审专家须使用限时的指定资源授权")
        if data.scope == "department":
            await self.department(data.scope_id)
        elif data.scope == "campus":
            await self.scoped(Campus, data.scope_id, Campus.active.is_(True))
        elif data.scope == "resource":
            await self.scoped(Resource, data.scope_id)
        if data.appointment_id is not None:
            appointment = await self.scoped(Appointment, data.appointment_id, Appointment.user_id == data.user_id, Appointment.revoked_at.is_(None))
            if data.scope == "department" and data.scope_id != appointment.dept_id:
                raise HTTPException(422, "部门授权范围须匹配绑定的任职")
            if data.scope == "campus" and data.scope_id != appointment.campus_id:
                raise HTTPException(422, "院区授权范围须匹配绑定的任职")
        start, end = effective_window(data)
        row = Grant(tenant_id=self.tenant_id, action=action, starts_at=start, ends_at=end, **data.model_dump(exclude={"starts_at", "ends_at"}))
        self.db.add(row)
        await self.flush()
        self.audit("grant.create", row.id, user_id=row.user_id, role_id=row.role_id, scope=row.scope, scope_id=row.scope_id, effect=row.effect, reason=row.reason, operation=action)
        if row.effect == "allow":
            await self.enable_workspace(row.user_id)
        return row.id

    async def requestable_resource(self, resource_id: int, requester_id: int):
        access = HospitalAccessService(self.db, self.tenant_id, requester_id)
        resource = await self.db.scalar(
            select(Resource)
            .where(
                Resource.id == resource_id,
                await access.scope_query("archive:view"),
                Resource.state.in_(("published", "frozen")),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if resource is None:
            raise HTTPException(404, "没有可申请的档案版本")
        # Authorization may have changed while awaiting the row lock.
        if not await access.authorize("archive:view", resource.id):
            raise HTTPException(404, "没有可申请的档案版本")
        return resource, access

    async def submit_grant_request(self, data: GrantRequestInput):
        resource, access = await self.requestable_resource(data.resource_id, self.user_id)
        now = utcnow()
        ends_at = data.ends_at.astimezone(UTC).replace(tzinfo=None)
        if ends_at <= now:
            raise HTTPException(422, "授权截止时间须晚于当前时间")
        if await access.authorize(data.action, resource.id):
            raise HTTPException(409, "已有该操作的有效授权")
        existing = await self.db.scalar(
            select(GrantRequest).where(
                GrantRequest.tenant_id == self.tenant_id,
                GrantRequest.user_id == self.user_id,
                GrantRequest.resource_id == resource.id,
                GrantRequest.action == data.action,
                GrantRequest.status == "pending",
                GrantRequest.ends_at > now,
            )
        )
        if existing is not None:
            if (existing.reason, existing.ends_at) == (data.reason, ends_at):
                return existing.id
            raise HTTPException(409, "已有同一档案和操作的待审申请")
        row = GrantRequest(
            tenant_id=self.tenant_id, user_id=self.user_id, resource_id=resource.id,
            action=data.action, reason=data.reason, ends_at=ends_at, created_at=now,
        )
        self.db.add(row)
        await self.flush()
        self.audit("grant_request.submit", row.id, resource_id=row.resource_id, operation=row.action)
        return row.id

    async def grant_requests(self, offset: int):
        now = utcnow()
        query = (
            select(GrantRequest)
            .join(TenantModel, TenantModel.id == GrantRequest.tenant_id)
            .where(GrantRequest.tenant_id == self.tenant_id, active_hospital(now))
        )
        if not await self.can_manage(MANAGE):
            query = query.where(GrantRequest.user_id == self.user_id)
        rows = await self.db.scalars(query.order_by(GrantRequest.id.desc()).offset(offset).limit(50))
        return [
            dict(
                public(row, "id", "user_id", "resource_id", "action", "reason", "created_at", "ends_at", "decided_at", "decision_reason", "grant_id"),
                status="expired" if row.status == "pending" and row.ends_at <= now else row.status,
            )
            for row in rows
        ]

    async def decide_grant_request(self, request_id: int, data: GrantDecisionInput):
        await self.require(MANAGE)
        query = select(GrantRequest).where(GrantRequest.id == request_id, GrantRequest.tenant_id == self.tenant_id)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "未找到授权申请")
        if row.user_id == self.user_id:
            raise HTTPException(403, "不能处理自己的申请")
        if row.status != "pending" or row.ends_at <= utcnow():
            raise HTTPException(409, "申请已处理或到期")
        if data.decision == "approve":
            # Archive voiding and approval take the resource lock before request rows.
            resource, access = await self.requestable_resource(row.resource_id, row.user_id)
        row = await self.db.scalar(query.with_for_update().execution_options(populate_existing=True))
        if row is None or row.status != "pending" or row.ends_at <= utcnow():
            raise HTTPException(409, "申请已处理或到期")
        if data.decision == "approve":
            if await access.authorize(row.action, resource.id):
                raise HTTPException(409, "申请人已有该操作的有效授权")
            role_id = await self.db.scalar(
                select(HospitalRole.id).where(
                    HospitalRole.tenant_id == self.tenant_id,
                    HospitalRole.code == "archive_reviewer",
                )
            )
            if role_id is None:
                raise HTTPException(409, "医院缺少档案审核员角色配置")
            row.grant_id = await self.create_grant(
                GrantInput(
                    user_id=row.user_id, role_id=role_id, scope="resource", scope_id=resource.id,
                    ends_at=row.ends_at.replace(tzinfo=UTC), max_classification=resource.classification, reason=data.reason,
                ),
                action=row.action,
            )
            if not await access.authorize(row.action, resource.id):
                raise HTTPException(409, "现行权限策略禁止该操作，无法批准")
        row.status = "approved" if data.decision == "approve" else "rejected"
        row.decided_at = utcnow()
        row.decided_by = self.user_id
        row.decision_reason = data.reason
        self.audit("grant_request.decision", row.id, result=row.status, resource_id=row.resource_id, grant_id=row.grant_id)
        return row.grant_id

    async def revoke(self, model, row_id, reason):
        await self.require(MANAGE)
        row = await self.db.scalar(
            select(model)
            .where(
                model.tenant_id == self.tenant_id,
                model.id == row_id,
            )
            .with_for_update()
        )
        if row is None:
            raise HTTPException(404, "本医院范围内不存在该对象")
        if isinstance(row, Grant):
            role = await self.scoped(HospitalRole, row.role_id)
            if set(role.actions) & {MANAGE, AUDIT}:
                raise HTTPException(403, "权限管理与审计岗位由部署管理员回收")
        if row.revoked_at is None:
            row.revoked_at = utcnow()
            self.audit(f"{'grant' if isinstance(row, Grant) else 'appointment'}.revoke", row.id, reason=reason)

    async def audit_log(
        self, offset, *, action=None, actor_id=None, target_id=None, from_at=None, until_at=None,
        before_id=None, limit=50,
    ):
        await self.require(AUDIT)
        if from_at and until_at and from_at >= until_at:
            raise HTTPException(422, "结束时间须晚于起始时间")
        query = select(Audit).where(Audit.tenant_id == self.tenant_id)
        for value, field in ((action, Audit.action), (actor_id, Audit.actor_id), (target_id, Audit.target_id)):
            if value is not None:
                query = query.where(field == value)
        if from_at:
            query = query.where(Audit.occurred_at >= from_at.astimezone(UTC).replace(tzinfo=None))
        if until_at:
            query = query.where(Audit.occurred_at < until_at.astimezone(UTC).replace(tzinfo=None))
        if before_id is not None:
            query = query.where(Audit.id < before_id)
        rows = await self.db.scalars(query.order_by(Audit.id.desc()).offset(offset).limit(limit))
        return [public(r, "id", "actor_id", "action", "target_id", "occurred_at", "details") for r in rows]
