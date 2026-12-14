"""Reconcile provisional metric contributions before and after a pinned conversion."""

import asyncio
import json
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field, PositiveInt, model_validator
from sqlalchemy import select

from app.config.setting import settings

from ..access import QUALITY_FINDINGS
from ..metric.ratio import FACTORS, UNITS, RatioScale
from ..service import public
from .collector_adapter import CollectorError, load_config
from .model import StandardExecutionPin, StandardReleaseBundle, StandardWarehouseRow
from .quality_adapter import QualityError
from .quality_service import read_bound_snapshot
from .schema import FieldName, Input, Title
from .standard_datasets import snapshot_hash
from .standard_mapping import Scalar
from .standard_warehouse import MAX_ROWS, SourceInput, StandardWarehouse

FINDING_LIMIT = 100


class MetricFilter(Input):
    model_config = ConfigDict(allow_inf_nan=False, str_strip_whitespace=False)

    field: FieldName
    values: list[Scalar] = Field(min_length=1, max_length=300)


class NumericRange(Input):
    field: FieldName
    minimum: int
    below: int | None = None
    integer: bool = False

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.below is not None and self.below <= self.minimum:
            raise ValueError("上界必须大于下界")
        return self


class MetricTerm(Input):
    ranges: list[NumericRange] = Field(default_factory=list, max_length=10)
    aggregation: Literal["count", "sum"] = "count"
    field: FieldName | None = None
    filters: list[MetricFilter] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check_term(self):
        if (self.field is not None) != (self.aggregation == "sum"):
            raise ValueError("求和须指定字段，计数按记录执行")
        return self


class MetricSide(Input):
    numerator: MetricTerm
    denominator: MetricTerm | None = None


class MetricCheckInput(Input):
    name: Title
    table: FieldName | None = None
    ratio_scale: RatioScale | None = None
    precision: int | None = Field(default=None, ge=0, le=6)
    period_grain: Literal["day", "month"] | None = Field(default=None, exclude_if=lambda value: value is None)
    additional_batch_ids: list[PositiveInt] | None = Field(
        default=None, min_length=1, max_length=4, exclude_if=lambda value: value is None,
    )
    hospital: MetricSide
    standard: MetricSide

    @model_validator(mode="after")
    def check_shape(self):
        if self.hospital.denominator is None and (self.ratio_scale is not None or self.precision is not None):
            raise ValueError("倍率和小数位数仅适用于有分母的指标")
        if (self.hospital.denominator is None) != (self.standard.denominator is None):
            raise ValueError("两侧须同时设置分母或同时采用单值指标")
        for left, right in zip(terms(self.hospital), terms(self.standard), strict=True):
            if left.aggregation != right.aggregation:
                raise ValueError("两侧对应汇总方式须一致")
        return self


def terms(side):
    return (side.numerator,) if side.denominator is None else (side.numerator, side.denominator)


def references(side):
    return set().union(*(term_fields(term) for term in terms(side)))


def term_fields(term):
    fields = {rule.field for rule in [*term.filters, *term.ranges]}
    if term.field:
        fields.add(term.field)
    return fields


def contribution(row, term):
    # Conjunction: a definite exclusion wins even when a different input is unknown.
    excluded, missing, invalid = set(), set(), set()
    for rule in term.filters:
        value = row.get(rule.field)
        if value is None:
            missing.add(rule.field)
        elif not any(type(value) is type(expected) and value == expected for expected in rule.values):
            excluded.add(rule.field)
    for interval in term.ranges:
        raw = row.get(interval.field)
        if raw is None:
            missing.add(interval.field)
            continue
        try:
            number = Decimal(str(raw))
        except InvalidOperation:
            invalid.add(interval.field)
            continue
        if not number.is_finite() or (interval.integer and number != number.to_integral_value()):
            invalid.add(interval.field)
        elif number < interval.minimum or (interval.below is not None and number >= interval.below):
            excluded.add(interval.field)
    if excluded:
        return Decimal(0), "excluded", sorted(excluded)
    if invalid:
        return None, "invalid_range_input", sorted(invalid)
    if missing:
        return None, "missing_filter_input", sorted(missing)
    if term.aggregation == "count":
        return Decimal(1), "included", []
    value = row.get(term.field)
    try:
        number = Decimal(str(value)) if type(value) in (int, float, str) else None
    except (ValueError, InvalidOperation):
        number = None
    if number is None or not number.is_finite() or len(number.as_tuple().digits) > 100 or abs(number.adjusted()) > 100:
        return None, "invalid_sum_input", [term.field]
    return number, "included", [term.field]


