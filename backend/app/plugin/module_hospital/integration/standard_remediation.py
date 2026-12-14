"""Route confirmed reconciliation discrepancies through the shared issue workflow."""

from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, NonNegativeInt, PositiveInt, model_validator
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import undefer

from ..access import SUBMISSION_REVIEW, utcnow
from ..archive.custody import hospital_date
from ..assessment.issue_workflow import advance_issue, issue_actions, issue_data
from ..assessment.review import event_view
from ..assessment.review_model import AssessmentEvent, AssessmentIssue
from .model import StandardAttribution as Attribution
from .model import StandardMatchRun as Run
from .model import StandardReleaseBundle, StandardSubmissionBatch
from .model import StandardRemediation as Work
from .model import StandardRemediationSource as Source
from .schema import AccessReference, Input, Text
from .standard_datasets import snapshot_hash
from .standard_submission import StandardSubmissions

KIND = "integration_gap"
Severity = Literal["normal", "high", "urgent"]
Action = Literal["start", "submit", "withdraw", "return", "close", "escalate", "reassign"]


class DispatchRemediation(Input):
    attribution_id: PositiveInt
    title: str = Field(min_length=1, max_length=150)
    measure: str = Field(min_length=1, max_length=2000)
    assignee_id: PositiveInt
    reviewer_id: PositiveInt
    due_on: date
    severity: Severity


class LinkOccurrence(Input):
    attribution_id: PositiveInt
    revision: NonNegativeInt
    reason: Text


class RemediationProof(Input):
    kind: Literal["rematch", "false_positive"]
    evidence_ref: AccessReference
    run_id: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_run(self):
        if (self.kind == "rematch") != (self.run_id is not None):
            raise ValueError("重采重算举证须填写新的院省核对运行编号")
        return self


class RemediationAction(Input):
    action: Action
    revision: NonNegativeInt
    reason: Text
    proof: RemediationProof | None = None
    escalated_to: PositiveInt | None = None
    assignee_id: PositiveInt | None = None
    reviewer_id: PositiveInt | None = None
    due_on: date | None = None

    @model_validator(mode="after")
    def validate_fields(self):
        if (self.action == "submit") != (self.proof is not None):
            raise ValueError("提交整改须提供举证")
        if (self.action == "escalate") != (self.escalated_to is not None):
            raise ValueError("升级须指明接收人")
        participants = self.assignee_id is not None or self.reviewer_id is not None or self.due_on is not None
        if self.action == "reassign":
            if self.assignee_id is None or self.reviewer_id is None:
                raise ValueError("调整分工须明确主责与复核人")
        elif participants:
            raise ValueError("仅调整分工可更改人员和期限")
        return self


def run_scope(run, submission, bundle):
    alignment = run.parameters["alignment"]
    return (alignment["organisation_ref"], alignment["business_on"], alignment["table_key"], alignment["grain"], submission.channel_ref, bundle.dataset_id, bundle.scope_code)


def check_run(row):
    if snapshot_hash([row.parameters, row.summary, row.findings]) != row.sha256:
        raise HTTPException(409, "明细核对运行摘要无法核验")


