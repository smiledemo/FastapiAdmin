"""Keep the exact package and the two stages of manually registered provincial feedback."""

from hashlib import sha256
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import AfterValidator, AwareDatetime, Field, NonNegativeInt, PositiveInt, model_validator
from sqlalchemy import and_, func, select
from sqlalchemy.orm import undefer

from ..access import SUBMISSION_OPERATE, SUBMISSION_REVIEW, utcnow
from ..service import public
from .model import StandardEffectiveEvent, StandardExecutionPin, StandardMappingVersion, StandardReleaseBundle, StandardWarehouseBatch, StandardWarehouseRow
from .model import StandardSubmissionBatch as Batch
from .model import StandardSubmissionEvent as Event
from .schema import AccessReference, Checksum, Input, Text, Title
from .standard_datasets import snapshot_hash
from .standard_effective import utc_naive
from .standard_release import StandardReleases

MAX_PACKAGE = 8 * 1024 * 1024
MAX_RECEIPT = 2 * 1024 * 1024
BATCH_FIELDS = (
    "id",
    "warehouse_id",
    "predecessor_id",
    "root_submission_id",
    "amendment_kind",
    "amendment_evidence",
    "channel_ref",
    "organisation_ref",
    "warehouse_snapshot",
    "package_name",
    "package_sha256",
    "package_size",
    "uploaded_at",
    "status",
    "revision",
    "dispatch_ref",
    "submitted_at",
    "reason",
    "created_by",
    "created_at",
)
EVENT_FIELDS = (
    "id",
    "revision",
    "kind",
    "from_status",
    "to_status",
    "external_ref",
    "evidence",
    "artifact_sha256",
    "artifact_size",
    "occurred_at",
    "recorded_at",
    "actor_id",
)
WAREHOUSE_FIELDS = (
    "id",
    "bundle_id",
    "bundle_sha256",
    "pin_id",
    "mapping_id",
    "mapping_sha256",
    "collection_batch_id",
    "source_quality_id",
    "source_sha256",
    "output_sha256",
    "row_count",
    "table_key",
    "business_on",
)
TRANSITIONS = {"approve": ("draft", "approved"), "return": ("draft", "returned"), "dispatch": ("approved", "submitted")}
RECEIPTS = {"acceptance": ("submitted", {"accepted", "rejected"}), "final": ("accepted", {"completed", "processing_failed"})}


