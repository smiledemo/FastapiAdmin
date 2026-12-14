"""Register immutable provincial dataset dictionaries and their provenance."""

import hashlib
import json
import re
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel

from ..access import INVENTORY_EDIT, INVENTORY_REVIEW, utcnow
from ..service import FoundationService, public
from .model import StandardCodeSetVersion, StandardDataset, StandardDatasetVersion
from .schema import AccessReference, Code, Input, Text, Title
from .service import IntegrationInventoryService

Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")]
IntegerCode = re.compile(r"0|-?[1-9][0-9]*")


async def require_standard_view(service):
    if not await service.can_manage(INVENTORY_EDIT):
        await service.require(INVENTORY_REVIEW)


async def confirmed_standard_source(service, source_id, revision):
    source = await IntegrationInventoryService(service.db, service.tenant_id, service.user_id).record(source_id, lock=True)
    if (source.kind, source.group_code, source.status, source.revision) != ("standard", "provincial_dataset", "confirmed", revision):
        raise HTTPException(409, "须引用已确认的省级报送资料及其当前修订")
    return {"code": source.code, "title": source.title, "details": source.payload}


def snapshot_hash(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


class DatasetInput(Input):
    code: Code
    title: Title


class RequiredWhen(Input):
    field: AccessReference
    values: list[str] = Field(min_length=1, max_length=100)


class ConditionClause(RequiredWhen):
    operator: Literal["in", "not_in"] = "in"


class ConditionGroups(Input):
    # A condition is true when at least one group has all clauses satisfied.
    any_of: list[Annotated[list[ConditionClause], Field(min_length=1, max_length=10)]] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def check_groups(self):
        for group in self.any_of:
            if len({clause.field for clause in group}) != len(group):
                raise ValueError("同一条件组内每个控制字段只能出现一次")
        return self


class StandardField(Input):
    key: AccessReference
    name: Name
    title: Title
    meaning: Text
    data_type: Literal["string", "integer", "decimal", "boolean", "date", "datetime"]
    required: bool
    length: int | None = Field(None, ge=1, le=65535)
    precision: int | None = Field(None, ge=1, le=38)
    scale: int | None = Field(None, ge=0, le=38)
    unit: Title | None = None
    code_set_version_id: PositiveInt | None = Field(default=None, exclude_if=lambda value: value is None)
    required_when: RequiredWhen | ConditionGroups | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_type(self):
        if self.required and self.required_when is not None:
            raise ValueError("无条件必填字段无需再登记必填条件")
        if self.length is not None and self.data_type != "string":
            raise ValueError("长度仅适用于字符字段")
        if self.precision is not None or self.scale is not None:
            if self.data_type != "decimal" or self.precision is None or self.scale is None or self.scale > self.precision:
                raise ValueError("小数精度及标度须成对登记且标度不得大于精度")
        if self.code_set_version_id is not None and self.data_type not in ("string", "integer"):
            raise ValueError("代码集引用适用于字符或整数编码字段")
        return self


def unique_definitions(items):
    if len({item.key for item in items}) != len(items) or len({item.name.casefold() for item in items}) != len(items):
        raise ValueError("同一范围内稳定标识和技术名称须唯一")


class StandardTable(Input):
    key: AccessReference
    name: Name
    title: Title
    grain: Text
    fields: list[StandardField] = Field(min_length=1, max_length=300)
    primary_key: list[AccessReference] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check_fields(self):
        unique_definitions(self.fields)
        by_key = {field.key: field for field in self.fields}
        for field in self.fields:
            if field.required_when is None:
                continue
            condition = field.required_when
            clauses = [condition] if isinstance(condition, RequiredWhen) else [
                clause for group in condition.any_of for clause in group
            ]
            for clause in clauses:
                key = clause.field
                if key == field.key or key not in by_key or by_key[key].data_type not in ("string", "integer"):
                    raise ValueError("必填条件须引用本表中的其他字符或整数编码字段")
                control = by_key[key]
                values = clause.values
                if not all(values) or len(set(values)) != len(values):
                    raise ValueError("条件触发编码不能为空或重复")
                if control.data_type == "integer" and not all(IntegerCode.fullmatch(value) for value in values):
                    raise ValueError("整数控制字段的触发编码须为规范整数，保留前导零请使用字符字段")
                if control.length and any(len(value) > control.length for value in values):
                    raise ValueError("触发编码超过控制字段长度")
        required = {field.key for field in self.fields if field.required}
        if len(set(self.primary_key)) != len(self.primary_key) or set(self.primary_key) - required:
            raise ValueError("主键须引用本表不重复的必填字段标识")
        return self


class DatasetVersionInput(Input):
    version: Title
    previous_id: PositiveInt | None = None
    source_id: PositiveInt
    source_revision: NonNegativeInt
    change_kind: Literal["official_change", "clarification", "local_correction", "source_revision"]
    change_note: Text
    data_from: date | None = None
    data_until: date | None = None
    tables: list[StandardTable] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_tables(self):
        unique_definitions(self.tables)
        if self.data_from and self.data_until and self.data_until < self.data_from:
            raise ValueError("适用数据期间结束日期不得早于开始日期")
        return self


def describe(version):
    return public(version, "id", "dataset_id", "version", "previous_id", "source_id", "source_revision", "snapshot", "sha256", "created_at")


class StandardDatasets(FoundationService):
    async def view(self):
        await require_standard_view(self)

    def datasets(self):
        return select(StandardDataset).where(StandardDataset.tenant_id == self.tenant_id)

    def versions(self, dataset_id):
        return select(StandardDatasetVersion).where(StandardDatasetVersion.tenant_id == self.tenant_id, StandardDatasetVersion.dataset_id == dataset_id)

    async def records(self, offset):
        await self.view()
        rows = list(await self.db.scalars(self.datasets().order_by(StandardDataset.id.desc()).offset(offset).limit(51)))
        return {"items": [public(row, "id", "code", "title", "created_at") for row in rows[:50]], "has_more": len(rows) > 50}

    async def create(self, data):
        await self.require(INVENTORY_EDIT)
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        row = await self.db.scalar(self.datasets().where(StandardDataset.code == data.code))
        if row is None:
            row = StandardDataset(tenant_id=self.tenant_id, code=data.code, title=data.title, created_at=utcnow())
            self.db.add(row)
            await self.flush()
            self.audit("integration.dataset.create", row.id, code=row.code)
        elif row.title != data.title:
            raise HTTPException(409, "该数据集编码已登记")
        return public(row, "id", "code", "title", "created_at")

    async def history(self, dataset_id, offset):
        await self.view()
        await self.scoped(StandardDataset, dataset_id)
        fields = ("id", "dataset_id", "version", "previous_id", "source_id", "source_revision", "sha256", "created_at")
        model = StandardDatasetVersion
        query = self.versions(dataset_id).with_only_columns(*(getattr(model, name) for name in fields))
        rows = (await self.db.execute(query.order_by(model.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *fields) for row in rows[:50]], "has_more": len(rows) > 50}

    async def detail(self, dataset_id, version_id):
        await self.view()
        return describe(await self.scoped(StandardDatasetVersion, version_id, StandardDatasetVersion.dataset_id == dataset_id))

    async def code_sets(self, data):
        fields = [field for table in data.tables for field in table.fields if field.code_set_version_id is not None]
        ids = {field.code_set_version_id for field in fields}
        if not ids:
            return {}
        versions = {
            row.id: row
            for row in await self.db.scalars(
                select(StandardCodeSetVersion).where(
                    StandardCodeSetVersion.tenant_id == self.tenant_id,
                    StandardCodeSetVersion.id.in_(ids),
                )
            )
        }
        if versions.keys() != ids:
            raise HTTPException(404, "本医院没有所引用的代码集版本")
        shapes = {}
        usable = {}
        start = (data.data_from or date.min).isoformat()
        end = (data.data_until or date.max).isoformat()
        for key, row in versions.items():
            if snapshot_hash(row.snapshot) != row.sha256:
                raise HTTPException(409, "引用的代码集版本摘要无法核验")
            definition = row.snapshot["definition"]
            codes = [entry["code"] for entry in definition["entries"]]
            lower = max(start, definition.get("data_from") or start)
            upper = min(end, definition.get("data_until") or end)
            usable[key] = {
                entry["code"] for entry in definition["entries"]
                if entry["status"] == "active"
                and max(lower, entry.get("data_from") or lower) <= min(upper, entry.get("data_until") or upper)
            }
            shapes[key] = (max(map(len, codes)), all(IntegerCode.fullmatch(code) for code in codes))
        for field in fields:
            max_length, integer_codes = shapes[field.code_set_version_id]
            if field.data_type == "integer" and not integer_codes:
                raise HTTPException(422, "代码集包含无法无损保存为整数的编码")
            if field.length is not None and max_length > field.length:
                raise HTTPException(422, "代码集编码超过字段长度")
        for table in data.tables:
            controls = {field.key: field.code_set_version_id for field in table.fields}
            for field in table.fields:
                condition = field.required_when
                if condition is None:
                    continue
                clauses = [condition] if isinstance(condition, RequiredWhen) else [
                    clause for group in condition.any_of for clause in group
                ]
                for clause in clauses:
                    version = controls[clause.field]
                    if version is not None and not usable[version].issuperset(clause.values):
                        raise HTTPException(422, f"{table.key} / {field.key} 的触发编码不存在、已停用或与数据集适用期不重叠")
        return {str(key): {"code_set_id": row.code_set_id, "version": row.version, "sha256": row.sha256} for key, row in versions.items()}

    async def register(self, dataset_id, data):
        await self.require(INVENTORY_EDIT)
        dataset = await self.db.scalar(self.datasets().where(StandardDataset.id == dataset_id).with_for_update())
        if dataset is None:
            raise HTTPException(404, "本医院没有该数据集")
        snapshot = data.model_dump(mode="json")
        existing = await self.db.scalar(self.versions(dataset_id).where(StandardDatasetVersion.version == data.version))
        if existing is not None:
            if existing.snapshot["definition"] != snapshot:
                raise HTTPException(409, "数据集版本已经冻结")
            return describe(existing)
        if data.previous_id is not None:
            await self.scoped(StandardDatasetVersion, data.previous_id, StandardDatasetVersion.dataset_id == dataset_id)
        source = await confirmed_standard_source(self, data.source_id, data.source_revision)
        frozen = {"definition": snapshot, "source": source}
        if code_sets := await self.code_sets(data):
            frozen["code_sets"] = code_sets
        digest = snapshot_hash(frozen)
        row = StandardDatasetVersion(
            tenant_id=self.tenant_id,
            dataset_id=dataset_id,
            previous_id=data.previous_id,
            version=data.version,
            source_id=data.source_id,
            source_revision=data.source_revision,
            snapshot=frozen,
            sha256=digest,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.dataset.freeze_version", row.id, dataset_id=dataset_id, source_id=data.source_id, sha256=digest)
        return describe(row)
