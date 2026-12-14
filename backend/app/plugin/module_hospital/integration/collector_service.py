"""Durable dispatch and reconciliation for explicit collection runs."""

import hashlib
import json
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel

from ..access import COLLECTOR_RUN, utcnow
from ..service import FoundationService, public
from .collection_reconciliation import compare_snapshots
from .collection_watermark import WatermarkLedger, describe_batch
from .collector_adapter import ACTIVE, CollectionInput, CollectorAdapter, CollectorError, Cursor, job_config, metric_count, snapshot_name
from .model import IntegrationCollectionBatch as Batch
from .model import IntegrationCollectorRun as Run
from .read_authorization import require_read_scope
from .service import IntegrationInventoryService

RUN_FIELDS = (
    "id",
    "interface_id",
    "authorization_id",
    "request_key",
    "external_id",
    "engine_ref",
    "template_version",
    "submitted_by",
    "status",
    "diagnostic",
    "created_at",
    "updated_at",
    "dispatched_at",
    "row_limit",
    "row_count",
)


def describe(row, batch=None):
    landed = row.status == "succeeded" and row.row_count is not None
    data = dict(
        public(row, *RUN_FIELDS),
        request=row.request,
        log_ref=f"seatunnel:{row.external_id}",
        snapshot_ref=row.snapshot_ref if landed and (batch is None or batch.disposition == "committed") else None,
        at_read_limit=row.row_count == row.row_limit if landed else None,
    )
    if batch is not None:
        data.update(collection_batch_id=batch.id, watermark_disposition=batch.disposition)
    return data


class CollectorRuns(FoundationService):
    async def list(self, offset):
        await self.require(COLLECTOR_RUN)
        query = self.query().add_columns(Batch).outerjoin(Batch, (Batch.tenant_id == Run.tenant_id) & (Batch.run_id == Run.id))
        rows = (await self.db.execute(query.order_by(Run.id.desc()).offset(offset).limit(51))).all()
        return {"items": [describe(row, batch) for row, batch in rows[:50]], "has_more": len(rows) > 50}

    def query(self):
        return select(Run).where(Run.tenant_id == self.tenant_id)

    async def record(self, run_id, *, lock=False):
        query = self.query().where(Run.id == run_id)
        if lock:
            query = query.with_for_update()
        row = await self.db.scalar(query.execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "本医院没有该采集运行")
        return row

    async def detail(self, run_id, *, result=False):
        await self.require(COLLECTOR_RUN)
        row = await self.record(run_id)
        batch = await WatermarkLedger(self.db, self.tenant_id, self.user_id).for_run(row.id)
        data = describe(row, batch)
        if result and data["snapshot_ref"] is None:
            raise HTTPException(409, "采集结果尚未就绪")
        return data

    async def lock_interface(self, interface_id):
        inventory = IntegrationInventoryService(self.db, self.tenant_id, self.user_id)
        await inventory.record(interface_id, lock=True)

    def record_status(self, row, status, diagnostic=None):
        if (row.status, row.diagnostic) != (status, diagnostic):
            previous = row.status
            row.status, row.diagnostic, row.updated_at = status, diagnostic, utcnow()
            self.audit(f"integration.collector.{status}", row.id, from_status=previous, external_id=row.external_id, diagnostic=diagnostic)

    async def scope(self, data, binding, *, check_window=True):
        scope = await require_read_scope(self.db, self.tenant_id, data.interface_id, target_ref=binding.target_ref, fields=data.fields)
        if (
            scope["protocol"] != "database"
            or scope["topology"] == "offline_extract"
            or scope["source_revision"] != binding.source_revision
            or scope["credential_ref"] != binding.credential_ref
            or scope["network_ref"] != binding.network_ref
            or scope["service_window"] != binding.service_window
        ):
            raise HTTPException(409, "采集模板与当前只读授权不一致")
        if check_window and not binding.within_window(utcnow()):
            raise HTTPException(409, "当前时间超出采集服务窗口")
        return scope


