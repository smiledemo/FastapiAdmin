"""Tenant-scoped indicator registry and immutable published definitions."""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from ..access import METRIC_BATCH_REVIEW, METRIC_COLLECT, METRIC_DEFINE, METRIC_PUBLISH, METRIC_REPORT, METRIC_REVIEW, METRIC_RUN, utcnow
from ..archive.service import digest
from ..model import Campus, Organisation, Resource
from ..service import FoundationService, public
from .model import MetricDefinition, MetricVersion, MetricVersionEvent
from .schema import NewVersion

SUMMARY = "metric:summary"
PAGE_SIZE = 50
OPERATIONS = (METRIC_DEFINE, METRIC_REVIEW, METRIC_PUBLISH)
OPEN = ("draft", "pending_review", "approved")
VERSION_FIELDS = ("id", "number", "status", "revision", "active", "important", "rollback_from", "created_by", "created_at", "published_at")
ACTION_PERMISSIONS = {
    "submit": METRIC_DEFINE,
    "withdraw": METRIC_DEFINE,
    "discard": METRIC_DEFINE,
    "approve": METRIC_REVIEW,
    "return": METRIC_REVIEW,
    "publish": METRIC_PUBLISH,
}


class MetricService(FoundationService):
    async def setup_grants(self):
        return [grant for grant in await self.grants(METRIC_DEFINE) if grant.effect == "allow" and grant.scope in {"hospital", "department", "campus"}]

    async def options(self):
        grants = await self.setup_grants()
        departments, campuses = [], []
        if grants:
            query = (
                select(DeptModel)
                .join(Organisation, and_(Organisation.tenant_id == DeptModel.tenant_id, Organisation.dept_id == DeptModel.id))
                .where(DeptModel.tenant_id == self.tenant_id, DeptModel.status == 0, DeptModel.is_deleted.is_(False))
                .order_by(DeptModel.id)
            )
            if all(grant.scope == "department" for grant in grants):
                query = query.where(DeptModel.id.in_({grant.scope_id for grant in grants}))
            departments = [public(row, "id", "name") for row in await self.db.scalars(query)]
            campuses = [public(row, "id", "name") for row in await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True)).order_by(Campus.id))]
        return {"can_create": bool(departments), "departments": departments, "campuses": campuses}

    async def people(self, keyword):
        if not await self.setup_grants():
            raise HTTPException(403, "缺少指标编制授权")
        query = select(UserModel).where(UserModel.tenant_id == self.tenant_id, UserModel.status == 0, UserModel.is_deleted.is_(False))
        if keyword:
            query = query.where(or_(UserModel.name.icontains(keyword, autoescape=True), UserModel.username.icontains(keyword, autoescape=True)))
        rows = await self.db.scalars(query.order_by((UserModel.id != self.user_id), UserModel.id).limit(PAGE_SIZE))
        return [public(row, "id", "name", "username") for row in rows]

    def definitions(self):
        return (
            select(MetricDefinition, Resource, DeptModel.name, UserModel.name)
            .join(Resource, and_(Resource.tenant_id == MetricDefinition.tenant_id, Resource.id == MetricDefinition.resource_id))
            .join(DeptModel, and_(DeptModel.tenant_id == Resource.tenant_id, DeptModel.id == Resource.owner_dept_id))
            .join(UserModel, and_(UserModel.tenant_id == MetricDefinition.tenant_id, UserModel.id == MetricDefinition.responsible_id))
            .where(MetricDefinition.tenant_id == self.tenant_id)
        )

    def versions(self, definition_id):
        return select(MetricVersion).where(MetricVersion.tenant_id == self.tenant_id, MetricVersion.definition_id == definition_id)

    def events(self, version_id):
        return select(MetricVersionEvent).where(MetricVersionEvent.tenant_id == self.tenant_id, MetricVersionEvent.version_id == version_id)

    async def staff_scope(self):
        return or_(*[await self.scope_query(action) for action in OPERATIONS])

    async def visibility(self, staff):
        return and_(await self.scope_query(SUMMARY), or_(Resource.state == "published", staff))

    @staticmethod
    def describe(row):
        definition, resource, department, responsible = row[:4]
        return dict(
            public(definition, "id", "code", "resource_id", "responsible_id", "created_at"),
            name=resource.name,
            department_id=resource.owner_dept_id,
            campus_id=resource.campus_id,
            department=department,
            responsible=responsible,
            classification=resource.classification,
        )

    async def catalogue(self, keyword, offset, pending=False):
        staff = await self.staff_scope()
        query = self.definitions().add_columns(staff.label("staff")).where(await self.visibility(staff))
        if keyword:
            query = query.where(or_(MetricDefinition.code.icontains(keyword, autoescape=True), Resource.name.icontains(keyword, autoescape=True)))
        if pending:
            query = query.where(
                or_(
                    and_(await self.scope_query(METRIC_REVIEW), self.versions(MetricDefinition.id).where(MetricVersion.status == "pending_review").exists()),
                    and_(await self.scope_query(METRIC_PUBLISH), self.versions(MetricDefinition.id).where(MetricVersion.status == "approved").exists()),
                )
            )
        rows = (await self.db.execute(query.order_by(MetricDefinition.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        ids = [row[0].id for row in rows[:PAGE_SIZE]]
        versions = await self.db.scalars(
            select(MetricVersion).where(MetricVersion.tenant_id == self.tenant_id, MetricVersion.definition_id.in_(ids), or_(MetricVersion.active, MetricVersion.status.in_(OPEN)))
        )
        active, working = {}, {}
        for version in versions:
            (active if version.active else working)[version.definition_id] = public(version, *VERSION_FIELDS)
        return {
            "items": [dict(self.describe(row), active=active.get(row[0].id), working=working.get(row[0].id) if row.staff else None) for row in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def definition(self, definition_id, action=None, *, lock=False):
        staff = await self.staff_scope()
        query = self.definitions().add_columns(staff.label("staff")).where(MetricDefinition.id == definition_id, await self.visibility(staff))
        if action is not None:
            query = query.where(await self.scope_query(action))
        if lock:
            query = query.with_for_update(of=MetricDefinition).execution_options(populate_existing=True)
        row = (await self.db.execute(query)).one_or_none()
        if row is None or (lock and (not await self.authorize(SUMMARY, row[1].id) or not await self.authorize(action, row[1].id))):
            raise HTTPException(404, "未找到可操作的指标")
        return row

    async def version(self, definition_id, version_id, staff=False):
        query = self.versions(definition_id).where(MetricVersion.id == version_id)
        if not staff:
            query = query.where(MetricVersion.status == "published")
        row = await self.db.scalar(query.execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "未找到可查看的口径版本")
        return row

    async def detail(self, definition_id, offset):
        row = await self.definition(definition_id)
        versions = self.versions(definition_id)
        if not row.staff:
            versions = versions.where(MetricVersion.status == "published")
        page = (await self.db.scalars(versions.order_by(MetricVersion.number.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        active = await self.db.scalar(self.versions(definition_id).where(MetricVersion.active.is_(True)))
        working = await self.db.scalar(self.versions(definition_id).where(MetricVersion.status.in_(OPEN))) if row.staff else None
        campus = await self.db.scalar(select(Campus.name).where(Campus.tenant_id == self.tenant_id, Campus.id == row[1].campus_id)) if row[1].campus_id else None
        return dict(
            self.describe(row),
            campus=campus,
            versions=[public(version, *VERSION_FIELDS) for version in page[:PAGE_SIZE]],
            has_more=len(page) > PAGE_SIZE,
            active=public(active, *VERSION_FIELDS) if active else None,
            working=public(working, *VERSION_FIELDS) if working else None,
            can_define=await self.authorize(METRIC_DEFINE, row[1].id),
            can_work_batches=active is not None and any([await self.authorize(action, row[1].id) for action in (METRIC_COLLECT, METRIC_REPORT, METRIC_BATCH_REVIEW)]),
            can_run=active is not None and await self.authorize(METRIC_RUN, row[1].id),
        )

    async def verify_independence(self, row):
        events = self.events(row.id)
        participants = set(await self.db.scalars(events.with_only_columns(MetricVersionEvent.actor_id).where(MetricVersionEvent.action.in_(("edit", "submit")))))
        reviewers = set(
            await self.db.scalars(events.with_only_columns(MetricVersionEvent.actor_id).where(MetricVersionEvent.action == "approve", MetricVersionEvent.revision > (row.submission_revision or 0)))
        )
        return self.user_id not in participants | {row.created_by}, reviewers

    async def permitted(self, row, resource_id):
        if row.status not in OPEN:
            return []
        actions = []
        if await self.authorize(METRIC_DEFINE, resource_id):
            actions.append("discard")
            if row.status == "draft":
                actions.append("submit")
                if not row.rollback_from:
                    actions.append("edit")
            else:
                actions.append("withdraw")
        if row.status == "pending_review" and await self.authorize(METRIC_REVIEW, resource_id):
            independent, reviewers = await self.verify_independence(row)
            if independent and self.user_id not in reviewers:
                actions += ["approve", "return"]
        if row.status == "approved" and await self.authorize(METRIC_PUBLISH, resource_id):
            independent, _ = await self.verify_independence(row)
            if independent:
                actions.append("publish")
        return actions

    async def read_version(self, definition_id, version_id, offset):
        definition = await self.definition(definition_id)
        row = await self.version(definition_id, version_id, definition.staff)
        result = dict(public(row, *VERSION_FIELDS), formula=row.formula, reason=row.reason, actions=[])
        if definition.staff:
            events = (
                await self.db.execute(
                    self.events(row.id)
                    .add_columns(UserModel.name)
                    .join(UserModel, and_(UserModel.tenant_id == MetricVersionEvent.tenant_id, UserModel.id == MetricVersionEvent.actor_id))
                    .order_by(MetricVersionEvent.revision.desc())
                    .offset(offset)
                    .limit(PAGE_SIZE + 1)
                )
            ).all()
            result.update(
                actions=await self.permitted(row, definition[1].id),
                events=[dict(public(event, "revision", "action", "actor_id", "occurred_at", "reason"), actor=name) for event, name in events[:PAGE_SIZE]],
                has_more=len(events) > PAGE_SIZE,
            )
        return result

    def add_event(self, row, action, reason, *, key=None, fingerprint=None):
        event = MetricVersionEvent(
            tenant_id=self.tenant_id,
            version_id=row.id,
            revision=row.revision,
            action=action,
            reason=reason,
            actor_id=self.user_id,
            occurred_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(event)
        self.audit("metric.definition." + action, row.definition_id, version_id=row.id, revision=row.revision, reason=reason)

    async def add_version(self, definition_id, number, data, key, fingerprint, *, rollback_from=None, important=False):
        row = MetricVersion(
            tenant_id=self.tenant_id,
            definition_id=definition_id,
            number=number,
            status="draft",
            revision=0,
            active=False,
            formula=data.formula.model_dump(mode="json"),
            reason=data.reason,
            important=important or data.important,
            rollback_from=rollback_from,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.add_event(row, "rollback" if rollback_from else "create", data.reason)
        return row

    async def create(self, data, key):
        if not await self.setup_grants():
            raise HTTPException(403, "缺少创建指标的编制授权")
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(select(MetricDefinition).where(MetricDefinition.tenant_id == self.tenant_id, MetricDefinition.created_by == self.user_id, MetricDefinition.request_key == key))
        if prior:
            await self.definition(prior.id, METRIC_DEFINE)
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一项指标")
            return {"id": prior.id}
        code = data.code.upper()
        if await self.db.scalar(select(MetricDefinition.id).where(MetricDefinition.tenant_id == self.tenant_id, MetricDefinition.code == code)):
            raise HTTPException(409, "该指标编码已存在")
        await self.department(data.department_id)
        await self.user(data.responsible_id)
        if data.campus_id:
            await self.scoped(Campus, data.campus_id, Campus.active.is_(True))
        resource = Resource(
            tenant_id=self.tenant_id,
            key=uuid4().hex,
            kind="metric",
            name=data.name,
            owner_dept_id=data.department_id,
            campus_id=data.campus_id,
            classification=data.classification,
            state="draft",
            created_by=self.user_id,
        )
        self.db.add(resource)
        await self.flush()
        if not await self.authorize(METRIC_DEFINE, resource.id) or not await self.authorize(SUMMARY, resource.id):
            raise HTTPException(403, "归口科室、院区或密级超出指标编制授权")
        row = MetricDefinition(
            tenant_id=self.tenant_id,
            resource_id=resource.id,
            code=code,
            responsible_id=data.responsible_id,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        await self.add_version(row.id, 1, data, key, fingerprint, important=resource.classification == 2)
        return {"id": row.id}

    async def next_version(self, definition_id, data, key, *, rollback=None):
        _, resource, *_ = await self.definition(definition_id, METRIC_DEFINE, lock=True)
        fingerprint = digest({"draft": data.model_dump(mode="json") if data else None, "rollback": rollback.model_dump(mode="json") if rollback else None})
        versions = self.versions(definition_id)
        prior = await self.db.scalar(versions.where(MetricVersion.created_by == self.user_id, MetricVersion.request_key == key))
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一份口径")
            return public(prior, *VERSION_FIELDS)
        head = await self.db.scalar(versions.order_by(MetricVersion.number.desc()).limit(1))
        if head.status in OPEN:
            raise HTTPException(409, "已有待办理版本，请先处理")
        active = await self.db.scalar(versions.where(MetricVersion.active.is_(True)))
        if rollback:
            historical = await self.version(definition_id, rollback.version_id)
            if historical.active:
                raise HTTPException(409, "该口径已是当前版本")
            data = NewVersion(formula=historical.formula, reason=rollback.reason, important=True)
        important = resource.classification == 2 or (active is not None and active.formula != data.formula.model_dump(mode="json"))
        row = await self.add_version(definition_id, head.number + 1, data, key, fingerprint, important=important, rollback_from=rollback.version_id if rollback else None)
        return public(row, *VERSION_FIELDS)

    async def prior_event(self, row, key, fingerprint):
        prior = await self.db.scalar(self.events(row.id).where(MetricVersionEvent.actor_id == self.user_id, MetricVersionEvent.request_key == key))
        if prior and prior.request_digest != fingerprint:
            raise HTTPException(409, "幂等键已用于另一项操作")
        return prior

    async def edit(self, definition_id, version_id, data, key):
        _, resource, *_ = await self.definition(definition_id, METRIC_DEFINE, lock=True)
        row = await self.version(definition_id, version_id, staff=True)
        fingerprint = digest({"edit": data.model_dump(mode="json")})
        if await self.prior_event(row, key, fingerprint):
            return public(row, *VERSION_FIELDS)
        if row.status != "draft" or row.rollback_from or row.revision != data.revision:
            raise HTTPException(409, "仅可编辑当前修订的普通草稿")
        body = data.formula.model_dump(mode="json")
        active = await self.db.scalar(self.versions(definition_id).where(MetricVersion.active.is_(True)))
        row.important = row.important or data.important or bool(active and active.formula != body) or resource.classification == 2
        row.formula, row.reason = body, data.reason
        row.revision += 1
        self.add_event(row, "edit", data.reason, key=key, fingerprint=fingerprint)
        return public(row, *VERSION_FIELDS)

    async def workflow(self, definition_id, version_id, data, key):
        _, resource, *_ = await self.definition(definition_id, ACTION_PERMISSIONS[data.action], lock=True)
        row = await self.version(definition_id, version_id, staff=True)
        fingerprint = digest({"action": data.model_dump(mode="json")})
        if await self.prior_event(row, key, fingerprint):
            return public(row, *VERSION_FIELDS)
        if row.revision != data.revision or data.action not in await self.permitted(row, resource.id):
            raise HTTPException(409, "当前口径状态、修订或独立复核条件不允许此操作")
        row.revision += 1
        match data.action:
            case "submit":
                row.status, row.submission_revision = "pending_review", row.revision
            case "approve":
                _, reviewers = await self.verify_independence(row)
                if not row.important or reviewers:
                    row.status = "approved"
            case "return" | "withdraw":
                row.status, row.submission_revision = "draft", None
            case "discard":
                row.status, row.submission_revision = "discarded", None
            case "publish":
                previous = await self.db.scalar(self.versions(definition_id).where(MetricVersion.active.is_(True)))
                if previous:
                    previous.active = False
                    await self.flush()
                row.status, row.active, row.published_at = "published", True, utcnow()
                resource.state = "published"
        self.add_event(row, data.action, data.reason, key=key, fingerprint=fingerprint)
        return public(row, *VERSION_FIELDS)
