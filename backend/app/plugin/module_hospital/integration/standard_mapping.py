"""Freeze field mappings and execute bounded, declarative conversions."""

import json
import re
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field, NonNegativeInt, PositiveInt, StrictBool, StrictFloat, StrictInt, StrictStr, model_validator
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel

from ..access import INVENTORY_EDIT, utcnow
from ..service import FoundationService, public
from .model import StandardCodeSetVersion, StandardDatasetVersion, StandardMappingVersion
from .schema import AccessReference, FieldName, Input, Text, Title
from .service import IntegrationInventoryService
from .standard_codesets import CodeValue, code_reason, in_period
from .standard_datasets import IntegerCode, require_standard_view, snapshot_hash

Scalar = StrictStr | StrictInt | StrictFloat | StrictBool
RULE_TYPE = Literal["copy", "cast", "trim", "coalesce", "constant", "code_map"]
VERSION_FIELDS = (
    "id",
    "source_id",
    "source_revision",
    "dataset_id",
    "dataset_version_id",
    "previous_id",
    "table_key",
    "version",
    "sha256",
    "created_at",
)
NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
CODE_ERRORS = {"unknown": "unknown_code", "outside_period": "code_outside_period", "retired": "retired_code"}


class CodePair(Input):
    source: CodeValue
    target: CodeValue


class MappingRule(Input):
    target: AccessReference
    operation: RULE_TYPE
    sources: list[FieldName] = Field(default_factory=list, max_length=10)
    value: Scalar | None = None
    codes: list[CodePair] = Field(default_factory=list, max_length=1500)

    @model_validator(mode="after")
    def check_operation(self):
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("同一规则不能重复引用源字段")
        if self.operation == "constant":
            valid = not self.sources and self.value is not None and not self.codes
        elif self.operation == "coalesce":
            valid = len(self.sources) >= 2 and self.value is None and not self.codes
        elif self.operation == "code_map":
            valid = len(self.sources) == 1 and self.value is None and bool(self.codes)
            valid = valid and len({pair.source for pair in self.codes}) == len(self.codes)
        else:
            valid = len(self.sources) == 1 and self.value is None and not self.codes
        if not valid:
            raise ValueError("字段转换参数与操作不匹配，源编码也不得重复")
        return self


class MappingInput(Input):
    version: Title
    source_id: PositiveInt
    source_revision: NonNegativeInt
    dataset_id: PositiveInt
    dataset_version_id: PositiveInt
    table_key: AccessReference
    previous_id: PositiveInt | None = None
    change_note: Text
    rules: list[MappingRule] = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def check_rules(self):
        if len({rule.target for rule in self.rules}) != len(self.rules):
            raise ValueError("目标字段只能登记一条规则")
        return self


class PreviewInput(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, allow_inf_nan=False)

    on: date
    rows: list[Annotated[dict[FieldName, Scalar | None], Field(max_length=300)]] = Field(min_length=1, max_length=100)


def typed_value(value, field, *, cast=False):
    target = field["data_type"]
    if value is None:
        if field["required"]:
            raise ValueError("required")
        return None
    if target == "string":
        if cast and type(value) is int:
            value = str(value)
        if not isinstance(value, str):
            raise ValueError("type")
        if field["required"] and not value.strip():
            raise ValueError("required")
        if field["length"] is not None and len(value) > field["length"]:
            raise ValueError("length")
    elif target == "integer":
        if cast and isinstance(value, str) and IntegerCode.fullmatch(value) and len(value) <= 39:
            value = int(value)
        if type(value) is not int:
            raise ValueError("type")
    elif target == "decimal":
        # Decimal strings preserve source precision and require no implicit rounding.
        if not (type(value) is int or (isinstance(value, str) and len(value) <= 100 and NUMERIC.fullmatch(value))):
            raise ValueError("type")
        try:
            decimal = Decimal(value)
        except InvalidOperation:
            raise ValueError("type") from None
        if field["precision"] is not None:
            scale = field["scale"]
            places = max(0, -decimal.as_tuple().exponent)
            if places > scale or (decimal and decimal.adjusted() >= field["precision"] - scale):
                raise ValueError("precision")
        value = format(decimal, "f")
    elif target == "boolean":
        if type(value) is not bool:
            raise ValueError("type")
    else:
        if not isinstance(value, str):
            raise ValueError("type")
        if target == "date" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                raise ValueError("type") from None
        if target == "datetime" and "T" in value:
            try:
                timestamp = datetime.fromisoformat(value)
                if timestamp.utcoffset() is not None:
                    return timestamp.astimezone(UTC).isoformat()
            except (ValueError, OverflowError):
                pass
        raise ValueError("type")
    return value


