"""Run isolated trials against fixed release definitions and historical inputs."""

import json
import platform
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, PositiveInt, RootModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config.setting import settings

from ..access import COLLECTOR_RUN, METRIC_RUN, QUALITY_RUN, utcnow
from ..archive.service import digest
from ..metric.analysis_result import protected, snapshot_rows, visible_row
from ..metric.run_compute import ENGINE, RunRejected, calculate, environment
from ..metric.run_rules import input_changes
from ..metric.run_service import RunService
from ..metric.schema import Formula
from ..service import public
from .collector_adapter import CollectorError, load_config
from .model import IntegrationCollectionBatch, IntegrationCollectionStream, IntegrationCollectorRun, IntegrationQualityRun, StandardReleaseTrial
from .quality_adapter import QualityError
from .quality_service import QualityRuns, read_bound_snapshot
from .schema import AccessReference, Input, Text
from .standard_codesets import in_period
from .standard_datasets import snapshot_hash
from .standard_impact import StandardImpact, component_pins
from .standard_mapping import convert_rows

FIELDS = ("id", "bundle_id", "baseline_id", "created_at", "parameters", "evidence", "sha256")
MAX_CONVERSION_ROWS = 100
CONVERSION_ENGINE = "hospital-mapping-trial-v1"


class TrialParameters(Input):
    baseline_id: PositiveInt | None = None
    reason: Text


class ConversionTrial(TrialParameters):
    kind: Literal["conversion"]
    source_id: PositiveInt
    table_key: AccessReference
    before_quality_id: PositiveInt
    after_quality_id: PositiveInt
    on: date


class MetricTrial(TrialParameters):
    kind: Literal["metric"]
    metric_id: PositiveInt
    before_run_id: PositiveInt
    after_run_id: PositiveInt


class TrialInput(RootModel[Annotated[ConversionTrial | MetricTrial, Field(discriminator="kind")]]):
    pass


@dataclass(frozen=True)
class ConversionSource:
    batch: IntegrationCollectionBatch
    run: IntegrationCollectorRun
    stream: IntegrationCollectionStream
    quality: IntegrationQualityRun

    def pin(self):
        return {
            "batch_id": self.batch.id,
            "run_id": self.run.id,
            "quality_id": self.quality.id,
            "sha256": self.quality.snapshot_hash,
            "row_count": self.run.row_count,
            "source_revision": self.stream.source_revision,
            "binding_sha256": self.run.binding_hash,
            "collector_engine": self.run.engine_ref,
        }


def comparison_basis(baseline, current, before_input, after_input):
    if baseline.id == current.id:
        return "reproduction" if before_input == after_input else "data_change"
    return "rule_change" if before_input == after_input else "mixed_changes"


def issue(code, **details):
    return {"code": code, **details}


def comparison_rows(before, after, field_names, identity):
    counts = Counter()
    details = []
    missing = object()
    for key in sorted(before.keys() | after.keys(), key=repr):
        left = before.get(key)
        right = after.get(key)
        changes = []
        if left is None:
            kind = "only_after"
        elif right is None:
            kind = "only_before"
        elif left["data"] is None or right["data"] is None:
            kind = "conversion_rejected"
        else:
            for field, (old_name, new_name, decimal) in field_names.items():
                old = left["data"].get(old_name, missing)
                new = right["data"].get(new_name, missing)
                if decimal and isinstance(old, str) and isinstance(new, str):
                    old, new = Decimal(old), Decimal(new)
                if old != new or type(old) is not type(new):
                    changes.append(field)
            kind = "changed" if changes else "unchanged"
        counts[kind] += 1
        if kind != "unchanged":
            details.append(
                {
                    "kind": kind,
                    "before_row": left["row"] if left else None,
                    "after_row": right["row"] if right else None,
                    "changed_fields": changes[:32],
                    "changed_field_count": len(changes),
                }
            )
    return {"matching": identity, "counts": dict(counts), "items": details}


