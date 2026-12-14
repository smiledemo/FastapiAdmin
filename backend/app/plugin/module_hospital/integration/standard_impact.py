"""Compare frozen release definitions and trace their declared dependencies."""

import json
from collections import Counter

from fastapi import HTTPException
from sqlalchemy import and_, func, select, tuple_

from ..access import COLLECTOR_RUN, METRIC_RUN
from ..archive.model import ArchiveVersion
from ..assessment.model import AssessmentProject, AssessmentRound, RoundItem
from ..assessment.review_model import AssessmentMetric
from ..metric.batch_model import MetricBatch
from ..metric.model import MetricDefinition
from ..metric.run_model import MetricRun, MetricSnapshot
from ..metric.run_service import RunService
from ..model import Resource
from ..report.model import ReportMetricRun
from ..service import public
from .model import IntegrationCollectionBatch, IntegrationCollectionStream, StandardCodeSetVersion, StandardDatasetVersion, StandardGovernanceVersion, StandardMappingVersion
from .standard_datasets import snapshot_hash
from .standard_release import StandardReleaseBundle, StandardReleases

VERSION_FIELDS = ("id", "dataset_id", "scope_code", "code", "version", "previous_id", "status", "sha256", "created_at")
PIN_FIELDS = ("id", "version", "sha256")
MODELS = {
    "dataset": StandardDatasetVersion,
    "code_sets": StandardCodeSetVersion,
    "mappings": StandardMappingVersion,
    "quality": StandardGovernanceVersion,
    "caliber": StandardGovernanceVersion,
}


def diff(section, before, after):
    for key in sorted(before.keys() | after.keys()):
        left, right = before.get(key), after.get(key)
        if left == right:
            continue
        yield section, key, left, right


def properties(mapping, *excluded):
    return {name: value for name, value in mapping.items() if name not in excluded}


def component_pins(manifest):
    return {key: [{field: pin[field] for field in PIN_FIELDS} for pin in ([manifest[key]] if key == "dataset" else manifest[key])] for key in MODELS}


def index_entries(bundle, components):
    manifest = bundle.snapshot
    dataset = components["dataset"][0].snapshot
    tables = {table["key"]: table for table in dataset["definition"]["tables"] if table["key"] in manifest["tables"]}
    return {
        "scope": {("bundle",): {**manifest["period"], "environment_ref": manifest["definition"]["environment_ref"]}},
        "dataset": {
            ("dataset",): {
                "source": dataset["source"],
                "data_from": dataset["definition"]["data_from"],
                "data_until": dataset["definition"]["data_until"],
            }
        },
        "table": {(key,): properties(table, "fields", "key") for key, table in tables.items()},
        "field": {(key, field["key"]): properties(field, "key") for key, table in tables.items() for field in table["fields"]},
        "code_set": {
            (row.code_set_id,): {
                "source": row.snapshot["source"],
                **properties(row.snapshot["definition"], "entries", "version", "previous_id", "source_id", "source_revision", "change_note"),
            }
            for row in components["code_sets"]
        },
        "code": {(row.code_set_id, entry["code"]): properties(entry, "code") for row in components["code_sets"] for entry in row.snapshot["definition"]["entries"]},
        "mapping": {
            (row.source_id, row.table_key): {
                "source_revision": row.source_revision,
                "source": {**row.snapshot["source"], "details": properties(row.snapshot["source"]["details"], "fields")},
            }
            for row in components["mappings"]
        },
        "source_field": {(row.source_id, row.table_key, field["name"]): properties(field, "name") for row in components["mappings"] for field in row.snapshot["source"]["details"]["fields"]},
        "mapping_rule": {(row.source_id, row.table_key, rule["target"]): properties(rule, "target") for row in components["mappings"] for rule in row.snapshot["definition"]["rules"]},
        "quality": {(row.code,): {**row.snapshot["period"], "engine": row.snapshot["engine"], "allow_empty": row.snapshot["definition"]["allow_empty"]} for row in components["quality"]},
        "quality_rule": {(row.code, rule["id"]): properties(rule, "id") for row in components["quality"] for rule in row.snapshot["definition"]["rules"]},
        "caliber": {(row.metric_definition_id,): {**row.snapshot["period"], "bindings": row.snapshot["definition"]["bindings"]} for row in components["caliber"]},
        "formula": {(row.metric_definition_id,): row.snapshot["metric"]["formula"] for row in components["caliber"]},
    }


