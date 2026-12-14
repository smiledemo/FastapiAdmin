"""Collect version-pinned inputs and preserve independent review and corrections."""

from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import and_, select

from app.api.v1.module_system.dept.model import DeptModel

from ..access import METRIC_BATCH_REVIEW, METRIC_COLLECT, METRIC_REPORT, HospitalAccessService, utcnow
from ..archive.service import ArchiveService, digest
from ..model import Audit, Campus, Organisation
from ..service import public
from .batch_input import entry_error, parse_csv, period_end, template, totals
from .batch_model import MetricBatch, MetricBatchRow
from .run_model import MetricRun, MetricSnapshot
from .service import PAGE_SIZE, SUMMARY, MetricService

EDITABLE = {"draft", "returned"}
BATCH_FIELDS = (
    "id",
    "definition_id",
    "version_id",
    "previous_id",
    "period",
    "starts_on",
    "ends_on",
    "cutoff",
    "status",
    "revision",
    "reason",
    "created_by",
    "created_at",
    "reviewed_at",
    "sealed_at",
    "sealed_run_id",
    "revision_kind",
)


class BatchService(MetricService):
    def batches(self, definition_id):
        return select(MetricBatch).where(MetricBatch.tenant_id == self.tenant_id, MetricBatch.definition_id == definition_id)

    def batch_rows(self, batch_id):
        return select(MetricBatchRow).where(MetricBatchRow.tenant_id == self.tenant_id, MetricBatchRow.batch_id == batch_id)

    async def batch_options(self, definition_id):
        _, resource, *_ = await self.definition(definition_id)
        can_collect = await self.authorize(METRIC_COLLECT, resource.id)
        can_review = await self.authorize(METRIC_BATCH_REVIEW, resource.id)
        can_report = await self.authorize(METRIC_REPORT, resource.id)
        return {"can_collect": can_collect, "can_review": can_review, "can_report": can_report}

    async def batch_people(self, definition_id, after, keyword):
        _, resource, *_ = await self.definition(definition_id, METRIC_COLLECT)
        return await ArchiveService(self.db, self.tenant_id, self.user_id).authorized_people(resource.id, METRIC_REPORT, after, keyword, include_self=True, view=SUMMARY)

    async def batch_organisations(self, definition_id):
        await self.definition(definition_id, METRIC_COLLECT)
        departments = await self.db.scalars(
            select(DeptModel)
            .join(Organisation, Organisation.dept_id == DeptModel.id)
            .where(
                Organisation.tenant_id == self.tenant_id,
                DeptModel.tenant_id == self.tenant_id,
                DeptModel.status == 0,
                DeptModel.is_deleted.is_(False),
            )
            .order_by(DeptModel.name, DeptModel.id)
        )
        campuses = await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True)).order_by(Campus.name, Campus.id))
        return {"departments": [public(row, "id", "name") for row in departments], "campuses": [public(row, "id", "name") for row in campuses]}

    async def batch_list(self, definition_id, offset):
        rights = await self.batch_options(definition_id)
        query = self.batches(definition_id)
        if not (rights["can_collect"] or rights["can_review"]):
            if not rights["can_report"]:
                return {"items": [], "has_more": False, **rights}
            query = query.where(self.batch_rows(MetricBatch.id).where(MetricBatchRow.assignee_id == self.user_id).exists())
        rows = (await self.db.scalars(query.order_by(MetricBatch.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {"items": [public(row, *BATCH_FIELDS) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE, **rights}

    async def context(self, definition_id, batch_id, *, lock=False):
        _, resource, *_ = await self.definition(definition_id)
        rights = {action: await self.authorize(action, resource.id) for action in (METRIC_COLLECT, METRIC_REPORT, METRIC_BATCH_REVIEW)}
        query = self.batches(definition_id).where(MetricBatch.id == batch_id)
        if not (rights[METRIC_COLLECT] or rights[METRIC_BATCH_REVIEW]):
            if not rights[METRIC_REPORT]:
                raise HTTPException(404, "未找到可查看的填报批次")
            query = query.where(self.batch_rows(MetricBatch.id).where(MetricBatchRow.assignee_id == self.user_id).exists())
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        batch = await self.db.scalar(query)
        if batch is None:
            raise HTTPException(404, "未找到可查看的填报批次")
        if lock:
            if not await self.authorize(SUMMARY, resource.id):
                raise HTTPException(404, "批次权限已变更")
            rights = {action: allowed and await self.authorize(action, resource.id) for action, allowed in rights.items()}
            if not any(rights.values()):
                raise HTTPException(404, "批次权限已变更")
        version = await self.version(definition_id, batch.version_id)
        return batch, version, rights

    async def batch_detail(self, definition_id, batch_id):
        batch, version, rights = await self.context(definition_id, batch_id)
        staff = rights[METRIC_COLLECT] or rights[METRIC_BATCH_REVIEW]
        query = self.batch_rows(batch.id)
        if not staff:
            query = query.where(MetricBatchRow.assignee_id == self.user_id)
        rows = (await self.db.scalars(query.order_by(MetricBatchRow.id))).all()
        ready = all(row.provenance is not None for row in rows)
        actions = []
        if rights[METRIC_COLLECT] and batch.status in EDITABLE and ready:
            actions.append("submit")
        if rights[METRIC_BATCH_REVIEW] and batch.status == "submitted" and await self.independent(batch, rows):
            actions += ["approve", "return"]
        successor = await self.db.scalar(self.batches(definition_id).where(MetricBatch.previous_id == batch.id)) if staff and batch.status == "approved" else None
        return dict(
            public(batch, *BATCH_FIELDS),
            formula={key: version.formula[key] for key in ("kind", "unit", "zero_denominator")},
            rows=[
                dict(
                    public(row, "id", "organisation", "assignee_id", "numerator", "denominator", "provenance", "revision"),
                    editable=batch.status in EDITABLE and rights[METRIC_REPORT] and row.assignee_id == self.user_id,
                )
                for row in rows
            ],
            actions=actions,
            can_correct=rights[METRIC_COLLECT] and batch.status == "approved" and successor is None,
            can_seal=rights[METRIC_COLLECT] and batch.status == "approved" and not batch.sealed_at and successor is None,
            can_reassign=rights[METRIC_COLLECT] and batch.status in EDITABLE,
            successor_id=successor.id if successor else None,
            totals=totals(version.formula, rows) if staff and ready else None,
            history=[{key: item[key] for key in ("action", "actor", "at", "reason")} for item in batch.workflow if item["action"] in {"submit", "approve", "return", "seal"}],
        )

    async def independent(self, batch, rows):
        submit = next((item for item in reversed(batch.workflow) if item["action"] == "submit"), None)
        if submit is None or self.user_id in (batch.created_by, submit["actor"]) or any(self.user_id in (row.assignee_id, row.provenance["actor"]) for row in rows):
            return False
        previous_entry = await self.db.scalar(
            select(Audit.id)
            .where(
                Audit.tenant_id == self.tenant_id,
                Audit.target_id == batch.id,
                Audit.actor_id == self.user_id,
                Audit.action.in_(("metric.batch.entry", "metric.batch.import")),
            )
            .limit(1)
        )
        return previous_entry is None

    async def eligible_assignee(self, resource_id, user_id):
        user = await self.user(user_id)
        access = HospitalAccessService(self.db, self.tenant_id, user_id)
        if not await access.authorize(METRIC_REPORT, resource_id) or not await access.authorize(SUMMARY, resource_id):
            raise HTTPException(422, "所选填报人缺少该指标的填报权限")
        return user.name or user.username

    async def assignment_rows(self, resource_id, formula, assignments):
        dimensions = set(formula["dimensions"])
        people = {}
        for user_id in dict.fromkeys(row.assignee_id for row in assignments):
            people[user_id] = await self.eligible_assignee(resource_id, user_id)
        result = {}
        for row in assignments:
            if bool(row.campus_id) != ("campus" in dimensions) or bool(row.department_id) != ("department" in dimensions):
                raise HTTPException(422, "分工须填写口径启用的院区和科室维度")
            key = f"{row.campus_id or 0}:{row.department_id or 0}"
            if key in result:
                raise HTTPException(422, "同一院区与科室只能分配一条汇总填报")
            campus = await self.scoped(Campus, row.campus_id, Campus.active.is_(True)) if row.campus_id else None
            department = await self.department(row.department_id) if row.department_id else None
            result[key] = MetricBatchRow(
                tenant_id=self.tenant_id,
                scope_key=key,
                assignee_id=row.assignee_id,
                revision=0,
                organisation={
                    "campus_id": row.campus_id,
                    "campus": campus.name if campus else None,
                    "department_id": row.department_id,
                    "department": department.name if department else None,
                    "assignee": people[row.assignee_id],
                },
            )
        return list(result.values())

    async def prior(self, definition_id, key, fingerprint):
        prior = await self.db.scalar(self.batches(definition_id).where(MetricBatch.created_by == self.user_id, MetricBatch.request_key == key))
        if prior and prior.request_digest != fingerprint:
            raise HTTPException(409, "幂等键已用于其他操作")
        return prior

    async def add_batch(self, values, rows, key, fingerprint):
        batch = MetricBatch(
            tenant_id=self.tenant_id,
            status="draft",
            revision=0,
            request_key=key,
            request_digest=fingerprint,
            created_by=self.user_id,
            created_at=utcnow(),
            workflow=[],
            **values,
        )
        self.db.add(batch)
        await self.flush()
        for row in rows:
            row.batch_id = batch.id
            self.db.add(row)
        self.audit("metric.batch.create", batch.id, version_id=batch.version_id, previous_id=batch.previous_id, rows=len(rows))
        return public(batch, *BATCH_FIELDS)

    async def create_batch(self, definition_id, data, key):
        _, resource, *_ = await self.definition(definition_id, METRIC_COLLECT, lock=True)
        fingerprint = digest({"create": data.model_dump(mode="json")})
        if prior := await self.prior(definition_id, key, fingerprint):
            return public(prior, *BATCH_FIELDS)
        version = await self.version(definition_id, data.version_id)
        if data.period not in version.formula["periods"]:
            raise HTTPException(422, "所选统计周期未在口径中启用")
        try:
            ends_on = period_end(data.period, data.starts_on, data.cutoff)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        duplicate = await self.db.scalar(
            self.batches(definition_id).where(MetricBatch.version_id == data.version_id, MetricBatch.period == data.period, MetricBatch.starts_on == data.starts_on, MetricBatch.previous_id.is_(None))
        )
        if duplicate:
            raise HTTPException(409, "该口径和统计时段已有批次")
        rows = await self.assignment_rows(resource.id, version.formula, data.assignments)
        values = dict(data.model_dump(exclude={"assignments"}), definition_id=definition_id, ends_on=ends_on)
        return await self.add_batch(values, rows, key, fingerprint)

    async def correct_batch(self, definition_id, batch_id, data, key):
        await self.definition(definition_id, METRIC_COLLECT, lock=True)
        request = {"correct": batch_id, "reason": data.reason}
        if data.cutoff is not None:
            request["cutoff"] = data.cutoff.isoformat()
        fingerprint = digest(request)
        if prior := await self.prior(definition_id, key, fingerprint):
            return public(prior, *BATCH_FIELDS)
        old = await self.db.scalar(self.batches(definition_id).where(MetricBatch.id == batch_id).with_for_update())
        if old is None or old.status != "approved":
            raise HTTPException(409, "仅可补正已审核的批次")
        if await self.db.scalar(self.batches(definition_id).where(MetricBatch.previous_id == old.id)):
            raise HTTPException(409, "该批次已有后续补正，请从后续批次办理")
        if data.cutoff is not None and (not old.sealed_at or data.cutoff <= old.cutoff):
            raise HTTPException(422, "迟到补报须从已封账批次发起，并指定更晚的数据截止日")
        rows = [
            MetricBatchRow(
                tenant_id=self.tenant_id,
                scope_key=row.scope_key,
                organisation=row.organisation,
                assignee_id=row.assignee_id,
                numerator=row.numerator,
                denominator=row.denominator,
                provenance=row.provenance,
                revision=0,
            )
            for row in await self.db.scalars(self.batch_rows(old.id).order_by(MetricBatchRow.id))
        ]
        values = {name: getattr(old, name) for name in ("definition_id", "version_id", "period", "starts_on", "ends_on", "cutoff")}
        if data.cutoff is not None:
            values.update(cutoff=data.cutoff, revision_kind="late")
        else:
            values["revision_kind"] = "sealed_revision" if old.sealed_at else "correction"
        return await self.add_batch(dict(values, previous_id=old.id, reason=data.reason), rows, key, fingerprint)

    def seal_runs(self, batch):
        return (
            select(MetricRun)
            .join(MetricSnapshot, and_(MetricSnapshot.tenant_id == MetricRun.tenant_id, MetricSnapshot.id == MetricRun.snapshot_id))
            .where(
                MetricRun.tenant_id == self.tenant_id,
                MetricSnapshot.batch_id == batch.id,
                MetricRun.status == "succeeded",
                MetricRun.evaluation.is_(None),
            )
        )

    async def seal_options(self, definition_id, batch_id, offset):
        await self.definition(definition_id, METRIC_COLLECT)
        batch, _, _ = await self.context(definition_id, batch_id)
        runs = (await self.db.scalars(self.seal_runs(batch).order_by(MetricRun.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {"items": [public(run, "id", "finished_at") for run in runs[:PAGE_SIZE]], "has_more": len(runs) > PAGE_SIZE}

    async def seal(self, definition_id, batch_id, data, key):
        await self.definition(definition_id, METRIC_COLLECT, lock=True)
        batch, _, rights = await self.context(definition_id, batch_id, lock=True)
        if not rights[METRIC_COLLECT]:
            raise HTTPException(404, "没有批次封账权限")
        fingerprint = digest({"seal": data.model_dump(mode="json")})
        if self.prior_action(batch, key, fingerprint):
            return public(batch, *BATCH_FIELDS)
        if batch.status != "approved" or batch.sealed_at or batch.revision != data.revision:
            raise HTTPException(409, "批次尚未审核、已封账或修订已变化")
        if await self.db.scalar(self.batches(definition_id).where(MetricBatch.previous_id == batch.id)):
            raise HTTPException(409, "该批次已有后续修订")
        run = await self.db.scalar(self.seal_runs(batch).where(MetricRun.id == data.run_id))
        if run is None:
            raise HTTPException(422, "请选择由本批次和原口径生成的成功运行")
        batch.sealed_at, batch.sealed_run_id = utcnow(), run.id
        self.log(batch, "seal", data.reason, key, fingerprint, run_id=run.id)
        self.audit("metric.batch.seal", batch.id, run_id=run.id, reason=data.reason)
        return public(batch, *BATCH_FIELDS)

    async def entry_context(self, definition_id, batch_id, *, lock=False):
        batch, version, rights = await self.context(definition_id, batch_id, lock=lock)
        if not rights[METRIC_REPORT]:
            raise HTTPException(404, "未找到可填报的批次")
        rows = (await self.db.scalars(self.batch_rows(batch.id).where(MetricBatchRow.assignee_id == self.user_id).order_by(MetricBatchRow.id).execution_options(populate_existing=True))).all()
        if not rows:
            raise HTTPException(404, "没有分配给本人的填报行")
        return batch, version, {str(row.id): row for row in rows}

    def store_entry(self, row, entry, mode, **details):
        row.numerator, row.denominator = entry.numerator, entry.denominator
        row.provenance = {"mode": mode, "source": entry.source, "at": utcnow().isoformat() + "Z", "actor": self.user_id, **details}
        row.revision += 1

    async def save_entry(self, definition_id, batch_id, row_id, data):
        batch, version, rows = await self.entry_context(definition_id, batch_id, lock=True)
        row = rows.get(str(row_id))
        if row is None:
            raise HTTPException(404, "未找到本人填报行")
        if batch.status not in EDITABLE or row.revision != data.revision:
            raise HTTPException(409, "批次已锁定或填报行已有新版本")
        if issue := entry_error(version.formula, data):
            raise HTTPException(422, issue)
        self.store_entry(row, data, "manual")
        batch.revision += 1
        self.audit("metric.batch.entry", batch.id, row_id=row.id, revision=row.revision)
        return {"revision": row.revision}

    async def csv_template(self, definition_id, batch_id):
        batch, _, rows = await self.entry_context(definition_id, batch_id)
        return template(batch, rows.values())

    async def reassign(self, definition_id, batch_id, row_id, data):
        batch, _, rights = await self.context(definition_id, batch_id, lock=True)
        if not rights[METRIC_COLLECT]:
            raise HTTPException(404, "缺少填报统筹权限")
        row = await self.db.scalar(self.batch_rows(batch.id).where(MetricBatchRow.id == row_id))
        if row is None:
            raise HTTPException(404, "未找到填报分工")
        if batch.status not in EDITABLE or row.revision != data.revision:
            raise HTTPException(409, "批次已锁定或填报行已有新版本")
        _, resource, *_ = await self.definition(definition_id, METRIC_COLLECT)
        name = await self.eligible_assignee(resource.id, data.assignee_id)
        self.audit("metric.batch.reassign", batch.id, row_id=row.id, previous=row.assignee_id, assignee=data.assignee_id, reason=data.reason)
        row.assignee_id = data.assignee_id
        row.organisation = dict(row.organisation, assignee=name)
        row.revision += 1
        batch.revision += 1
        return {"revision": row.revision}

    async def import_csv(self, definition_id, batch_id, content, filename, key):
        batch, version, rows = await self.entry_context(definition_id, batch_id, lock=key is not None)
        content_hash = sha256(content).hexdigest()
        fingerprint = digest({"hash": content_hash, "filename": filename})
        if key:
            prior = self.prior_action(batch, key, fingerprint)
            if prior:
                return {"accepted": prior["count"], "errors": [], "committed": True}
        if batch.status not in EDITABLE:
            raise HTTPException(409, "批次已提交锁定")
        accepted, errors = parse_csv(content, batch, rows, version.formula)
        result = {"accepted": len(accepted), "errors": errors, "committed": False}
        if key and not errors:
            for row, entry in accepted:
                self.store_entry(row, entry, "csv", filename=filename, sha256=content_hash)
            batch.revision += 1
            self.log(batch, "import", filename, key, fingerprint, count=len(accepted))
            result["committed"] = True
            self.audit("metric.batch.import", batch.id, rows=len(accepted), sha256=content_hash)
        return result

    def prior_action(self, batch, key, fingerprint):
        prior = next((row for row in batch.workflow if row["key"] == key and row["actor"] == self.user_id), None)
        if prior and prior["digest"] != fingerprint:
            raise HTTPException(409, "幂等键已用于其他操作")
        return prior

    def log(self, batch, action, reason, key, fingerprint, **details):
        batch.workflow = [
            *batch.workflow,
            {"action": action, "reason": reason, "actor": self.user_id, "at": utcnow().isoformat() + "Z", "key": key, "digest": fingerprint, **details},
        ]

    async def batch_action(self, definition_id, batch_id, data, key):
        batch, _, rights = await self.context(definition_id, batch_id, lock=True)
        permission = METRIC_COLLECT if data.action == "submit" else METRIC_BATCH_REVIEW
        if not rights[permission]:
            raise HTTPException(404, "缺少对应的批次办理权限")
        fingerprint = digest(data.model_dump(mode="json"))
        if self.prior_action(batch, key, fingerprint):
            return public(batch, *BATCH_FIELDS)
        if batch.revision != data.revision:
            raise HTTPException(409, "批次已有新修订，请刷新")
        rows = (await self.db.scalars(self.batch_rows(batch.id))).all()
        if data.action == "submit":
            if batch.status not in EDITABLE or not rows or any(row.provenance is None for row in rows):
                raise HTTPException(409, "所有分工完成后才可提交")
            batch.status = "submitted"
        else:
            if batch.status != "submitted" or not await self.independent(batch, rows):
                raise HTTPException(409, "仅独立审核员可办理已提交批次")
            if data.action == "approve":
                batch.status, batch.reviewed_at = "approved", utcnow()
            else:
                batch.status = "returned"
        batch.revision += 1
        self.log(batch, data.action, data.reason, key, fingerprint)
        self.audit("metric.batch." + data.action, batch.id, revision=batch.revision, reason=data.reason)
        return public(batch, *BATCH_FIELDS)
