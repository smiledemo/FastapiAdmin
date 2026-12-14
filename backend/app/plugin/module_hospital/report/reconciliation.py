"""Freeze the evidence known at the cutoff for one comparable reporting scope."""

from collections import Counter
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import undefer

from ..access import SUBMISSION_REVIEW, utcnow
from ..assessment.issue_workflow import NEXT_STATUS
from ..assessment.review_model import AssessmentEvent
from ..integration.model import (
    StandardAttribution,
    StandardHistoricalRun,
    StandardMappingVersion,
    StandardMatchRun,
    StandardReleaseBundle,
    StandardRemediationSource,
    StandardSubmissionBatch,
    StandardSubmissionEvent,
    StandardWarehouseBatch,
)
from ..integration.standard_datasets import snapshot_hash
from ..integration.standard_history import StandardHistory, replay_evidence
from ..integration.standard_remediation import check_run
from ..integration.standard_submission import warehouse_snapshot
from .statistics import midnight

MAX_BATCHES = 75
MAX_REMEDIATIONS = 300
STATUS = {
    "submitted": "已提交，待接收回执",
    "accepted": "已接收，待最终反馈",
    "rejected": "拒收",
    "completed": "处理完成",
    "processing_failed": "处理失败",
}
REPLAY_STATUS = {"matched": "院端重算一致", "different": "院端重算有差异", "limited": "院端重算受限"}
FINDING_LABELS = {
    "field_difference": "字段差异", "key_conflict": "主键冲突", "split_candidate": "疑似拆分",
    "merge_candidate": "疑似合并", "unmatchable": "无法匹配", "hospital_only": "仅院端", "province_only": "仅省端",
}


def report_lines(snapshot):
    scope = snapshot["scope"]
    batches = snapshot["batches"]
    tasks = snapshot["remediations"]
    counts = Counter(batch["status"] for batch in batches)
    covered = sum(bool(batch["match"] and batch["match"]["mode"] == "province_detail") for batch in batches)
    closed = sum(task["status"] == "closed" for task in tasks)
    lines = [
        "院省差异报告",
        f"业务期间 {snapshot['start']} 至 {snapshot['end']} · 数据截止 {snapshot['cutoff']}（北京时间）",
        f"机构 {scope['organisation']} · 通道 {scope['channel']} · 数据集 #{scope['dataset_id']}",
        f"执行范围 {scope['scope_code']} · 目标表 {scope['table']} · 粒度 {scope['grain']}",
        f"报送批次 {len(batches)} · 省端明细核对覆盖 {covered} 批 · 省端明细未覆盖 {len(batches) - covered} 批",
        f"去重整改任务 {len(tasks)} · 已关闭 {closed} · 待关闭 {len(tasks) - closed}",
        "每次实际提交独立列示。补报、更正与原批次相互关联，记录数及差异数按各批的固定版本分别展示。",
        "缺少省端明细时仅展示院端可核验证据，无法判定双方一致性。",
        "截止日同时约束发生时间和院内登记时间。每批优先引用截止前最后一次省端明细核对。",
        f"来源快照 SHA-256 {snapshot_hash(snapshot)}",
    ]
    lines.extend(f"{label} {counts[status]} 批" for status, label in STATUS.items())
    for batch in batches:
        lines.extend([
            "",
            f"报送 #{batch['id']} · {batch['business_on']} · {STATUS[batch['status']]} · 提交事件 #{batch['dispatch_event']}",
            f"中间库 #{batch['warehouse_id']} · 组合 #{batch['bundle_id']} · 院端 {batch['warehouse_rows']} 行 · 原件 SHA-256 {batch['package_sha256']}",
        ])
        if batch["predecessor_id"] is not None:
            label = "补报" if batch["amendment_kind"] == "supplement" else "更正"
            lines.append(f"{label}前序批次 #{batch['predecessor_id']}")
        for receipt in batch["receipts"]:
            label = "接收回执" if receipt["kind"] == "acceptance" else "最终反馈"
            lines.append(f"{label} #{receipt['id']} · SHA-256 {receipt['sha256']}")
        match = batch["match"]
        if match is None:
            lines.append("截止前暂无核对运行。")
        else:
            lines.append(f"核对运行 #{match['id']} · SHA-256 {match['sha256']}")
            if match["mode"] == "province_detail":
                summary = match["summary"]
                lines.append(f"省端 {summary['province_rows']} 行 · 差异 {summary['finding_count']} 项")
                groups = summary["groups"]
                if groups:
                    lines.append(" · ".join(f"{label} {groups[kind]} 组" for kind, label in FINDING_LABELS.items() if groups.get(kind)) or "本轮明细无差异。")
            else:
                lines.append("本批仅核验院端快照，省端明细未覆盖。")
        replay = batch["replay"]
        if replay:
            lines.append(f"历史复现 #{replay['id']} · {REPLAY_STATUS[replay['status']]} · SHA-256 {replay['sha256']}")
    for task in tasks:
        sources = ", ".join(f"#{source['id']}（核对 #{source['run_id']}）" for source in task["sources"])
        lines.append(f"整改 #{task['issue_id']} · {'已关闭' if task['status'] == 'closed' else '办理中'} · 事件 #{task['event_id']} · 来源 {sources}")
    return lines