def limited_value(value):
    if value is None or len(json.dumps(value, ensure_ascii=False).encode()) <= 4096:
        return value
    return {"omitted": True, "sha256": snapshot_hash(value)}


def changes_for(before, after, offset):
    counts = Counter()
    sample = []
    groups = set()
    keys = set()
    count = 0
    for section, earlier in before.items():
        for _, key, left, right in diff(section, earlier, after[section]):
            groups.add(section)
            keys.add((section, key))
            kind = "added" if left is None else "removed" if right is None else "changed"
            counts[section] += 1
            if offset <= count < offset + 50:
                properties_changed = sorted(name for name in (left or {}).keys() | (right or {}).keys() if (left or {}).get(name) != (right or {}).get(name))
                sample.append({"section": section, "key": key, "kind": kind, "properties": properties_changed, "before": limited_value(left), "after": limited_value(right)})
            count += 1
    return {"items": sample, "offset": offset, "has_more": count > offset + 50, "total": count, "counts": dict(counts)}, groups, keys


def dependency_scope(components, changes):
    tables = set()
    metric_ids = set()
    code_sets = set()
    quality_codes = set()
    for section, key in changes:
        if section in {"table", "field"}:
            tables.add(key[0])
        elif section in {"mapping", "mapping_rule", "source_field"}:
            tables.add(key[1])
        elif section in {"code", "code_set"}:
            code_sets.add(key[0])
        elif section in {"quality", "quality_rule"}:
            quality_codes.add(key[0])
        elif section in {"caliber", "formula"}:
            metric_ids.add(key[0])
    for side in components:
        code_versions = {row.id for row in side["code_sets"] if row.code_set_id in code_sets}
        tables.update(table["key"] for table in side["dataset"][0].snapshot["definition"]["tables"] if any(field.get("code_set_version_id") in code_versions for field in table["fields"]))
        tables.update(rule["table_key"] for row in side["quality"] if row.code in quality_codes for rule in row.snapshot["definition"]["rules"])
        if any(section in {"scope", "dataset"} for section, _ in changes):
            tables.update(row.table_key for row in side["mappings"])
    used_metrics = {
        (row.metric_definition_id, row.metric_version_id)
        for side in components
        for row in side["caliber"]
        if row.metric_definition_id in metric_ids or any(item["table_key"] in tables for item in row.snapshot["definition"]["bindings"])
    }
    tables.update(binding["table_key"] for side in components for row in side["caliber"] if row.metric_definition_id in metric_ids for binding in row.snapshot["definition"]["bindings"])
    sources = {(row.source_id, row.source_revision) for side in components for row in side["mappings"] if row.table_key in tables}
    return sorted(tables), sorted(sources), sorted(used_metrics)


def source_inputs(components, table_keys, metric_versions):
    targets = set(table_keys)
    versions = set(metric_versions)
    entries = set()
    for side in components:
        targets_for_metrics = {
            (binding["table_key"], binding["field"]) for row in side["caliber"] if (row.metric_definition_id, row.metric_version_id) in versions for binding in row.snapshot["definition"]["bindings"]
        }
        entries.update(
            (row.source_id, row.source_revision, field, row.table_key, rule["target"])
            for row in side["mappings"]
            for rule in row.snapshot["definition"]["rules"]
            if row.table_key in targets or (row.table_key, rule["target"]) in targets_for_metrics
            for field in rule["sources"]
        )
    return {
        "items": [{"interface_id": source, "revision": revision, "source_field": field, "table": table, "target_field": target} for source, revision, field, table, target in sorted(entries)[:50]],
        "has_more": len(entries) > 50,
    }


