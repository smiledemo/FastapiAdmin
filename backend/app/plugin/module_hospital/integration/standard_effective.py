"""Select release versions by business date and hospital execution time."""

from datetime import UTC, date, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import AwareDatetime, NonNegativeInt, PositiveInt
from sqlalchemy import or_, select

from ..access import INVENTORY_EDIT, RELEASE_REVIEW, utcnow
from ..service import public
from .model import StandardDataset, StandardReleaseBundle, StandardReleaseReviewEvent, StandardReleaseTrial
from .model import StandardEffectiveEvent as Event
from .model import StandardExecutionPin as Pin
from .schema import AccessReference, Checksum, Input, Text
from .standard_codesets import CodePeriod, in_period
from .standard_datasets import snapshot_hash
from .standard_impact import StandardImpact

EVENT_FIELDS = (
    "id",
    "revision",
    "action",
    "bundle_id",
    "approval_id",
    "trial_id",
    "bundle_sha256",
    "trial_sha256",
    "data_from",
    "data_until",
    "execution_at",
    "created_at",
    "actor_id",
    "reason",
    "evidence_ref",
)
PIN_FIELDS = ("id", "effective_id", "bundle_id", "bundle_sha256", "business_on", "purpose", "input_ref", "input_sha256", "execution_at")


class EffectiveInput(CodePeriod):
    action: Literal["publish", "rollback", "disable"]
    revision: NonNegativeInt
    bundle_id: PositiveInt
    bundle_sha256: Checksum
    trial_id: PositiveInt | None = None
    data_from: date
    execution_at: AwareDatetime | None = None
    evidence_ref: AccessReference
    reason: Text


class PinInput(Input):
    effective_id: PositiveInt
    business_on: date
    purpose: Literal["conversion", "quality", "metric", "submission"]
    input_ref: AccessReference
    input_sha256: Checksum


def utc_naive(value):
    return value.astimezone(UTC).replace(tzinfo=None)


def covered(row, start, end):
    return row.data_from <= start and (row.data_until is None or (end is not None and end <= row.data_until))


def effective_segments(events, start, end):
    """Check winners wherever the latest eligible event can change."""
    dates = {start}
    for event in events:
        if start < event.data_from and (end is None or event.data_from <= end):
            dates.add(event.data_from)
        if event.data_until and start <= event.data_until < (end or date.max):
            dates.add(event.data_until + timedelta(days=1))
    return [next((event for event in events if event.data_from <= day <= (event.data_until or date.max)), None) for day in sorted(dates)]


