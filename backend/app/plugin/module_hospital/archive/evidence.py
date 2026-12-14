"""Capture references to approved archive sources for a fixed business revision."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt
from sqlalchemy import and_, select
from sqlalchemy.exc import DBAPIError

from ..access import utcnow
from ..model import Resource
from ..service import public
from .disposition_guard import approved_destruction
from .evidence_model import EvidenceReference, for_target
from .model import ArchiveVersion
from .search import CHUNK_LOCATION_FIELDS, SEARCH, ArchiveSearchService
from .service import digest, latest_approval, workflow_state
from .workflow import APPROVE, EDIT, VIEW, ArchiveWorkflowService, require_revision


class EvidenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target_kind: Literal["archive"]
    target_id: PositiveInt
    target_revision: NonNegativeInt
    source_version_id: PositiveInt
    chunk_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    reason: str = Field(min_length=1, max_length=250)


class EvidenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "discard"]
    target_revision: NonNegativeInt


class EvidenceService(ArchiveWorkflowService):
    async def sources(self, version_ids, chunk_versions):
        if not version_ids:
            return {}
        rows = await self.db.execute(
            select(ArchiveVersion.id, ArchiveVersion.version_no, Resource.name, and_(ArchiveVersion.id.in_(chunk_versions), await self.scope_query(SEARCH)).label("searchable"))
            .join(Resource, and_(Resource.tenant_id == ArchiveVersion.tenant_id, Resource.id == ArchiveVersion.resource_id))
            .where(
                ArchiveVersion.tenant_id == self.tenant_id,
                ArchiveVersion.id.in_(version_ids),
                Resource.state.in_(("published", "frozen")),
                await self.scope_query(VIEW),
            )
        )
        return {row.id: row for row in rows}

    async def source(self, version_id, *, chunk):
        rows = await self.sources({version_id}, {version_id} if chunk else set())
        row = rows.get(version_id)
        return row if row and (not chunk or row.searchable) else None

    @staticmethod
    def describe(row, source, may_review):
        visible = source is not None and (not row.location or source.searchable)
        return {
            **public(row, "id", "target_kind", "target_id", "target_revision", "status", "created_at", "reviewed_at"),
            "can_review": visible and may_review and row.status == "candidate",
            "reason": row.reason if visible else None,
            "source": {
                "version_id": source.id,
                "version_no": source.version_no,
                "title": source.name,
                "approval_id": row.source_approval_id,
                "location": row.location,
            }
            if visible
            else None,
        }

    async def references(self, target_id, revision, offset):
        version, resource, _, approval = await self.context(target_id)
        draft = workflow_state(resource.state, approval.status if approval else None) == "draft"
        # While reviewing or viewing an official version, show the references frozen at submission.
        default_revision = version.workflow_revision if draft else approval.submitted_revision - 1 if approval else version.workflow_revision
        current = revision is None
        revision = default_revision if current else revision
        query = select(EvidenceReference).where(*for_target(self.tenant_id, "archive", target_id, revision))
        if current and not draft:
            query = query.where(EvidenceReference.status == "confirmed")
        rows = list(await self.db.scalars(query.order_by(EvidenceReference.id.desc()).offset(offset).limit(51)))
        revisions = list(
            await self.db.scalars(
                select(EvidenceReference.target_revision)
                .where(EvidenceReference.tenant_id == self.tenant_id, EvidenceReference.target_kind == "archive", EvidenceReference.target_id == target_id)
                .distinct()
                .order_by(EvidenceReference.target_revision.desc())
            )
        )
        page = rows[:50]
        sources = await self.sources({row.source_version_id for row in page}, {row.source_version_id for row in page if row.location})
        may_review = draft and revision == version.workflow_revision and await self.authorize(APPROVE, version.resource_id)
        return {
            "target_revision": revision,
            "revisions": revisions,
            "can_create": draft and revision == version.workflow_revision and await self.authorize(EDIT, version.resource_id),
            "has_more": len(rows) > 50,
            "items": [self.describe(row, sources.get(row.source_version_id), may_review and row.created_by != self.user_id) for row in page],
        }

    async def evidence(self, evidence_id):
        row = await self.scoped(EvidenceReference, evidence_id)
        if row.target_kind != "archive":
            raise HTTPException(404, "未找到可查看的证据引用")
        version, resource, _, approval = await self.context(row.target_id)
        draft = workflow_state(resource.state, approval.status if approval else None) == "draft"
        source = await self.source(row.source_version_id, chunk=bool(row.location))
        may_review = draft and row.target_revision == version.workflow_revision and row.created_by != self.user_id and await self.authorize(APPROVE, version.resource_id)
        return self.describe(row, source, may_review)

    async def source_provenance(self, version_id, chunk_key):
        # Pair the source lock with disposal's resource lock before saving any permanent citation.
        try:
            source = await self.db.scalar(
                select(Resource.id)
                .join(ArchiveVersion, and_(ArchiveVersion.tenant_id == Resource.tenant_id, ArchiveVersion.resource_id == Resource.id))
                .where(ArchiveVersion.id == version_id, Resource.state.in_(("published", "frozen")), await self.scope_query(VIEW))
                .with_for_update(of=Resource, read=True, nowait=True)
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                raise HTTPException(409, "来源档案正在变更，请刷新后重试") from exc
            raise
        if source is None or await self.db.scalar(select(approved_destruction(self.tenant_id, version_id))):
            raise HTTPException(409, "来源档案状态已变化或已批准销毁")
        source_approval = await self.db.scalar(latest_approval(self.tenant_id, version_id))
        if source_approval is None or source_approval.status != "approved":
            raise HTTPException(409, "证据来源须有正式批准记录")
        location = None
        if chunk_key:
            search = ArchiveSearchService(self.db, self.tenant_id, self.user_id)
            chunk = await search.chunk(chunk_key)
            if chunk["version_id"] != version_id or chunk["approval_id"] != source_approval.id:
                raise HTTPException(422, "正文片段与来源版本或审批快照不匹配")
            location = {field: chunk[field] for field in CHUNK_LOCATION_FIELDS}
        return source_approval, location

    async def create_reference(self, data, key):
        version, resource, _, approval = await self.context(data.target_id, EDIT, locked=True)
        if version.id == data.source_version_id:
            raise HTTPException(422, "档案版本不能引用自身")
        source = await self.source(data.source_version_id, chunk=bool(data.chunk_key))
        if source is None:
            raise HTTPException(404, "未找到可引用的来源版本")
        request_digest = digest(data.model_dump())
        prior = await self.db.scalar(
            select(EvidenceReference).where(
                EvidenceReference.tenant_id == self.tenant_id,
                EvidenceReference.target_kind == data.target_kind,
                EvidenceReference.target_id == data.target_id,
                EvidenceReference.created_by == self.user_id,
                EvidenceReference.request_key == key,
            )
        )
        if prior is not None:
            if prior.request_digest != request_digest:
                raise HTTPException(409, "幂等键已用于不同引用请求")
            return self.describe(prior, source, False)
        require_revision(version, data.target_revision)
        if workflow_state(resource.state, approval.status if approval else None) != "draft":
            raise HTTPException(409, "只有当前草稿修订可添加证据引用")
        source_approval, location = await self.source_provenance(data.source_version_id, data.chunk_key)
        row = EvidenceReference(
            tenant_id=self.tenant_id,
            target_kind=data.target_kind,
            target_id=version.id,
            target_revision=version.workflow_revision,
            source_version_id=data.source_version_id,
            source_approval_id=source_approval.id,
            location=location,
            reason=data.reason,
            status="candidate",
            request_digest=request_digest,
            request_key=key,
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit(
            "evidence.create",
            row.id,
            target_version_id=version.id,
            target_revision=row.target_revision,
            source_version_id=row.source_version_id,
            source_approval_id=row.source_approval_id,
            reason=row.reason,
            result=row.status,
        )
        return self.describe(row, source, False)

    async def review_reference(self, evidence_id, data):
        row = await self.scoped(EvidenceReference, evidence_id)
        if row.target_kind != "archive":
            raise HTTPException(404, "未找到可审核的证据引用")
        version, resource, _, approval = await self.context(row.target_id, APPROVE, locked=True)
        await self.db.refresh(row)
        if row.created_by == self.user_id:
            raise HTTPException(403, "引用提交人与审核人须为不同账号")
        source = await self.source(row.source_version_id, chunk=bool(row.location))
        if source is None:
            raise HTTPException(404, "证据来源当前不可访问")
        if row.target_revision != data.target_revision:
            raise HTTPException(409, "引用所属修订已变化")
        status = {"confirm": "confirmed", "discard": "discarded"}[data.decision]
        if row.status == status and row.reviewed_by == self.user_id:
            return self.describe(row, source, False)
        require_revision(version, data.target_revision)
        if row.status != "candidate" or workflow_state(resource.state, approval.status if approval else None) != "draft":
            raise HTTPException(409, "引用已处理或目标修订已冻结")
        row.status = status
        row.reviewed_by = self.user_id
        row.reviewed_at = utcnow()
        self.audit(
            "evidence." + data.decision,
            row.id,
            target_version_id=version.id,
            target_revision=row.target_revision,
            source_version_id=row.source_version_id,
            source_approval_id=row.source_approval_id,
            result=row.status,
        )
        return self.describe(row, source, False)
