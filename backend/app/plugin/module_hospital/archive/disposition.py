"""Retained records of archive appraisal, hold, destruction approval and transfer."""

from calendar import isleap, monthrange
from csv import writer
from datetime import UTC, date, timedelta
from io import StringIO

from fastapi import HTTPException
from sqlalchemy import and_, extract, or_, select

from ..access import CUSTODY, utcnow
from ..assessment.review_model import AssessmentEvent, AssessmentMetric
from ..meeting.minutes_model import MinutesVersion
from ..model import Resource
from ..report.model import HospitalReport
from ..service import public
from .custody import OPEN, ArchiveCustodyService, hospital_date
from .custody_model import ArchiveCustody
from .disposition_guard import active_hold, open_disposition, require_unheld
from .disposition_model import ArchiveDisposition
from .evidence_model import EvidenceReference
from .model import ArchiveVersion
from .service import digest
from .workflow import VIEW, WORKFLOW_ACTIONS, add_notice

STATES = {"approve": "approved", "reject": "rejected", "cancel": "cancelled", "complete": "completed", "release": "released"}


def retention_date(formed_on, years, permanent):
    if permanent or not formed_on or not years or formed_on.year + years > date.max.year:
        return None
    year = formed_on.year + years
    return formed_on.replace(year=year, day=min(formed_on.day, monthrange(year, formed_on.month)[1]))


def expired_as_of(today):
    """Filter the same anniversary as retention_date using portable SQL and bounded pagination."""
    cutoff = today - timedelta(days=1)
    formed = ArchiveVersion.formed_on
    year = extract("year", formed) + ArchiveVersion.retention_years
    month = extract("month", formed)
    day = extract("day", formed)
    last_day = 29 if (cutoff.month, cutoff.day) == (2, 28) and not isleap(cutoff.year) else cutoff.day
    return and_(
        ArchiveVersion.retention_permanent.is_(False), formed.is_not(None), ArchiveVersion.retention_years > 0,
        or_(year < cutoff.year, and_(year == cutoff.year, or_(month < cutoff.month, and_(month == cutoff.month, day <= last_day)))),
    )


async def protected_source(db, tenant, version):
    references = (
        select(EvidenceReference.id).where(EvidenceReference.tenant_id == tenant, EvidenceReference.source_version_id == version,
                                           EvidenceReference.status != "discarded"),
        select(AssessmentMetric.id).where(AssessmentMetric.tenant_id == tenant, AssessmentMetric.source_version_id == version),
        select(AssessmentEvent.id).where(AssessmentEvent.tenant_id == tenant, AssessmentEvent.target_kind == "dossier",
                                         AssessmentEvent.action == "supplement", AssessmentEvent.snapshot["source_version_id"].as_integer() == version),
        select(MinutesVersion.id).where(MinutesVersion.tenant_id == tenant, MinutesVersion.archive_version_id == version),
        select(HospitalReport.id).where(HospitalReport.tenant_id == tenant, HospitalReport.version_id == version),
    )
    return await db.scalar(select(or_(*(query.exists() for query in references))))


