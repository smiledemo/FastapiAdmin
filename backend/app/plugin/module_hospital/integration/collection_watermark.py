"""Track confirmed source intervals and advance the cursor with the collection result."""

from fastapi import HTTPException
from pydantic import Field, PositiveInt
from sqlalchemy import select

from ..access import COLLECTOR_RUN, utcnow
from ..service import FoundationService, public
from .collector_adapter import Cursor, Identifier
from .model import IntegrationCollectionBatch as Batch
from .model import IntegrationCollectionStream as Stream
from .model import IntegrationCollectorRun as Run
from .schema import AccessReference, Input, Text

STREAM_FIELDS = (
    "id",
    "interface_id",
    "source_revision",
    "template",
    "template_version",
    "fields",
    "baseline",
    "baseline_evidence",
    "watermark",
    "created_by",
    "created_at",
    "advanced_at",
)


class CollectionStreamInput(Input):
    interface_id: PositiveInt
    template: AccessReference
    fields: list[Identifier] = Field(min_length=1, max_length=200)
    baseline: Cursor
    baseline_evidence: AccessReference


class CollectionBatchInput(Input):
    request_key: AccessReference
    upper: Cursor
    upper_evidence: AccessReference


class CollectionReplayInput(Input):
    request_key: AccessReference
    reason: Text


def describe_batch(batch, run):
    return dict(
        public(batch, "id", "stream_id", "run_id", "upper_evidence", "disposition", "source_count", "finalized_at"),
        **public(run, "request_key", "external_id", "status", "diagnostic", "row_limit", "row_count", "created_at"),
        lower=run.request["lower"],
        upper=run.request["upper"],
        snapshot_ref=run.snapshot_ref if batch.disposition == "committed" else None,
        replay_of_id=batch.replay_of_id,
        replay_reason=batch.replay_reason,
        reconciliation=batch.reconciliation,
    )


class WatermarkLedger(FoundationService):
    def streams(self):
        return select(Stream).where(Stream.tenant_id == self.tenant_id)

    def batches(self):
        return select(Batch, Run).join(Run, (Run.id == Batch.run_id) & (Run.tenant_id == Batch.tenant_id)).where(Batch.tenant_id == self.tenant_id)

    async def stream(self, stream_id, *, lock=False):
        query = self.streams().where(Stream.id == stream_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "本医院没有该采集水位流")
        return row

    async def list(self, offset):
        await self.require(COLLECTOR_RUN)
        rows = list(await self.db.scalars(self.streams().order_by(Stream.id.desc()).offset(offset).limit(51)))
        return {"items": [public(row, *STREAM_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def detail(self, stream_id):
        await self.require(COLLECTOR_RUN)
        return public(await self.stream(stream_id), *STREAM_FIELDS)

    async def list_batches(self, stream_id, offset):
        await self.require(COLLECTOR_RUN)
        await self.stream(stream_id)
        rows = (await self.db.execute(self.batches().where(Batch.stream_id == stream_id).order_by(Batch.id.desc()).offset(offset).limit(51))).all()
        return {"items": [describe_batch(batch, run) for batch, run in rows[:50]], "has_more": len(rows) > 50}

    async def batch(self, stream_id, batch_id):
        query = self.batches().where(Batch.stream_id == stream_id, Batch.id == batch_id).execution_options(populate_existing=True)
        row = (await self.db.execute(query)).one_or_none()
        if row is None:
            raise HTTPException(404, "本医院没有该采集批次")
        return row

    async def batch_detail(self, stream_id, batch_id):
        await self.require(COLLECTOR_RUN)
        return describe_batch(*await self.batch(stream_id, batch_id))

    async def create(self, data, binding, binding_hash):
        baseline = data.baseline.model_dump(mode="json")
        existing = await self.db.scalar(
            self.streams().where(
                Stream.interface_id == data.interface_id,
                Stream.template == data.template,
                Stream.source_revision == binding.source_revision,
                Stream.template_version == binding.version,
            )
        )
        if existing:
            if existing.baseline != baseline or existing.baseline_evidence != data.baseline_evidence or existing.fields != data.fields or existing.binding_hash != binding_hash:
                raise HTTPException(409, "该采集版本的起点或采集范围已经固定")
            return public(existing, *STREAM_FIELDS)
        if data.baseline.changed_at.replace(tzinfo=None) > utcnow():
            raise HTTPException(422, "起始水位时间不得晚于当前时间")
        stream = Stream(
            tenant_id=self.tenant_id,
            interface_id=data.interface_id,
            source_revision=binding.source_revision,
            template=data.template,
            template_version=binding.version,
            binding_hash=binding_hash,
            fields=data.fields,
            baseline=baseline,
            baseline_evidence=data.baseline_evidence,
            watermark=baseline,
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(stream)
        await self.flush()
        self.audit("integration.watermark.initialize", stream.id, interface_id=data.interface_id, baseline=baseline, baseline_evidence=data.baseline_evidence, template_version=binding.version)
        return public(stream, *STREAM_FIELDS)

    async def for_run(self, run_id):
        return await self.db.scalar(select(Batch).where(Batch.tenant_id == self.tenant_id, Batch.run_id == run_id))

    async def settle(self, batch, run, source_count=None):
        if batch is None or batch.disposition != "open":
            return
        disposition = run.status
        if run.status == "succeeded":
            batch.source_count = source_count
            if source_count != run.row_count:
                disposition = "count_mismatch"
            elif run.row_count >= run.row_limit:
                disposition = "read_limit"
            elif batch.replay_of_id is not None:
                return
            else:
                stream = await self.stream(batch.stream_id, lock=True)
                if stream.watermark != run.request["lower"]:
                    disposition = "superseded"
                else:
                    disposition = "committed"
                    stream.watermark = run.request["upper"]
                    stream.advanced_at = utcnow()
        self.finalize(batch, run, disposition)

    def finalize(self, batch, run, disposition):
        batch.disposition, batch.finalized_at = disposition, utcnow()
        self.audit(
            f"integration.watermark.{disposition}",
            batch.id,
            stream_id=batch.stream_id,
            run_id=run.id,
            lower=run.request["lower"],
            upper=run.request["upper"],
            source_count=batch.source_count,
            row_count=run.row_count,
            replay_of_id=batch.replay_of_id,
            outcome=batch.reconciliation["outcome"] if batch.reconciliation else None,
        )
