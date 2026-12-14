"""Human archive approvals and official version transitions."""

from datetime import timedelta
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from sqlalchemy import and_, func, select, update

from ..access import CUSTODY, utcnow
from ..model import GrantRequest, Resource
from ..service import public
from .custody_model import ArchiveCustody
from .disposition_guard import open_disposition, require_unheld
from .evidence_model import EvidenceReference, for_target
from .extraction_schema import OFFICE_TYPES, PDF, SUPPORTED_TYPES
from .files import MEDIA_SIGNATURES, ArchiveFileService
from .indexing import queue_index, withdraw_index
from .migration.checks import access_mismatches, migration_entry
from .model import Archive, ArchiveApproval, ArchiveCollaborator, ArchiveExemption, ArchiveExtraction, ArchiveNotice, ArchiveProofread, ArchiveVersion
from .service import digest, latest_approval, workflow_state

VIEW = "archive:view"
EDIT = "archive:edit"
APPROVE = "archive:approve"
WORKFLOW_ACTIONS = {"publish": "archive:publish", "archive": "archive:archive", "void": "archive:void"}
APPROVAL_NOTICES = {"submitted", "review_due", "review_reminded", "review_escalated", "review_reassigned"}
COLLABORATION_NOTICES = {"collaboration_assigned", "collaboration_ready"}
DISPOSITION_NOTICES = {"disposition_requested", "disposition_changed"}
DECISIONS = {"approve": "approved", "return": "returned", "withdraw": "withdrawn"}
NOTICE_MESSAGES = {
    "submitted": "有一份档案等待您审核",
    "review_due": "档案审核即将到期",
    "review_escalated": "您已启用为档案替补审核人",
    "review_reassigned": "档案审核已升级至替补审核人",
    "collaboration_assigned": "有档案需要您协同确认",
    "collaboration_ready": "前一位协同人已确认，可继续办理",
    "collaboration_complete": "档案协同已全部确认",
    "review_reminded": "提交人提醒您处理档案审核",
    "approved": "档案审核已通过",
    "returned": "档案审核已退回",
    "withdrawn": "待审档案已撤回",
    "expired": "档案审核已到期，可重新提交",
    "published": "档案版本已发布",
    "archived": "档案版本已归档",
    "voided": "档案版本已作废",
    "custody_requested": "有一条档案保管业务等待审批",
    "custody_decided": "您的档案保管申请已有处理结果",
    "disposition_requested": "有一条档案处置记录等待办理",
    "disposition_changed": "您的档案处置记录已有更新",
    "loan_due": "档案借阅即将到期",
    "loan_expired": "档案借阅申请已到期关闭",
    "loan_overdue": "档案借阅已逾期，请归还",
    "validity_due": "档案有效期或复核日期将在 30 日内到期",
    "validity_expired": "档案有效期或复核日期已到期",
    "watermark_requested": "有一份无水印下载申请等待您审批",
    "watermark_approved": "无水印下载申请已批准",
    "watermark_rejected": "无水印下载申请已拒绝",
    "watermark_withdrawn": "无水印下载申请已撤回",
    "watermark_revoked": "无水印下载批准已撤销",
}


def add_notice(db, version, kind, event_key, recipients, *, now):
    db.add_all(
        ArchiveNotice(tenant_id=version.tenant_id, version_id=version.id, recipient_id=user_id, kind=kind, event_key=event_key, created_at=now)
        for user_id in sorted({value for value in recipients if value is not None})
    )


def finish_approval(approval, status, actor, note, now):
    approval.status = status
    approval.decided_by = actor
    approval.decided_at = now
    approval.decision_note = note


def approval_metadata(approval):
    return public(
        approval,
        "id",
        "status",
        "active_reviewer_id",
        "substitute_id",
        "escalated_at",
        "submitted_revision",
        "submitted_by",
        "reviewer_id",
        "submission_note",
        "submitted_at",
        "due_at",
        "decided_by",
        "decided_at",
        "decision_note",
    )


def require_revision(version, expected):
    if version.workflow_revision != expected:
        raise HTTPException(409, "流程已变化，请刷新档案后重试")


