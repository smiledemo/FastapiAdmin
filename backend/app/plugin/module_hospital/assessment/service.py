import re
from collections import defaultdict
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, case, insert, or_, select
from sqlalchemy.orm import aliased

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from ..access import ASSESS_MANAGE, ASSESS_STANDARD, utcnow
from ..archive.evidence import EvidenceService
from ..archive.evidence_model import EvidenceReference, for_target
from ..archive.model import ArchiveVersion
from ..archive.search import ArchiveSearchService
from ..archive.search_schema import ArchiveSearchInput
from ..archive.service import digest
from ..model import Campus, Organisation, Resource, ResourceCampus
from ..service import public
from .model import AssessmentProject, AssessmentReminder, AssessmentRound, MaterialRequirement, RoundItem, Standard, StandardNode
from .schema import CONCLUSIONS

VIEW = "assessment:view"
EDIT = "assessment:edit"
EVIDENCE_KIND = "assessment_material"
PAGE_SIZE = 50


def page(rows, serialize):
    return {"items": [serialize(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}


def standard_data(row, *, detail=False):
    data = public(row, "id", "business_type", "title", "version", "source_name", "released_at")
    if detail:
        data.update(public(row, "source_sha256", "source_note", "release_note", "diagnostics"))
    return data


def people_ids(roles):
    if not roles:
        return set()
    return {person for person in (roles["primary_id"], roles["reviewer_id"], roles["substitute_id"], *roles["collaborator_ids"]) if person is not None}


def material_row(row):
    return public(row, "id", "title", "choice_group", "valid_from", "valid_until", "campus_id")


class AssessmentService(EvidenceService):
    async def setup_grants(self):
        return [row for row in await self.grants(ASSESS_MANAGE) if row.effect == "allow" and row.scope in {"hospital", "department", "campus"}]

    async def options(self):
        grants = await self.setup_grants()
        departments, campuses = [], []
        if grants:
            query = (
                select(DeptModel)
                .join(Organisation, and_(Organisation.tenant_id == DeptModel.tenant_id, Organisation.dept_id == DeptModel.id))
                .where(DeptModel.tenant_id == self.tenant_id, DeptModel.status == 0, DeptModel.is_deleted.is_(False))
            )
            if not any(grant.scope in {"hospital", "campus"} for grant in grants):
                query = query.where(DeptModel.id.in_({grant.scope_id for grant in grants}))
            departments = [public(row, "id", "name") for row in await self.db.scalars(query.order_by(DeptModel.name))]
            campuses = await self.campus_options()
        return {"can_import": await self.can_manage(ASSESS_STANDARD), "can_create": bool(grants), "departments": departments, "campuses": campuses}

    async def campus_options(self):
        return [public(row, "id", "name") for row in await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True)).order_by(Campus.id))]

    async def lock_tenant(self):
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())

    async def standard_scope(self, business_type):
        query = select(Standard).where(Standard.tenant_id == self.tenant_id, Standard.business_type == business_type)
        if not await self.can_manage(ASSESS_STANDARD) and not await self.setup_grants():
            visible = (
                select(AssessmentProject.standard_id).join(Resource, Resource.id == AssessmentProject.resource_id).where(AssessmentProject.tenant_id == self.tenant_id, await self.scope_query(VIEW))
            )
            query = query.where(Standard.id.in_(visible))
        return query

    async def standards(self, business_type, offset):
        query = await self.standard_scope(business_type)
        rows = list(await self.db.scalars(query.order_by(Standard.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return page(rows, standard_data)

    async def get_standard(self, business_type, standard_id):
        query = await self.standard_scope(business_type)
        row = await self.db.scalar(query.where(Standard.id == standard_id))
        if row is None:
            raise HTTPException(404, "未找到该业务的标准版本")
        return standard_data(row, detail=True)

    async def record_standard(self, business_type, data, filename, raw, tree):
        await self.require(ASSESS_STANDARD)
        await self.lock_tenant()
        checksum = sha256(raw).hexdigest()
        prior = await self.db.scalar(
            select(Standard).where(
                Standard.tenant_id == self.tenant_id,
                Standard.business_type == business_type,
                Standard.version == data.version,
            )
        )
        if prior:
            if (prior.source_sha256, prior.title, prior.source_note) != (checksum, data.title, data.source_note):
                raise HTTPException(409, "版本号已登记，请为变更内容使用新版本号")
            return standard_data(prior, detail=True)
        row = Standard(
            tenant_id=self.tenant_id,
            business_type=business_type,
            title=data.title,
            version=data.version,
            source_name=filename,
            source_sha256=checksum,
            source_note=data.source_note,
            diagnostics=tree.diagnostics,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        await self.db.execute(insert(StandardNode), [dict(node, standard_id=row.id, tenant_id=self.tenant_id) for node in tree.nodes])
        self.audit("assessment.standard.import", row.id, business_type=business_type, version=data.version, source_sha256=checksum)
        return standard_data(row, detail=True)

    async def release_standard(self, business_type, standard_id, reason):
        await self.require(ASSESS_STANDARD)
        await self.lock_tenant()
        row = await self.scoped(Standard, standard_id, Standard.business_type == business_type)
        if row.released_at is not None:
            if row.release_note != reason:
                raise HTTPException(409, "标准版本已确认")
            return standard_data(row, detail=True)
        row.release_note = reason
        row.released_at = utcnow()
        self.audit("assessment.standard.release", row.id, business_type=business_type, reason=reason)
        return standard_data(row, detail=True)

    def project_rows(self):
        return (
            select(AssessmentProject, Resource, Standard)
            .join(Resource, and_(Resource.tenant_id == AssessmentProject.tenant_id, Resource.id == AssessmentProject.resource_id))
            .join(Standard, and_(Standard.tenant_id == AssessmentProject.tenant_id, Standard.id == AssessmentProject.standard_id))
            .where(AssessmentProject.tenant_id == self.tenant_id)
        )

    async def project(self, business_type, project_id, action=VIEW, *, lock=False):
        filters = [Standard.business_type == business_type, AssessmentProject.id == project_id, await self.scope_query(VIEW)]
        if action != VIEW:
            filters.append(await self.scope_query(action))
        query = self.project_rows().where(*filters)
        if lock:
            query = query.with_for_update(of=AssessmentProject).execution_options(populate_existing=True)
        row = (await self.db.execute(query)).one_or_none()
        if row is None:
            raise HTTPException(404, "未找到可办理的项目")
        if lock and (not await self.authorize(VIEW, row[1].id) or (action != VIEW and not await self.authorize(action, row[1].id))):
            raise HTTPException(404, "未找到可办理的项目")
        return row

    @staticmethod
    def project_data(project, resource, standard):
        return dict(
            public(project, "id", "created_at", "trial"),
            title=resource.name,
            resource_id=resource.id,
            owner_dept_id=resource.owner_dept_id,
            classification=resource.classification,
            standard=standard_data(standard),
        )

    async def projects(self, business_type, offset):
        query = self.project_rows().where(Standard.business_type == business_type, await self.scope_query(VIEW))
        rows = (await self.db.execute(query.order_by(AssessmentProject.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return page(rows, lambda row: self.project_data(*row))

    async def resource_campuses(self, resource):
        campuses = set(
            await self.db.scalars(
                select(ResourceCampus.campus_id).where(
                    ResourceCampus.tenant_id == self.tenant_id,
                    ResourceCampus.resource_id == resource.id,
                )
            )
        )
        if resource.campus_id is not None:
            campuses.add(resource.campus_id)
        return campuses

    async def project_detail(self, business_type, project_id):
        project, resource, standard = await self.project(business_type, project_id)
        rounds = await self.db.scalars(
            select(AssessmentRound)
            .where(
                AssessmentRound.tenant_id == self.tenant_id,
                AssessmentRound.project_id == project.id,
            )
            .order_by(AssessmentRound.number.desc())
        )
        manages = await self.authorize(ASSESS_MANAGE, resource.id)
        campus_ids = await self.resource_campuses(resource)
        return dict(
            self.project_data(project, resource, standard),
            can_manage=manages,
            campuses=[row for row in await self.campus_options() if not campus_ids or row["id"] in campus_ids] if manages else [],
            rounds=[self.round_data(row) for row in rounds],
            standard=standard_data(standard, detail=True),
        )

    async def create_project(self, business_type, data, key):
        if not await self.setup_grants():
            raise HTTPException(403, "缺少立项授权")
        await self.lock_tenant()
        fingerprint = digest(dict(data.model_dump(mode="json"), business_type=business_type))
        prior = await self.db.scalar(
            select(AssessmentProject).where(
                AssessmentProject.tenant_id == self.tenant_id,
                AssessmentProject.created_by == self.user_id,
                AssessmentProject.request_key == key,
            )
        )
        if prior:
            row = await self.project(business_type, prior.id, ASSESS_MANAGE)
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他项目")
            return self.project_data(*row)
        standard = await self.scoped(Standard, data.standard_id, Standard.business_type == business_type)
        if not data.trial and standard.released_at is None:
            raise HTTPException(409, "正式项目须绑定已确认的标准版本")
        await self.department(data.owner_dept_id)
        campus_ids = set(data.campus_ids)
        for campus_id in campus_ids:
            await self.scoped(Campus, campus_id, Campus.active.is_(True))
        resource = Resource(
            tenant_id=self.tenant_id,
            kind="assessment",
            key=uuid4().hex,
            name=data.title,
            owner_dept_id=data.owner_dept_id,
            classification=data.classification,
            state="draft",
            created_by=self.user_id,
        )
        self.db.add(resource)
        await self.flush()
        self.db.add_all(ResourceCampus(tenant_id=self.tenant_id, resource_id=resource.id, campus_id=campus_id) for campus_id in campus_ids)
        await self.flush()
        if not await self.authorize(VIEW, resource.id) or not await self.authorize(ASSESS_MANAGE, resource.id):
            raise HTTPException(403, "无权在选择的组织、院区或密级立项")
        project = AssessmentProject(
            tenant_id=self.tenant_id,
            standard_id=standard.id,
            resource_id=resource.id,
            trial=data.trial,
            created_by=self.user_id,
            request_key=key,
            request_digest=fingerprint,
            created_at=utcnow(),
        )
        self.db.add(project)
        await self.flush()
        self.db.add(AssessmentRound(tenant_id=self.tenant_id, project_id=project.id, number=1, cutoff=data.cutoff, status="preparation"))
        self.audit("assessment.project.create", project.id, standard_id=standard.id, business_type=business_type, trial=data.trial)
        return self.project_data(project, resource, standard)

    async def round_for(self, project, round_id):
        return await self.scoped(AssessmentRound, round_id, AssessmentRound.project_id == project.id)

    @staticmethod
    def round_data(row):
        return public(row, "id", "number", "cutoff", "status", "revision", "mode", "source_round_id", "scope_node_ids")

    @staticmethod
    def require_round_node(round_row, node_id):
        if round_row.scope_node_ids is not None and node_id not in round_row.scope_node_ids:
            raise HTTPException(404, "条目不在本轮复评范围")

    def node_query(self, standard):
        return select(StandardNode).where(StandardNode.tenant_id == self.tenant_id, StandardNode.standard_id == standard.id)

    async def material_state_query(self, round_row):
        rule = MaterialRequirement
        alternative = aliased(MaterialRequirement)
        source_visible = await self.scope_query("archive:view")
        source_searchable = await self.scope_query("archive:search")
        covers = (
            select(EvidenceReference.id)
            .join(alternative, and_(alternative.tenant_id == EvidenceReference.tenant_id, alternative.id == EvidenceReference.target_id))
            .join(ArchiveVersion, and_(ArchiveVersion.tenant_id == EvidenceReference.tenant_id, ArchiveVersion.id == EvidenceReference.source_version_id))
            .join(Resource, and_(Resource.tenant_id == ArchiveVersion.tenant_id, Resource.id == ArchiveVersion.resource_id))
            .where(
                EvidenceReference.tenant_id == self.tenant_id,
                EvidenceReference.target_kind == EVIDENCE_KIND,
                EvidenceReference.target_revision == round_row.number,
                EvidenceReference.status == "confirmed",
                alternative.item_id == rule.item_id,
                or_(
                    alternative.id == rule.id,
                    and_(rule.choice_group.is_not(None), alternative.choice_group == rule.choice_group),
                ),
                Resource.state.in_(("published", "frozen")),
                source_visible,
                or_(EvidenceReference.location.is_(None), source_searchable),
            )
            .correlate(rule)
            .exists()
        )
        configured = select(rule.id).where(rule.tenant_id == self.tenant_id, rule.item_id == RoundItem.id).correlate(RoundItem)
        return case((~configured.exists(), "unconfigured"), (configured.where(~covers).exists(), "missing"), else_="ready")

    async def nodes(self, business_type, project_id, round_id, parent, keyword, assigned, gaps, offset):
        project, _, standard = await self.project(business_type, project_id)
        round_row = await self.round_for(project, round_id)
        material_state = await self.material_state_query(round_row)
        query = (
            self.node_query(standard)
            .add_columns(RoundItem, material_state.label("material_state"))
            .outerjoin(
                RoundItem,
                and_(RoundItem.tenant_id == self.tenant_id, RoundItem.round_id == round_row.id, RoundItem.node_id == StandardNode.id),
            )
        )
        if assigned:
            query = query.where(RoundItem.responsibilities.is_not(None))
        if round_row.scope_node_ids is not None:
            query = query.where(or_(StandardNode.actionable.is_(False), StandardNode.id.in_(round_row.scope_node_ids)))
        if gaps:
            query = query.where(StandardNode.actionable.is_(True), material_state != "ready")
        if keyword:
            query = query.where(or_(StandardNode.title.contains(keyword, autoescape=True), StandardNode.code.contains(keyword, autoescape=True)))
        elif not assigned and not gaps:
            query = query.where(StandardNode.parent_key == parent)
        order = RoundItem.responsibilities["submission_order"].as_integer().asc().nulls_last() if assigned else StandardNode.position
        rows = (await self.db.execute(query.order_by(order, StandardNode.position).offset(offset).limit(PAGE_SIZE + 1))).all()
        return page(
            rows,
            lambda row: dict(
                public(row[0], "id", "key", "parent_key", "title", "code", "actionable"),
                revision=row[1].revision if row[1] else 0,
                responsibilities=row[1].responsibilities if row[1] else None,
                material_state=row[2] if row[0].actionable else None,
                workflow_state=row[1].workflow_state if row[1] else "draft",
            ),
        )

    async def eligible_people(self, business_type, project_id, after, keyword):
        _, resource, _ = await self.project(business_type, project_id, ASSESS_MANAGE)
        return await self.authorized_people(resource.id, EDIT, after, keyword, include_self=True, view=VIEW)

    async def item_row(self, round_row, node_id, *, initialize=False):
        row = await self.db.scalar(
            select(RoundItem)
            .where(
                RoundItem.tenant_id == self.tenant_id,
                RoundItem.round_id == round_row.id,
                RoundItem.node_id == node_id,
            )
            .execution_options(populate_existing=True)
        )
        if row is None and initialize:
            row = RoundItem(tenant_id=self.tenant_id, round_id=round_row.id, node_id=node_id, revision=0)
            self.db.add(row)
            await self.flush()
        return row

    async def actionable_node(self, standard, node_id):
        row = await self.db.scalar(self.node_query(standard).where(StandardNode.id == node_id, StandardNode.actionable.is_(True)))
        if row is None:
            raise HTTPException(404, "未找到该项目的检查要点或条款")
        return row

    @staticmethod
    def check_revision(item, expected):
        current = item.revision if item else 0
        if current != expected:
            raise HTTPException(409, "条目已更新，请刷新后重试")

    @staticmethod
    def require_preparation(round_row):
        if round_row.status != "preparation":
            raise HTTPException(409, "本轮材料准备已关闭")

    @staticmethod
    def require_draft(item):
        if item is not None and item.workflow_state != "draft":
            raise HTTPException(409, "条目已提交，请退回后再修改")

    async def assign(self, business_type, project_id, round_id, data):
        project, resource, standard = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        round_row = await self.round_for(project, round_id)
        self.require_preparation(round_row)
        if len({item.node_id for item in data.items}) != len(data.items):
            raise HTTPException(422, "批量分派包含重复条目")
        roles = data.responsibilities.model_dump(mode="json")
        for person in people_ids(roles):
            if not await self.person_has_access(person, resource.id, EDIT, VIEW):
                raise HTTPException(422, "指定人员当前无该项目的查看和办理权限")
        result = []
        if roles["submission_order"] + len(data.items) - 1 > 10000:
            raise HTTPException(422, "批量分派后的汇总顺序超出范围")
        for position, assignment in enumerate(data.items, roles["submission_order"]):
            await self.actionable_node(standard, assignment.node_id)
            self.require_round_node(round_row, assignment.node_id)
            item = await self.item_row(round_row, assignment.node_id, initialize=True)
            self.require_draft(item)
            self.check_revision(item, assignment.revision)
            previous = item.responsibilities
            item.responsibilities = dict(roles, submission_order=position, substitute_active=False)
            item.revision += 1
            self.audit("assessment.assignment.set", item.id, project_id=project.id, round_id=round_id, previous=previous, roles=item.responsibilities)
            result.append(public(item, "id", "node_id", "revision"))
        return result

    async def item_context(self, business_type, project_id, round_id, node_id, action=VIEW, *, lock=False, initialize=False):
        project, resource, standard = await self.project(business_type, project_id, action, lock=lock)
        round_row = await self.round_for(project, round_id)
        node = await self.actionable_node(standard, node_id)
        self.require_round_node(round_row, node_id)
        if lock:
            self.require_preparation(round_row)
        item = await self.item_row(round_row, node_id, initialize=initialize)
        return project, resource, round_row, node, item

    async def can_material_edit(self, resource, item):
        if not await self.authorize(EDIT, resource.id):
            return False
        if await self.authorize(ASSESS_MANAGE, resource.id):
            return True
        roles = item.responsibilities if item else None
        return bool(roles and self.user_id in [roles["primary_id"], *roles["collaborator_ids"]])

    async def can_material_review(self, resource, item):
        roles = item.responsibilities if item else None
        return bool(roles and self.user_id == roles["substitute_id" if roles.get("substitute_active") else "reviewer_id"] and await self.authorize(EDIT, resource.id))

    async def requirements(self, item):
        if item is None:
            return []
        return list(
            await self.db.scalars(
                select(MaterialRequirement)
                .where(
                    MaterialRequirement.tenant_id == self.tenant_id,
                    MaterialRequirement.item_id == item.id,
                )
                .order_by(MaterialRequirement.id)
            )
        )

    async def item_detail(self, business_type, project_id, round_id, node_id):
        _, resource, round_row, node, item = await self.item_context(business_type, project_id, round_id, node_id)
        materials = await self.requirements(item)
        references = (
            list(
                await self.db.scalars(
                    select(EvidenceReference)
                    .where(
                        EvidenceReference.tenant_id == self.tenant_id,
                        EvidenceReference.target_kind == EVIDENCE_KIND,
                        EvidenceReference.target_id.in_([row.id for row in materials]),
                        EvidenceReference.target_revision == round_row.number,
                    )
                    .order_by(EvidenceReference.id.desc())
                )
            )
            if materials
            else []
        )
        sources = await self.sources({row.source_version_id for row in references}, {row.source_version_id for row in references if row.location})
        evidence = defaultdict(list)
        preparing = round_row.status == "preparation"
        open_round = preparing and (item is None or item.workflow_state == "draft")
        may_review = open_round and await self.can_material_review(resource, item)
        for row in references:
            evidence[row.target_id].append(self.describe(row, sources.get(row.source_version_id), may_review and row.created_by != self.user_id))
        groups = defaultdict(list)
        rows = []
        for rule in materials:
            refs = evidence[rule.id]
            covered = any(ref["status"] == "confirmed" and ref["source"] is not None for ref in refs)
            group = ("alternative", rule.choice_group) if rule.choice_group else ("required", rule.id)
            groups[group].append(covered)
            rows.append(dict(material_row(rule), evidence=refs, covered=covered))
        missing = [{"type": kind, "key": group} for (kind, group), coverage in groups.items() if not any(coverage)]
        people = []
        if item and item.responsibilities:
            people = [
                public(user, "id", "name")
                for user in await self.db.scalars(
                    select(UserModel).where(
                        UserModel.tenant_id == self.tenant_id,
                        UserModel.id.in_(people_ids(item.responsibilities)),
                    )
                )
            ]
        manages = await self.authorize(ASSESS_MANAGE, resource.id)
        return {
            **public(node, "id", "code", "title", "source"),
            **(
                public(item, "revision", "responsibilities", "conclusion", "conclusion_note", "concluded_at")
                if item
                else {"revision": 0, "responsibilities": None, "conclusion": None, "conclusion_note": None, "concluded_at": None}
            ),
            "material_state": ("missing" if missing else "ready") if materials else "unconfigured",
            "missing": missing,
            "requirements": rows,
            "people": people,
            "can_manage": open_round and manages,
            "can_curate_knowledge": manages,
            "can_replace_reviewer": preparing and item is not None and item.workflow_state in ("draft", "department_review") and manages,
            "can_edit": open_round and await self.can_material_edit(resource, item),
        }

    async def create_requirement(self, business_type, project_id, round_id, node_id, data):
        project, resource, _, _, item = await self.item_context(business_type, project_id, round_id, node_id, ASSESS_MANAGE, lock=True, initialize=True)
        self.require_draft(item)
        self.check_revision(item, data.revision)
        if data.campus_id is not None:
            await self.scoped(Campus, data.campus_id, Campus.active.is_(True))
            campuses = await self.resource_campuses(resource)
            if campuses and data.campus_id not in campuses:
                raise HTTPException(422, "材料要求的院区超出项目范围")
        row = MaterialRequirement(tenant_id=self.tenant_id, item_id=item.id, **data.model_dump(exclude={"revision"}))
        self.db.add(row)
        item.revision += 1
        await self.flush()
        self.audit("assessment.material.create", row.id, project_id=project.id, round_id=round_id, item_id=item.id)
        return material_row(row)

    async def save_conclusion(self, business_type, project_id, round_id, node_id, data):
        _, resource, _, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True, initialize=True)
        if not await self.can_material_edit(resource, item):
            raise HTTPException(403, "仅主责、协同或项目统筹可填写")
        self.require_draft(item)
        self.check_revision(item, data.revision)
        if data.conclusion is not None and (data.conclusion not in CONCLUSIONS[business_type] or not data.note):
            raise HTTPException(422, "结论类型与业务不符或缺少依据")
        item.conclusion, item.conclusion_note = data.conclusion, data.note
        item.concluded_by, item.concluded_at = self.user_id, utcnow()
        item.revision += 1
        self.audit("assessment.conclusion.draft", item.id, project_id=project_id, round_id=round_id, conclusion=data.conclusion, revision=item.revision)
        return public(item, "id", "revision", "conclusion")

    async def activate_substitute(self, business_type, project_id, round_id, node_id, revision, reason):
        _, resource, _, _, item = await self.item_context(business_type, project_id, round_id, node_id, ASSESS_MANAGE, lock=True)
        self.check_revision(item, revision)
        if item and item.workflow_state == "department_approved":
            self.require_draft(item)
        roles = item.responsibilities if item else None
        if not roles or not roles["substitute_id"] or roles.get("substitute_active"):
            raise HTTPException(409, "没有可启用的替补")
        if not await self.person_has_access(roles["substitute_id"], resource.id, EDIT, VIEW):
            raise HTTPException(409, "替补当前没有该项目的办理权限")
        item.responsibilities = dict(roles, substitute_active=True)
        item.revision += 1
        self.audit("assessment.assignment.substitute", item.id, project_id=project_id, round_id=round_id, reason=reason, substitute_id=roles["substitute_id"])
        return public(item, "id", "revision", "responsibilities")

    async def check_source_coverage(self, rule, round_row, source_version_id):
        version = await self.scoped(ArchiveVersion, source_version_id)
        if (
            (version.formed_on and version.formed_on > round_row.cutoff)
            or (rule.valid_from and (version.valid_from is None or version.valid_from > rule.valid_from))
            or (rule.valid_until and (version.valid_until is None or version.valid_until < rule.valid_until))
        ):
            raise HTTPException(422, "来源档案的日期超出轮次或未覆盖材料要求")
        if rule.campus_id is not None:
            resource = await self.scoped(Resource, version.resource_id)
            if rule.campus_id not in await self.resource_campuses(resource):
                raise HTTPException(422, "来源档案未明确覆盖材料要求的院区")

    async def suggestions(self, business_type, project_id, round_id, node_id, requirement_id):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id)
        if item is None or round_row.status != "preparation" or not await self.can_material_edit(resource, item):
            raise HTTPException(404, "未找到可提报的材料要求")
        requirement = await self.scoped(MaterialRequirement, requirement_id, MaterialRequirement.item_id == item.id)
        phrases = re.findall(r"[㐀-鿿]+|[A-Za-z0-9]+", requirement.title)[:4]
        keyword = " ".join(phrase[:4] if re.match(r"[㐀-鿿]", phrase) else phrase[:20] for phrase in phrases)
        if not keyword:
            return []
        search = ArchiveSearchService(self.db, self.tenant_id, self.user_id)
        result = await search.search(ArchiveSearchInput(q=keyword, campus_id=requirement.campus_id, current_only=False))
        suggestions = []
        for row in result["items"]:
            try:
                await self.check_source_coverage(requirement, round_row, row["id"])
            except HTTPException as exc:
                if exc.status_code != 422:
                    raise
                continue
            hit = row["hit"]
            suggestions.append(
                {
                    "version_id": row["id"],
                    "version_no": row["version_no"],
                    "title": row["title"],
                    "chunk_key": hit["chunk_key"] if hit else None,
                    "page_label": hit["page_label"] if hit else None,
                    "match": keyword,
                }
            )
        return suggestions[:10]

    async def add_evidence(self, business_type, project_id, round_id, node_id, requirement_id, data, key):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True)
        if item is None or not await self.can_material_edit(resource, item):
            raise HTTPException(404, "未找到可提报的材料要求")
        self.require_draft(item)
        rule = await self.scoped(MaterialRequirement, requirement_id, MaterialRequirement.item_id == item.id)
        source = await self.source(data.source_version_id, chunk=bool(data.chunk_key))
        if source is None:
            raise HTTPException(404, "未找到可引用的档案")
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(EvidenceReference).where(
                *for_target(self.tenant_id, EVIDENCE_KIND, rule.id, round_row.number),
                EvidenceReference.created_by == self.user_id,
                EvidenceReference.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他材料引用")
            return self.describe(prior, source, False)
        await self.check_source_coverage(rule, round_row, data.source_version_id)
        approval, location = await self.source_provenance(data.source_version_id, data.chunk_key)
        row = EvidenceReference(
            tenant_id=self.tenant_id,
            target_kind=EVIDENCE_KIND,
            target_id=rule.id,
            target_revision=round_row.number,
            source_version_id=data.source_version_id,
            source_approval_id=approval.id,
            location=location,
            reason=data.reason,
            status="candidate",
            request_key=key,
            request_digest=fingerprint,
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("assessment.evidence.submit", row.id, project_id=project_id, round_id=round_id, requirement_id=rule.id, source_version_id=data.source_version_id)
        return self.describe(row, source, False)

    async def review_evidence(self, business_type, project_id, round_id, node_id, evidence_id, decision):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True)
        if item is None or not await self.can_material_review(resource, item):
            raise HTTPException(404, "未找到可审核的材料引用")
        self.require_draft(item)
        row = await self.scoped(EvidenceReference, evidence_id, EvidenceReference.target_kind == EVIDENCE_KIND, EvidenceReference.target_revision == round_row.number)
        rule = await self.scoped(MaterialRequirement, row.target_id, MaterialRequirement.item_id == item.id)
        if row.created_by == self.user_id:
            raise HTTPException(403, "材料提报人和审核人须为不同账号")
        source = await self.source(row.source_version_id, chunk=bool(row.location))
        if source is None:
            raise HTTPException(404, "材料来源当前不可访问")
        status = "confirmed" if decision == "confirm" else "discarded"
        if row.status == status and row.reviewed_by == self.user_id:
            return self.describe(row, source, False)
        if row.status != "candidate":
            raise HTTPException(409, "材料引用已有审核结果")
        if decision == "confirm":
            await self.check_source_coverage(rule, round_row, row.source_version_id)
        row.status, row.reviewed_by, row.reviewed_at = status, self.user_id, utcnow()
        self.audit("assessment.evidence.review", row.id, project_id=project_id, round_id=round_id, requirement_id=rule.id, result=status)
        return self.describe(row, source, False)

    async def remind(self, business_type, project_id, round_id, data, key):
        project, resource, standard = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        round_row = await self.round_for(project, round_id)
        self.require_preparation(round_row)
        count = 0
        for node_id in set(data.node_ids):
            await self.actionable_node(standard, node_id)
            item = await self.item_row(round_row, node_id)
            if not item or not item.responsibilities:
                raise HTTPException(409, "请先为催办条目分配责任人员")
            prior = list(
                await self.db.scalars(
                    select(AssessmentReminder).where(
                        AssessmentReminder.tenant_id == self.tenant_id,
                        AssessmentReminder.item_id == item.id,
                        AssessmentReminder.actor_id == self.user_id,
                        AssessmentReminder.request_key == key,
                    )
                )
            )
            if prior:
                if any(row.reason != data.reason for row in prior):
                    raise HTTPException(409, "幂等键已用于其他催办")
                count += len(prior)
                continue
            recipients = [person for person in sorted(people_ids(item.responsibilities) - {self.user_id}) if await self.person_has_access(person, resource.id, EDIT, VIEW)]
            if not recipients:
                raise HTTPException(409, "没有具备现行项目权限的催办收件人")
            moment = utcnow()
            self.db.add_all(
                AssessmentReminder(tenant_id=self.tenant_id, item_id=item.id, actor_id=self.user_id, recipient_id=person, reason=data.reason, request_key=key, delivered_at=moment)
                for person in recipients
            )
            self.audit("assessment.assignment.remind", item.id, project_id=project.id, round_id=round_id, recipients=recipients, reason=data.reason)
            count += len(recipients)
        return {"delivered": count}

    def reminder_query(self, business_type):
        return (
            select(AssessmentReminder, AssessmentProject.id, AssessmentRound.id, RoundItem.node_id, Resource.id, Resource.name)
            .join(RoundItem, and_(RoundItem.tenant_id == AssessmentReminder.tenant_id, RoundItem.id == AssessmentReminder.item_id))
            .join(AssessmentRound, and_(AssessmentRound.tenant_id == RoundItem.tenant_id, AssessmentRound.id == RoundItem.round_id))
            .join(AssessmentProject, and_(AssessmentProject.tenant_id == AssessmentRound.tenant_id, AssessmentProject.id == AssessmentRound.project_id))
            .join(Standard, and_(Standard.tenant_id == AssessmentProject.tenant_id, Standard.id == AssessmentProject.standard_id))
            .join(Resource, and_(Resource.tenant_id == AssessmentProject.tenant_id, Resource.id == AssessmentProject.resource_id))
            .where(
                AssessmentReminder.tenant_id == self.tenant_id,
                AssessmentReminder.recipient_id == self.user_id,
                Standard.business_type == business_type,
            )
        )

    async def reminders(self, business_type, offset, unread):
        query = self.reminder_query(business_type)
        if unread:
            query = query.where(AssessmentReminder.read_at.is_(None))
        rows = (await self.db.execute(query.order_by(AssessmentReminder.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        visible = await self.batch_authorize(VIEW, [row[4] for row in rows[:PAGE_SIZE]])

        def describe(row):
            notice, project_id, round_id, node_id, resource_id, title = row
            return dict(
                public(notice, "id", "delivered_at", "read_at"),
                title=title if resource_id in visible else None,
                reason=notice.reason if resource_id in visible else "项目当前不可访问",
                project_id=project_id if resource_id in visible else None,
                round_id=round_id if resource_id in visible else None,
                node_id=node_id if resource_id in visible else None,
            )

        return page(rows, describe)

    async def read_reminder(self, business_type, reminder_id):
        result = (
            await self.db.execute(self.reminder_query(business_type).where(AssessmentReminder.id == reminder_id).with_for_update(of=AssessmentReminder).execution_options(populate_existing=True))
        ).one_or_none()
        if result is None:
            raise HTTPException(404, "未找到站内催办")
        row, project_id, round_id, node_id, resource_id, _ = result
        row.read_at = row.read_at or utcnow()
        visible = await self.authorize(VIEW, resource_id)
        return dict(
            public(row, "id", "read_at"),
            project_id=project_id if visible else None,
            round_id=round_id if visible else None,
            node_id=node_id if visible else None,
        )
