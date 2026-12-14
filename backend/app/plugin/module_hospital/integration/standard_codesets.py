"""Register immutable provincial code sets and resolve values by version and date."""

from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel

from ..access import INVENTORY_EDIT, utcnow
from ..service import FoundationService, public
from .model import StandardCodeSet, StandardCodeSetVersion
from .schema import Input, Text, Title
from .standard_datasets import confirmed_standard_source, require_standard_view, snapshot_hash

CodeValue = Annotated[str, StringConstraints(pattern=r"^[^\s\x00-\x1f\x7f]{1,80}$")]
CATALOG_FIELDS = ("id", "code", "title", "created_at")
VERSION_FIELDS = ("id", "code_set_id", "version", "previous_id", "source_id", "source_revision", "sha256", "created_at")


class CodePeriod(Input):
    data_from: date | None = None
    data_until: date | None = None

    @model_validator(mode="after")
    def check_period(self):
        if self.data_from and self.data_until and self.data_until < self.data_from:
            raise ValueError("适用期间结束日期不得早于开始日期")
        return self


class CodeEntry(CodePeriod):
    code: CodeValue
    title: Title
    meaning: Text | None = None
    status: Literal["active", "retired"] = "active"


class CodeSetVersionInput(CodePeriod):
    version: Title
    source_id: PositiveInt
    source_revision: NonNegativeInt
    previous_id: PositiveInt | None = None
    change_note: Text
    entries: list[CodeEntry] = Field(min_length=1, max_length=50_000)

    @model_validator(mode="after")
    def check_entries(self):
        if len({entry.code for entry in self.entries}) != len(self.entries):
            raise ValueError("同一代码集版本内编码不得重复")
        return self


def describe(row):
    definition = row.snapshot["definition"]
    return dict(
        public(row, *VERSION_FIELDS),
        definition={name: value for name, value in definition.items() if name != "entries"},
        source=row.snapshot["source"],
        entry_count=len(definition["entries"]),
    )


def in_period(data, day):
    return (data["data_from"] is None or day >= data["data_from"]) and (data["data_until"] is None or day <= data["data_until"])


def code_reason(definition, entry, day):
    if entry is None:
        return "unknown"
    if not in_period(definition, day) or not in_period(entry, day):
        return "outside_period"
    return "valid" if entry["status"] == "active" else "retired"


class StandardCodeSets(FoundationService):
    def catalog(self):
        return select(StandardCodeSet).where(StandardCodeSet.tenant_id == self.tenant_id)

    def versions(self, code_set_id):
        return select(StandardCodeSetVersion).where(
            StandardCodeSetVersion.tenant_id == self.tenant_id,
            StandardCodeSetVersion.code_set_id == code_set_id,
        )

    async def list(self, offset):
        await require_standard_view(self)
        rows = list(await self.db.scalars(self.catalog().order_by(StandardCodeSet.id.desc()).offset(offset).limit(51)))
        return {"items": [public(row, *CATALOG_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def create(self, data):
        await self.require(INVENTORY_EDIT)
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        row = await self.db.scalar(self.catalog().where(StandardCodeSet.code == data.code))
        if row is None:
            row = StandardCodeSet(tenant_id=self.tenant_id, code=data.code, title=data.title, created_at=utcnow())
            self.db.add(row)
            await self.flush()
            self.audit("integration.codeset.create", row.id, code=row.code)
        elif row.title != data.title:
            raise HTTPException(409, "该代码集编码已登记")
        return public(row, *CATALOG_FIELDS)

    async def history(self, code_set_id, offset):
        await require_standard_view(self)
        await self.scoped(StandardCodeSet, code_set_id)
        model = StandardCodeSetVersion
        query = self.versions(code_set_id).with_only_columns(*(getattr(model, field) for field in VERSION_FIELDS))
        rows = (await self.db.execute(query.order_by(model.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *VERSION_FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def version(self, code_set_id, version_id):
        await require_standard_view(self)
        return await self.scoped(StandardCodeSetVersion, version_id, StandardCodeSetVersion.code_set_id == code_set_id)

    async def register(self, code_set_id, data):
        await self.require(INVENTORY_EDIT)
        catalog = await self.db.scalar(self.catalog().where(StandardCodeSet.id == code_set_id).with_for_update())
        if catalog is None:
            raise HTTPException(404, "本医院没有该代码集")
        definition = data.model_dump(mode="json")
        definition["entries"].sort(key=lambda entry: entry["code"])
        version = await self.db.scalar(self.versions(code_set_id).where(StandardCodeSetVersion.version == data.version))
        if version is not None:
            if version.snapshot["definition"] != definition:
                raise HTTPException(409, "该代码集版本已经冻结")
            return describe(version)
        if data.previous_id is not None:
            await self.scoped(StandardCodeSetVersion, data.previous_id, StandardCodeSetVersion.code_set_id == code_set_id)
        source = await confirmed_standard_source(self, data.source_id, data.source_revision)
        snapshot = {"definition": definition, "source": source}
        version = StandardCodeSetVersion(
            tenant_id=self.tenant_id,
            code_set_id=code_set_id,
            previous_id=data.previous_id,
            source_id=data.source_id,
            source_revision=data.source_revision,
            version=data.version,
            snapshot=snapshot,
            sha256=snapshot_hash(snapshot),
            created_at=utcnow(),
        )
        self.db.add(version)
        await self.flush()
        self.audit("integration.codeset.freeze_version", version.id, code_set_id=code_set_id, source_id=data.source_id, sha256=version.sha256)
        return describe(version)

    async def entries(self, code_set_id, version_id, keyword, offset):
        row = await self.version(code_set_id, version_id)
        items = row.snapshot["definition"]["entries"]
        if keyword:
            needle = keyword.casefold()
            items = [item for item in items if needle in item["code"].casefold() or needle in item["title"].casefold()]
        return {"items": items[offset : offset + 50], "has_more": len(items) > offset + 50, "total": len(items)}

    async def validate(self, code_set_id, version_id, code, on):
        row = await self.version(code_set_id, version_id)
        definition = row.snapshot["definition"]
        entry = next((item for item in definition["entries"] if item["code"] == code), None)
        day = on.isoformat()
        reason = code_reason(definition, entry, day)
        return {"version_id": row.id, "code": code, "on": day, "valid": reason == "valid", "reason": reason, "entry": entry}
