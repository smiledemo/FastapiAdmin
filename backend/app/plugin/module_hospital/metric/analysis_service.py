"""Expose fixed-period metric analysis without disclosing protected input rows."""

import csv
from io import StringIO
from unicodedata import category

from fastapi import HTTPException

from ..access import METRIC_DETAIL, METRIC_EXPORT
from ..service import public
from .analysis_result import MIN_SAMPLE, aggregate, enabled_dimensions, group_rows, snapshot_rows, visible_row
from .batch_input import result_value
from .run_model import MetricRun
from .run_rules import evaluation_rule
from .run_service import RunService
from .service import PAGE_SIZE, SUMMARY

DETAIL_COLUMNS = {
    "reference": "快照分工",
    "period": "统计时段",
    "campus": "历史院区",
    "department": "历史科室",
    "numerator": "分子或计数",
    "denominator": "分母",
    "value": "结果",
}


class AnalysisService(RunService):
    async def analysis_runs(self, definition_id, offset):
        _, resource, *_ = await self.definition(definition_id)
        grants = await self.grants(SUMMARY)
        rows = (await self.db.execute(self.runs(definition_id).where(MetricRun.status == "succeeded").order_by(MetricRun.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {
            "items": [
                dict(
                    public(run, "id", "finished_at"),
                    snapshot_id=snapshot.id,
                    batch_id=snapshot.batch_id,
                    version_number=evaluation_rule(run, snapshot)["number"],
                    parameters=snapshot.payload["parameters"],
                )
                for run, snapshot in rows[:PAGE_SIZE]
                if any(visible_row(row, resource, grants) for row in snapshot_rows(snapshot))
            ],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def analysis_context(self, definition_id, run_id, dimension, resource):
        run, snapshot = await self.run_pair(definition_id, run_id)
        if run.status != "succeeded":
            raise HTTPException(409, "运行成功后可进行维度分析")
        entries = snapshot_rows(snapshot)
        if not entries:
            raise HTTPException(409, "运行快照校验失败")
        formula = evaluation_rule(run, snapshot)["formula"]
        dims = enabled_dimensions(formula)
        if dimension not in dims:
            raise HTTPException(422, "该历史口径未启用所选维度")
        summary_grants = await self.grants(SUMMARY)
        allowed = [(index, row) for index, row in enumerate(entries, 1) if visible_row(row, resource, summary_grants)]
        if not allowed:
            raise HTTPException(404, "没有当前授权下可查看的快照分工")
        groups, names = group_rows(allowed, dimension)
        return snapshot, formula, dims, groups, names, len(allowed) != len(entries)

    async def analysis_summary(self, definition_id, run_id, dimension):
        _, resource, *_ = await self.definition(definition_id)
        snapshot, formula, dims, groups, names, restricted = await self.analysis_context(definition_id, run_id, dimension, resource)
        detail_policy = await self.field_policy(METRIC_DETAIL, resource.id)
        export_policy = await self.field_policy(METRIC_EXPORT, resource.id) if detail_policy else frozenset()
        detail_grants = await self.grants(METRIC_DETAIL) if detail_policy else []
        export_grants = await self.grants(METRIC_EXPORT) if export_policy else []
        items = []
        for key, entries in groups.items():
            rows = [row for _, row in entries]
            values = aggregate(formula, rows)
            safe = not values["suppressed"]
            can_drill = safe and bool(detail_policy) and all(visible_row(row, resource, detail_grants) for row in rows)
            can_export = can_drill and bool(export_policy) and all(visible_row(row, resource, export_grants) for row in rows)
            items.append(dict(key=key, **names[key], **values, can_drill=can_drill, can_export=can_export))
        self.audit("metric.analysis.summary", definition_id, run_id=run_id, dimension=dimension)
        return {
            "items": items,
            "dimensions": dims,
            "restricted": restricted,
            "sample_threshold": MIN_SAMPLE,
            "parameters": snapshot.payload["parameters"],
            "kind": formula["kind"],
            "unit": formula["unit"],
        }

    async def project_group(self, definition_id, run_id, dimension, group, *, exporting=False):
        # Check the action before reading the snapshot, then check every row against its historical scope.
        _, resource, *_ = await self.definition(definition_id, METRIC_DETAIL)
        fields = await self.field_policy(METRIC_DETAIL, resource.id)
        if exporting:
            fields &= await self.field_policy(METRIC_EXPORT, resource.id)
        if not fields:
            raise HTTPException(404, "没有对应的明细操作授权")
        snapshot, formula, _, groups, _, _ = await self.analysis_context(definition_id, run_id, dimension, resource)
        entries = groups.get(group)
        if entries is None:
            raise HTTPException(404, "未找到该维度汇总")
        grants = [await self.grants(METRIC_DETAIL)]
        if exporting:
            grants.append(await self.grants(METRIC_EXPORT))
        if any(not visible_row(row, resource, scope) for scope in grants for _, row in entries):
            raise HTTPException(404, "没有该历史维度的明细操作授权")
        if aggregate(formula, [row for _, row in entries])["suppressed"]:
            raise HTTPException(409, "该汇总包含受保护的小样本")
        params = snapshot.payload["parameters"]
        period = f"{params['starts_on']} 至 {params['ends_on']}"
        result = []
        for index, row in entries:
            org = row["organisation"]
            values = result_value(formula, row["numerator"], row["denominator"])
            projected = dict(reference=f"R{index:03d}", period=period, campus=org["campus"], department=org["department"], **values)
            result.append({key: projected[key] for key in DETAIL_COLUMNS if key in fields})
        return result, [key for key in DETAIL_COLUMNS if key in fields]

    async def analysis_details(self, definition_id, run_id, dimension, group, offset):
        rows, _ = await self.project_group(definition_id, run_id, dimension, group)
        self.audit("metric.analysis.detail", definition_id, run_id=run_id, dimension=dimension, group=group, offset=offset)
        return {"items": rows[offset : offset + PAGE_SIZE], "has_more": len(rows) > offset + PAGE_SIZE}

    async def analysis_export(self, definition_id, run_id, dimension, group, reason):
        rows, fields = await self.project_group(definition_id, run_id, dimension, group, exporting=True)
        stream = StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow([DETAIL_COLUMNS[key] for key in fields])
        writer.writerows([csv_value(row[key]) for key in fields] for row in rows)
        self.audit("metric.analysis.export", definition_id, run_id=run_id, dimension=dimension, group=group, rows=len(rows), reason=reason)
        return stream.getvalue().encode("utf-8-sig")


def csv_value(value):
    if isinstance(value, str) and value:
        first = value.lstrip()[:1]
        if category(value[0]) in {"Cc", "Cf"} or (first and (first in "=+-@" or category(first) in {"Cc", "Cf"})):
            return "'" + value
    return value
