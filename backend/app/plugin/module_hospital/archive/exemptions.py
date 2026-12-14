from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, select

from ..access import utcnow
from ..model import Resource
from ..service import public
from .files import DOWNLOAD, ArchiveFileService
from .model import ArchiveExemption, ArchiveExemptionClaim, ArchiveExemptionDecision, ArchiveVersion
from .service import digest
from .workflow import add_notice

EXEMPT_APPROVE = "archive:watermark_approve"
TRANSITIONS = {"approve": "approved", "reject": "rejected", "withdraw": "withdrawn", "revoke": "revoked"}


def summary(row, *, now=None):
    now = now or utcnow()
    status = row.status
    if (status == "pending" and row.review_until <= now) or (status == "approved" and (row.expires_at is None or row.expires_at <= now)):
        status = "expired"
    return dict(
        public(
            row,
            "id",
            "version_id",
            "requester_id",
            "reviewer_id",
            "purpose",
            "requested_hours",
            "requested_uses",
            "remaining",
            "revision",
            "created_at",
            "review_until",
            "expires_at",
        ),
        status=status,
    )


class ArchiveExemptionService(ArchiveFileService):
    def exemption_query(self, exemption_id):
        return select(ArchiveExemption).where(ArchiveExemption.tenant_id == self.tenant_id, ArchiveExemption.id == exemption_id)

    async def reviewers(self, resource_id, after, keyword):
        await self.delivery_source(resource_id, DOWNLOAD)
        return await self.authorized_people(resource_id, EXEMPT_APPROVE, after, keyword)

    async def submit(self, resource_id, data, request_key):
        original = await self.delivery_source(resource_id, DOWNLOAD, locked=True)
        fingerprint = digest(data.model_dump(mode="json"))
        row = await self.db.scalar(
            select(ArchiveExemption).where(
                ArchiveExemption.tenant_id == self.tenant_id,
                ArchiveExemption.version_id == original.version_id,
                ArchiveExemption.requester_id == self.user_id,
                ArchiveExemption.request_key == request_key,
            )
        )
        if row is not None:
            if fingerprint != row.request_digest:
                raise HTTPException(409, "幂等键已用于不同的无水印申请")
            return summary(row)
        if data.reviewer_id == self.user_id:
            raise HTTPException(403, "申请人与审批人须为不同账号")
        if not await self.user_can_access(data.reviewer_id, resource_id, EXEMPT_APPROVE):
            raise HTTPException(422, "该审批人当前无权处理此档案")
        now = utcnow()
        row = ArchiveExemption(
            tenant_id=self.tenant_id,
            version_id=original.version_id,
            original_id=original.id,
            requester_id=self.user_id,
            reviewer_id=data.reviewer_id,
            purpose=data.purpose,
            requested_hours=data.hours,
            requested_uses=data.uses,
            remaining=0,
            status="pending",
            revision=0,
            request_key=request_key,
            request_digest=fingerprint,
            created_at=now,
            review_until=now + timedelta(days=7),
        )
        self.db.add(row)
        await self.flush()
        self.audit("archive.exemption.submit", resource_id, exemption_id=row.id)
        version = await self.db.get(ArchiveVersion, row.version_id)
        add_notice(self.db, version, "watermark_requested", f"wm:{row.id}:0", [row.reviewer_id], now=now)
        return summary(row, now=now)

    async def requests(self, resource_id, offset, exemption_id=None):
        original = await self.delivery_source(resource_id, DOWNLOAD)
        query = (
            select(ArchiveExemption)
            .where(
                ArchiveExemption.tenant_id == self.tenant_id,
                ArchiveExemption.version_id == original.version_id,
                ArchiveExemption.requester_id == self.user_id,
            )
        )
        if exemption_id is not None:
            query = query.where(ArchiveExemption.id == exemption_id)
        rows = await self.db.scalars(query.order_by(ArchiveExemption.id.desc()).offset(offset).limit(50))
        return [summary(row) for row in rows]

    async def inbox(self, offset, exemption_id=None):
        query = (
            select(ArchiveExemption, Resource.name)
            .join(
                ArchiveVersion,
                and_(
                    ArchiveVersion.id == ArchiveExemption.version_id,
                    ArchiveVersion.tenant_id == ArchiveExemption.tenant_id,
                ),
            )
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(
                ArchiveExemption.tenant_id == self.tenant_id,
                ArchiveExemption.reviewer_id == self.user_id,
                await self.scope_query(EXEMPT_APPROVE),
                await self.scope_query("archive:view"),
            )
        )
        if exemption_id is not None:
            query = query.where(ArchiveExemption.id == exemption_id)
        rows = await self.db.execute(query.order_by(ArchiveExemption.id.desc()).offset(offset).limit(50))
        return [dict(summary(row), title=title) for row, title in rows]

    async def decide(self, exemption_id, data, request_key):
        query = self.exemption_query(exemption_id)
        prior = await self.db.scalar(query)
        owner = data.decision == "withdraw"
        if prior is None or (prior.requester_id if owner else prior.reviewer_id) != self.user_id:
            raise HTTPException(404, "未找到可处理的无水印申请")

        resource_id = await self.db.scalar(select(ArchiveVersion.resource_id).where(ArchiveVersion.id == prior.version_id, ArchiveVersion.tenant_id == self.tenant_id))
        if owner:
            await self.delivery_source(resource_id, DOWNLOAD, locked=True)
        else:
            await self.resource_version(resource_id, EXEMPT_APPROVE, locked=True)
            if not await self.authorize("archive:view", resource_id):
                raise HTTPException(404, "未找到可处理的无水印申请")
        row = await self.db.scalar(query.with_for_update().execution_options(populate_existing=True))
        fingerprint = digest(data.model_dump(mode="json"))
        replay = await self.db.scalar(
            select(ArchiveExemptionDecision).where(
                ArchiveExemptionDecision.tenant_id == self.tenant_id,
                ArchiveExemptionDecision.exemption_id == exemption_id,
                ArchiveExemptionDecision.actor_id == self.user_id,
                ArchiveExemptionDecision.request_key == request_key,
            )
        )
        if replay:
            if replay.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他审批决定")
            return replay.result
        now = utcnow()
        expected = "approved" if data.decision == "revoke" else "pending"
        if row.revision != data.revision or summary(row, now=now)["status"] != expected:
            raise HTTPException(409, "审批状态已变化或到期，请刷新")
        if data.decision == "approve":
            if not await self.user_can_access(row.requester_id, resource_id, DOWNLOAD):
                raise HTTPException(409, "申请人当前已无下载权限")
            hours, uses = data.hours or row.requested_hours, data.uses or row.requested_uses
            if hours > row.requested_hours or uses > row.requested_uses:
                raise HTTPException(422, "批准期限和次数不得超过申请范围")
            row.remaining = uses
            row.expires_at = now + timedelta(hours=hours)
        row.status = TRANSITIONS[data.decision]
        row.revision += 1
        result = summary(row, now=now)
        self.db.add(
            ArchiveExemptionDecision(
                tenant_id=self.tenant_id,
                exemption_id=row.id,
                actor_id=self.user_id,
                request_key=request_key,
                request_digest=fingerprint,
                result=result,
                reason=data.reason,
                created_at=now,
            )
        )
        self.audit("archive.exemption." + data.decision, resource_id, exemption_id=row.id, reason=data.reason, revision=row.revision)
        version = await self.db.get(ArchiveVersion, row.version_id)
        recipient = row.reviewer_id if owner else row.requester_id
        add_notice(self.db, version, "watermark_" + row.status, f"wm:{row.id}:{row.revision}", [recipient], now=now)
        return result

    async def claim(self, resource_id, exemption_id, purpose, request_key):
        original = await self.delivery_source(resource_id, DOWNLOAD, locked=True)
        row = await self.db.scalar(
            self.exemption_query(exemption_id)
            .where(
                ArchiveExemption.version_id == original.version_id,
                ArchiveExemption.original_id == original.id,
                ArchiveExemption.requester_id == self.user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise HTTPException(404, "未找到可领取的无水印批准")
        if row.purpose != purpose:
            raise HTTPException(409, "下载用途须与批准用途一致")
        previous = await self.db.scalar(
            select(ArchiveExemptionClaim).where(
                ArchiveExemptionClaim.tenant_id == self.tenant_id,
                ArchiveExemptionClaim.exemption_id == row.id,
                ArchiveExemptionClaim.recipient_id == self.user_id,
                ArchiveExemptionClaim.request_key == request_key,
            )
        )
        if previous:
            return public(previous, "id", "trace", "remaining", "claimed_at"), None, None
        self.require_claimable(row)
        stored = await self.verified_file(original)
        await self.delivery_source(resource_id, DOWNLOAD, locked=True)
        self.require_claimable(row)
        row.remaining -= 1
        row.revision += 1
        if row.remaining == 0:
            row.status = "exhausted"
        claim = ArchiveExemptionClaim(
            tenant_id=self.tenant_id,
            exemption_id=row.id,
            recipient_id=self.user_id,
            request_key=request_key,
            purpose=purpose,
            remaining=row.remaining,
            trace=uuid4().hex,
            claimed_at=utcnow(),
        )
        self.db.add(claim)
        await self.flush()
        self.audit(DOWNLOAD, resource_id, mode="exempt", exemption_id=row.id, claim_id=claim.id, trace=claim.trace, purpose=purpose)
        return public(claim, "id", "trace", "remaining", "claimed_at"), stored.content, original.media_type

    @staticmethod
    def require_claimable(row):
        if row.status != "approved" or row.expires_at is None or row.expires_at <= utcnow() or row.remaining <= 0:
            raise HTTPException(409, "无水印批准未生效、已到期、已撤销或次数用尽")
