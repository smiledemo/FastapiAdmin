"""Version target quality rules and reuse the published indicator formulas."""

from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, PositiveInt, RootModel, model_validator
from sqlalchemy import and_, or_, select

from ..access import INVENTORY_EDIT, utcnow
from ..metric.model import MetricDefinition
from ..metric.service import MetricService
from ..model import Resource
from ..service import FoundationService, public
from .model import StandardDataset, StandardDatasetVersion
from .model import StandardGovernanceVersion as Version
from .quality_adapter import ENGINE_VERSION, Rule
from .schema import AccessReference, Code, FieldName, Input, Text, Title
from .standard_codesets import CodePeriod
from .standard_datasets import require_standard_view, snapshot_hash

Kind = Literal["quality", "caliber"]
FIELDS = ("id", "dataset_id", "dataset_version_id", "previous_id", "metric_definition_id", "metric_version_id", "kind", "code", "version", "sha256", "created_at")


class TargetRule(Rule):
    table_key: AccessReference
    field: AccessReference


class Binding(Input):
    input: FieldName
    table_key: AccessReference
    field: AccessReference


class VersionInput(CodePeriod):
    dataset_id: PositiveInt
    dataset_version_id: PositiveInt
    code: Code
    version: Title
    previous_id: PositiveInt | None = None
    change_kind: Literal["official_change", "clarification", "local_correction", "source_revision"]
    change_note: Text


class QualityVersionInput(VersionInput):
    kind: Literal["quality"]
    rules: list[TargetRule] = Field(min_length=1, max_length=32)
    allow_empty: bool = False

    @model_validator(mode="after")
    def unique_rules(self):
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("规则编号不得重复")
        return self


class CaliberVersionInput(VersionInput):
    kind: Literal["caliber"]
    metric_definition_id: PositiveInt
    metric_version_id: PositiveInt
    bindings: list[Binding] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_inputs(self):
        if len({binding.input for binding in self.bindings}) != len(self.bindings):
            raise ValueError("口径输入名称不得重复")
        return self


class GovernanceInput(RootModel[Annotated[QualityVersionInput | CaliberVersionInput, Field(discriminator="kind")]]):
    """Validate the two independently versioned definition types."""


def target_field(tables, table_key, field_key):
    field = tables.get((table_key, field_key))
    if field is None:
        raise HTTPException(422, "字段引用超出所选数据集版本")
    return field


def quality_snapshot(data, tables):
    targets = {}
    for rule in data.rules:
        field = target_field(tables, rule.table_key, rule.field)
        kind = field["data_type"]
        if rule.kind == "between" and kind not in ("integer", "decimal"):
            raise HTTPException(422, "区间规则须绑定数值字段")
        allowed_type = {"string": str, "integer": int, "boolean": bool}.get(kind)
        if rule.kind == "in_set" and (allowed_type is None or any(type(value) is not allowed_type for value in rule.values)):
            raise HTTPException(422, "规则值集与目标字段类型不匹配")
        targets[rule.id] = field
    return {"engine": {"name": "great_expectations", "version": ENGINE_VERSION}, "fields": targets}