class StandardImpact(StandardReleases):
    async def timeline(self, bundle_id, offset):
        bundle = await self.record(bundle_id)
        model = StandardReleaseBundle
        query = (await self.visible()).where(model.dataset_id == bundle.dataset_id, model.code == bundle.code, model.scope_code == bundle.scope_code)
        fields = (*VERSION_FIELDS, "period", "received_at")
        query = query.with_only_columns(
            *(getattr(model, field) for field in VERSION_FIELDS),
            model.snapshot["period"].label("period"),
            model.snapshot["definition"]["received_at"].as_string().label("received_at"),
        )
        rows = (await self.db.execute(query.order_by(model.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *fields) for row in rows[:50]], "offset": offset, "has_more": len(rows) > 50}

    async def components(self, bundle):
        results, missing = {}, []
        for key, model in MODELS.items():
            pins = [bundle.snapshot[key]] if key == "dataset" else bundle.snapshot[key]
            expected = {pin["id"]: pin["sha256"] for pin in pins}
            rows = await self.db.scalars(select(model).where(model.tenant_id == self.tenant_id, model.id.in_(expected))) if expected else []
            results[key] = [row for row in rows if row.sha256 == expected[row.id] == snapshot_hash(row.snapshot)]
            missing.extend({"section": key, "version_id": value} for value in sorted(expected.keys() - {row.id for row in results[key]}))
        return results, missing

    async def compare(self, bundle_id, baseline_id, offset):
        current = await self.record(bundle_id)
        prior_id = baseline_id or current.previous_id
        if prior_id is None:
            raise HTTPException(422, "没有前一版，请指定对比基准")
        baseline = await self.record(prior_id)
        result = {
            "baseline": public(baseline, *VERSION_FIELDS),
            "current": public(current, *VERSION_FIELDS),
        }
        if baseline.dataset_id != current.dataset_id or baseline.scope_code != current.scope_code:
            return dict(result, comparable=False, reason="scope_mismatch")
        invalid = [bundle.id for bundle in (baseline, current) if bundle.sha256 != snapshot_hash(bundle.snapshot)]
        if invalid:
            return dict(result, comparable=False, reason="invalid_manifest", bundle_ids=sorted(set(invalid)))
        old, missing_old = await self.components(baseline)
        new, missing_new = await self.components(current)
        if missing_old or missing_new:
            return dict(result, comparable=False, reason="missing_components", missing={"baseline": missing_old, "current": missing_new})
        before, after = index_entries(baseline, old), index_entries(current, new)
        changes, groups, keys = changes_for(before, after, offset)
        tables, source_versions, metric_versions = dependency_scope((old, new), keys)
        impact = await self.lineage(tables, source_versions, metric_versions, (old, new))
        if any((key in before[section]) != (key in after[section]) for section, key in keys if section in {"table", "field"}):
            impact["pending_verification"].append("structure_remapping")
        old_pins, new_pins = component_pins(baseline.snapshot), component_pins(current.snapshot)
        return dict(
            result,
            comparable=True,
            changes=changes,
            basis="mixed_changes" if len(groups) > 1 else next(iter(groups), "unchanged"),
            component_changes={key: {"before": old_pins[key], "after": new_pins[key]} for key in MODELS if old_pins[key] != new_pins[key]},
            change_declaration={
                side: bundle.snapshot["definition"]["change_kind"]
                for side, bundle in (
                    ("baseline", baseline),
                    ("current", current),
                )
            },
            impact=impact,
        )

    async def page(self, query, order, fields):
        rows = (await self.db.execute(query.order_by(*order).limit(51))).all()
        return {"items": [public(row, *fields) for row in rows[:50]], "has_more": len(rows) > 50}

    async def lineage(self, tables, source_versions, metric_versions, components):
        result = {
            "tables": tables,
            "source_revisions": [{"interface_id": source, "revision": revision} for source, revision in source_versions],
            "source_fields": source_inputs(components, tables, metric_versions),
            "metric_versions": [{"metric_id": metric, "version_id": version} for metric, version in metric_versions],
            "collection_batches": {"items": [], "has_more": False},
            "metric_batches": {"items": [], "has_more": False},
            "metric_runs": {"items": [], "has_more": False},
            "assessment_rounds": {"items": [], "has_more": False},
            "reports": {"items": [], "has_more": False},
            "pending_verification": ["historical_report_lineage", "submission_tasks", "bundle_consumption"],
            "indicator_references": [],
        }
        metric_keys = set(metric_versions)
        references = {
            (row.metric_definition_id, row.metric_version_id, ref["system"], ref["edition"], ref["code"])
            for side in components
            for row in side["caliber"]
            if (row.metric_definition_id, row.metric_version_id) in metric_keys
            for ref in row.snapshot["metric"]["formula"].get("references", [])
        }
        result["indicator_references"] = [
            {"metric_id": metric, "version_id": version, "system": system, "edition": edition, "code": code} for metric, version, system, edition, code in sorted(references)
        ]
        if source_versions and await self.can_manage(COLLECTOR_RUN):
            batch, stream = IntegrationCollectionBatch, IntegrationCollectionStream
            query = (
                select(batch.id, batch.stream_id, batch.disposition, stream.interface_id, stream.source_revision)
                .join(
                    stream,
                    and_(batch.stream_id == stream.id, batch.tenant_id == stream.tenant_id),
                )
                .where(batch.tenant_id == self.tenant_id, tuple_(stream.interface_id, stream.source_revision).in_(source_versions))
            )
            result["collection_batches"] = await self.page(query, (batch.id.desc(),), ("id", "stream_id", "disposition", "interface_id", "source_revision"))
        if metric_versions:
            result.update(await self.metric_lineage(metric_versions))
        return result

    async def metric_lineage(self, versions):
        service = RunService(self.db, self.tenant_id, self.user_id)
        definitions = (
            service.definitions()
            .with_only_columns(MetricDefinition.id, Resource.classification)
            .where(
                MetricDefinition.id.in_({metric for metric, _ in versions}),
                await service.visibility(await service.staff_scope()),
                await service.scope_query(METRIC_RUN),
            )
            .subquery()
        )
        batch, snapshot, run = MetricBatch, MetricSnapshot, MetricRun
        batches = (
            select(batch.id, batch.definition_id, batch.version_id, batch.status)
            .join(
                definitions,
                definitions.c.id == batch.definition_id,
            )
            .where(batch.tenant_id == self.tenant_id, tuple_(batch.definition_id, batch.version_id).in_(versions))
        )

        # A backcast may evaluate a version different from the batch's original rule.
        evaluated = func.coalesce(run.evaluation["id"].as_integer(), batch.version_id)
        runs = (
            select(run.id, batch.id.label("batch_id"), batch.definition_id, evaluated.label("version_id"), run.status)
            .select_from(run)
            .join(snapshot, and_(snapshot.id == run.snapshot_id, snapshot.tenant_id == run.tenant_id))
            .join(batch, and_(batch.id == snapshot.batch_id, batch.tenant_id == snapshot.tenant_id))
            .join(definitions, definitions.c.id == batch.definition_id)
            .where(run.tenant_id == self.tenant_id, tuple_(batch.definition_id, evaluated).in_(versions))
        )
        item, round_row, project, reference = RoundItem, AssessmentRound, AssessmentProject, AssessmentMetric
        rounds = (
            runs.with_only_columns(round_row.id, round_row.project_id, round_row.number)
            .join(reference, and_(reference.metric_run_id == run.id, reference.tenant_id == run.tenant_id))
            .join(item, and_(item.id == reference.item_id, item.tenant_id == reference.tenant_id))
            .join(round_row, and_(round_row.id == item.round_id, round_row.tenant_id == item.tenant_id))
            .join(project, and_(project.id == round_row.project_id, project.tenant_id == round_row.tenant_id))
            .join(Resource, and_(Resource.id == project.resource_id, Resource.tenant_id == project.tenant_id))
            .where(
                await self.scope_query("assessment:view"),
                definitions.c.classification <= Resource.classification,
                batch.cutoff <= round_row.cutoff,
                batch.sealed_run_id == run.id,
                run.status == "succeeded",
            )
            .distinct()
        )
        reports = (
            runs.with_only_columns(ArchiveVersion.id.label("version_id"), Resource.id.label("resource_id"), Resource.state)
            .join(ReportMetricRun, and_(ReportMetricRun.run_id == run.id, ReportMetricRun.tenant_id == run.tenant_id))
            .join(ArchiveVersion, and_(ArchiveVersion.id == ReportMetricRun.version_id, ArchiveVersion.tenant_id == ReportMetricRun.tenant_id))
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .where(await self.scope_query("archive:view"), definitions.c.classification <= Resource.classification)
            .distinct()
        )
        return {
            "metric_batches": await self.page(batches, (batch.id.desc(),), ("id", "definition_id", "version_id", "status")),
            "metric_runs": await self.page(runs, (run.id.desc(),), ("id", "batch_id", "definition_id", "version_id", "status")),
            "assessment_rounds": await self.page(rounds, (round_row.id.desc(),), ("id", "project_id", "number")),
            "reports": await self.page(reports, (ArchiveVersion.id.desc(),), ("version_id", "resource_id", "state")),
        }