def execute_rule(rule, row):
    operation = rule["operation"]
    if operation == "constant":
        return rule["value"]
    if operation == "coalesce":
        return next((row[field] for field in rule["sources"] if row.get(field) is not None), None)
    value = row.get(rule["sources"][0])
    if value is None:
        return None
    if operation == "trim":
        if not isinstance(value, str):
            raise ValueError("type")
        return value.strip()
    if operation == "code_map":
        if type(value) not in (str, int):
            raise ValueError("type")
        if str(value) not in rule["code_lookup"]:
            raise ValueError("unmapped_code")
        return rule["code_lookup"][str(value)]
    return value


def condition_groups(condition):
    if "any_of" in condition:
        return condition["any_of"]
    return [[condition]]


def blank(value):
    return value is None or isinstance(value, str) and not value.strip()


def condition_status(groups, output):
    unknown = False
    for group in groups:
        missing = False
        for name, operator, values in group:
            value = output.get(name)
            if blank(value):
                missing = True
            elif (str(value) in values) != (operator == "in"):
                break
        else:
            if not missing:
                return True
            unknown = True
    return None if unknown else False


def convert_rows(snapshot, code_sets, rows, day):
    table = snapshot["target_table"]
    fields = {field["key"]: field for field in table["fields"]}
    rules = {}
    for rule in snapshot["definition"]["rules"]:
        rules[rule["target"]] = dict(rule, code_lookup={pair["source"]: pair["target"] for pair in rule["codes"]})
    conditions = {
        key: [[(fields[clause["field"]]["name"], clause.get("operator", "in"), set(clause["values"]))
               for clause in group] for group in condition_groups(field["required_when"])]
        for key, field in fields.items() if field.get("required_when")
    }
    results = []
    keys = {}
    output_size = 0
    for index, row in enumerate(rows):
        output, errors = {}, []
        for key, field in fields.items():
            rule = rules.get(key)
            try:
                value = execute_rule(rule, row) if rule else None
                value = typed_value(value, field, cast=bool(rule and rule["operation"] in ("cast", "code_map")))
                code_set = code_sets.get(field.get("code_set_version_id"))
                if value is not None and code_set:
                    definition, entries = code_set
                    reason = code_reason(definition, entries.get(str(value)), day)
                    if reason != "valid":
                        raise ValueError(CODE_ERRORS[reason])
                output[field["name"]] = value
            except ValueError as error:
                errors.append({"field": key, "code": str(error)})
        for key, groups in conditions.items():
            status = condition_status(groups, output)
            if status is None:
                errors.append({"field": key, "code": "condition_input_missing"})
            elif status and blank(output.get(fields[key]["name"])):
                errors.append({"field": key, "code": "conditional_required"})
        if not errors and table["primary_key"]:
            key_fields = (fields[key] for key in table["primary_key"])
            keys[index] = tuple(Decimal(output[field["name"]]) if field["data_type"] == "decimal" else output[field["name"]] for field in key_fields)
        if not errors:
            output_size += len(json.dumps(output, ensure_ascii=False).encode())
            if output_size > 4 * 1024 * 1024:
                raise HTTPException(413, "试转结果超过大小限制，请减少样本")
        results.append({"row": index + 1, "data": output if not errors else None, "errors": errors})
    counts = Counter(keys.values())
    for index, key in keys.items():
        if counts[key] > 1:
            results[index].update(data=None, errors=[{"field": None, "code": "duplicate_primary_key"}])
    return results