def plain_filename(value):
    if value in {".", ".."} or any(char in "/\\" or ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("请输入文件本身的名称")
    return value


ArtifactName = Annotated[Title, AfterValidator(plain_filename)]


class SubmissionMaterial(Input):
    warehouse_id: PositiveInt
    package_name: ArtifactName
    package_sha256: Checksum
    package_size: PositiveInt = Field(le=MAX_PACKAGE)
    reason: Text


class SubmissionInput(SubmissionMaterial):
    channel_ref: AccessReference
    organisation_ref: AccessReference


class AmendmentInput(SubmissionMaterial):
    amendment_kind: Literal["supplement", "correction"]
    amendment_evidence: AccessReference


class SubmissionAction(Input):
    action: Literal["approve", "return", "dispatch"]
    revision: NonNegativeInt
    reason: Text
    dispatch_ref: AccessReference | None = None
    occurred_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def dispatch_details(self):
        if self.action == "dispatch":
            if self.dispatch_ref is None or self.occurred_at is None:
                raise ValueError("须登记省端批次编号和实际提交时间")
        elif self.dispatch_ref is not None or self.occurred_at is not None:
            raise ValueError("审核操作不登记提交时间或省端批次编号")
        return self


class ReceiptInput(Input):
    revision: NonNegativeInt
    outcome: Literal["accepted", "rejected", "completed", "processing_failed"]
    receipt_ref: AccessReference
    dispatch_ref: AccessReference
    package_sha256: Checksum
    checksum: Checksum
    occurred_at: AwareDatetime
    reported_rows: NonNegativeInt | None = Field(None, le=2**31 - 1)
    artifact_name: ArtifactName | None = None


class DownloadSubmission(Input):
    reason: Text


def warehouse_snapshot(row):
    fields = public(row, *WAREHOUSE_FIELDS)
    fields["business_on"] = row.business_on.isoformat()
    return fields


class StandardSubmissions(StandardReleases):
    async def permissions(self):
        return await self.can_manage(SUBMISSION_OPERATE), await self.can_manage(SUBMISSION_REVIEW)

    async def require_view(self):
        rights = await self.permissions()
        if not any(rights):
            raise HTTPException(403, "缺少省标报送授权")
        return rights

    async def batches(self):
        visible = (await self.visible()).with_only_columns(StandardReleaseBundle.id)
        return (
            select(Batch)
            .join(StandardWarehouseBatch, and_(Batch.tenant_id == StandardWarehouseBatch.tenant_id, Batch.warehouse_id == StandardWarehouseBatch.id))
            .where(Batch.tenant_id == self.tenant_id, StandardWarehouseBatch.bundle_id.in_(visible))
        )

    def events(self, batch_id):
        return select(Event).where(Event.tenant_id == self.tenant_id, Event.batch_id == batch_id)

    async def submission(self, batch_id, *, package=False, lock=False):
        query = (await self.batches()).where(Batch.id == batch_id)
        if package:
            query = query.options(undefer(Batch.package))
        if lock:
            query = query.with_for_update(of=Batch)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "没有可查阅的报送批次")
        return row

    async def submission_list(self, offset):
        operate, review = await self.require_view()
        query = await self.batches()
        rows = list(await self.db.scalars(query.order_by(Batch.id.desc()).offset(offset).limit(51)))
        return {
            "items": [public(row, *BATCH_FIELDS) for row in rows[:50]],
            "has_more": len(rows) > 50,
            "can_operate": operate,
            "can_review": review,
        }

    async def submission_detail(self, batch_id):
        operate, review = await self.require_view()
        row = await self.submission(batch_id)
        events = list(await self.db.scalars(self.events(row.id).order_by(Event.revision)))
        related = await self.batches()
        parent = await self.db.scalar(related.where(Batch.id == row.predecessor_id)) if row.predecessor_id else None
        children = list(await self.db.scalars(related.where(Batch.predecessor_id == row.id).order_by(Batch.id.desc()).limit(51)))
        return dict(
            public(row, *BATCH_FIELDS),
            is_owner=self.user_id == row.created_by,
            can_operate=operate,
            can_review=review,
            history=[public(event, *EVENT_FIELDS) for event in events],
            predecessor=self.lineage_entry(parent) if parent else None,
            amendments=[self.lineage_entry(child) for child in children[:50]],
            amendments_truncated=len(children) > 50,
        )

    @staticmethod
    def lineage_entry(row):
        return public(row, "id", "amendment_kind", "status", "dispatch_ref", "package_sha256")

    async def warehouse_source(self, warehouse_id, *, lock=False):
        model = StandardWarehouseBatch
        visible = (await self.visible()).with_only_columns(StandardReleaseBundle.id)
        query = select(model).where(model.tenant_id == self.tenant_id, model.id == warehouse_id, model.bundle_id.in_(visible))
        source = await self.db.scalar(query.with_for_update() if lock else query)
        if source is None:
            raise HTTPException(404, "没有可用于报送的中间库批次")
        return source

    async def create_submission(self, data, key, *, predecessor_id=None):
        await self.require(SUBMISSION_OPERATE)
        parent = await self.submission(predecessor_id, package=True, lock=True) if predecessor_id is not None else None
        source = await self.warehouse_source(data.warehouse_id, lock=True)
        request = data.model_dump(mode="json")
        fingerprint = snapshot_hash(request if predecessor_id is None else {"predecessor_id": predecessor_id, **request})
        existing = await self.db.scalar(select(Batch).where(Batch.tenant_id == self.tenant_id, Batch.created_by == self.user_id, Batch.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他报送批次")
            return public(existing, *BATCH_FIELDS)
        if source.status != "ready" or not source.output_sha256:
            raise HTTPException(409, "只有通过目标质控的中间库批次可以报送")
        lineage = {}
        if parent is not None:
            lineage = await self.amendment_lineage(parent, source, data.package_sha256)
        await self.verify_warehouse(source)
        row = Batch(
            tenant_id=self.tenant_id,
            **data.model_dump(),
            **lineage,
            warehouse_snapshot=warehouse_snapshot(source),
            status="draft",
            revision=0,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.submission_create", row.id, warehouse_id=source.id, sha256=row.package_sha256, predecessor_id=predecessor_id)
        return public(row, *BATCH_FIELDS)

    async def warehouse_scope(self, source):
        bundle = await self.scoped(StandardReleaseBundle, source.bundle_id)
        mapping = await self.scoped(StandardMappingVersion, source.mapping_id)
        pin = await self.scoped(StandardExecutionPin, source.pin_id)
        decision = await self.scoped(StandardEffectiveEvent, pin.effective_id)
        if (
            bundle.sha256 != source.bundle_sha256
            or snapshot_hash(bundle.snapshot) != bundle.sha256
            or mapping.sha256 != source.mapping_sha256
            or snapshot_hash(mapping.snapshot) != mapping.sha256
            or not any(item["id"] == mapping.id and item["sha256"] == mapping.sha256 for item in bundle.snapshot["mappings"])
            or (pin.bundle_id, pin.bundle_sha256, pin.business_on, pin.input_sha256, pin.purpose) != (bundle.id, bundle.sha256, source.business_on, source.source_sha256, "conversion")
            or (pin.dataset_id, pin.scope_code) != (bundle.dataset_id, bundle.scope_code)
            or (decision.bundle_id, decision.bundle_sha256, decision.dataset_id, decision.scope_code) != (pin.bundle_id, pin.bundle_sha256, pin.dataset_id, pin.scope_code)
            or decision.action == "disable"
            or decision.execution_at > pin.execution_at
            or not decision.data_from <= source.business_on <= (decision.data_until or source.business_on)
        ):
            raise HTTPException(409, "中间库原执行绑定或冻结映射无法核验")
        return (bundle.dataset_id, bundle.scope_code, source.business_on, source.table_key, mapping.snapshot["target_table"]["grain"])

    async def amendment_lineage(self, parent, source, checksum):
        if parent.dispatch_ref is None or parent.submitted_at is None:
            raise HTTPException(409, "须从已登记实际提交的报送批次发起补报或更正")
        if not parent.package or sha256(parent.package).hexdigest() != parent.package_sha256:
            raise HTTPException(409, "原报送文件无法核验")
        if parent.package_sha256 == checksum and parent.status not in ("rejected", "processing_failed"):
            raise HTTPException(422, "原件内容一致，请核对补报或更正材料")
        await self.require_leaf(parent.id)
        origin = await self.warehouse_source(parent.warehouse_id)
        if warehouse_snapshot(origin) != parent.warehouse_snapshot:
            raise HTTPException(409, "原报送关联的中间库记录无法核验")
        if await self.warehouse_scope(origin) != await self.warehouse_scope(source):
            raise HTTPException(422, "补报更正须匹配原数据集、执行范围、业务日期、表及粒度")
        return {
            "predecessor_id": parent.id,
            "root_submission_id": parent.root_submission_id or parent.id,
            "channel_ref": parent.channel_ref,
            "organisation_ref": parent.organisation_ref,
        }

    async def require_leaf(self, parent_id):
        child = await self.db.scalar(
            select(Batch.id)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.predecessor_id == parent_id,
                Batch.dispatch_ref.is_not(None),
            )
            .limit(1)
        )
        if child is not None:
            raise HTTPException(409, "原批次已有后续提交，请沿已提交的批次办理")

    async def verify_warehouse(self, source):
        query = (
            select(StandardWarehouseRow)
            .where(
                StandardWarehouseRow.tenant_id == self.tenant_id,
                StandardWarehouseRow.batch_id == source.id,
            )
            .order_by(StandardWarehouseRow.ordinal)
        )
        rows = list(await self.db.scalars(query.limit(source.row_count + 1)))
        entries = [public(item, "ordinal", "source_locator", "values") for item in rows]
        if len(rows) != source.row_count or any(snapshot_hash(entry) != row.sha256 for row, entry in zip(rows, entries, strict=True)):
            raise HTTPException(409, "中间库行记录无法核验")
        if snapshot_hash(entries) != source.output_sha256:
            raise HTTPException(409, "中间库输出摘要无法核验")
        return rows

    async def upload_package(self, batch_id, payload):
        await self.require(SUBMISSION_OPERATE)
        row = await self.submission(batch_id, lock=True)
        if row.created_by != self.user_id:
            raise HTTPException(403, "由报送登记人上传原文件")
        if len(payload) != row.package_size or sha256(payload).hexdigest() != row.package_sha256:
            raise HTTPException(422, "报送文件大小或摘要与冻结登记不符")
        if row.uploaded_at is not None:
            return public(row, *BATCH_FIELDS)
        if row.status != "draft":
            raise HTTPException(409, "仅草稿可上传原报送文件")
        row.package = payload
        row.uploaded_at = utcnow()
        self.audit("integration.standard.submission_package", row.id, sha256=row.package_sha256)
        return public(row, *BATCH_FIELDS)

    async def prior_event(self, row, key, fingerprint):
        event = await self.db.scalar(self.events(row.id).where(Event.actor_id == self.user_id, Event.request_key == key))
        if event and event.request_hash != fingerprint:
            raise HTTPException(409, "该幂等键已用于其他报送操作")
        return event

    async def append_event(self, row, key, fingerprint, *, kind, status, external_ref, evidence, occurred_at, artifact=None):
        previous = row.status
        row.status = status
        row.revision += 1
        event = Event(
            tenant_id=self.tenant_id,
            batch_id=row.id,
            channel_ref=row.channel_ref,
            revision=row.revision,
            kind=kind,
            from_status=previous,
            to_status=status,
            external_ref=external_ref,
            evidence=evidence,
            recorded_at=utcnow(),
            occurred_at=occurred_at,
            actor_id=self.user_id,
            request_key=key,
            request_hash=fingerprint,
            artifact=artifact,
            artifact_sha256=sha256(artifact).hexdigest() if artifact is not None else None,
            artifact_size=len(artifact) if artifact is not None else None,
        )
        self.db.add(event)
        await self.flush()
        self.audit(f"integration.standard.submission_{kind}", row.id, event_id=event.id, status=status, package_sha256=row.package_sha256)
        return public(event, *EVENT_FIELDS)

    async def act_submission(self, batch_id, data, key):
        is_dispatch = data.action == "dispatch"
        await self.require(SUBMISSION_OPERATE if is_dispatch else SUBMISSION_REVIEW)
        row = await self.submission(batch_id, package=data.action != "return", lock=True)
        if is_dispatch and row.created_by != self.user_id:
            raise HTTPException(403, "由报送登记人确认实际提交")
        if not is_dispatch and row.created_by == self.user_id:
            raise HTTPException(403, "报送登记人须回避复核")
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        if existing := await self.prior_event(row, key, fingerprint):
            return public(existing, *EVENT_FIELDS)
        expected, target = TRANSITIONS[data.action]
        if row.status != expected or row.revision != data.revision:
            raise HTTPException(409, "报送状态或修订已变化")
        now = utcnow()
        occurred_at = now
        if data.action != "return" and (row.package is None or sha256(row.package).hexdigest() != row.package_sha256):
            raise HTTPException(409, "须先保存并核验实际报送文件")
        if data.action == "approve" and row.predecessor_id is not None:
            await self.submission(row.predecessor_id, lock=True)
            await self.require_leaf(row.predecessor_id)
        if is_dispatch:
            occurred_at = utc_naive(data.occurred_at)
            await self.check_dispatch(row, occurred_at, now)
            row.dispatch_ref = data.dispatch_ref
            row.submitted_at = occurred_at
        evidence = {"reason": data.reason, "mode": "manual"}
        if row.predecessor_id is not None:
            evidence.update(public(row, "predecessor_id", "root_submission_id", "amendment_kind", "amendment_evidence"))
        return await self.append_event(
            row,
            key,
            fingerprint,
            kind=data.action,
            status=target,
            external_ref=data.dispatch_ref,
            evidence=evidence,
            occurred_at=occurred_at,
        )

    async def check_dispatch(self, row, occurred_at, now):
        approval_at = await self.db.scalar(self.events(row.id).with_only_columns(Event.occurred_at).where(Event.kind == "approve"))
        if approval_at is None or not approval_at <= occurred_at <= now:
            raise HTTPException(422, "实际提交时间须介于审批时间和当前时间")
        if row.predecessor_id is not None:
            parent = await self.submission(row.predecessor_id, lock=True)
            if (
                parent.submitted_at is None
                or occurred_at < parent.submitted_at
                or (row.root_submission_id, row.channel_ref, row.organisation_ref) != (parent.root_submission_id or parent.id, parent.channel_ref, parent.organisation_ref)
            ):
                raise HTTPException(409, "补报更正须沿用原报送关系及提交顺序")
            await self.require_leaf(parent.id)
        # Serialize first dispatches for the same warehouse input, including independently prepared drafts.
        await self.db.scalar(
            select(StandardWarehouseBatch.id)
            .where(
                StandardWarehouseBatch.tenant_id == self.tenant_id,
                StandardWarehouseBatch.id == row.warehouse_id,
            )
            .with_for_update()
        )
        duplicate = await self.db.scalar(
            select(Batch.id)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.warehouse_id == row.warehouse_id,
                Batch.channel_ref == row.channel_ref,
                Batch.id != row.id,
                Batch.dispatch_ref.is_not(None),
                func.coalesce(Batch.root_submission_id, Batch.id) != (row.root_submission_id or row.id),
            )
            .limit(1)
        )
        if duplicate is not None:
            raise HTTPException(409, "该中间库批次在指定通道已有报送记录")

    async def receive(self, batch_id, stage, data, key, payload):
        await self.require(SUBMISSION_REVIEW)
        row = await self.submission(batch_id, lock=True)
        if not payload or sha256(payload).hexdigest() != data.checksum:
            raise HTTPException(422, "回执文件不能为空且须与登记摘要一致")
        fingerprint = snapshot_hash({"stage": stage, **data.model_dump(mode="json")})
        if existing := await self.prior_event(row, key, fingerprint):
            return public(existing, *EVENT_FIELDS)
        required, outcomes = RECEIPTS[stage]
        if data.outcome not in outcomes:
            raise HTTPException(422, "反馈结论与所选阶段不符")
        if row.revision != data.revision or row.status != required:
            raise HTTPException(409, "只能依次登记接收回执和最终处理反馈")
        if data.dispatch_ref != row.dispatch_ref or data.package_sha256 != row.package_sha256:
            raise HTTPException(409, "回执须匹配原报送批次和文件摘要")
        occurred_at = utc_naive(data.occurred_at)
        earliest = row.submitted_at
        if stage == "final":
            earliest = await self.db.scalar(self.events(row.id).with_only_columns(Event.occurred_at).where(Event.kind == "acceptance"))
        if earliest is None or not earliest <= occurred_at <= utcnow():
            raise HTTPException(422, "省端反馈时间超出本批次顺序")
        return await self.append_event(
            row,
            key,
            fingerprint,
            kind=stage,
            status=data.outcome,
            external_ref=data.receipt_ref,
            evidence={"mode": "manual", "outcome": data.outcome, "reported_rows": data.reported_rows, "dispatch_ref": data.dispatch_ref, "artifact_name": data.artifact_name},
            occurred_at=occurred_at,
            artifact=payload,
        )

    async def download(self, batch_id, reason, *, event_id=None):
        operate, review = await self.require_view()
        row = await self.submission(batch_id, package=event_id is None)
        is_owner = self.user_id == row.created_by
        if not (review and not is_owner) and not (operate and is_owner and row.status not in ("draft", "returned")):
            raise HTTPException(403, "仅授权复核人和获批批次经办人可提取原件")
        if event_id is None:
            payload, digest, name = row.package, row.package_sha256, row.package_name
        else:
            event = await self.db.scalar(
                self.events(row.id)
                .options(undefer(Event.artifact))
                .where(
                    Event.id == event_id,
                    Event.artifact_sha256.is_not(None),
                )
            )
            if event is None:
                raise HTTPException(404, "没有可查阅的回执原件")
            payload, digest, name = event.artifact, event.artifact_sha256, event.evidence.get("artifact_name") or f"receipt-{event.id}.bin"
        if not payload or sha256(payload).hexdigest() != digest:
            raise HTTPException(409, "原件缺失或摘要无法核验")
        self.audit("integration.standard.submission_artifact_read", row.id, event_id=event_id, sha256=digest, reason=reason)
        return payload, digest, name
