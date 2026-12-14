"""Issue assignment, versioned remediation proof, and independent closure."""

from fastapi import HTTPException
from sqlalchemy import and_, select

from ..access import ASSESS_MANAGE, utcnow
from ..archive.custody import hospital_date
from ..archive.evidence_model import EvidenceReference
from ..archive.service import digest
from ..service import public
from .issue_workflow import advance_issue, issue_actions, issue_data
from .model import AssessmentReminder, AssessmentRound, RoundItem, StandardNode
from .review import AssessmentReviewService, event_view
from .review_model import AssessmentEvent, AssessmentIssue
from .schema import INSPECTION
from .service import EDIT, VIEW, page

FIX = "assessment_fix"


class AssessmentWorkflowService(AssessmentReviewService):
    async def issue_context(self, business_type, project_id, round_id, node_id, *, action=VIEW, lock=False, initialize=False):
        project, resource, standard = await self.project(business_type, project_id, action, lock=lock)
        round_row = await self.round_for(project, round_id)
        node = await self.actionable_node(standard, node_id)
        self.require_round_node(round_row, node_id)
        item = await self.item_row(round_row, node_id, initialize=initialize)
        return project, resource, round_row, node, item

    issue_data = staticmethod(issue_data)

    def notify_issue(self, issue, recipient, message):
        if recipient != self.user_id:
            self.db.add(
                AssessmentReminder(
                    tenant_id=self.tenant_id,
                    item_id=issue.item_id,
                    actor_id=self.user_id,
                    recipient_id=recipient,
                    reason=message,
                    request_key=f"issue:{issue.id}:{issue.revision}",
                    delivered_at=utcnow(),
                )
            )

    async def dispatch_issue(self, business_type, project_id, round_id, node_id, data, key):
        project, resource, round_row, _, item = await self.issue_context(
            business_type,
            project_id,
            round_id,
            node_id,
            action=ASSESS_MANAGE,
            lock=True,
            initialize=True,
        )
        if data.assignee_id == data.reviewer_id:
            raise HTTPException(422, "整改责任人与复核人须为不同账号")
        for participant in {data.assignee_id, data.reviewer_id}:
            if not await self.person_has_access(participant, resource.id, EDIT, VIEW):
                raise HTTPException(422, "指定人员当前无项目办理权限")
        fingerprint = digest(data.model_dump(mode="json"))
        old = await self.db.scalar(
            select(AssessmentIssue).where(
                AssessmentIssue.tenant_id == self.tenant_id,
                AssessmentIssue.item_id == item.id,
                AssessmentIssue.created_by == self.user_id,
                AssessmentIssue.request_key == key,
            )
        )
        if old:
            if old.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他整改问题")
            return self.issue_data(old)
        duplicate = await self.db.scalar(
            self.project_issues(project.id, round_row.number)
            .where(RoundItem.node_id == node_id, AssessmentIssue.title == data.title, AssessmentIssue.finding == data.finding)
            .order_by(AssessmentIssue.id)
            .limit(1)
        )
        if duplicate:
            raise HTTPException(409, f"同一问题已登记为 #{duplicate.id}，请沿用既有整改记录")
        if data.due_on < hospital_date(utcnow()):
            raise HTTPException(422, "整改截止日不能早于今天")
        issue = AssessmentIssue(
            tenant_id=self.tenant_id,
            item_id=item.id,
            **data.model_dump(),
            kind="inspection_finding" if business_type == INSPECTION else "accreditation_gap",
            created_by=self.user_id,
            status="assigned",
            revision=0,
            attempt=1,
            request_key=key,
            request_digest=fingerprint,
            created_at=utcnow(),
        )
        self.db.add(issue)
        await self.flush()
        self.log_event("issue", issue, "dispatch", data.finding[:500], {"node_id": node_id, "round_id": round_id, "project_id": project_id})
        self.notify_issue(issue, issue.assignee_id, "有一项整改已派发给您，请进入条目办理。")
        return self.issue_data(issue)

    def project_issues(self, project_id, number):
        return (
            select(AssessmentIssue)
            .join(RoundItem, and_(RoundItem.tenant_id == AssessmentIssue.tenant_id, RoundItem.id == AssessmentIssue.item_id))
            .join(AssessmentRound, and_(AssessmentRound.tenant_id == RoundItem.tenant_id, AssessmentRound.id == RoundItem.round_id))
            .where(AssessmentIssue.tenant_id == self.tenant_id, AssessmentRound.project_id == project_id, AssessmentRound.number <= number)
        )

    async def list_issues(self, business_type, project_id, round_id, offset, status, mine, node_id=None):
        project, _, _ = await self.project(business_type, project_id)
        round_row = await self.round_for(project, round_id)
        query = self.project_issues(project.id, round_row.number).join(
            StandardNode, and_(StandardNode.tenant_id == RoundItem.tenant_id, StandardNode.id == RoundItem.node_id),
        ).add_columns(StandardNode, AssessmentRound.id)
        if round_row.scope_node_ids is not None:
            query = query.where(RoundItem.node_id.in_(round_row.scope_node_ids))
        if node_id:
            query = query.where(StandardNode.id == node_id)
        if mine:
            query = query.where((AssessmentIssue.assignee_id == self.user_id) | (AssessmentIssue.reviewer_id == self.user_id))
        if status == "active":
            query = query.where(AssessmentIssue.status != "closed")
        elif status != "all":
            query = query.where(AssessmentIssue.status == status)
        rows = (await self.db.execute(query.order_by(AssessmentIssue.due_on, AssessmentIssue.id).offset(offset).limit(51))).all()
        return page(rows, lambda row: dict(self.issue_data(row[0]), node_id=row[1].id, node_title=row[1].title, node_code=row[1].code, origin_round_id=row[2]))

    def issue_actions(self, issue, can_edit):
        return issue_actions(issue, self.user_id, can_edit)

    async def issue_for(self, item, issue_id):
        if item is None:
            raise HTTPException(404, "未找到该条目的问题")
        return await self.scoped(AssessmentIssue, issue_id, AssessmentIssue.item_id == item.id)

    async def issue_proofs(self, issue, *, current=False):
        query = select(EvidenceReference).where(
            EvidenceReference.tenant_id == self.tenant_id,
            EvidenceReference.target_kind == FIX,
            EvidenceReference.target_id == issue.id,
        )
        if current:
            query = query.where(EvidenceReference.target_revision == issue.attempt)
        return list(await self.db.scalars(query.order_by(EvidenceReference.id.desc())))

    async def issue_detail(self, business_type, project_id, round_id, node_id, issue_id):
        _, resource, _, _, item = await self.issue_context(business_type, project_id, round_id, node_id)
        issue = await self.issue_for(item, issue_id)
        records = await self.issue_proofs(issue)
        visible = await self.source_map(records)
        events = await self.db.scalars(self.events("issue", issue.id).order_by(AssessmentEvent.revision.desc()).limit(50))
        can_edit = await self.authorize(EDIT, resource.id)
        return dict(
            self.issue_data(issue),
            actions=self.issue_actions(issue, can_edit),
            can_attach=can_edit and self.user_id == issue.assignee_id and issue.status in ("assigned", "in_progress"),
            can_reassign=issue.status in ("assigned", "in_progress", "pending_review") and await self.authorize(ASSESS_MANAGE, resource.id),
            proofs=[self.describe(row, visible.get(row.source_version_id), False) for row in records],
            history=[event_view(row) for row in events],
        )

    async def attach_proof(self, business_type, project_id, round_id, node_id, issue_id, data, key):
        _, _, _, _, item = await self.issue_context(business_type, project_id, round_id, node_id, action=EDIT, lock=True)
        issue = await self.issue_for(item, issue_id)
        if issue.assignee_id != self.user_id:
            raise HTTPException(404, "未找到可举证的整改问题")
        source = await self.source(data.source_version_id, chunk=bool(data.chunk_key))
        if source is None:
            raise HTTPException(404, "未找到可引用的整改来源")
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(EvidenceReference).where(
                EvidenceReference.tenant_id == self.tenant_id,
                EvidenceReference.target_kind == FIX,
                EvidenceReference.target_id == issue.id,
                EvidenceReference.created_by == self.user_id,
                EvidenceReference.request_key == key,
            )
        )
        if prior:
            if prior.target_revision != issue.attempt or prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他举证")
            return self.describe(prior, source, False)
        if issue.status not in ("assigned", "in_progress"):
            raise HTTPException(409, "仅办理中的整改可继续举证")
        approval, location = await self.source_provenance(data.source_version_id, data.chunk_key)
        row = EvidenceReference(
            tenant_id=self.tenant_id,
            target_kind=FIX,
            target_id=issue.id,
            target_revision=issue.attempt,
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
        self.audit("assessment.issue.proof", issue.id, evidence_id=row.id, attempt=issue.attempt)
        return self.describe(row, source, False)

    async def act_issue(self, business_type, project_id, round_id, node_id, issue_id, data):
        _, resource, _, _, item = await self.issue_context(business_type, project_id, round_id, node_id, action=EDIT, lock=True)
        issue = await self.issue_for(item, issue_id)
        if self.user_id not in {issue.assignee_id, issue.reviewer_id}:
            raise HTTPException(404, "未找到可办理的问题")
        self.check_revision(issue, data.revision)
        if data.action not in self.issue_actions(issue, True):
            raise HTTPException(409, "当前责任或整改状态不允许此操作")
        snapshot = {"attempt": issue.attempt}
        if data.action == "submit":
            if not await self.person_has_access(issue.reviewer_id, resource.id, EDIT, VIEW):
                raise HTTPException(409, "整改复核人当前没有办理权限")
            proof = await self.issue_proofs(issue, current=True)
            if not proof:
                raise HTTPException(409, "请先关联整改证据")
            await self.require_sources(proof)
            if issue.reviewer_id in {row.created_by for row in proof}:
                raise HTTPException(403, "举证人与复核人须为不同账号")
            snapshot["evidence_ids"] = [row.id for row in proof]
        elif data.action in ("return", "withdraw", "close"):
            submitted = await self.latest_event("issue", issue.id, "submit")
            if submitted is None or submitted.snapshot.get("attempt") != issue.attempt:
                raise HTTPException(409, "未找到本次举证快照")
            snapshot["submission_id"] = submitted.id
            proof = await self.issue_proofs(issue, current=True)
            if {row.id for row in proof} != set(submitted.snapshot["evidence_ids"]):
                raise HTTPException(409, "本次举证与提交记录不一致")
            if data.action == "close":
                if submitted.actor_id == self.user_id or self.user_id in {row.created_by for row in proof}:
                    raise HTTPException(403, "提交人不能关闭本人整改")
                await self.require_sources(proof)
            for row in proof:
                row.status = "confirmed" if data.action == "close" else "discarded"
                if data.action != "withdraw":
                    row.reviewed_by, row.reviewed_at = self.user_id, utcnow()
        advance_issue(issue, data.action)
        issue.revision += 1
        self.log_event("issue", issue, data.action, data.reason, snapshot)
        if data.action == "submit":
            self.notify_issue(issue, issue.reviewer_id, "整改举证已提交，请进入条目复核。")
        elif data.action in ("return", "close"):
            message = "整改已退回，请查看办理记录并补充举证。" if data.action == "return" else "整改经复核已关闭。"
            self.notify_issue(issue, issue.assignee_id, message)
        return self.issue_data(issue)

    async def reassign_issue(self, business_type, project_id, round_id, node_id, issue_id, data):
        _, resource, _, _, item = await self.issue_context(business_type, project_id, round_id, node_id, action=ASSESS_MANAGE, lock=True)
        issue = await self.issue_for(item, issue_id)
        self.check_revision(issue, data.revision)
        if issue.status == "closed" or (issue.status == "pending_review" and data.assignee_id != issue.assignee_id):
            raise HTTPException(409, "本次举证待复核时仅可更换复核人")
        if data.assignee_id == data.reviewer_id:
            raise HTTPException(422, "整改责任人与复核人须为不同账号")
        for participant in {data.assignee_id, data.reviewer_id}:
            if not await self.person_has_access(participant, resource.id, EDIT, VIEW):
                raise HTTPException(422, "指定人员当前无项目办理权限")
        if data.reviewer_id in {row.created_by for row in await self.issue_proofs(issue, current=True)}:
            raise HTTPException(422, "当前举证人不能担任复核人")
        previous = public(issue, "assignee_id", "reviewer_id")
        issue.assignee_id, issue.reviewer_id = data.assignee_id, data.reviewer_id
        issue.revision += 1
        self.log_event("issue", issue, "reassign", data.reason, {"previous": previous, "current": public(issue, "assignee_id", "reviewer_id")})
        self.notify_issue(issue, issue.assignee_id, "整改分工已调整，请查看条目办理记录。")
        self.notify_issue(issue, issue.reviewer_id, "整改复核分工已调整，请查看条目办理记录。")
        return self.issue_data(issue)