def compare_conversion(before, after, left_table, right_table, same_source):
    left_fields, right_fields = ({field["key"]: field for field in table["fields"]} for table in (left_table, right_table))
    names = {}
    for key in sorted(left_fields.keys() | right_fields.keys()):
        left, right = left_fields.get(key, {}), right_fields.get(key, {})
        names[key] = (left.get("name"), right.get("name"), left.get("data_type") == right.get("data_type") == "decimal")
    if same_source:
        # Source ordinals are deterministic within the same verified, ordered snapshot.
        return comparison_rows({row["row"]: row for row in before}, {row["row"]: row for row in after}, names, "source_ordinal")
    keys = left_table["primary_key"]
    if not keys or keys != right_table["primary_key"]:
        return None
    key_types = [{field["key"]: field["data_type"] for field in table["fields"] if field["key"] in keys} for table in (left_table, right_table)]
    if key_types[0] != key_types[1]:
        return None

    def keyed(rows, fields):
        def value(key, row):
            field = fields[key]
            raw = row["data"][field["name"]]
            return Decimal(raw) if field["data_type"] == "decimal" else raw

        return {tuple(value(key, row) for key in keys): row for row in rows if row["data"] is not None}

    return comparison_rows(keyed(before, left_fields), keyed(after, right_fields), names, "target_primary_key")


def conversion_result(rows):
    return {
        "accepted": sum(row["data"] is not None for row in rows),
        "rejected": [{"row": row["row"], "errors": row["errors"][:16], "error_count": len(row["errors"])} for row in rows if row["errors"]],
    }


def metric_result(snapshot, formula, rule):
    original = Formula.model_validate(snapshot.payload["rule"]["formula"]).model_dump(mode="json")
    if altered := input_changes(original, formula):
        return None, issue("aggregate_inputs_changed", fields=altered)
    rows = snapshot_rows(snapshot)
    if not rows:
        return None, issue("metric_snapshot_invalid")
    if any(protected(row, formula["kind"] == "ratio") for row in rows):
        return None, issue("metric_result_protected")
    frozen_rule = {
        "id": rule["id"],
        "number": rule["number"],
        "published_at": rule["published_at"],
        "formula": formula,
    }
    try:
        result = calculate(snapshot.payload, snapshot.content_digest, ENGINE, evaluation=dict(frozen_rule, sha256=digest(frozen_rule)))
    except RunRejected as exc:
        return None, issue(str(exc))
    return result, None


def metric_delta(before, after):
    return {
        "numerator": after["numerator"] - before["numerator"],
        "denominator": after["denominator"] - before["denominator"] if after["denominator"] is not None else None,
        "value": format(Decimal(after["value"]) - Decimal(before["value"]), "f") if before["value"] is not None and after["value"] is not None else None,
    }


