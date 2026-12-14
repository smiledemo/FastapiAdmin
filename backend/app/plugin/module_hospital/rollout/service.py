from datetime import UTC

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from ..access import AUDIT, MANAGE, active_hospital, utcnow
from ..identity_model import HospitalIdentity
from ..model import Appointment, BusinessUnit, Campus, Organisation, UnitDepartment
from ..service import FoundationService, public
from .model import Rollout, RolloutBatch

TRANSITIONS = {
    "train": (("draft",), "trained"),
    "reopen": (("trained", "paused"), "draft"),
    "launch": (("trained",), "active"),
    "pause": (("active",), "paused"),
    "resume": (("paused",), "active"),
    "verify": (("active",), "verified"),
}
PROGRAM_FIELDS = (
    "id", "code", "title", "scope_kind", "scope_id", "scope_name", "status",
    "receiver_id", "created_at", "accepted_at",
)


class RolloutService(FoundationService):
    async def capabilities(self):
        manage = await self.can_manage(MANAGE)
        if manage or await self.can_manage(AUDIT):
            return {"visible": True, "manage": manage}
        return {"visible": bool(await self.db.scalar(self.visible_programs(False).exists().select())), "manage": False}

    def visible_programs(self, oversight):
        statement = select(Rollout).where(Rollout.tenant_id == self.tenant_id)
        if not oversight:
            active_employee = select(UserModel.id).where(UserModel.id == self.user_id, *self.employee_filter()).exists()
            statement = statement.where(
                Rollout.receiver_id == self.user_id, Rollout.status.in_(("handoff", "accepted")), active_employee,
            )
        return statement

    async def list_programs(self, offset):
        oversight = await self.can_manage(MANAGE) or await self.can_manage(AUDIT)
        rows = await self.db.scalars(self.visible_programs(oversight).order_by(Rollout.id.desc()).offset(offset).limit(30))
        return [public(row, *PROGRAM_FIELDS) for row in rows]

    async def targets(self):
        await self.require(MANAGE)
        result = {}
        for kind, model in (("campus", Campus), ("unit", BusinessUnit)):
            query = select(model).where(model.tenant_id == self.tenant_id, model.active.is_(True))
            if kind == "unit":
                query = query.where(BusinessUnit.kind == "center")
            rows = await self.db.scalars(query.order_by(model.name, model.id))
            result[kind] = [public(row, "id", "name", "code") for row in rows]
        return result

    def employee_filter(self):
        excluded = select(HospitalIdentity.id).where(
            HospitalIdentity.tenant_id == self.tenant_id,
            HospitalIdentity.user_id == UserModel.id,
            or_(HospitalIdentity.kind == "expert", HospitalIdentity.revoked_at.is_not(None)),
        ).exists()
        return (
            UserModel.tenant_id == self.tenant_id, UserModel.status == 0, UserModel.is_deleted.is_(False), ~excluded,
            select(TenantModel.id).where(TenantModel.id == self.tenant_id, active_hospital(utcnow())).exists(),
        )

    def appointments_in_scope(self, campus_id):
        now = utcnow()
        statement = select(Appointment.dept_id, UserModel.id.label("user_id"), UserModel.name, UserModel.username).join(
            UserModel, UserModel.id == Appointment.user_id,
        ).where(
            Appointment.tenant_id == self.tenant_id, Appointment.revoked_at.is_(None), Appointment.starts_at <= now,
            or_(Appointment.ends_at.is_(None), Appointment.ends_at > now), *self.employee_filter(),
        )
        if campus_id is not None:
            statement = statement.where(Appointment.campus_id == campus_id)
        else:
            active_campuses = select(Campus.id).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True))
            statement = statement.where(or_(Appointment.campus_id.is_(None), Appointment.campus_id.in_(active_campuses)))
        return statement

    async def scope(self, kind, scope_id):
        departments = select(DeptModel.id, DeptModel.name, DeptModel.code).join(
            Organisation, Organisation.dept_id == DeptModel.id,
        ).where(
            DeptModel.tenant_id == self.tenant_id, Organisation.tenant_id == self.tenant_id,
            DeptModel.status == 0, DeptModel.is_deleted.is_(False),
        )
        if kind == "campus":
            target = await self.scoped(Campus, scope_id, Campus.active.is_(True))
            campus_id = target.id
            staffed = self.appointments_in_scope(campus_id).with_only_columns(Appointment.dept_id)
            linked = select(UnitDepartment.dept_id).join(BusinessUnit, BusinessUnit.id == UnitDepartment.unit_id).where(
                UnitDepartment.tenant_id == self.tenant_id, BusinessUnit.tenant_id == self.tenant_id,
                BusinessUnit.active.is_(True), BusinessUnit.campus_id == campus_id,
            )
            membership = staffed.union(linked)
        else:
            target = await self.scoped(BusinessUnit, scope_id, BusinessUnit.active.is_(True), BusinessUnit.kind == "center")
            campus_id = target.campus_id
            if campus_id is not None:
                await self.scoped(Campus, campus_id, Campus.active.is_(True))
            membership = select(UnitDepartment.dept_id).where(
                UnitDepartment.tenant_id == self.tenant_id, UnitDepartment.unit_id == target.id,
            )
        rows = await self.db.execute(departments.where(DeptModel.id.in_(membership)).order_by(DeptModel.id))
        return target, campus_id, [dict(row._mapping) for row in rows]

    async def create(self, data):
        await self.require(MANAGE)
        target, _, departments = await self.scope(data.scope_kind, data.scope_id)
        all_ids = {dept["id"] for dept in departments}
        if not data.pilot_department_ids < all_ids:
            raise HTTPException(422, "试点科室须属于目标范围，且须保留至少一个待推广科室")
        row = Rollout(
            tenant_id=self.tenant_id, code=data.code, title=data.title, scope_kind=data.scope_kind,
            scope_id=target.id, scope_name=target.name, departments=departments,
            pilot_department_ids=sorted(data.pilot_department_ids), status="planning",
            created_by=self.user_id, created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("rollout.create", row.id, scope_kind=row.scope_kind, scope_id=row.scope_id, department_ids=sorted(all_ids))
        return public(row, *PROGRAM_FIELDS)

    async def program(self, rollout_id, *, lock=False):
        if lock:
            query = select(Rollout).where(Rollout.tenant_id == self.tenant_id).with_for_update().execution_options(populate_existing=True)
        else:
            query = self.visible_programs(await self.can_manage(MANAGE) or await self.can_manage(AUDIT))
        row = await self.db.scalar(query.where(Rollout.id == rollout_id))
        if row is None:
            raise HTTPException(404, "本账号范围内不存在该推广计划")
        return row

    async def batches(self, row):
        return list(await self.db.scalars(select(RolloutBatch).where(
            RolloutBatch.tenant_id == self.tenant_id, RolloutBatch.rollout_id == row.id,
        ).order_by(RolloutBatch.sequence).execution_options(populate_existing=True)))

    async def detail(self, rollout_id):
        row = await self.program(rollout_id)
        oversight = await self.can_manage(MANAGE) or await self.can_manage(AUDIT)
        batches = []
        for batch in await self.batches(row):
            item = public(batch, "id", "sequence", "name", "department_ids", "status", "evidence", "updated_at")
            item["attendee_count"] = len(batch.roster)
            item["roster"] = batch.roster if oversight else []
            batches.append(item)
        return dict(
            public(row, *PROGRAM_FIELDS, "departments", "pilot_department_ids", "handoff"),
            batches=batches, can_accept=row.status == "handoff" and row.receiver_id == self.user_id,
        )

    async def scope_departments(self, kind, scope_id):
        await self.require(MANAGE)
        return (await self.scope(kind, scope_id))[2]

    async def attendees(self, rollout_id, keyword, offset):
        await self.require(MANAGE)
        row = await self.program(rollout_id)
        _, campus_id, current_departments = await self.scope(row.scope_kind, row.scope_id)
        eligible = {dept["id"] for dept in current_departments} & {dept["id"] for dept in row.departments}
        rows = await self.db.execute(self.appointments_in_scope(campus_id).where(
            Appointment.dept_id.in_(eligible),
            UserModel.username.contains(keyword, autoescape=True) | UserModel.name.contains(keyword, autoescape=True),
        ).distinct().order_by(UserModel.id, Appointment.dept_id).offset(offset).limit(50))
        return [dict(record._mapping) for record in rows]

    async def active_roster(self, row, department_ids, user_ids, *, recorded=False):
        _, campus_id, departments = await self.scope(row.scope_kind, row.scope_id)
        if department_ids - {dept["id"] for dept in departments}:
            raise HTTPException(409, "批次科室已不属于当前目标范围")
        roster = {}
        records = await self.db.execute(self.appointments_in_scope(campus_id).where(
            Appointment.dept_id.in_(department_ids), UserModel.id.in_(user_ids),
        ).order_by(UserModel.id, Appointment.dept_id))
        for record in records:
            attendee = roster.setdefault(record.user_id, {
                "user_id": record.user_id, "name": record.name, "department_ids": [],
            })
            if record.dept_id not in attendee["department_ids"]:
                attendee["department_ids"].append(record.dept_id)
        if user_ids != roster.keys() or department_ids != {dept for member in roster.values() for dept in member["department_ids"]}:
            if recorded:
                raise HTTPException(409, "培训名册的任职已变化，请重开培训登记并核对名册")
            raise HTTPException(422, "人员须具备批次范围内的有效任职，每个科室至少登记一人")
        return list(roster.values())

    @staticmethod
    def planning(row):
        if row.status != "planning":
            raise HTTPException(409, "推广计划已进入运维移交流程")

    @staticmethod
    def find_batch(batches, batch_id):
        for batch in batches:
            if batch.id == batch_id:
                return batch
        raise HTTPException(404, "本计划不存在该推广批次")

    async def save_batch(self, rollout_id, data, batch_id=None):
        await self.require(MANAGE)
        row = await self.program(rollout_id, lock=True)
        self.planning(row)
        batches = await self.batches(row)
        if batch_id is None:
            batch = RolloutBatch(tenant_id=self.tenant_id, rollout_id=row.id, sequence=len(batches) + 1, status="draft", evidence={})
            self.db.add(batch)
        else:
            batch = self.find_batch(batches, batch_id)
            if batch.status != "draft":
                raise HTTPException(409, "仅待培训批次可以调整名册和范围")
        pilot_ids = set(row.pilot_department_ids)
        eligible = pilot_ids if batch.sequence == 1 else {dept["id"] for dept in row.departments} - pilot_ids
        if not data.department_ids <= eligible or (batch.sequence == 1 and data.department_ids != pilot_ids):
            raise HTTPException(422, "首批须覆盖全部试点科室，后续批次仅登记推广科室")
        if any(data.department_ids.intersection(other.department_ids) for other in batches if other.id != batch.id):
            raise HTTPException(409, "科室已登记在同一计划的其他批次")
        with self.db.no_autoflush:
            batch.roster = await self.active_roster(row, data.department_ids, data.attendee_ids)
        batch.name = data.name
        batch.department_ids = sorted(data.department_ids)
        batch.updated_at = utcnow()
        await self.flush()
        self.audit("rollout.batch_save", row.id, batch_id=batch.id, department_ids=batch.department_ids, attendee_count=len(batch.roster))
        return public(batch, "id", "sequence", "status")

    async def batch_action(self, rollout_id, batch_id, data):
        await self.require(MANAGE)
        row = await self.program(rollout_id, lock=True)
        self.planning(row)
        batches = await self.batches(row)
        batch = self.find_batch(batches, batch_id)
        expected, status = TRANSITIONS[data.action]
        if batch.status not in expected:
            raise HTTPException(409, "批次状态已变化，请刷新后操作")
        if data.action in ("launch", "resume") and any(item.status != "verified" for item in batches if item.sequence < batch.sequence):
            raise HTTPException(409, "前序批次验收完成后才能启用本批")
        if data.action in ("train", "launch", "resume"):
            roster = await self.active_roster(
                row, set(batch.department_ids), {member["user_id"] for member in batch.roster}, recorded=True,
            )
            if [member["department_ids"] for member in roster] != [member["department_ids"] for member in batch.roster]:
                raise HTTPException(409, "培训名册的任职已变化，请重开培训登记并核对名册")
        batch.status = status
        batch.updated_at = utcnow()
        batch.evidence = dict(batch.evidence)
        if data.action == "reopen":
            for key in ("train", "launch", "pause", "resume"):
                batch.evidence.pop(key, None)
        batch.evidence[data.action] = {"reference": data.reference, "actor_id": self.user_id, "at": batch.updated_at.replace(tzinfo=UTC).isoformat()}
        self.audit("rollout." + data.action, row.id, batch_id=batch.id, reference=data.reference)
        return public(batch, "id", "status")

    async def submit_handoff(self, rollout_id, data):
        await self.require(MANAGE)
        row = await self.program(rollout_id, lock=True)
        self.planning(row)
        batches = await self.batches(row)
        _, _, departments = await self.scope(row.scope_kind, row.scope_id)
        assigned = {dept for batch in batches for dept in batch.department_ids}
        if len(batches) < 2 or any(batch.status != "verified" for batch in batches) or assigned != {dept["id"] for dept in row.departments}:
            raise HTTPException(409, "试点和推广批次须覆盖全部计划科室且全部通过验收")
        if assigned != {dept["id"] for dept in departments}:
            raise HTTPException(409, "目标范围已变化，请按当前科室范围重新登记推广计划")
        if data.receiver_id == self.user_id:
            raise HTTPException(422, "提交人与接收人须使用不同的院内账号")
        receiver = await self.scoped(UserModel, data.receiver_id, *self.employee_filter())
        await self.enable_workspace(receiver.id)
        row.receiver_id = receiver.id
        row.submitted_by = self.user_id
        row.handoff = dict(data.model_dump(exclude={"receiver_id"}), receiver_name=receiver.name,
                           submitted_at=utcnow().replace(tzinfo=UTC).isoformat())
        row.status = "handoff"
        self.audit("rollout.handoff_submit", row.id, receiver_id=receiver.id, evidence=row.handoff)
        return public(row, *PROGRAM_FIELDS)

    async def accept_handoff(self, rollout_id, data):
        await self.program(rollout_id)
        row = await self.program(rollout_id, lock=True)
        if row.status != "handoff":
            raise HTTPException(409, "推广计划当前没有待接收的移交")
        if row.receiver_id != self.user_id or row.submitted_by == self.user_id:
            raise HTTPException(403, "仅指定运维接收人可以确认")
        await self.scoped(UserModel, self.user_id, *self.employee_filter())
        if data.submitted_at != row.handoff["submitted_at"]:
            raise HTTPException(409, "移交材料已更新，请刷新后重新核对")
        row.accepted_at = utcnow()
        row.status = "accepted"
        row.handoff = dict(row.handoff, receipt=data.reference)
        self.audit("rollout.handoff_accept", row.id, reference=data.reference)
        return public(row, *PROGRAM_FIELDS)

    async def withdraw_handoff(self, rollout_id, data):
        await self.require(MANAGE)
        row = await self.program(rollout_id, lock=True)
        if row.status != "handoff":
            raise HTTPException(409, "仅待接收的移交可以撤回")
        self.audit("rollout.handoff_withdraw", row.id, receiver_id=row.receiver_id, reference=data.reference)
        row.status = "planning"
        row.receiver_id = None
        row.submitted_by = None
        row.handoff = None
        return public(row, *PROGRAM_FIELDS)