class StandardGovernance(FoundationService):
    def rows(self):
        return select(Version).where(Version.tenant_id == self.tenant_id)

    def metrics(self):
        return MetricService(self.db, self.tenant_id, self.user_id)

    async def list(self, offset, dataset_id, kind):
        await require_standard_view(self)
        metrics = self.metrics()
        visible = (
            select(MetricDefinition.id)
            .join(
                Resource,
                and_(Resource.tenant_id == MetricDefinition.tenant_id, Resource.id == MetricDefinition.resource_id),
            )
            .where(
                MetricDefinition.tenant_id == self.tenant_id,
                MetricDefinition.id == Version.metric_definition_id,
                await metrics.visibility(await metrics.staff_scope()),
            )
        )
        query = self.rows().where(or_(Version.kind == "quality", visible.exists()))
        if dataset_id is not None:
            query = query.where(Version.dataset_id == dataset_id)
        if kind is not None:
            query = query.where(Version.kind == kind)
        query = query.with_only_columns(*(getattr(Version, field) for field in FIELDS))
        rows = (await self.db.execute(query.order_by(Version.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def detail(self, version_id):
        await require_standard_view(self)
        row = await self.scoped(Version, version_id)
        if row.metric_definition_id is not None:
            await self.metrics().definition(row.metric_definition_id)
        return public(row, *FIELDS, "snapshot")

    @staticmethod
    def caliber_snapshot(data, tables, metric, definition):
        inputs = {item.input: target_field(tables, item.table_key, item.field) for item in data.bindings}
        formula = metric.formula
        required = {formula["business_date"], *formula["dedupe_keys"]}
        if required - inputs.keys():
            raise HTTPException(422, "须绑定指标业务日期和全部去重输入字段")
        if inputs[formula["business_date"]]["data_type"] not in ("date", "datetime"):
            raise HTTPException(422, "指标业务日期须绑定日期或时间字段")
        return {
            "metric": dict(public(metric, "id", "definition_id", "number", "published_at"), code=definition.code, formula=formula),
            "fields": inputs,
        }

    async def register(self, data):
        await self.require(INVENTORY_EDIT)
        dataset = await self.db.scalar(
            select(StandardDataset)
            .where(
                StandardDataset.tenant_id == self.tenant_id,
                StandardDataset.id == data.dataset_id,
            )
            .with_for_update()
        )
        if dataset is None:
            raise HTTPException(404, "本医院没有该数据集")
        definition = data.model_dump(mode="json")
        metric_id = metric_version_id = None
        if data.kind == "caliber":
            service = self.metrics()
            metric_def = (await service.definition(data.metric_definition_id))[0]
            metric = await service.version(metric_def.id, data.metric_version_id)
            metric_id, metric_version_id = metric_def.id, metric.id
            definition["bindings"].sort(key=lambda item: item["input"])
        else:
            definition["rules"].sort(key=lambda item: item["id"])
        scope = (Version.dataset_id == data.dataset_id, Version.kind == data.kind, Version.code == data.code)
        existing = await self.db.scalar(self.rows().where(*scope, Version.version == data.version))
        if existing is not None:
            if snapshot_hash(existing.snapshot["definition"]) != snapshot_hash(definition):
                raise HTTPException(409, "该版本已冻结")
            return public(existing, *FIELDS, "snapshot")
        if data.previous_id is not None:
            await self.scoped(Version, data.previous_id, *scope)
        if metric_id is not None:
            other = await self.db.scalar(self.rows().with_only_columns(Version.id).where(*scope, Version.metric_definition_id != metric_id).limit(1))
            if other is not None:
                raise HTTPException(409, "同一口径编码须沿用原指标")
        target = await self.scoped(StandardDatasetVersion, data.dataset_version_id, StandardDatasetVersion.dataset_id == data.dataset_id)
        target_definition = target.snapshot["definition"]
        start, end = definition["data_from"], definition["data_until"]
        target_start, target_end = target_definition["data_from"], target_definition["data_until"]
        if (start and target_start and start < target_start) or (end and target_end and end > target_end):
            raise HTTPException(422, "版本适用期须在数据集适用期内")
        period = {"data_from": start or target_start, "data_until": end or target_end}
        if period["data_from"] and period["data_until"] and period["data_from"] > period["data_until"]:
            raise HTTPException(422, "版本与数据集适用期没有交集")
        tables = {(table["key"], field["key"]): field for table in target_definition["tables"] for field in table["fields"]}
        payload = self.caliber_snapshot(data, tables, metric, metric_def) if metric_id is not None else quality_snapshot(data, tables)
        used_codes = {str(field["code_set_version_id"]) for field in payload["fields"].values() if field.get("code_set_version_id") is not None}
        frozen = {
            "definition": definition,
            "dataset": {"id": dataset.id, "code": dataset.code, "version_id": target.id, "sha256": target.sha256},
            "period": period,
            "code_sets": {key: target.snapshot["code_sets"][key] for key in sorted(used_codes)},
            **payload,
        }
        row = Version(
            tenant_id=self.tenant_id,
            dataset_id=dataset.id,
            dataset_version_id=target.id,
            previous_id=data.previous_id,
            metric_definition_id=metric_id,
            metric_version_id=metric_version_id,
            kind=data.kind,
            code=data.code,
            version=data.version,
            snapshot=frozen,
            sha256=snapshot_hash(frozen),
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.freeze_version", row.id, dataset_id=dataset.id, kind=row.kind, sha256=row.sha256)
        return public(row, *FIELDS, "snapshot")