def compare_contributions(data, row_pairs, mapping):
    findings, details, groups = [], [], Counter()
    contexts = {}
    for part, left, right in zip(("numerator", "denominator"), terms(data.hospital), terms(data.standard), strict=False):
        keys = sorted(term_fields(right))
        contexts[part] = {
            "hospital_fields": sorted(term_fields(left)), "standard_fields": keys,
            "mapping": [mapping[key] for key in keys if key in mapping],
        }
    totals = [[Decimal(0) for _ in terms(side)] for side in (data.hospital, data.standard)]
    incomplete = [[0 for _ in values] for values in totals]
    with localcontext() as context:
        context.prec = 420
        for ordinal, hospital_row, standard_row in row_pairs:
            for index, pair in enumerate(zip(terms(data.hospital), terms(data.standard), strict=True)):
                left, right = pair
                a, reason_a, fields_a = contribution(hospital_row, left)
                b, reason_b, fields_b = contribution(standard_row, right)
                for side, result in enumerate((a, b)):
                    if result is None:
                        incomplete[side][index] += 1
                    else:
                        totals[side][index] += result
                if a is None or b is None:
                    kind = "invalid_input"
                elif reason_a != reason_b:
                    kind = "inclusion_changed"
                elif a != b:
                    kind = "contribution_changed"
                else:
                    continue
                groups[kind] += 1
                part = "numerator" if index == 0 else "denominator"
                item = {
                    "row": ordinal, "part": part, "kind": kind,
                    "hospital_status": reason_a, "standard_status": reason_b,
                }
                # Preserve the bounded legacy preview. Share field and mapping metadata across rows.
                if len(findings) < FINDING_LIMIT:
                    findings.append({**item, **contexts[part]})
                details.append({**item, "hospital_causes": fields_a, "standard_causes": fields_b})
        summary = []
        for counts, missing in zip(totals, incomplete, strict=True):
            numerator, *rest = (None if invalid else value for value, invalid in zip(counts, missing, strict=True))
            denominator = rest[0] if rest else None
            value = numerator
            if rest:
                value = None
                if numerator is not None and denominator:
                    value = numerator * FACTORS[data.ratio_scale or "fraction"] / denominator
                    if data.precision is not None:
                        value = value.quantize(Decimal(1).scaleb(-data.precision), rounding=ROUND_HALF_UP)
            summary.append({
                "numerator": fmt(numerator), "denominator": fmt(denominator), "value": fmt(value),
                "incomplete_numerator": missing[0], "incomplete_denominator": missing[1] if rest else None,
            })
        complete = not any(any(side) for side in incomplete)
        if len(totals[0]) == 2:
            complete = complete and all(side[1] != 0 for side in totals)
        difference = {}
        for part in ("numerator", "denominator", "value"):
            a, b = (side[part] for side in summary)
            difference[part] = fmt(Decimal(b) - Decimal(a)) if a is not None and b is not None else None
    return {
        "unit": UNITS[data.ratio_scale or "fraction"] if data.hospital.denominator else "",
        "hospital": summary[0], "standard": summary[1], "difference": difference,
        "comparable": complete, "groups": dict(groups), "findings": findings,
        "details": details, "contexts": contexts,
        "finding_count": groups.total(), "truncated": groups.total() > len(findings),
    }


def filter_checks(data, mapping):
    results = []
    for index, (hospital, standard) in enumerate(zip(terms(data.hospital), terms(data.standard), strict=True)):
        part = "numerator" if index == 0 else "denominator"
        for target in standard.filters:
            rule = mapping.get(target.field)
            if not rule or rule["operation"] != "code_map":
                continue
            field = rule["sources"][0]
            local = [item for item in hospital.filters if item.field == field]
            if len(local) != 1:
                continue
            source_codes = {str(value) for value in local[0].values if type(value) in (str, int)}
            target_codes = {str(value) for value in target.values if type(value) in (str, int)}
            if len(source_codes) != len(local[0].values) or len(target_codes) != len(target.values):
                continue
            lookup = {pair["source"]: pair["target"] for pair in rule["codes"]}
            mapped = {lookup[code] for code in source_codes & lookup.keys()}
            results.append({
                "part": part, "hospital_field": field, "standard_field": target.field,
                "unmapped_local_filter_codes": len(source_codes - lookup.keys()),
                "mapped_codes_missing_on_standard_side": len(mapped - target_codes),
                "extra_standard_filter_codes": len(target_codes - mapped),
                "other_local_codes_matching_standard_filter": sum(
                    code not in source_codes and result in target_codes for code, result in lookup.items()
                ),
            })
    return results