class StandardMappings(FoundationService):
    def versions(self):
        return select(StandardMappingVersion).where(StandardMappingVersion.tenant_id == self.tenant_id)

    async def list(self, offset, dataset_id):
        await require_standard_view(self)
        query = self.versions()
        if dataset_id is not None:
            query = query.where(StandardMappingVersion.dataset_id == dataset_id)
        query = query.with_only_columns(*(getattr(StandardMappingVersion, name) for name in VERSION_FIELDS))
        rows = (await self.db.execute(query.order_by(StandardMappingVersion.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *VERSION_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def detail(self, version_id):
        await require_standard_view(self)
        row = await self.scoped(StandardMappingVersion, version_id)
        return public(row, *VERSION_FIELDS, "snapshot")

    async def codes(self, pins):
        if not pins:
            return {}
        rows = await self.db.scalars(
            select(StandardCodeSetVersion).where(
                StandardCodeSetVersion.tenant_id == self.tenant_id,
                StandardCodeSetVersion.id.in_([int(key) for key in pins]),
            )
        )
        results = {}
        for row in rows:
            if pins[str(row.id)]["sha256"] != row.sha256:
                raise HTTPException(409, "被引用的代码集摘要已发生变化")
            definition = row.snapshot["definition"]
            results[row.id] = (definition, {entry["code"]: entry for entry in definition["entries"]})
        if len(results) != len(pins):
            raise HTTPException(409, "被引用的代码集不可用")
        return results

    async def register(self, data):
        await self.require(INVENTORY_EDIT)
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        scope = (
            StandardMappingVersion.source_id == data.source_id,
            StandardMappingVersion.dataset_id == data.dataset_id,
            StandardMappingVersion.table_key == data.table_key,
        )
        definition = data.model_dump(mode="json")
        definition["rules"].sort(key=lambda rule: rule["target"])
        for rule in definition["rules"]:
            rule["codes"].sort(key=lambda pair: pair["source"])
        existing = await self.db.scalar(self.versions().where(*scope, StandardMappingVersion.version == data.version))
        if existing is not None:
            if snapshot_hash(existing.snapshot["definition"]) != snapshot_hash(definition):
                raise HTTPException(409, "映射版本已冻结")
            return public(existing, *VERSION_FIELDS, "snapshot")
        if data.previous_id is not None:
            await self.scoped(StandardMappingVersion, data.previous_id, *scope)
        source = await IntegrationInventoryService(self.db, self.tenant_id, self.user_id).record(data.source_id, lock=True)
        if (source.kind, source.status, source.revision) != ("interface", "confirmed", data.source_revision):
            raise HTTPException(409, "须使用已确认的源接口及其当前修订")
        target = await self.scoped(StandardDatasetVersion, data.dataset_version_id, StandardDatasetVersion.dataset_id == data.dataset_id)
        target_definition = target.snapshot["definition"]
        table = next((table for table in target_definition["tables"] if table["key"] == data.table_key), None)
        if table is None:
            raise HTTPException(422, "目标版本中没有该表")
        fields = {field["key"]: field for field in table["fields"]}
        source_fields = {field["name"] for field in source.payload["fields"]}
        covered = {rule.target for rule in data.rules}
        necessary = {field["key"] for field in fields.values() if field["required"] or field.get("required_when")}
        necessary.update(
            clause["field"] for field in fields.values() if field.get("required_when")
            for group in condition_groups(field["required_when"]) for clause in group
        )
        if covered - fields.keys() or necessary - covered:
            raise HTTPException(422, "映射须覆盖所有必填字段且只引用目标表字段")
        if any(set(rule.sources) - source_fields for rule in data.rules):
            raise HTTPException(422, "映射引用了未确认的源字段")
        pins = {str(field["code_set_version_id"]): target.snapshot["code_sets"][str(field["code_set_version_id"])] for field in fields.values() if field.get("code_set_version_id") is not None}
        code_sets = await self.codes(pins)
        for rule in data.rules:
            field = fields[rule.target]
            entries = code_sets.get(field.get("code_set_version_id"))
            if rule.operation == "code_map" and (not entries or any(pair.target not in entries[1] for pair in rule.codes)):
                raise HTTPException(422, "代码转换目标须来自字段所引用的代码集版本")
            if rule.operation == "trim" and field["data_type"] != "string":
                raise HTTPException(422, "去除空白规则仅适用于字符目标字段")
            if rule.operation == "constant":
                try:
                    value = typed_value(rule.value, field)
                    if entries and str(value) not in entries[1]:
                        raise ValueError("unknown_code")
                except ValueError:
                    raise HTTPException(422, "常量与目标类型或值域不匹配") from None
        snapshot = {
            "definition": definition,
            "source": {"code": source.code, "title": source.title, "details": source.payload},
            "target_table": table,
            "target_sha256": target.sha256,
            "code_sets": pins,
            "target_period": {key: target_definition[key] for key in ("data_from", "data_until")},
        }
        row = StandardMappingVersion(
            tenant_id=self.tenant_id,
            source_id=data.source_id,
            source_revision=data.source_revision,
            dataset_id=data.dataset_id,
            dataset_version_id=data.dataset_version_id,
            previous_id=data.previous_id,
            table_key=data.table_key,
            version=data.version,
            snapshot=snapshot,
            sha256=snapshot_hash(snapshot),
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.mapping.freeze_version", row.id, source_id=row.source_id, dataset_version_id=row.dataset_version_id, sha256=row.sha256)
        return public(row, *VERSION_FIELDS, "snapshot")

    async def preview(self, version_id, data):
        await self.require(INVENTORY_EDIT)
        row = await self.scoped(StandardMappingVersion, version_id)
        day = data.on.isoformat()
        if not in_period(row.snapshot["target_period"], day):
            raise HTTPException(422, "业务日期超出目标数据集适用期")
        allowed = {field["name"] for field in row.snapshot["source"]["details"]["fields"]}
        if any(set(record) - allowed for record in data.rows):
            raise HTTPException(422, "样本包含未登记的源字段")
        results = convert_rows(row.snapshot, await self.codes(row.snapshot["code_sets"]), data.rows, day)
        return {
            "version_id": row.id,
            "sha256": row.sha256,
            "on": day,
            "accepted": sum(result["data"] is not None for result in results),
            "rows": results,
        }