class CollectionExecution:
    def __init__(self, sessions, tenant_id, user_id, adapter, config):
        self.sessions = sessions
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.adapter: CollectorAdapter = adapter
        self.config = config

    def service(self, session):
        return CollectorRuns(session, self.tenant_id, self.user_id)

    def binding(self, data, *, incremental):
        binding = next((item for item in self.config.bindings if (item.tenant_id, item.interface_id, item.template) == (self.tenant_id, data.interface_id, data.template)), None)
        if binding is None:
            raise HTTPException(422, "该接口没有对应的采集白名单模板")
        if len(set(data.fields)) != len(data.fields) or set(data.fields) - set(binding.columns) or binding.required_fields - set(data.fields) or incremental != bool(binding.watermark):
            raise HTTPException(422, "所选字段或水位与白名单模板不匹配")
        return binding

    @staticmethod
    def binding_hash(binding):
        # Pydantic serializes passwords as masks. Rotating credentials under the same alias does not change the scope.
        return hashlib.sha256(json.dumps(binding.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()

    async def lock_tenant(self, service):
        await service.require(COLLECTOR_RUN)
        await service.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())

    async def initialize_stream(self, data):
        async with self.sessions.begin() as db:
            service = self.service(db)
            await self.lock_tenant(service)
            binding = self.binding(data, incremental=True)
            await service.lock_interface(data.interface_id)
            await service.scope(data, binding, check_window=False)
            return await WatermarkLedger(db, self.tenant_id, self.user_id).create(data, binding, self.binding_hash(binding))

    async def submit_batch(self, stream_id, batch_input):
        upper = batch_input.upper.model_dump(mode="json")
        async with self.sessions.begin() as db:
            service = self.service(db)
            await self.lock_tenant(service)
            ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
            stream = await ledger.stream(stream_id)
            existing = await db.scalar(service.query().where(Run.request_key == batch_input.request_key))
            if existing:
                batch = await ledger.for_run(existing.id)
                if batch is None or batch.replay_of_id is not None or batch.stream_id != stream_id or batch.upper_evidence != batch_input.upper_evidence or existing.request["upper"] != upper:
                    raise HTTPException(409, "请求编号已用于另一采集范围")
                return describe_batch(batch, existing)
            await service.lock_interface(stream.interface_id)
            stream = await ledger.stream(stream_id, lock=True)
            lower_cursor = Cursor.model_validate(stream.watermark)
            if batch_input.upper.key() <= lower_cursor.key() or batch_input.upper.changed_at.replace(tzinfo=None) > utcnow():
                raise HTTPException(422, "批次上界须大于已提交水位且不晚于当前时间")
            data = CollectionInput(
                interface_id=stream.interface_id,
                template=stream.template,
                fields=stream.fields,
                request_key=batch_input.request_key,
                lower=lower_cursor,
                upper=batch_input.upper,
            )
            binding = self.binding(data, incremental=True)
            if self.binding_hash(binding) != stream.binding_hash:
                raise HTTPException(409, "采集模板或源版本已改变，请使用当前版本的水位流")
            row = await self.reserve(service, data, binding)
            run_id = row.id
            batch = Batch(tenant_id=self.tenant_id, stream_id=stream.id, run_id=run_id, upper_evidence=batch_input.upper_evidence, disposition="open")
            db.add(batch)
            await service.flush()
            service.audit("integration.watermark.reserve", batch.id, stream_id=stream.id, run_id=run_id, lower=row.request["lower"], upper=upper, upper_evidence=batch.upper_evidence)
        return await self.dispatch_batch(run_id, data, binding)

    async def dispatch_batch(self, run_id, data, binding):
        await self.dispatch(run_id, data, binding)
        async with self.sessions() as db:
            ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
            batch, row = (await db.execute(ledger.batches().where(Batch.run_id == run_id))).one()
            return describe_batch(batch, row)

    def replay_binding(self, data, run):
        binding = self.binding(data, incremental=True)
        if run.binding_hash != self.binding_hash(binding) or run.engine_ref != self.config.engine_ref:
            raise HTTPException(409, "原采集模板或引擎版本已变化，无法按原范围重跑对账")
        return binding

    async def submit_replay(self, stream_id, batch_id, replay):
        async with self.sessions.begin() as db:
            service = self.service(db)
            await self.lock_tenant(service)
            ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
            original, origin_run = await ledger.batch(stream_id, batch_id)
            existing = await db.scalar(service.query().where(Run.request_key == replay.request_key))
            if existing:
                attempt = await ledger.for_run(existing.id)
                if attempt is None or attempt.replay_of_id != batch_id or attempt.replay_reason != replay.reason:
                    raise HTTPException(409, "请求编号已用于另一采集范围")
                return describe_batch(attempt, existing)
            await service.lock_interface(origin_run.interface_id)
            await ledger.stream(stream_id, lock=True)
            original, origin_run = await ledger.batch(stream_id, batch_id)
            if original.replay_of_id is not None or original.disposition == "open":
                raise HTTPException(409, "请同步原批次至终态后，从原批次发起重跑")
            open_attempt = await db.scalar(
                select(Batch.id).where(Batch.tenant_id == self.tenant_id, Batch.replay_of_id == original.id, Batch.disposition == "open").limit(1),
            )
            if open_attempt is not None:
                raise HTTPException(409, "原批次已有待完成或待对账的重跑")
            data = CollectionInput.model_validate(dict(origin_run.request, request_key=replay.request_key))
            binding = self.replay_binding(data, origin_run)
            row = await self.reserve(service, data, binding)
            run_id = row.id
            attempt = Batch(
                tenant_id=self.tenant_id,
                stream_id=stream_id,
                run_id=run_id,
                upper_evidence=original.upper_evidence,
                disposition="open",
                replay_of_id=original.id,
                replay_reason=replay.reason,
            )
            db.add(attempt)
            await service.flush()
            service.audit("integration.watermark.replay", attempt.id, stream_id=stream_id, run_id=run_id, replay_of_id=original.id, reason=replay.reason)
        return await self.dispatch_batch(run_id, data, binding)

    async def reconcile_replay(self, stream_id, batch_id):
        async with self.sessions.begin() as db:
            service = self.service(db)
            await service.require(COLLECTOR_RUN)
            ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
            attempt, _ = await ledger.batch(stream_id, batch_id)
            await service.record(attempt.run_id, lock=True)
            attempt, run = await ledger.batch(stream_id, batch_id)
            if attempt.replay_of_id is None:
                raise HTTPException(409, "仅重跑批次可执行对账")
            if attempt.disposition != "open":
                return describe_batch(attempt, run)
            if run.status != "succeeded":
                raise HTTPException(409, "请先同步重跑至成功")
            stream = await ledger.stream(stream_id, lock=True)
            original, original_run = await ledger.batch(stream_id, attempt.replay_of_id)
            baseline_id, baseline_run = None, None
            if original.disposition == "committed":
                baseline_id, baseline_run = original.id, original_run
            else:
                prior = (
                    await db.execute(
                        ledger.batches()
                        .where(
                            Batch.stream_id == stream_id,
                            Batch.replay_of_id == original.id,
                            Batch.disposition == "committed",
                        )
                        .order_by(Batch.id)
                        .limit(1)
                    )
                ).one_or_none()
                if prior is not None:
                    baseline_id, baseline_run = prior[0].id, prior[1]
            if baseline_run is None and stream.watermark != run.request["lower"]:
                attempt.reconciliation = {"outcome": "superseded"}
                ledger.finalize(attempt, run, "superseded")
                return describe_batch(attempt, run)
            data = CollectionInput.model_validate(run.request)
            binding = self.replay_binding(data, run)
            try:
                report = await compare_snapshots(binding, run, baseline_run)
            except CollectorError as exc:
                raise HTTPException(503, "暂存快照暂不可读取，请确认后再对账") from exc
            attempt.reconciliation = dict(report, baseline_batch_id=baseline_id, algorithm="postgres-jsonb-sha256-v1")
            outcome = report["outcome"]
            if outcome == "recovered":
                stream.watermark = run.request["upper"]
                stream.advanced_at = utcnow()
                disposition = "committed"
            else:
                disposition = "invalid_snapshot" if outcome == "invalid_snapshot" else "verified"
            ledger.finalize(attempt, run, disposition)
            return describe_batch(attempt, run)

    async def submit(self, data):
        payload = data.model_dump(mode="json")
        async with self.sessions.begin() as db:
            service = self.service(db)
            await self.lock_tenant(service)
            existing = await db.scalar(service.query().where(Run.request_key == data.request_key))
            if existing:
                if existing.request != payload or await WatermarkLedger(db, self.tenant_id, self.user_id).for_run(existing.id):
                    raise HTTPException(409, "请求编号已用于另一采集范围")
                return describe(existing)
            binding = self.binding(data, incremental=bool(data.lower))
            await service.lock_interface(data.interface_id)
            row = await self.reserve(service, data, binding)
            run_id = row.id
        return await self.dispatch(run_id, data, binding)

    async def reserve(self, service, data, binding):
        scope = await service.scope(data, binding)
        db = service.db
        history = service.query().where(Run.interface_id == data.interface_id)
        if await db.scalar(history.with_only_columns(Run.id).where(Run.status.in_(ACTIVE)).limit(1)):
            raise HTTPException(409, "该接口仍有未结束或待确认的采集运行")
        last = await db.scalar(
            history.with_only_columns(Run.dispatched_at).where(Run.dispatched_at.is_not(None)).order_by(Run.dispatched_at.desc()).limit(1),
        )
        now = utcnow()
        if last and now < last + timedelta(seconds=scope["min_interval_seconds"]):
            raise HTTPException(409, "未达到授权要求的最短采集间隔")
        external_id = str(secrets.randbelow(2**63 - 1) + 1)
        row = Run(
            tenant_id=self.tenant_id,
            interface_id=data.interface_id,
            authorization_id=scope["authorization_id"],
            submitted_by=self.user_id,
            request_key=data.request_key,
            request=data.model_dump(mode="json"),
            external_id=external_id,
            template_version=binding.version,
            binding_hash=self.binding_hash(binding),
            engine_ref=self.config.engine_ref,
            snapshot_ref=f"{binding.staging_schema}.{snapshot_name(self.tenant_id, external_id)}",
            row_limit=scope["max_rows_per_request"],
            status="submitting",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        await service.flush()
        service.audit("integration.collector.submit", row.id, interface_id=data.interface_id, external_id=external_id)
        return row

    async def dispatch(self, run_id, data, binding):
        async with self.sessions.begin() as db:
            service = self.service(db)
            await service.lock_interface(data.interface_id)
            row = await service.record(run_id, lock=True)
            if row.status != "submitting":
                return describe(row)
            try:
                await service.require(COLLECTOR_RUN)
                scope = await service.scope(data, binding)
                timeout = min(scope["timeout_seconds"], int((scope["ends_at"] - utcnow()).total_seconds()))
                if scope["authorization_id"] != row.authorization_id or timeout < 1:
                    raise HTTPException(409, "授权已变化或即将到期")
            except HTTPException:
                service.record_status(row, "failed", "authorization_changed")
                ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
                await ledger.settle(await ledger.for_run(row.id), row)
                return describe(row)
            row.dispatched_at = utcnow()
            config = job_config(binding, data, timeout=timeout, limit=row.row_limit, snapshot=snapshot_name(self.tenant_id, row.external_id))
            try:
                await self.adapter.submit(row.external_id, config)
            except CollectorError as error:
                service.record_status(row, "unknown", str(error))
            else:
                service.record_status(row, "pending")
            return describe(row)

    async def reconcile(self, run_id, *, cancel=False):
        async with self.sessions.begin() as db:
            service = self.service(db)
            await service.require(COLLECTOR_RUN)
            row = await service.record(run_id, lock=True)
            ledger = WatermarkLedger(db, self.tenant_id, self.user_id)
            batch = await ledger.for_run(row.id)
            if row.status not in ACTIVE:
                return describe(row, batch)
            if row.engine_ref != self.config.engine_ref:
                raise HTTPException(409, "采集引擎配置与原运行不一致")
            if row.status == "submitting" and row.dispatched_at is None and utcnow() - row.created_at < timedelta(seconds=30):
                return describe(row, batch)
            source_count = None
            try:
                info = await self.adapter.status(row.external_id)
                state = info["status"] if info else "unknown"
                if state == "succeeded":
                    if batch is None:
                        count = await self.adapter.result(row.external_id)
                    else:
                        count = metric_count(info["metrics"], "SinkWriteCount")
                        source_count = metric_count(info["metrics"], "SourceReceivedCount")
                    if count > row.row_limit:
                        raise CollectorError("engine_row_limit_exceeded")
                    row.row_count = count
                if cancel and state in ("pending", "running"):
                    await self.adapter.cancel(row.external_id)
                    state = "canceling"
            except CollectorError as error:
                service.record_status(row, "unknown", str(error))
            else:
                diagnostic = "engine_failed" if state == "failed" else ("engine_job_unconfirmed" if state == "unknown" else None)
                service.record_status(row, state, diagnostic)
                if state not in ACTIVE:
                    await ledger.settle(batch, row, source_count)
            return describe(row, batch)