def diagnostic_summary(result, code_checks):
    """Summarize observations without asserting that one side is the source of truth."""
    counts = Counter()
    for finding in result["details"]:
        part = finding["part"]
        for side in ("hospital", "standard"):
            status = finding[f"{side}_status"]
            if status in ("missing_filter_input", "invalid_range_input", "invalid_sum_input"):
                counts[part, side, status] += 1
        if finding["kind"] in ("inclusion_changed", "contribution_changed"):
            counts[part, "both", finding["kind"]] += 1
    items = [
        {"part": part, "side": side, "code": code, "count": count}
        for (part, side, code), count in sorted(counts.items())
    ]
    for check in code_checks:
        for code in ("unmapped_local_filter_codes", "mapped_codes_missing_on_standard_side",
                     "extra_standard_filter_codes", "other_local_codes_matching_standard_filter"):
            if check[code]:
                items.append({
                    "part": check["part"], "side": "both", "code": code, "count": check[code],
                    "hospital_field": check["hospital_field"], "standard_field": check["standard_field"],
                })
    return items


def fmt(value):
    if value is None:
        return None
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


class WarehouseMetricCheck(StandardWarehouse):
    async def checked_context(self, batch_id):
        await self.require(QUALITY_FINDINGS)
        batch = await self.warehouse_record(batch_id)
        if batch.status != "ready":
            raise HTTPException(409, "目标转换或质控未放行，请先查看中间库异常位置")
        bundle = await self.scoped(StandardReleaseBundle, batch.bundle_id)
        if bundle.sha256 != batch.bundle_sha256 or snapshot_hash(bundle.snapshot) != bundle.sha256:
            raise HTTPException(409, "原发布组合摘要无法核验")
        components, missing = await self.components(bundle)
        mapping = next((row for row in components["mappings"] if row.id == batch.mapping_id and row.sha256 == batch.mapping_sha256), None)
        if missing or mapping is None:
            raise HTTPException(409, "原冻结版本无法核验")
        quality, run, stream = await self.source(SourceInput(collection_batch_id=batch.collection_batch_id, quality_id=batch.source_quality_id))
        if quality.snapshot_hash != batch.source_sha256 or (mapping.source_id, mapping.source_revision) != (stream.interface_id, stream.source_revision):
            raise HTTPException(409, "原源快照或接口版本无法核验")
        return batch, mapping, run, stream

    async def field_options(self, batch_id):
        _, mapping, run, _ = await self.checked_context(batch_id)
        table = mapping.snapshot["target_table"]
        return {
            "table": table["key"], "hospital": run.request["fields"],
            "standard": [{"key": field["key"], "title": field["title"], "data_type": field["data_type"]} for field in table["fields"]],
        }

    async def checked_rows(self, batch, run, stream, source_fields, standard_fields):
        if source_fields - set(run.request["fields"]):
            raise HTTPException(422, "医院口径引用了原采集范围之外的字段")
        try:
            # Snapshot reader requires a projection even for unfiltered count(*) on both sides.
            source = await read_bound_snapshot(
                load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE), run, stream,
                fields=source_fields or {run.request["fields"][0]}, expected_hash=batch.source_sha256, max_rows=MAX_ROWS,
            )
        except (CollectorError, QualityError):
            raise HTTPException(409, "原暂存快照或绑定不可用，无法对账") from None
        rows = list(await self.db.scalars(select(StandardWarehouseRow).where(
            StandardWarehouseRow.tenant_id == self.tenant_id, StandardWarehouseRow.batch_id == batch.id,
        ).order_by(StandardWarehouseRow.ordinal).limit(MAX_ROWS + 1)))
        records = [public(row, "ordinal", "source_locator", "values") for row in rows]
        if (
            len(rows) != batch.row_count or len(rows) != len(source.rows) or len(rows) != len(source.locators)
            or any(row.sha256 != snapshot_hash(record) for row, record in zip(rows, records, strict=True))
            or snapshot_hash(records) != batch.output_sha256
        ):
            raise HTTPException(409, "院端和标准行的固定摘要或数量无法核验")
        if any(row.ordinal != index or row.source_locator != list(locator) for index, (row, locator)
               in enumerate(zip(rows, source.locators, strict=True), 1)):
            raise HTTPException(409, "院端和标准行的来源定位无法核验")
        return [
            (row.ordinal, json.loads(raw, parse_float=str), {key: row.values[name] for key, name in standard_fields.items()})
            for row, raw in zip(rows, source.rows, strict=True)
        ]

    async def compare(self, batch_id, data):
        batch, mapping, run, stream = await self.checked_context(batch_id)
        table = mapping.snapshot["target_table"]
        if data.table and table["key"] != data.table:
            raise HTTPException(422, "测试口径与当前批次的省标目标表不符")
        source_fields = references(data.hospital)
        standard_fields = {field["key"]: field["name"] for field in table["fields"]}
        if references(data.standard) - standard_fields.keys():
            raise HTTPException(422, "省标口径须使用当前目标表的字段标识")
        requested = data.additional_batch_ids
        if requested and (len(set(requested)) != len(requested) or batch_id in requested):
            raise HTTPException(422, "每个入库批次只能选择一次")
        origin = (batch, run, stream)
        contexts = [origin]
        if requested:
            if not table["primary_key"]:
                raise HTTPException(409, "跨批次计算须有冻结的目标表主键")
            contexts.extend(await self.additional_contexts(origin, sorted(requested)))
        pairs, locations, batches = [], {}, []
        seen_keys = set()
        decimal_keys = {field["key"] for field in table["fields"] if field["data_type"] == "decimal"}
        try:
            async with asyncio.timeout(65):
                for item, item_run, item_stream in contexts:
                    rows = await self.checked_rows(item, item_run, item_stream, source_fields, standard_fields)
                    batches.append({
                        "id": item.id, "business_on": item.business_on.isoformat(), "rows_checked": len(rows),
                        "source_sha256": item.source_sha256, "output_sha256": item.output_sha256,
                    })
                    for row, hospital, standard in rows:
                        if requested:
                            key = tuple(
                                Decimal(standard[field]) if field in decimal_keys and standard[field] is not None else standard[field]
                                for field in table["primary_key"]
                            )
                            if key in seen_keys or any(value is None for value in key):
                                raise HTTPException(409, "发现重复或空主键，请先确认补报及去重口径")
                            seen_keys.add(key)
                        ordinal = len(pairs) + 1
                        locations[ordinal] = (item.id, row)
                        pairs.append((ordinal, hospital, standard))
        except TimeoutError:
            raise HTTPException(503, "跨批次快照核验超时，请减少批次数量") from None
        source_rules = {rule["target"]: rule for rule in mapping.snapshot["definition"]["rules"]}
        rules = {
            rule["target"]: {key: rule[key] for key in ("target", "operation", "sources")}
            for rule in source_rules.values()
        }
        result = compare_contributions(data, pairs, rules)
        evidence = dict(
            result, name=data.name, batch_id=batch.id, business_on=batch.business_on.isoformat(), mapping_id=mapping.id,
            mapping_sha256=mapping.sha256, definition_sha256=snapshot_hash(data.model_dump(mode="json")),
            source_sha256=batch.source_sha256, output_sha256=batch.output_sha256, rows_checked=len(pairs),
            code_filter_checks=filter_checks(data, source_rules),
        )
        evidence["diagnostics"] = diagnostic_summary(result, evidence["code_filter_checks"])
        if requested:
            evidence["batches"] = batches
            for item in [*result["findings"], *result["details"]]:
                item["batch_id"], item["row"] = locations[item["row"]]
        if data.period_grain:
            period_by_batch = {
                item["id"]: item["business_on"][:7] if data.period_grain == "month" else item["business_on"]
                for item in batches
            }
            by_period = {period: [] for period in sorted(set(period_by_batch.values()))}
            for pair in pairs:
                item_id, _ = locations[pair[0]]
                by_period[period_by_batch[item_id]].append(pair)
            evidence["periods"] = []
            for period, period_rows in by_period.items():
                subtotal = compare_contributions(data, period_rows, rules)
                evidence["periods"].append({
                    "period": period, "rows": len(period_rows), "comparable": subtotal["comparable"],
                    **{key: subtotal[key] for key in ("hospital", "standard", "difference")},
                })
        fingerprint = snapshot_hash(evidence)
        self.audit(
            "integration.standard.metric_check", batch.id, sha256=fingerprint,
            additional_batch_ids=requested,
            definition_sha256=evidence["definition_sha256"], mapping_id=mapping.id, finding_count=result["finding_count"],
        )
        return dict(evidence, sha256=fingerprint)


    async def additional_contexts(self, origin, batch_ids):
        first, _, stream = origin
        pin = await self.scoped(StandardExecutionPin, first.pin_id)
        collection_ids = {first.collection_batch_id}
        contexts = []
        for batch_id in batch_ids:
            batch, mapping, run, other_stream = await self.checked_context(batch_id)
            other_pin = await self.scoped(StandardExecutionPin, batch.pin_id)
            if (
                batch.bundle_id != first.bundle_id or mapping.id != first.mapping_id
                or other_pin.scope_code != pin.scope_code or other_stream.id != stream.id
            ):
                raise HTTPException(409, "跨批次计算须使用相同范围、采集水位流和冻结映射")
            if batch.collection_batch_id in collection_ids:
                raise HTTPException(409, "多个入库批次引用同一采集批次")
            collection_ids.add(batch.collection_batch_id)
            contexts.append((batch, run, other_stream))
        return contexts