class StandardTrials(StandardImpact):
    def trials_for(self, bundle_id):
        return select(StandardReleaseTrial).where(
            StandardReleaseTrial.tenant_id == self.tenant_id,
            StandardReleaseTrial.bundle_id == bundle_id,
            StandardReleaseTrial.created_by == self.user_id,
        )

    async def source(self, quality_id):
        service = QualityRuns(self.db, self.tenant_id, self.user_id)
        quality = await self.scoped(IntegrationQualityRun, quality_id)
        batch, run, stream = await service.batch(quality.batch_id)
        return ConversionSource(batch, run, stream, quality)

    async def inputs(self, data, *, evidence=None):
        if data.kind == "conversion":
            await self.require(COLLECTOR_RUN)
            await self.require(QUALITY_RUN)
            before = await self.source(data.before_quality_id)
            after = before if data.before_quality_id == data.after_quality_id else await self.source(data.after_quality_id)
            return before, after
        service = RunService(self.db, self.tenant_id, self.user_id)
        _, resource, *_ = await service.definition(data.metric_id, METRIC_RUN)
        _, summary, execution = await service.result_scope(resource)
        before = await service.run_pair(data.metric_id, data.before_run_id)
        after = before if data.before_run_id == data.after_run_id else await service.run_pair(data.metric_id, data.after_run_id)
        for side, (_, snapshot) in zip(("before", "after"), (before, after), strict=True):
            rows = snapshot_rows(snapshot)
            if evidence and evidence[side].get("result") and (not rows or snapshot.content_digest != evidence[side]["input"]["sha256"]):
                raise HTTPException(409, "试算来源无法核验")
            if any(not visible_row(row, resource, summary) or not visible_row(row, resource, execution) for row in rows):
                raise HTTPException(404, "没有可查看的完整指标输入快照")
        return before, after

    async def locate(self, bundle_id, trial_id):
        await self.record(bundle_id)
        query = self.trials_for(bundle_id)
        trial = await self.db.scalar(query.where(StandardReleaseTrial.id == trial_id))
        if trial is None:
            raise HTTPException(404, "没有可查阅的发布组合试算")
        await self.record(trial.baseline_id)
        data = TrialInput.model_validate(trial.parameters).root
        await self.inputs(data, evidence=trial.evidence)
        return trial, data

    async def trial_history(self, bundle_id, offset):
        await self.record(bundle_id)
        query = self.trials_for(bundle_id).with_only_columns(StandardReleaseTrial.id, StandardReleaseTrial.created_at)
        rows = (await self.db.execute(query.order_by(StandardReleaseTrial.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, "id", "created_at") for row in rows[:50]], "has_more": len(rows) > 50}

    async def trial_detail(self, bundle_id, trial_id):
        trial, _ = await self.locate(bundle_id, trial_id)
        return public(trial, *FIELDS)

    async def create_trial(self, bundle_id, data, key):
        current = await self.record(bundle_id)
        baseline = await self.record(data.baseline_id or current.previous_id or current.id)
        sources = await self.inputs(data)
        parameters = data.model_dump(mode="json")
        parameters["baseline_id"] = baseline.id
        fingerprint = snapshot_hash(parameters)
        query = self.trials_for(bundle_id).where(StandardReleaseTrial.request_key == key)
        existing = await self.db.scalar(query)
        if existing is not None:
            await self.inputs(data, evidence=existing.evidence)
            return self.existing(existing, fingerprint)
        evidence = await self.evaluate(baseline, current, data, sources)
        row = StandardReleaseTrial(
            tenant_id=self.tenant_id,
            bundle_id=current.id,
            baseline_id=baseline.id,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_hash=fingerprint,
            parameters=parameters,
            evidence=evidence,
            sha256=snapshot_hash(evidence),
        )
        try:
            async with self.db.begin_nested():
                self.db.add(row)
                await self.db.flush()
        except IntegrityError:
            duplicate = await self.db.scalar(query)
            if duplicate is None:
                raise
            await self.inputs(data, evidence=duplicate.evidence)
            return self.existing(duplicate, fingerprint)
        self.audit("integration.standard.trial", row.id, bundle_id=bundle_id, baseline_id=baseline.id, sha256=row.sha256)
        return public(row, *FIELDS)

    @staticmethod
    def existing(row, fingerprint):
        if row.request_hash != fingerprint:
            raise HTTPException(409, "该幂等键已用于其他试算")
        return public(row, *FIELDS)

    async def replay_trial(self, bundle_id, trial_id):
        trial, data = await self.locate(bundle_id, trial_id)
        baseline, current = await self.record(trial.baseline_id), await self.record(bundle_id)
        evidence = await self.evaluate(baseline, current, data, await self.inputs(data))
        checksum = snapshot_hash(evidence)
        if not trial.evidence["comparable"] or not evidence["comparable"]:
            status = "unavailable"
        elif trial.evidence["environment"] != evidence["environment"]:
            status = "environment_changed"
        else:
            status = "matched" if checksum == trial.sha256 else "different"
        self.audit("integration.standard.trial_replay", trial.id, outcome=status, sha256=checksum)
        return {"trial_id": trial.id, "status": status, "original_sha256": trial.sha256, "current_sha256": checksum, "issues": evidence["issues"]}

    async def evaluate(self, baseline, current, data, sources):
        result = {
            "kind": data.kind,
            "comparable": False,
            "issues": [],
            "basis": None,
            "before": {"bundle_id": baseline.id, "bundle_sha256": baseline.sha256},
            "after": {"bundle_id": current.id, "bundle_sha256": current.sha256},
            "environment": None,
        }
        if (baseline.dataset_id, baseline.scope_code) != (current.dataset_id, current.scope_code):
            return dict(result, issues=[issue("scope_mismatch")])
        components = []
        for side, bundle in (("before", baseline), ("after", current)):
            if snapshot_hash(bundle.snapshot) != bundle.sha256:
                return dict(result, issues=[issue("manifest_mismatch", side=side)])
            pins, missing = await self.components(bundle)
            if missing:
                return dict(result, issues=[issue("missing_components", side=side, components=missing)])
            result[side]["components"] = component_pins(bundle.snapshot)
            components.append(pins)
        if data.kind == "conversion":
            return await self.convert(baseline, current, data, sources, components, result)
        return self.metric(baseline, current, data, sources, components, result)

    async def convert(self, baseline, current, data, sources, components, result):
        day = data.on.isoformat()
        result["environment"] = {"engine": CONVERSION_ENGINE, "python": platform.python_version(), "snapshot_digest": "postgres-jsonb-sha256-v1"}
        result["basis"] = comparison_basis(baseline, current, *(source.batch.id for source in sources))
        plans = []
        for side, bundle, source, pins in zip(("before", "after"), (baseline, current), sources, components, strict=True):
            result[side]["input"] = source.pin()
            mapping = next((row for row in pins["mappings"] if (row.source_id, row.table_key) == (data.source_id, data.table_key)), None)
            if mapping is None:
                result["issues"].append(issue("mapping_missing", side=side))
                continue
            required = {field for rule in mapping.snapshot["definition"]["rules"] for field in rule["sources"]}
            if (mapping.source_id, mapping.source_revision) != (source.stream.interface_id, source.stream.source_revision):
                result["issues"].append(issue("source_revision_mismatch", side=side))
            elif required - set(source.run.request["fields"]):
                result["issues"].append(issue("missing_source_fields", side=side, fields=sorted(required - set(source.run.request["fields"]))))
            elif not in_period(bundle.snapshot["period"], day):
                result["issues"].append(issue("outside_business_period", side=side))
            else:
                plans.append((mapping, required))
        if result["issues"]:
            return result
        try:
            config = load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE)
        except CollectorError:
            return dict(result, issues=[issue("staging_configuration_unavailable")])
        same_source = sources[0].batch.id == sources[1].batch.id
        if same_source and sources[0].quality.snapshot_hash != sources[1].quality.snapshot_hash:
            return dict(result, issues=[issue("snapshot_identity_mismatch")])

        converted = []
        for index, (source, (mapping, required), pins) in enumerate(zip(sources, plans, components, strict=True)):
            side = "before" if index == 0 else "after"
            fields = plans[0][1] | plans[1][1] if same_source else required
            try:
                if index == 0 or not same_source:
                    rows = await self.staged_rows(config, source, fields)
                codes = {row.id: (row.snapshot["definition"], {entry["code"]: entry for entry in row.snapshot["definition"]["entries"]}) for row in pins["code_sets"]}
                values = convert_rows(mapping.snapshot, codes, rows, day)
            except QualityError as exc:
                result["issues"].append(issue(str(exc), side=side))
                return result
            except HTTPException as exc:
                if exc.status_code != 413:
                    raise
                result["issues"].append(issue("conversion_output_limit", side=side))
                return result
            result[side]["conversion"] = conversion_result(values)
            converted.append(values)
        left_table, right_table = (plan[0].snapshot["target_table"] for plan in plans)
        if left_table["grain"] != right_table["grain"]:
            return dict(result, issues=[issue("target_grain_changed")])
        delta = compare_conversion(*converted, left_table, right_table, same_source)
        if delta is None:
            return dict(result, issues=[issue("matching_key_unavailable")])
        if any(result[side]["conversion"]["rejected"] for side in ("before", "after")):
            result["issues"].append(issue("rejected_records_require_review"))
        return dict(result, comparable=True, delta=delta)

    @staticmethod
    async def staged_rows(config, source, fields):
        batch, run, stream, quality = source.batch, source.run, source.stream, source.quality
        if batch.disposition != "committed":
            raise QualityError("snapshot_evidence_unavailable")
        snapshot = await read_bound_snapshot(
            config, run, stream, fields=fields, expected_hash=quality.snapshot_hash, max_rows=MAX_CONVERSION_ROWS,
        )
        # Keep decimal text exact for the mapping runtime.
        return [json.loads(row, parse_float=str) for row in snapshot.rows]

    @staticmethod
    def metric(baseline, current, data, sources, components, result):
        result["environment"] = environment()
        result["basis"] = comparison_basis(baseline, current, *(snapshot.id for _, snapshot in sources))
        formulas, definitions = [], []
        for side, bundle, (run, snapshot), pins in zip(("before", "after"), (baseline, current), sources, components, strict=True):
            metadata = {
                "run_id": run.id,
                "snapshot_id": snapshot.id,
                "batch_id": snapshot.batch_id,
                "sha256": snapshot.content_digest,
                "mapping_sha256": snapshot.mapping_digest,
            }
            result[side]["input"] = metadata
            caliber = next((row for row in pins["caliber"] if row.metric_definition_id == data.metric_id), None)
            if caliber is None or run.status != "succeeded":
                result["issues"].append(issue("metric_caliber_or_source_unavailable", side=side))
                continue
            if not snapshot_rows(snapshot):
                result["issues"].append(issue("metric_snapshot_invalid", side=side))
                continue
            params = snapshot.payload["parameters"]
            metadata["parameters"] = params
            if not all(in_period(bundle.snapshot["period"], params[key]) for key in ("starts_on", "ends_on")):
                result["issues"].append(issue("outside_business_period", side=side))
                continue
            rule = caliber.snapshot["metric"]
            formula = Formula.model_validate(rule["formula"]).model_dump(mode="json")
            formulas.append(formula)
            definitions.append(caliber.snapshot["definition"]["bindings"])
            value, error = metric_result(snapshot, formula, rule)
            result[side].update(metric_version_id=rule["id"], result=value)
            if error:
                result["issues"].append(dict(error, side=side))

        if len(formulas) == 2:
            left, right = formulas
            if definitions[0] != definitions[1] or input_changes(left, right) or (left["unit"], left["ratio_scale"]) != (right["unit"], right["ratio_scale"]):
                result["issues"].append(issue("metric_basis_incomparable"))
            before, after = (snapshot for _, snapshot in sources)
            if before.mapping_digest != after.mapping_digest:
                result["issues"].append(issue("metric_organisation_mapping_changed"))
            if any(before.payload["parameters"][key] != after.payload["parameters"][key] for key in ("period", "starts_on", "ends_on", "timezone")):
                result["issues"].append(issue("metric_period_incomparable"))
        result["input_scope"] = "approved_aggregates"
        result["pending_verification"] = ["source_row_inclusion", "bundle_consumption"]
        if result["issues"]:
            return result
        return dict(result, comparable=True, delta=metric_delta(result["before"]["result"], result["after"]["result"]))