class StandardEffective(StandardImpact):
    def events(self, dataset_id, scope_code):
        return select(Event).where(Event.tenant_id == self.tenant_id, Event.dataset_id == dataset_id, Event.scope_code == scope_code)

    def pins(self, dataset_id, scope_code):
        return select(Pin).where(Pin.tenant_id == self.tenant_id, Pin.dataset_id == dataset_id, Pin.scope_code == scope_code)

    async def visible_scope(self, dataset_id, scope_code):
        await self.require_release_view()
        visible = (await self.visible()).where(StandardReleaseBundle.dataset_id == dataset_id, StandardReleaseBundle.scope_code == scope_code)
        if await self.db.scalar(visible.with_only_columns(StandardReleaseBundle.id).limit(1)) is None:
            raise HTTPException(404, "没有可查询的省标执行范围")
        return visible

    async def lock_dataset(self, dataset_id):
        current = await self.db.scalar(select(StandardDataset.id).where(StandardDataset.tenant_id == self.tenant_id, StandardDataset.id == dataset_id).with_for_update())
        if current is None:
            raise HTTPException(404, "本医院没有该数据集")

    async def manifest(self, bundle, checksum):
        if bundle.sha256 != checksum or snapshot_hash(bundle.snapshot) != checksum:
            raise HTTPException(409, "执行组合摘要无法核验")
        _, missing = await self.components(bundle)
        if missing:
            raise HTTPException(409, "执行组合缺少可核验的冻结组件")
        return bundle.snapshot

    async def history(self, dataset_id, scope_code, offset):
        visible = await self.visible_scope(dataset_id, scope_code)
        query = self.events(dataset_id, scope_code).where(Event.bundle_id.in_(visible.with_only_columns(StandardReleaseBundle.id)))
        revision = await self.db.scalar(query.with_only_columns(Event.revision).order_by(Event.revision.desc()).limit(1))
        rows = list(await self.db.scalars(query.order_by(Event.revision.desc()).offset(offset).limit(51)))
        return {
            "revision": revision or 0, "can_manage": await self.can_manage(RELEASE_REVIEW),
            "items": [public(row, *EVENT_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50,
        }

    async def winner(self, dataset_id, scope_code, day, at):
        return await self.db.scalar(
            self.events(dataset_id, scope_code)
            .where(Event.execution_at <= at, Event.created_at <= at, Event.data_from <= day, or_(Event.data_until.is_(None), day <= Event.data_until))
            .order_by(Event.revision.desc())
            .limit(1)
        )

    async def resolve(self, dataset_id, scope_code, day, at):
        await self.visible_scope(dataset_id, scope_code)
        row = await self.winner(dataset_id, scope_code, day, at)
        resolved_at = at.replace(tzinfo=UTC).isoformat()
        if row is None:
            return {"status": "unconfigured", "execution_at": resolved_at, "business_on": day}
        # Apply visibility to the winner so a hidden binding never falls back to an older release.
        bundle = await self.record(row.bundle_id)
        manifest = await self.manifest(bundle, row.bundle_sha256) if row.action != "disable" else None
        return {
            "status": "disabled" if row.action == "disable" else "selected",
            "execution_at": resolved_at,
            "business_on": day,
            "event": public(row, *EVENT_FIELDS),
            "bundle": public(bundle, "id", "code", "version", "sha256"),
            "manifest": manifest,
        }

    async def publication_evidence(self, bundle, trial_id):
        if bundle.status != "approved":
            raise HTTPException(409, "发布组合须先通过独立审批")
        approval = await self.db.scalar(
            select(StandardReleaseReviewEvent.id).where(
                StandardReleaseReviewEvent.tenant_id == self.tenant_id,
                StandardReleaseReviewEvent.bundle_id == bundle.id,
                StandardReleaseReviewEvent.action == "approve",
                StandardReleaseReviewEvent.revision == bundle.revision,
                StandardReleaseReviewEvent.bundle_sha256 == bundle.sha256,
            )
        )
        trial = await self.db.scalar(
            select(StandardReleaseTrial).where(
                StandardReleaseTrial.tenant_id == self.tenant_id,
                StandardReleaseTrial.bundle_id == bundle.id,
                StandardReleaseTrial.id == trial_id,
            )
        )
        if approval is None or trial is None or snapshot_hash(trial.evidence) != trial.sha256:
            raise HTTPException(409, "缺少可核验的审批或试算凭据")
        if not trial.evidence.get("comparable") or trial.evidence.get("after", {}).get("bundle_sha256") != bundle.sha256:
            raise HTTPException(409, "试算须可比较并绑定当前冻结组合")
        baseline = await self.record(bundle.previous_id or bundle.id)
        if trial.baseline_id != baseline.id or trial.evidence.get("before", {}).get("bundle_sha256") != baseline.sha256:
            raise HTTPException(409, "试算须以登记的前一版或首版自身作为基准")
        if bundle.previous_id and trial.evidence.get("basis") != "rule_change":
            raise HTTPException(409, "新版本须使用同一输入完成版本对照")
        return approval, trial.id, trial.sha256

    async def act(self, dataset_id, scope_code, data, key):
        await self.require(RELEASE_REVIEW)
        await self.visible_scope(dataset_id, scope_code)
        await self.lock_dataset(dataset_id)
        bundle = await self.record(data.bundle_id)
        if (bundle.dataset_id, bundle.scope_code) != (dataset_id, scope_code):
            raise HTTPException(404, "执行范围没有该组合")
        events = self.events(dataset_id, scope_code)
        payload = data.model_dump(mode="json")
        if data.execution_at is not None:
            payload["execution_at"] = data.execution_at.astimezone(UTC).isoformat()
        fingerprint = snapshot_hash(payload)
        existing = await self.db.scalar(events.where(Event.actor_id == self.user_id, Event.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他生效操作")
            return public(existing, *EVENT_FIELDS)
        latest = await self.db.scalar(events.with_only_columns(Event.revision).order_by(Event.revision.desc()).limit(1))
        if (latest or 0) != data.revision:
            raise HTTPException(409, "执行范围的版本记录已变化，请刷新")
        if self.user_id in (bundle.created_by, bundle.submitted_by):
            raise HTTPException(403, "组合登记人及提交人须回避生效操作")
        now = utcnow()
        execution_at = utc_naive(data.execution_at) if data.execution_at is not None else now
        if execution_at < now:
            raise HTTPException(422, "院内执行时间不能早于登记时间")
        manifest = await self.manifest(bundle, data.bundle_sha256)
        period = manifest["period"]
        if (
            not in_period(period, data.data_from.isoformat())
            or (data.data_until is None and period["data_until"] is not None)
            or (data.data_until is not None and not in_period(period, data.data_until.isoformat()))
        ):
            raise HTTPException(422, "执行范围须在组合冻结的业务适用期内")
        overlap = events.where(or_(Event.data_until.is_(None), Event.data_until >= data.data_from))
        if data.data_until is not None:
            overlap = overlap.where(Event.data_from <= data.data_until)
        affected = list(await self.db.scalars(overlap.order_by(Event.revision.desc())))
        for other_id in {event.bundle_id for event in affected} - {bundle.id}:
            await self.record(other_id)
        ready = [event for event in affected if event.execution_at <= execution_at]
        evidence = await self.action_evidence(bundle, data, ready)
        row = Event(
            tenant_id=self.tenant_id,
            dataset_id=dataset_id,
            scope_code=scope_code,
            revision=data.revision + 1,
            action=data.action,
            bundle_id=bundle.id,
            approval_id=evidence[0],
            trial_id=evidence[1],
            trial_sha256=evidence[2],
            bundle_sha256=bundle.sha256,
            data_from=data.data_from,
            data_until=data.data_until,
            execution_at=execution_at,
            created_at=now,
            actor_id=self.user_id,
            reason=data.reason,
            evidence_ref=data.evidence_ref,
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit(f"integration.standard.effective_{data.action}", row.id, bundle_id=bundle.id, revision=row.revision, sha256=bundle.sha256)
        return public(row, *EVENT_FIELDS)

    async def action_evidence(self, bundle, data, events):
        winners = effective_segments(events, data.data_from, data.data_until)
        if data.action == "publish":
            allowed = {bundle.id, bundle.previous_id}
            if any(event and event.bundle_id not in allowed for event in winners):
                raise HTTPException(409, "重叠期间的执行组合须与本次发布的版本沿革一致")
            return await self.publication_evidence(bundle, data.trial_id)
        if data.trial_id is not None:
            raise HTTPException(422, "回退或停用沿用原发布凭据")
        published = next((event for event in events if event.action == "publish" and event.bundle_id == bundle.id and covered(event, data.data_from, data.data_until)), None)
        if not published:
            raise HTTPException(409, "所选组合在该业务范围缺少原发布记录")
        if data.action == "disable" and any(not event or event.bundle_id != bundle.id or event.action == "disable" for event in winners):
            raise HTTPException(409, "待停用组合须覆盖并正在执行所选业务范围")
        if data.action == "rollback" and (
            any(not event for event in winners) or all(event.bundle_id == bundle.id and event.action != "disable" for event in winners)
        ):
            raise HTTPException(409, "所选范围没有可回退的执行选择")
        return published.approval_id, published.trial_id, published.trial_sha256

    async def pin(self, dataset_id, scope_code, data, key):
        await self.require(INVENTORY_EDIT)
        await self.visible_scope(dataset_id, scope_code)
        await self.lock_dataset(dataset_id)
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        existing = await self.db.scalar(self.pins(dataset_id, scope_code).where(Pin.actor_id == self.user_id, Pin.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他执行绑定")
            return await self.describe_pin(existing)
        at = utcnow()
        effective = await self.winner(dataset_id, scope_code, data.business_on, at)
        if effective is None or effective.id != data.effective_id or effective.action == "disable":
            raise HTTPException(409, "没有预期的生效版本，请重新核对业务日期和执行选择")
        bundle = await self.record(effective.bundle_id)
        manifest = await self.manifest(bundle, effective.bundle_sha256)
        row = Pin(
            tenant_id=self.tenant_id,
            dataset_id=dataset_id,
            scope_code=scope_code,
            effective_id=effective.id,
            bundle_id=bundle.id,
            bundle_sha256=bundle.sha256,
            business_on=data.business_on,
            purpose=data.purpose,
            input_ref=data.input_ref,
            input_sha256=data.input_sha256,
            execution_at=at,
            actor_id=self.user_id,
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.execution_pin", row.id, bundle_id=bundle.id, effective_id=effective.id, sha256=bundle.sha256)
        return dict(public(row, *PIN_FIELDS), manifest=manifest)

    async def describe_pin(self, row):
        bundle = await self.record(row.bundle_id)
        return dict(public(row, *PIN_FIELDS), manifest=await self.manifest(bundle, row.bundle_sha256))

    async def pin_detail(self, dataset_id, scope_code, pin_id):
        await self.visible_scope(dataset_id, scope_code)
        row = await self.db.scalar(self.pins(dataset_id, scope_code).where(Pin.id == pin_id, Pin.actor_id == self.user_id))
        if row is None:
            raise HTTPException(404, "没有可查询的执行绑定")
        return await self.describe_pin(row)