class ArchiveDispositionService(ArchiveCustodyService):
    def records(self):
        return select(ArchiveDisposition).where(ArchiveDisposition.tenant_id == self.tenant_id)

    def available_actions(self, row, held):
        if row.status == "held":
            return ["release"] if row.reviewer_id == self.user_id else []
        if row.status not in ("pending", "approved"):
            return []
        actor_is_requester = row.requested_by == self.user_id
        actor_is_reviewer = row.reviewer_id == self.user_id
        actions = ["cancel"] if actor_is_requester else []
        if row.status == "pending" and actor_is_reviewer:
            actions += ["reject"] if held else ["approve", "reject"]
        if row.status == "approved" and not held and (actor_is_requester if row.kind == "destroy" else actor_is_reviewer):
            actions.append("complete")
        return actions

    def describe_record(self, row, held, title):
        return dict(
            public(row, "id", "archive_id", "version_id", "kind", "status", "revision", "reason", "basis",
                   "requested_by", "reviewer_id", "snapshot", "history", "created_at", "updated_at"),
            title=title, is_held=held, actions=self.available_actions(row, held),
        )

    async def eligibility(self, version, resource, archive):
        due = retention_date(version.formed_on, version.retention_years, version.retention_permanent)
        held, pending = (await self.db.execute(select(
            active_hold(self.tenant_id, archive.id), open_disposition(self.tenant_id, version.id),
        ))).one()
        protected = await protected_source(self.db, self.tenant_id, version.id)
        available = resource.state == "frozen" and not held and not pending
        current = await self.latest_transfer(version.id)
        return {
            "version_id": version.id, "title": resource.name, "version_no": version.version_no,
            "state": resource.state, "due_on": due, "is_held": held, "has_pending": pending,
            "is_protected": protected,
            "can_destroy": bool(available and due and due < hospital_date(utcnow()) and not protected),
            "can_transfer": available,
            "can_hold": resource.state in ("published", "frozen", "voided"),
            "paper_location": await self.paper_location(version) if resource.state != "voided" else None,
            "custodian": current.snapshot["destination"] if current else None,
        }

    async def details(self, version_id):
        version, resource, archive, _ = await self.context(version_id, CUSTODY, custody_return=True)
        return await self.eligibility(version, resource, archive)

    async def reviewers(self, version_id, after, keyword):
        _, resource, _, _ = await self.context(version_id, CUSTODY, custody_return=True)
        return await self.authorized_people(resource.id, CUSTODY, after, keyword, include_voided=True)

    async def list_items(self, mode, offset, version_id, *, export=False):
        if version_id is not None:
            await self.context(version_id, CUSTODY, custody_return=True)
        scope = await self.custody_scope(include_voided=True)
        if export:
            scope = and_(scope, await self.scope_query("archive:export", include_voided=True))
        held = active_hold(self.tenant_id, ArchiveVersion.archive_id).label("held")
        resource_join = and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id)
        if mode == "due":
            query = (
                select(ArchiveVersion, Resource.name, held, open_disposition(self.tenant_id, ArchiveVersion.id).label("pending"))
                .join(Resource, resource_join)
                .where(ArchiveVersion.tenant_id == self.tenant_id, Resource.state == "frozen",
                       expired_as_of(hospital_date(utcnow())), scope)
            )
            if version_id is not None:
                query = query.where(ArchiveVersion.id == version_id)
            found = (await self.db.execute(query.order_by(ArchiveVersion.id).offset(offset).limit(51))).all()
            result = [{
                "version_id": version.id, "title": title, "version_no": version.version_no, "is_held": paused, "has_pending": pending,
                "due_on": retention_date(version.formed_on, version.retention_years, version.retention_permanent),
            } for version, title, paused, pending in found[:50]]
        else:
            query = (
                self.records().add_columns(Resource.name, held)
                .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveDisposition.version_id, ArchiveVersion.tenant_id == ArchiveDisposition.tenant_id))
                .join(Resource, resource_join)
                .where(scope)
            )
            if version_id is not None:
                query = query.where(ArchiveDisposition.version_id == version_id)
            is_open = ArchiveDisposition.status.in_(("held", "pending", "approved"))
            query = query.where(is_open if mode == "open" else ~is_open)
            found = (await self.db.execute(query.order_by(ArchiveDisposition.id.desc()).offset(offset).limit(51))).all()
            result = [self.describe_record(row, paused, title) for row, title, paused in found[:50]]
        return {"items": result, "has_more": len(found) > 50}

    async def manifest(self, mode, offset, version_id, purpose):
        if not all([any(grant.effect == "allow" for grant in await self.grants(action)) for action in (CUSTODY, "archive:export")]):
            raise HTTPException(403, "缺少档案处置清单权限")
        page = await self.list_items(mode, offset, version_id, export=True)
        output = StringIO()
        csv = writer(output)
        csv.writerow(["处置编号", "档案版本编号", "档案名称", "版本", "业务", "状态", "到期日", "暂停处置",
                      "依据", "原件 SHA-256", "接收方", "登记人", "审核或接收人", "更新时间"])
        kinds = {"destroy": "销毁", "transfer": "正式移交", "hold": "暂停处置"}
        labels = {"pending": "待审批", "approved": "已批准", "rejected": "已拒绝", "cancelled": "已撤回",
                  "completed": "已登记执行", "held": "暂停中", "released": "已解除"}

        def cell(value):
            return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value

        for item in page["items"]:
            snapshot = item.get("snapshot", {})
            csv.writerow(cell(value) for value in (
                item.get("id"), item["version_id"], item["title"], item.get("version_no", snapshot.get("version_no")),
                kinds.get(item.get("kind"), "到期核查"),
                labels.get(item.get("status"), "处置办理中" if item.get("has_pending") else "待核查"),
                item.get("due_on", snapshot.get("policy_due_on")), "是" if item["is_held"] else "否",
                item.get("basis"), snapshot.get("sha256"), snapshot.get("destination"), item.get("requested_by"),
                item.get("reviewer_id"), item.get("updated_at"),
            ))
        self.audit("archive.disposition.manifest", version_id, purpose=purpose, mode=mode, offset=offset, returned_count=len(page["items"]))
        return ("\ufeff" + output.getvalue()).encode("utf-8")

    async def available_for_disposition(self, version, resource, approval, kind, policy_due_on):
        if resource.state != "frozen" or not approval or approval.status != "approved":
            raise HTTPException(409, "须先将通过审核的正式版本归档")
        if kind == "destroy":
            due = retention_date(version.formed_on, version.retention_years, version.retention_permanent)
            if not due or not policy_due_on or policy_due_on < due or policy_due_on >= hospital_date(utcnow()):
                raise HTTPException(409, "保管期未届满、永久保管或缺少有效期限依据")
            if await protected_source(self.db, self.tenant_id, version.id):
                raise HTTPException(409, "该版本仍有需留存的业务引用，不能销毁")
        original = await self.original(version.id)
        if not original or original.id != approval.original_id:
            raise HTTPException(409, "正式原件与审核记录不一致")
        return original

    async def require_closed_circulation(self, version):
        exists = self.version_records(version.id).where(
            ArchiveCustody.status.in_(OPEN), ArchiveCustody.kind.in_(("loan", "transfer")),
        ).exists()
        if await self.db.scalar(select(exists)):
            raise HTTPException(409, "请先归还借阅原件并关闭借阅或纸件移交记录")

    async def person_can_manage(self, user_id, resource, *, voided):
        return await self.person_has_access(user_id, resource.id, CUSTODY, VIEW, include_voided=voided)

    async def latest_transfer(self, version_id):
        return await self.db.scalar(self.records().where(
            ArchiveDisposition.version_id == version_id, ArchiveDisposition.kind == "transfer",
            ArchiveDisposition.status == "completed",
        ).order_by(ArchiveDisposition.updated_at.desc(), ArchiveDisposition.id.desc()).limit(1))

    async def submit(self, version_id, data, key):
        version, resource, archive, approval = await self.context(version_id, CUSTODY, locked=True, custody_return=True)
        payload = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(self.records().where(
            ArchiveDisposition.version_id == version.id, ArchiveDisposition.requested_by == self.user_id, ArchiveDisposition.request_key == key,
        ))
        if prior is not None:
            if prior.request_digest != payload:
                raise HTTPException(409, "幂等键已用于不同的处置申请")
            return self.describe_record(prior, await self.db.scalar(select(active_hold(self.tenant_id, archive.id))), resource.name)
        if data.reviewer_id == self.user_id:
            raise HTTPException(403, "登记人与审核或接收人须为不同账号")
        if not await self.person_can_manage(data.reviewer_id, resource, voided=resource.state == "voided"):
            raise HTTPException(422, "指定人员当前无此档案的保管经办权限")
        snapshot = {"title": resource.name, "version_no": version.version_no, "policy_due_on": None}
        if data.kind == "hold":
            duplicate = self.records().where(
                ArchiveDisposition.archive_id == archive.id, ArchiveDisposition.status == "held", ArchiveDisposition.basis == data.basis,
            ).exists()
            if await self.db.scalar(select(duplicate)):
                raise HTTPException(409, "此案号已有有效的暂停处置记录")
        else:
            await require_unheld(self.db, self.tenant_id, archive.id)
            if await self.db.scalar(select(open_disposition(self.tenant_id, version.id))):
                raise HTTPException(409, "该版本已有待审批或已批准处置")
            original = await self.available_for_disposition(version, resource, approval, data.kind, data.policy_due_on)
            paper_from = await self.paper_location(version)
            if data.paper_destination and (not paper_from or paper_from == data.paper_destination):
                raise HTTPException(422, "纸件须已登记，且接收位置须与当前不同")
            if data.kind == "transfer":
                prior_transfer = await self.latest_transfer(version.id)
                if prior_transfer and prior_transfer.snapshot["destination"] == data.destination and not data.paper_destination:
                    raise HTTPException(409, "当前正式保管方已是所选接收方")
            snapshot.update(
                original_id=original.id, sha256=original.sha256, byte_size=original.byte_size, approval_id=approval.id,
                policy_due_on=data.policy_due_on.isoformat() if data.policy_due_on else None,
                destination=data.destination, paper_from=paper_from, paper_destination=data.paper_destination,
            )
        now = utcnow()
        row = ArchiveDisposition(
            tenant_id=self.tenant_id, archive_id=archive.id, version_id=version.id, kind=data.kind,
            status="held" if data.kind == "hold" else "pending", revision=0, requested_by=self.user_id,
            reviewer_id=data.reviewer_id, reason=data.reason, basis=data.basis, snapshot=snapshot, history=[],
            created_at=now, updated_at=now, request_key=key, request_digest=payload,
        )
        self.db.add(row)
        await self.flush()
        self.audit("archive.disposition.submit", row.id, archive_id=archive.id, version_id=version.id, kind=row.kind, basis=row.basis, result=row.status)
        add_notice(self.db, version, "disposition_requested", f"d:{row.id}:0", [row.reviewer_id], now=now)
        return self.describe_record(row, row.status == "held", resource.name)

    async def complete_transfer(self, row, version, now, note):
        snapshot = row.snapshot
        if snapshot["paper_destination"]:
            self.db.add(ArchiveCustody(
                tenant_id=self.tenant_id, version_id=version.id, kind="transfer", status="completed", revision=1,
                requested_by=row.requested_by, reviewer_id=self.user_id, reason=row.reason,
                paper_location=snapshot["paper_from"], destination=snapshot["paper_destination"],
                created_at=row.created_at, decided_at=now, decision_note=note, closed_at=now, closed_by=self.user_id,
                request_key=f"disposition:{row.id}", request_digest=row.request_digest,
            ))

    async def act(self, record_id, data):
        row = await self.scoped(ArchiveDisposition, record_id)
        version, resource, archive, approval = await self.context(row.version_id, CUSTODY, locked=True, custody_return=True)
        await self.db.refresh(row, with_for_update=True)
        if self.user_id not in (row.reviewer_id, row.requested_by):
            raise HTTPException(404, "未找到本账号可办理的处置记录")
        if data.revision != row.revision:
            raise HTTPException(409, "处置记录已变化，请刷新后操作")
        held = await self.db.scalar(select(active_hold(self.tenant_id, archive.id)))
        if data.action not in self.available_actions(row, held):
            raise HTTPException(409, "当前状态、暂停处置或责任关系不允许该操作")
        now = utcnow()
        if data.action in ("approve", "complete"):
            other = row.reviewer_id if data.action == "complete" and row.kind == "destroy" else row.requested_by
            if not await self.user_can_access(other, resource.id, CUSTODY):
                raise HTTPException(409, "另一经办人权限已变化，请重新申请")
            due = row.snapshot["policy_due_on"]
            original = await self.available_for_disposition(version, resource, approval, row.kind, date.fromisoformat(due) if due else None)
            if (original.id, original.sha256, approval.id) != (row.snapshot["original_id"], row.snapshot["sha256"], row.snapshot["approval_id"]):
                raise HTTPException(409, "原件或批准记录已变化")
            await self.require_closed_circulation(version)
            if row.snapshot["paper_from"] != await self.paper_location(version):
                raise HTTPException(409, "纸件保管位置已变化，请重新申请")
            if data.action == "complete" and row.kind == "destroy":
                if not await self.authorize(WORKFLOW_ACTIONS["void"], resource.id):
                    raise HTTPException(403, "登记销毁执行还须具备档案作废权限")
                await self.withdraw_version(version, resource, archive, approval, data.note)
                self.record_transition(version, resource, archive, approval, "void", "voided", data.note)
            elif data.action == "complete":
                await self.complete_transfer(row, version, now, data.note)
        row.status = STATES[data.action]
        row.revision += 1
        row.updated_at = now
        row.history = [*row.history, {"action": data.action, "actor_id": self.user_id, "note": data.note, "at": now.replace(tzinfo=UTC).isoformat()}]
        self.audit("archive.disposition." + data.action, row.id, archive_id=archive.id, version_id=version.id,
                   kind=row.kind, result=row.status, reason=data.note, revision=row.revision)
        receiver = row.reviewer_id if self.user_id == row.requested_by else row.requested_by
        add_notice(self.db, version, "disposition_changed", f"d:{row.id}:{row.revision}", [receiver], now=now)
        if data.action == "release":
            await self.db.flush()
            held = await self.db.scalar(select(active_hold(self.tenant_id, archive.id)))
        return self.describe_record(row, held, resource.name)