def detected_ocr_type(content):
    if b"%PDF-" in content[:1024]:
        return PDF
    for media_type in ("image/jpeg", "image/png"):
        if content.startswith(MEDIA_SIGNATURES[media_type]):
            return media_type
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith(b"PK"):
        try:
            with ZipFile(BytesIO(content)) as archive:
                names = set(archive.namelist())
        except BadZipFile:
            return None
        entries = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml", ".pptx": "ppt/presentation.xml"}
        return next((media_type for media_type, suffix in OFFICE_TYPES.items() if entries[suffix] in names), None)
    return None


class ArchiveWorkflowService(ArchiveFileService):
    async def context(self, version_id, action=VIEW, *, locked=False, custody_return=False):
        # The archive is locked first so numbering and updates of the official pointer use the same order.
        query = (
            select(ArchiveVersion, Resource, Archive)
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .join(Archive, and_(Archive.id == ArchiveVersion.archive_id, Archive.tenant_id == ArchiveVersion.tenant_id))
            .where(ArchiveVersion.id == version_id, ArchiveVersion.tenant_id == self.tenant_id, await self.scope_query(action, include_voided=custody_return))
        )
        if locked:
            archive_id = await self.db.scalar(query.with_only_columns(Archive.id))
            if archive_id is None:
                raise HTTPException(404, "未找到可操作的档案版本")
            await self.db.execute(select(Archive.id).where(Archive.id == archive_id, Archive.tenant_id == self.tenant_id).with_for_update())
            query = query.with_for_update(of=(ArchiveVersion, Resource)).execution_options(populate_existing=True)
        row = (await self.db.execute(query)).one_or_none()
        if row is None:
            raise HTTPException(404, "未找到可操作的档案版本")
        version, resource, archive = row
        permissions = [await self.scope_query(VIEW, include_voided=custody_return)]
        if locked and action != VIEW:
            permissions.append(await self.scope_query(action, include_voided=custody_return))
        if not await self.db.scalar(select(Resource.id).where(Resource.id == resource.id, *permissions)):
            raise HTTPException(404, "未找到可操作的档案版本")
        approval_query = latest_approval(self.tenant_id, version.id)
        if locked:
            approval_query = approval_query.execution_options(populate_existing=True)
        approval = await self.db.scalar(approval_query)
        return version, resource, archive, approval

    @staticmethod
    def view_state(version, resource, archive, approval):
        return {
            "state": workflow_state(resource.state, approval.status if approval else None),
            "revision": version.workflow_revision,
            "is_current": archive.current_version_id == version.id,
            "approval": approval_metadata(approval) if approval else None,
        }

    async def collaborators(self, approvals):
        records = await self.db.scalars(
            select(ArchiveCollaborator)
            .where(ArchiveCollaborator.tenant_id == self.tenant_id, ArchiveCollaborator.approval_id.in_(approvals))
            .order_by(ArchiveCollaborator.position)
        )
        result = {approval_id: [] for approval_id in approvals}
        for row in records:
            result[row.approval_id].append(public(row, "user_id", "position", "completed_at"))
        return result

    async def check_responsibilities(self, data, resource_id):
        if self.user_id in {data.reviewer_id, data.substitute_id, *data.collaborator_ids}:
            raise HTTPException(403, "主责提交人须与协同、审核及替补人员分开")
        for reviewer in (data.reviewer_id, data.substitute_id):
            if reviewer is not None and not await self.can_review_as(reviewer, resource_id):
                raise HTTPException(422, "指定审核或替补人员当前无权审核此档案")
        for collaborator in data.collaborator_ids:
            if not await self.user_can_access(collaborator, resource_id, EDIT):
                raise HTTPException(422, "指定协同人员当前无权办理此档案")

    async def status(self, version_id, approval_id=None):
        version, resource, archive, approval = await self.context(version_id)
        result = self.view_state(version, resource, archive, approval)
        if approval_id is not None and (approval is None or approval.id != approval_id):
            prior = await self.scoped(ArchiveApproval, approval_id, ArchiveApproval.version_id == version.id)
            collaborators = (await self.collaborators([prior.id]))[prior.id]
            return dict(result, approval=dict(approval_metadata(prior), collaborators=collaborators), actions=[], reference_only=True)
        state = result["state"]
        collaborators = (await self.collaborators([approval.id]))[approval.id] if approval else []
        if approval:
            result["approval"]["collaborators"] = collaborators
        allowed = []
        blocked = None
        can_collaborate = False
        if state == "draft" and await self.authorize(EDIT, resource.id):
            try:
                await self.submission_snapshot(version)
            except HTTPException as exc:
                blocked = exc.detail
            else:
                allowed.append("submit")
        if state == "pending_review":
            next_member = next((row for row in collaborators if not row["completed_at"]), None)
            can_collaborate = (
                next_member is not None
                and next_member["user_id"] == self.user_id
                and approval.due_at > utcnow()
                and await self.authorize(EDIT, resource.id)
            )
            if approval.submitted_by == self.user_id and await self.authorize(EDIT, resource.id):
                allowed.append("withdraw")
            if approval.due_at > utcnow() and approval.active_reviewer_id == self.user_id and await self.authorize(APPROVE, resource.id):
                allowed.append("return")
                if all(row["completed_at"] for row in collaborators):
                    allowed.append("approve")
        if approval and approval.status == "approved" and not result["is_current"] and await self.authorize(WORKFLOW_ACTIONS["publish"], resource.id):
            allowed.append("publish")
        if state == "published" and await self.authorize(WORKFLOW_ACTIONS["archive"], resource.id):
            allowed.append("archive")
        if await self.authorize(WORKFLOW_ACTIONS["void"], resource.id):
            allowed.append("void")
        return dict(result, actions=allowed, submission_blocker=blocked, can_collaborate=can_collaborate)

    async def approval_history(self, version_id, offset):
        await self.context(version_id)
        rows = await self.db.scalars(
            select(ArchiveApproval)
            .where(ArchiveApproval.tenant_id == self.tenant_id, ArchiveApproval.version_id == version_id)
            .order_by(ArchiveApproval.submitted_revision.desc())
            .offset(offset)
            .limit(50)
        )
        rows = list(rows)
        collaborators = await self.collaborators([row.id for row in rows]) if rows else {}
        return [dict(approval_metadata(row), snapshot=row.snapshot, collaborators=collaborators[row.id]) for row in rows]

    async def can_review_as(self, reviewer_id, resource_id):
        return await self.user_can_access(reviewer_id, resource_id, APPROVE)

    async def reviewers(self, version_id, after, keyword, role="reviewer"):
        _, resource, _, _ = await self.context(version_id, EDIT)
        return await self.authorized_people(resource.id, EDIT if role == "collaborator" else APPROVE, after, keyword)

    async def submission_snapshot(self, version, *, evidence_revision=None):
        original = await self.original(version.id)
        if original is None:
            raise HTTPException(409, "请先上传并确认档案原件")
        job = await self.db.scalar(select(ArchiveExtraction).where(ArchiveExtraction.tenant_id == self.tenant_id, ArchiveExtraction.version_id == version.id))
        reviewed = []
        if original.media_type in SUPPORTED_TYPES:
            if job is None or job.status != "ready" or job.original_id != original.id or not (job.result or {}).get("page_count"):
                raise HTTPException(409, "请先完成该原件的识别和人工校对")
            reviewed = (
                await self.db.execute(
                    select(ArchiveProofread.page_number, func.max(ArchiveProofread.revision))
                    .where(ArchiveProofread.tenant_id == self.tenant_id, ArchiveProofread.extraction_id == job.id)
                    .group_by(ArchiveProofread.page_number)
                    .order_by(ArchiveProofread.page_number)
                )
            ).all()
            if [number for number, _ in reviewed] != list(range(1, job.result["page_count"] + 1)):
                raise HTTPException(409, "请保存每一页的人工校对后再提交")
        snapshot = {
            "version": version.id,
            "metadata": version.request_digest,
            "original": original.id,
            "sha256": original.sha256,
            "extraction": job.id if job else None,
            "proofread": [list(row) for row in reviewed],
        }

        revision = version.workflow_revision if evidence_revision is None else evidence_revision
        reference_ids = list(await self.db.scalars(
            select(EvidenceReference.id)
            .where(*for_target(self.tenant_id, "archive", version.id, revision), EvidenceReference.status == "confirmed")
            .order_by(EvidenceReference.id)
        ))
        if reference_ids:
            snapshot["evidence_reference_ids"] = reference_ids
        return original, snapshot

    async def check_file(self, original):
        stored = await self.verified_file(original)
        detected = detected_ocr_type(stored.content)
        if detected and detected != original.media_type:
            raise HTTPException(409, "文件格式与登记类型不一致，请以正确的文件类型新增版本")

    def notify(self, version, kind, *recipients, approval_id=None):
        reference = f"a:{approval_id}" if approval_id is not None else f"v:{version.id}"
        add_notice(self.db, version, kind, f"{reference}:{version.workflow_revision}:{kind}", recipients, now=utcnow())

    async def submit(self, version_id, data):
        version, resource, archive, prior = await self.context(version_id, EDIT, locked=True)
        require_revision(version, data.revision)
        if workflow_state(resource.state, prior.status if prior else None) != "draft":
            raise HTTPException(409, "只有草稿可以提交审核")
        await self.check_responsibilities(data, resource.id)
        original, snapshot = await self.submission_snapshot(version)
        await self.check_file(original)
        if not await self.authorize(EDIT, resource.id) or not await self.authorize(VIEW, resource.id):
            raise HTTPException(404, "未找到可操作的档案版本")
        await self.check_responsibilities(data, resource.id)
        now = utcnow()
        version.workflow_revision += 1
        approval = ArchiveApproval(
            tenant_id=self.tenant_id,
            version_id=version.id,
            original_id=original.id,
            snapshot_digest=digest(snapshot),
            snapshot=snapshot,
            submitted_revision=version.workflow_revision,
            submitted_by=self.user_id,
            reviewer_id=data.reviewer_id,
            substitute_id=data.substitute_id,
            submission_note=data.note,
            status="pending",
            submitted_at=now,
            due_at=now + timedelta(days=data.due_days),
        )
        self.db.add(approval)
        await self.flush()
        self.db.add_all(
            ArchiveCollaborator(tenant_id=self.tenant_id, approval_id=approval.id, user_id=user_id, position=position)
            for position, user_id in enumerate(data.collaborator_ids, 1)
        )
        self.audit(
            "archive.approval.submit", version.id, approval_id=approval.id, reviewer_id=data.reviewer_id,
            substitute_id=data.substitute_id, collaborator_ids=data.collaborator_ids, revision=version.workflow_revision,
        )
        if data.collaborator_ids:
            self.notify(version, "collaboration_assigned", *data.collaborator_ids, approval_id=approval.id)
        self.notify(version, "submitted", approval.reviewer_id, approval_id=approval.id)
        return self.view_state(version, resource, archive, approval)

    async def decide(self, approval_id, data):
        version_id = await self.db.scalar(select(ArchiveApproval.version_id).where(ArchiveApproval.id == approval_id, ArchiveApproval.tenant_id == self.tenant_id))
        if version_id is None:
            raise HTTPException(404, "未找到档案审批")
        withdrawing = data.decision == "withdraw"
        version, resource, archive, approval = await self.context(version_id, EDIT if withdrawing else APPROVE, locked=True)
        if approval is None or approval.id != approval_id:
            raise HTTPException(409, "该审批已结束")
        actor = approval.submitted_by if withdrawing else approval.active_reviewer_id
        if actor != self.user_id or (not withdrawing and approval.submitted_by == self.user_id):
            raise HTTPException(403, "当前账号不是该操作的受理人")
        require_revision(version, data.revision)
        now = utcnow()
        if resource.state != "draft" or approval.status != "pending" or (not withdrawing and approval.due_at <= now):
            raise HTTPException(409, "审批已处理或到期")
        collaborators = (await self.collaborators([approval.id]))[approval.id]
        if data.decision == "approve" and any(not member["completed_at"] for member in collaborators):
            raise HTTPException(409, "请先完成所有协同确认")
        verdict = DECISIONS[data.decision]
        finish_approval(approval, verdict, self.user_id, data.reason, now)
        version.workflow_revision += 1
        self.audit("archive.approval.decision", version.id, approval_id=approval.id, result=verdict, reason=data.reason, revision=version.workflow_revision)
        participants = [approval.reviewer_id, approval.active_reviewer_id] if withdrawing else [approval.submitted_by]
        self.notify(version, verdict, *participants, *(member["user_id"] for member in collaborators), approval_id=approval.id)
        return self.view_state(version, resource, archive, approval)

    async def transition(self, version_id, action, data):
        permission = WORKFLOW_ACTIONS[action]
        version, resource, archive, approval = await self.context(version_id, permission, locked=True)
        require_revision(version, data.revision)
        if action == "publish":
            if not approval or approval.status != "approved" or archive.current_version_id == version.id:
                raise HTTPException(409, "仅已审核通过且未列为当前正式版的档案可发布")
            original, snapshot = await self.submission_snapshot(version, evidence_revision=approval.submitted_revision - 1)
            if original.id != approval.original_id or digest(snapshot) != approval.snapshot_digest:
                raise HTTPException(409, "发布内容与批准的提交修订不一致")
            await self.check_file(original)
            if not await self.authorize(permission, resource.id) or not await self.authorize(VIEW, resource.id):
                raise HTTPException(404, "未找到可操作的档案版本")
            if resource.state == "draft":
                resource.state = "published"
            migration = await migration_entry(self.db, self.tenant_id, version.id)
            if migration is not None:
                if migration.stored_at is None:
                    raise HTTPException(409, "请先完成迁移原件登记")
                await self.db.flush()
                if await access_mismatches(self.db, self.tenant_id, resource.id, migration.expected):
                    raise HTTPException(409, "目标档案权限与历史迁移清单不符，请核对权限后再发布")
            archive.current_version_id = version.id
            await queue_index(self.db, version, approval.id)
            event = "published"
        elif action == "archive":
            if resource.state != "published":
                raise HTTPException(409, "只有已发布的档案可以归档")
            resource.state = "frozen"
            event = "archived"
        else:
            await require_unheld(self.db, self.tenant_id, archive.id)
            if await self.db.scalar(select(open_disposition(self.tenant_id, version.id))):
                raise HTTPException(409, "档案正在办理处置，请在处置台账中处理")
            await self.withdraw_version(version, resource, archive, approval, data.reason)
            event = "voided"
        return self.record_transition(version, resource, archive, approval, action, event, data.reason)

    async def withdraw_version(self, version, resource, archive, approval, reason):
        cancelled = await self.db.scalars(
            update(ArchiveCustody)
            .where(
                ArchiveCustody.tenant_id == self.tenant_id,
                ArchiveCustody.version_id == version.id,
                ArchiveCustody.status.in_(("pending", "approved"))
                | ((ArchiveCustody.status == "active") & (ArchiveCustody.medium == "electronic")),
            )
            .values(status="cancelled", revision=ArchiveCustody.revision + 1, closed_at=utcnow(), closed_by=self.user_id)
            .returning(ArchiveCustody.id)
        )
        for record_id in cancelled:
            self.audit("archive.custody.void", record_id, version_id=version.id, reason=reason, result="cancelled")
        resource.state = "voided"
        await withdraw_index(self.db, version)
        if archive.current_version_id == version.id:
            archive.current_version_id = None
        now = utcnow()
        if approval and approval.status == "pending":
            finish_approval(approval, "invalidated", self.user_id, reason, now)
        await self.db.execute(
            update(GrantRequest)
            .where(
                GrantRequest.tenant_id == self.tenant_id,
                GrantRequest.resource_id == resource.id,
                GrantRequest.status == "pending",
            )
            .values(status="invalidated", decided_by=self.user_id, decided_at=now, decision_reason=reason)
        )
        await self.db.execute(
            update(ArchiveExemption)
            .where(
                ArchiveExemption.tenant_id == self.tenant_id,
                ArchiveExemption.version_id == version.id,
                ArchiveExemption.status == "pending",
            )
            .values(status="invalidated", revision=ArchiveExemption.revision + 1)
        )

    def record_transition(self, version, resource, archive, approval, action, event, reason):
        version.workflow_revision += 1
        self.audit("archive.workflow." + action, version.id, resource_id=resource.id, approval_id=approval.id if approval else None, reason=reason, revision=version.workflow_revision)
        self.notify(
            version,
            event,
            version.created_by,
            version.responsible_user_id,
            approval.submitted_by if approval else None,
            approval.reviewer_id if approval and event == "voided" else None,
            approval.active_reviewer_id if approval and event == "voided" else None,
        )
        return self.view_state(version, resource, archive, approval)

    async def inbox(self, offset):
        rows = await self.db.execute(
            select(ArchiveApproval, Resource.name)
            .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveApproval.version_id, ArchiveVersion.tenant_id == ArchiveApproval.tenant_id))
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(
                ArchiveApproval.tenant_id == self.tenant_id,
                ArchiveApproval.active_reviewer_id == self.user_id,
                ArchiveApproval.status == "pending",
                ArchiveApproval.due_at > utcnow(),
                Resource.state == "draft",
                await self.scope_query(VIEW),
                await self.scope_query(APPROVE),
            )
            .order_by(ArchiveApproval.due_at, ArchiveApproval.id)
            .offset(offset)
            .limit(50)
        )
        return [dict(approval_metadata(row), version_id=row.version_id, title=title) for row, title in rows]

    async def notices(self, offset, unread, *, notice_id=None):
        query = (
            select(ArchiveNotice, Resource.name, ArchiveVersion.resource_id)
            .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveNotice.version_id, ArchiveVersion.tenant_id == ArchiveNotice.tenant_id))
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .where(ArchiveNotice.tenant_id == self.tenant_id, ArchiveNotice.recipient_id == self.user_id)
        )
        if notice_id is not None:
            query = query.where(ArchiveNotice.id == notice_id)
        if unread:
            query = query.where(ArchiveNotice.read_at.is_(None))
        rows = (await self.db.execute(query.order_by(ArchiveNotice.id.desc()).offset(offset).limit(50))).all()
        visible = await self.batch_authorize(VIEW, list({resource_id for _, _, resource_id in rows}))
        reviewable = await self.batch_authorize(APPROVE, list({resource_id for row, _, resource_id in rows if row.kind in APPROVAL_NOTICES}))
        collaborators = await self.batch_authorize(EDIT, list({rid for row, _, rid in rows if row.kind in COLLABORATION_NOTICES}))
        exemption_review = {"watermark_requested", "watermark_withdrawn"}
        exemption_download = {"watermark_approved", "watermark_rejected", "watermark_revoked"}
        may_review_exemptions = await self.batch_authorize("archive:watermark_approve", list({rid for row, _, rid in rows if row.kind in exemption_review}))
        may_download = await self.batch_authorize("archive:download", list({rid for row, _, rid in rows if row.kind in exemption_download}))
        custody_reviewable = await self.batch_authorize(CUSTODY, list({rid for row, _, rid in rows if row.kind == "custody_requested"}))
        disposition_ids = {rid for row, _, rid in rows if row.kind in DISPOSITION_NOTICES}
        disposition_visible = set()
        if disposition_ids:
            disposition_visible = set(await self.db.scalars(select(Resource.id).where(
                Resource.id.in_(disposition_ids), await self.scope_query(CUSTODY, include_voided=True),
                await self.scope_query(VIEW, include_voided=True),
            )))
        result = []
        for row, title, resource_id in rows:
            allowed = (
                resource_id in visible
                and (row.kind not in APPROVAL_NOTICES or resource_id in reviewable)
                and (row.kind not in COLLABORATION_NOTICES or resource_id in collaborators)
                and (row.kind != "custody_requested" or resource_id in custody_reviewable)
                and (row.kind not in exemption_review or resource_id in may_review_exemptions)
                and (row.kind not in exemption_download or resource_id in may_download)
            )
            if row.kind in DISPOSITION_NOTICES:
                allowed = resource_id in disposition_visible
            kind = row.kind if allowed else None
            prefix, _, suffix = row.event_key.partition(":")
            target_id = suffix.split(":", 1)[0]
            target = "archive_approval"
            if kind in exemption_review:
                target = "watermark_exemption"
            elif kind in exemption_download:
                target = "archive_delivery"
            elif prefix == "c":
                target = "custody"
            elif kind in DISPOSITION_NOTICES:
                target = "archive_disposition"
            timestamps = public(row, "id", "created_at", "read_at")
            result.append(
                dict(
                    timestamps,
                    delivered_at=timestamps["created_at"],
                    target_kind=target if allowed else None,
                    target_id=int(target_id) if allowed and prefix in {"wm", "c", "a", "d"} and target_id.isdecimal() else None,
                    kind=kind,
                    title=title if allowed else None,
                    version_id=row.version_id if allowed else None,
                    message=NOTICE_MESSAGES[row.kind] if allowed else "有一条档案流程通知，相关档案当前不可访问。",
                )
            )
        return result

    async def notice(self, notice_id):
        rows = await self.notices(0, False, notice_id=notice_id)
        if not rows:
            raise HTTPException(404, "未找到站内提醒")
        return rows[0]

    async def mark_notice_read(self, notice_id):
        notice = await self.db.scalar(
            select(ArchiveNotice)
            .where(
                ArchiveNotice.id == notice_id,
                ArchiveNotice.tenant_id == self.tenant_id,
                ArchiveNotice.recipient_id == self.user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if notice is None:
            raise HTTPException(404, "未找到站内提醒")
        notice.read_at = notice.read_at or utcnow()
        return public(notice, "id", "read_at")
