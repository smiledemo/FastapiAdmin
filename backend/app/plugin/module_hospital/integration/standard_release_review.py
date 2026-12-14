"""Review a fixed release manifest and append each decision atomically."""

from typing import Literal

from fastapi import HTTPException
from pydantic import NonNegativeInt
from sqlalchemy import select

from ..access import INVENTORY_EDIT, RELEASE_REVIEW, utcnow
from ..service import public
from .model import StandardReleaseReviewEvent as Event
from .schema import AccessReference, Checksum, Input, Text
from .standard_datasets import snapshot_hash
from .standard_release import StandardReleases

Status = Literal["draft", "pending_review", "returned", "approved"]
EVENT_FIELDS = ("id", "bundle_id", "revision", "actor_id", "action", "from_status", "to_status", "bundle_sha256", "reason", "evidence_ref", "occurred_at")
TRANSITIONS = {
    "submit": ({"draft", "returned"}, "pending_review"),
    "withdraw": ({"pending_review"}, "draft"),
    "return": ({"pending_review"}, "returned"),
    "approve": ({"pending_review"}, "approved"),
}


class ReviewInput(Input):
    action: Literal["submit", "withdraw", "return", "approve"]
    revision: NonNegativeInt
    bundle_sha256: Checksum
    reason: Text
    evidence_ref: AccessReference | None = None


class StandardReleaseReviews(StandardReleases):
    def events(self, bundle_id):
        return select(Event).where(Event.tenant_id == self.tenant_id, Event.bundle_id == bundle_id)

    async def history(self, bundle_id, offset):
        await self.record(bundle_id)
        rows = list(await self.db.scalars(self.events(bundle_id).order_by(Event.revision.desc()).offset(offset).limit(51)))
        return {"items": [public(row, *EVENT_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def act(self, bundle_id, data, key):
        reviewer = data.action in ("approve", "return")
        await self.require(RELEASE_REVIEW if reviewer else INVENTORY_EDIT)
        bundle = await self.record(bundle_id, lock=True)
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        existing = await self.db.scalar(self.events(bundle_id).where(Event.actor_id == self.user_id, Event.request_key == key))
        if existing is not None:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "请求编号已用于其他审批操作")
            return public(existing, *EVENT_FIELDS)
        if bundle.revision != data.revision or bundle.sha256 != data.bundle_sha256:
            raise HTTPException(409, "组合内容或审批状态已变化，请刷新后操作")
        allowed, next_status = TRANSITIONS[data.action]
        if bundle.status not in allowed:
            raise HTTPException(409, "当前状态禁止此操作")
        if reviewer and self.user_id in (bundle.created_by, bundle.submitted_by):
            raise HTTPException(403, "组合登记人及提交人须回避复核")
        if data.action == "withdraw" and self.user_id != bundle.submitted_by:
            raise HTTPException(403, "只有当前提交人可以撤回")
        before = bundle.status
        bundle.status = next_status
        bundle.revision += 1
        if data.action == "submit":
            bundle.submitted_by = self.user_id
        elif data.action == "withdraw":
            bundle.submitted_by = None
        event = Event(
            tenant_id=self.tenant_id,
            bundle_id=bundle.id,
            revision=bundle.revision,
            actor_id=self.user_id,
            action=data.action,
            from_status=before,
            to_status=next_status,
            bundle_sha256=bundle.sha256,
            reason=data.reason,
            evidence_ref=data.evidence_ref,
            request_key=key,
            request_hash=fingerprint,
            occurred_at=utcnow(),
        )
        self.db.add(event)
        await self.flush()
        self.audit(f"integration.standard.release_{data.action}", bundle.id, revision=bundle.revision, event_id=event.id, from_status=before, to_status=next_status, sha256=bundle.sha256)
        return public(event, *EVENT_FIELDS)