class ReconciliationReport(StandardHistory):
    async def capture(self, data, window):
        await self.require(SUBMISSION_REVIEW)
        anchor = await self.submission(data.reconciliation_submission_id)
        if not anchor.dispatch_ref:
            raise HTTPException(422, "请选择已登记实际提交的范围参考批次")
        original = await self.warehouse_source(anchor.warehouse_id)
        dataset_id, scope_code, _, table, grain = await self.warehouse_scope(original)
        before = min(midnight(data.cutoff + timedelta(days=1)), utcnow())
        batch, warehouse, bundle, mapping, event = (
            StandardSubmissionBatch, StandardWarehouseBatch, StandardReleaseBundle, StandardMappingVersion, StandardSubmissionEvent,
        )
        query = (
            (await self.batches())
            .join(bundle, and_(bundle.id == warehouse.bundle_id, bundle.tenant_id == warehouse.tenant_id))
            .join(mapping, and_(mapping.id == warehouse.mapping_id, mapping.tenant_id == warehouse.tenant_id))
            .join(event, and_(event.batch_id == batch.id, event.tenant_id == batch.tenant_id, event.kind == "dispatch"))
            .where(
                batch.organisation_ref == anchor.organisation_ref, batch.channel_ref == anchor.channel_ref,
                bundle.dataset_id == dataset_id, bundle.scope_code == scope_code, warehouse.table_key == table,
                mapping.snapshot["target_table"]["grain"].as_string() == grain,
                warehouse.business_on.between(*window), event.recorded_at < before, event.occurred_at < before,
            )
            .add_columns(warehouse, event.id)
            .order_by(warehouse.business_on, batch.id)
            .limit(MAX_BATCHES + 1)
        )
        rows = (await self.db.execute(query)).all()
        if len(rows) > MAX_BATCHES:
            raise HTTPException(422, "当前范围超过 75 个已报送批次，请缩小报告业务日期范围")
        ids = [row.id for row, _, _ in rows]
        receipts = await self.receipts_at(ids, before)
        matches = await self.latest_sources(StandardMatchRun, ids, before, province_priority=True)
        replays = await self.latest_sources(StandardHistoricalRun, ids, before)
        batches = []
        for row, source, dispatch_event in rows:
            if row.warehouse_snapshot != warehouse_snapshot(source):
                raise HTTPException(409, "原报送关联的中间库快照无法核验")
            ledger = receipts.get(row.id, [])
            match = matches.get(row.id)
            replay = replays.get(row.id)
            if match is not None:
                check_run(match)
                if match.receipt_id is not None and match.receipt_id not in {item["id"] for item in ledger}:
                    raise HTTPException(409, "核对运行引用的回执超出报告截止范围")
            if replay is not None:
                replay_evidence(replay)
            batches.append({
                "id": row.id, "business_on": source.business_on.isoformat(), "dispatch_event": dispatch_event,
                "status": ledger[-1]["status"] if ledger else "submitted", "receipts": ledger,
                "package_sha256": row.package_sha256, "warehouse_id": source.id, "warehouse_rows": source.row_count,
                "warehouse_sha256": source.output_sha256, "bundle_id": source.bundle_id, "bundle_sha256": source.bundle_sha256,
                "predecessor_id": row.predecessor_id, "amendment_kind": row.amendment_kind,
                "match": {"id": match.id, "sha256": match.sha256, "mode": match.mode, "summary": match.summary} if match else None,
                "replay": {"id": replay.id, "sha256": replay.sha256, "status": replay.evidence["conversion"]["status"]} if replay else None,
            })
        return {
            "scope": {"organisation": anchor.organisation_ref, "channel": anchor.channel_ref, "dataset_id": dataset_id,
                      "scope_code": scope_code, "table": table, "grain": grain, "reference_submission_id": anchor.id},
            "start": window[0].isoformat(), "end": window[1].isoformat(), "cutoff": data.cutoff.isoformat(),
            "captured_through": before.isoformat() + "Z", "batches": batches, "remediations": await self.remediations_at(ids, before),
        }

    async def receipts_at(self, ids, before):
        event = StandardSubmissionEvent
        rows = await self.db.scalars(select(event).where(
            event.tenant_id == self.tenant_id, event.batch_id.in_(ids), event.kind.in_(("acceptance", "final")),
            event.recorded_at < before, event.occurred_at < before,
        ).order_by(event.batch_id, event.revision))
        result = {}
        for row in rows:
            result.setdefault(row.batch_id, []).append({
                "id": row.id, "kind": row.kind, "status": row.to_status, "sha256": row.artifact_sha256,
            })
        return result

    async def latest_sources(self, model, ids, before, *, province_priority=False):
        order = [model.created_at.desc(), model.id.desc()]
        if province_priority:
            order.insert(0, case((model.mode == "province_detail", 0), else_=1))
        query = select(model.id, func.row_number().over(partition_by=model.submission_id, order_by=order).label("rank")).where(
            model.tenant_id == self.tenant_id, model.submission_id.in_(ids), model.created_at < before,
        )
        if province_priority:
            query = query.where(model.parameters["replay_of"].as_integer().is_(None))
        ranked = query.subquery()
        query = select(model).join(ranked, ranked.c.id == model.id).where(ranked.c.rank == 1)
        if province_priority:
            query = query.options(undefer(model.findings))
        return {row.submission_id: row for row in await self.db.scalars(query)}

    async def remediations_at(self, ids, before):
        source, attribution, run, event = StandardRemediationSource, StandardAttribution, StandardMatchRun, AssessmentEvent
        query = (
            select(source.id, source.issue_id, attribution.id, run.id)
            .join(attribution, and_(attribution.id == source.attribution_id, attribution.tenant_id == source.tenant_id))
            .join(run, and_(run.id == attribution.run_id, run.tenant_id == attribution.tenant_id))
            .where(source.tenant_id == self.tenant_id, source.created_at < before, run.submission_id.in_(ids), run.created_at < before)
            .order_by(source.id)
            .limit(MAX_REMEDIATIONS + 1)
        )
        sources = (await self.db.execute(query)).all()
        if len(sources) > MAX_REMEDIATIONS:
            raise HTTPException(422, "整改证据超过报告容量，请缩小报告业务日期范围")
        grouped = {}
        for source_id, issue_id, attribution_id, run_id in sources:
            grouped.setdefault(issue_id, []).append({"id": source_id, "attribution_id": attribution_id, "run_id": run_id})
        ranked = select(event.id, func.row_number().over(partition_by=event.target_id, order_by=event.revision.desc()).label("rank")).where(
            event.tenant_id == self.tenant_id, event.target_kind == "issue", event.target_id.in_(grouped),
            event.created_at < before, event.action.in_(("dispatch", *NEXT_STATUS)),
        ).subquery()
        events = await self.db.scalars(select(event).join(ranked, ranked.c.id == event.id).where(ranked.c.rank == 1).order_by(event.target_id))
        return [
            {"issue_id": row.target_id, "event_id": row.id, "status": NEXT_STATUS.get(row.action, "assigned"), "sources": grouped[row.target_id]}
            for row in events
        ]