class StandardRemediations(StandardSubmissions):
    async def query(self, review):
        visible = (await self.batches()).with_only_columns(StandardSubmissionBatch.id)
        query = (
            select(AssessmentIssue, Work, Attribution, Run)
            .join(Work, and_(Work.issue_id == AssessmentIssue.id, Work.tenant_id == AssessmentIssue.tenant_id))
            .join(Attribution, and_(Attribution.id == Work.root_attribution_id, Attribution.tenant_id == Work.tenant_id))
            .join(Run, and_(Run.id == Attribution.run_id, Run.tenant_id == Attribution.tenant_id))
            .where(AssessmentIssue.tenant_id == self.tenant_id, AssessmentIssue.kind == KIND, Run.submission_id.in_(visible))
        )
        if not review:
            query = query.where(AssessmentIssue.assignee_id == self.user_id)
        return query

    async def task(self, issue_id, *, lock=False):
        _, review = await self.require_view()
        query = (await self.query(review)).where(AssessmentIssue.id == issue_id)
        if lock:
            query = query.with_for_update(of=AssessmentIssue)
        row = (await self.db.execute(query)).one_or_none()
        if row is None:
            raise HTTPException(404, "没有可查阅的院省整改任务")
        return row

    def describe(self, row, review):
        issue, work, case, run = row
        actions = issue_actions(issue, self.user_id)
        if not review:
            actions = [action for action in actions if action not in ("return", "close")]
        if review and issue.status != "closed":
            actions = [*actions, "reassign"]
            if issue.due_on < hospital_date(utcnow()):
                actions.append("escalate")
        return dict(
            issue_data(issue),
            severity=work.severity,
            escalated_to=work.escalated_to,
            outcome=work.outcome,
            root_attribution_id=case.id,
            submission_id=run.submission_id,
            run_id=run.id,
            actions=actions,
        )

    async def list_tasks(self, offset, mine, status, attribution_id=None):
        _, review = await self.require_view()
        query = await self.query(review)
        if mine:
            query = query.where(or_(AssessmentIssue.assignee_id == self.user_id, AssessmentIssue.reviewer_id == self.user_id, Work.escalated_to == self.user_id))
        if status == "active":
            query = query.where(AssessmentIssue.status != "closed")
        elif status == "closed":
            query = query.where(AssessmentIssue.status == "closed")
        if attribution_id is not None:
            query = query.where(
                select(Source.id).where(Source.tenant_id == self.tenant_id, Source.attribution_id == attribution_id, Source.issue_id == AssessmentIssue.id).exists(),
            )
        rows = (await self.db.execute(query.order_by(AssessmentIssue.due_on, AssessmentIssue.id).offset(offset).limit(51))).all()
        return {"items": [self.describe(row, review) for row in rows[:50]], "has_more": len(rows) > 50, "can_dispatch": review}

    def issue_events(self, issue_id):
        return select(AssessmentEvent).where(
            AssessmentEvent.tenant_id == self.tenant_id,
            AssessmentEvent.target_kind == "issue",
            AssessmentEvent.target_id == issue_id,
        )

    async def task_detail(self, issue_id, offset):
        _, review = await self.require_view()
        row = await self.task(issue_id)
        sources = list(await self.db.scalars(select(Source).where(Source.tenant_id == self.tenant_id, Source.issue_id == issue_id).order_by(Source.id)))
        events = list(await self.db.scalars(self.issue_events(issue_id).order_by(AssessmentEvent.revision.desc()).offset(offset).limit(51)))
        proof_submissions = {item.snapshot["proof"]["submission_id"] for item in events if item.snapshot.get("proof", {}).get("submission_id")}
        visible_proofs = (
            set(
                await self.db.scalars(
                    (await self.batches())
                    .with_only_columns(StandardSubmissionBatch.id)
                    .where(
                        StandardSubmissionBatch.id.in_(proof_submissions),
                    )
                )
            )
            if proof_submissions
            else set()
        )
        return dict(
            self.describe(row, review),
            sources=[item.evidence for item in sources],
            history_truncated=len(events) > 50,
            history=[self.describe_event(item, visible_proofs) for item in events[:50]],
        )

    @staticmethod
    def describe_event(event, visible_proofs):
        evidence = {key: value for key, value in event.snapshot.items() if key not in {"request_key", "request_hash"}}
        proof = evidence.get("proof")
        if proof and proof.get("submission_id") and proof["submission_id"] not in visible_proofs:
            evidence["proof"] = {"kind": proof["kind"], "restricted": True}
        return dict(event_view(event), evidence=evidence)

    async def match_run(self, run_id):
        row = await self.db.scalar(select(Run).options(undefer(Run.findings)).where(Run.tenant_id == self.tenant_id, Run.id == run_id))
        if row is None:
            raise HTTPException(404, "没有可用于整改的核对运行")
        submission = await self.submission(row.submission_id)
        check_run(row)
        return row, submission

    async def attribution_source(self, attribution_id):
        row = await self.db.scalar(select(Attribution).where(Attribution.tenant_id == self.tenant_id, Attribution.id == attribution_id).with_for_update())
        if row is None:
            raise HTTPException(404, "没有可用于整改的归因")
        run, submission = await self.match_run(row.run_id)
        if row.status != "confirmed" or row.run_sha256 != run.sha256 or row.category == "reasonable_caliber":
            raise HTTPException(409, "须选择已确认且需要整改的归因")
        return row, run, submission

    async def participants(self, submission_id, assignee_id, reviewer_id):
        if assignee_id == reviewer_id:
            raise HTTPException(422, "主责与复核须为不同账号")
        await self.check_person(submission_id, assignee_id, review_required=False)
        await self.check_person(submission_id, reviewer_id, review_required=True)

    async def check_person(self, submission_id, user_id, *, review_required):
        service = StandardSubmissions(self.db, self.tenant_id, user_id)
        operate, review = await service.permissions()
        if not (review or (operate and not review_required)):
            raise HTTPException(422, "指定人员当前缺少对应的报送办理权限")
        await service.submission(submission_id)

    async def attached(self, case, fingerprint, key, issue_id=None):
        existing = await self.db.scalar(select(Source).where(Source.tenant_id == self.tenant_id, Source.attribution_id == case.id))
        if existing and (existing.created_by != self.user_id or existing.request_key != key or existing.request_hash != fingerprint or (issue_id is not None and existing.issue_id != issue_id)):
            raise HTTPException(409, "该归因已关联整改")
        return existing

    def add_source(self, issue, case, run, submission, key, fingerprint):
        self.db.add(
            Source(
                tenant_id=self.tenant_id,
                issue_id=issue.id,
                attribution_id=case.id,
                evidence={
                    "attribution_id": case.id,
                    "category": case.category,
                    "scope_sha256": case.scope_sha256,
                    "run_id": run.id,
                    "run_sha256": run.sha256,
                    "submission_id": submission.id,
                    "warehouse_id": submission.warehouse_id,
                    "collection_batch_id": submission.warehouse_snapshot["collection_batch_id"],
                    "bundle_id": submission.warehouse_snapshot["bundle_id"],
                    "finding_nos": case.finding_nos,
                    "metric_versions": case.assessment["affected_metric_versions"],
                },
                request_key=key,
                request_hash=fingerprint,
                created_by=self.user_id,
                created_at=utcnow(),
            )
        )

    def log(self, issue, action, reason, snapshot):
        self.db.add(
            AssessmentEvent(
                tenant_id=self.tenant_id,
                target_kind="issue",
                target_id=issue.id,
                revision=issue.revision,
                action=action,
                actor_id=self.user_id,
                reason=reason,
                snapshot=snapshot,
                created_at=utcnow(),
            )
        )
        self.audit(f"integration.standard.remediation_{action}", issue.id, revision=issue.revision)

    async def dispatch(self, data, key):
        await self.require(SUBMISSION_REVIEW)
        case, run, submission = await self.attribution_source(data.attribution_id)
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        if existing := await self.attached(case, fingerprint, key):
            return self.describe(await self.task(existing.issue_id), True)
        await self.participants(submission.id, data.assignee_id, data.reviewer_id)
        if data.due_on < hospital_date(utcnow()):
            raise HTTPException(422, "整改时限不能早于今天")
        issue = AssessmentIssue(
            tenant_id=self.tenant_id,
            item_id=None,
            kind=KIND,
            title=data.title,
            finding=case.reason,
            measure=data.measure,
            assignee_id=data.assignee_id,
            reviewer_id=data.reviewer_id,
            due_on=data.due_on,
            status="assigned",
            revision=0,
            attempt=1,
            request_key=key,
            request_digest=fingerprint,
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(issue)
        await self.flush()
        work = Work(tenant_id=self.tenant_id, issue_id=issue.id, root_attribution_id=case.id, severity=data.severity)
        self.db.add(work)
        self.add_source(issue, case, run, submission, key, fingerprint)
        self.log(issue, "dispatch", data.measure[:500], {"attribution_id": case.id, "run_id": run.id, "severity": data.severity})
        await self.flush()
        return self.describe((issue, work, case, run), True)

    async def link(self, issue_id, data, key):
        await self.require(SUBMISSION_REVIEW)
        row = await self.task(issue_id, lock=True)
        issue, _, root, _ = row
        case, run, submission = await self.attribution_source(data.attribution_id)
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        if await self.attached(case, fingerprint, key, issue.id):
            return self.describe(row, True)
        if issue.revision != data.revision or issue.status not in ("assigned", "in_progress"):
            raise HTTPException(409, "只能为派发或办理中的任务关联重复差异")
        if (case.scope_sha256, case.category) != (root.scope_sha256, root.category):
            raise HTTPException(422, "重复差异须与原归因的版本、范围及原因类别一致")
        self.add_source(issue, case, run, submission, key, fingerprint)
        issue.revision += 1
        self.log(issue, "link_repeat", data.reason, {"attribution_id": case.id, "run_id": run.id})
        await self.flush()
        return self.describe(row, True)

    async def proof_snapshot(self, row, proof, *, include_comparison=True):
        issue, _, _, _ = row
        source_ids = list(
            await self.db.scalars(
                select(Source.id).where(Source.tenant_id == self.tenant_id, Source.issue_id == issue.id).order_by(Source.id),
            )
        )
        output = proof.model_dump(mode="json") | {"source_ids": source_ids}
        if proof.kind == "false_positive":
            return output
        candidate, new_submission = await self.match_run(proof.run_id)
        candidate_bundle = await self.scoped(StandardReleaseBundle, new_submission.warehouse_snapshot["bundle_id"])
        if candidate.mode != "province_detail":
            raise HTTPException(422, "院省差异复核须使用具有省端明细的核对运行")
        candidate_scope = run_scope(candidate, new_submission, candidate_bundle)
        originals = await self.db.scalars(select(Source).where(Source.tenant_id == self.tenant_id, Source.issue_id == issue.id))
        comparisons = {}
        for origin in originals:
            prior, prior_submission = await self.match_run(origin.evidence["run_id"])
            prior_bundle = await self.scoped(StandardReleaseBundle, prior_submission.warehouse_snapshot["bundle_id"])
            same_inputs = all(
                candidate.parameters.get(key) == prior.parameters.get(key)
                for key in (
                    "warehouse_sha256",
                    "mapping_sha256",
                    "province_detail_sha256",
                )
            )
            if candidate.id <= prior.id or same_inputs or candidate_scope != run_scope(prior, prior_submission, prior_bundle):
                raise HTTPException(422, "复核运行须晚于原核对、范围一致且具有更新的实际输入")
            if include_comparison:
                before = prior.summary["finding_count"]
                after = candidate.summary["finding_count"]
                comparisons[prior.id] = {"run_id": prior.id, "before": before, "after": after}
        if include_comparison:
            output["comparison"] = [comparisons[key] for key in sorted(comparisons)]
        return output | {
            "run_sha256": candidate.sha256,
            "submission_id": candidate.submission_id,
            "warehouse_id": new_submission.warehouse_id,
            "collection_batch_id": new_submission.warehouse_snapshot["collection_batch_id"],
            "finding_count": candidate.summary["finding_count"],
            "bundle_id": new_submission.warehouse_snapshot["bundle_id"],
        }

    async def act(self, issue_id, data, key):
        _, review = await self.require_view()
        row = await self.task(issue_id, lock=True)
        issue, work, _, run = row
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        existing = await self.db.scalar(
            self.issue_events(issue.id).where(
                AssessmentEvent.actor_id == self.user_id,
                AssessmentEvent.snapshot["request_key"].as_string() == key,
            )
        )
        if existing:
            if existing.snapshot["request_hash"] != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他整改操作")
            return self.describe(row, review)
        if issue.revision != data.revision or data.action not in self.describe(row, review)["actions"]:
            raise HTTPException(409, "任务修订、状态或办理人已变化")
        snapshot = {"attempt": issue.attempt, "request_key": key, "request_hash": fingerprint}
        if data.action == "escalate":
            if data.escalated_to in (self.user_id, issue.assignee_id) or data.escalated_to == work.escalated_to:
                raise HTTPException(422, "请选择另一位有办理权限的升级接收人")
            await self.check_person(run.submission_id, data.escalated_to, review_required=True)
            work.escalated_to, work.escalated_at = data.escalated_to, utcnow()
            snapshot["escalated_to"] = data.escalated_to
        elif data.action == "reassign":
            await self.participants(run.submission_id, data.assignee_id, data.reviewer_id)
            if issue.status == "pending_review" and data.assignee_id != issue.assignee_id:
                raise HTTPException(409, "待复核时只能调整复核人或时限")
            if data.due_on is not None and data.due_on < hospital_date(utcnow()):
                raise HTTPException(422, "调整后的截止日不能早于今天")
            snapshot["previous"] = {"assignee_id": issue.assignee_id, "reviewer_id": issue.reviewer_id, "due_on": issue.due_on.isoformat()}
            issue.assignee_id, issue.reviewer_id = data.assignee_id, data.reviewer_id
            issue.due_on = data.due_on or issue.due_on
            snapshot["current"] = {"assignee_id": issue.assignee_id, "reviewer_id": issue.reviewer_id, "due_on": issue.due_on.isoformat()}
        else:
            await self.advance(row, data, snapshot)
        issue.revision += 1
        self.log(issue, data.action, data.reason, snapshot)
        await self.flush()
        return self.describe(row, review)

    async def advance(self, row, data, snapshot):
        issue, work, _, run = row
        if data.action == "submit":
            await self.participants(run.submission_id, issue.assignee_id, issue.reviewer_id)
            snapshot["proof"] = await self.proof_snapshot(row, data.proof)
        if data.action in ("return", "close", "withdraw"):
            submitted = await self.db.scalar(self.issue_events(issue.id).where(AssessmentEvent.action == "submit").order_by(AssessmentEvent.revision.desc()).limit(1))
            if submitted is None or submitted.snapshot["attempt"] != issue.attempt:
                raise HTTPException(409, "本次举证快照无法核验")
            snapshot["submission_event_id"] = submitted.id
            if data.action == "close":
                if submitted.actor_id == self.user_id:
                    raise HTTPException(403, "提交人不能关闭本人整改")
                proof = submitted.snapshot["proof"]
                regenerated = await self.proof_snapshot(
                    row,
                    RemediationProof.model_validate({key: proof[key] for key in ("kind", "evidence_ref", "run_id")}),
                    include_comparison="comparison" in proof,
                )
                if regenerated != proof:
                    raise HTTPException(409, "原举证与本次核对结果不一致")
                work.outcome = proof["kind"]
        advance_issue(issue, data.action)
