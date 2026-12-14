"""Build release drafts with fixed, same-revision standard components."""

from datetime import UTC
from typing import Literal

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, PositiveInt, model_validator
from sqlalchemy import and_, select

from ..access import INVENTORY_EDIT, RELEASE_REVIEW, utcnow
from ..metric.model import MetricDefinition
from ..metric.service import MetricService
from ..model import Resource
from ..service import FoundationService, public
from .model import (
    StandardCodeSetVersion,
    StandardDataset,
    StandardDatasetVersion,
    StandardGovernanceVersion,
    StandardMappingVersion,
    StandardReleaseBundle,
    StandardReleaseMetric,
)
from .schema import AccessReference, Code, Text, Title
from .standard_codesets import CodePeriod
from .standard_datasets import require_standard_view, snapshot_hash

FIELDS = ("id", "dataset_id", "dataset_version_id", "previous_id", "scope_code", "code", "version", "status", "revision", "submitted_by", "sha256", "created_by", "created_at")


class ReleaseInput(CodePeriod):
    dataset_id: PositiveInt
    dataset_version_id: PositiveInt
    scope_code: AccessReference
    code: Code
    version: Title
    change_kind: Literal["official_change", "clarification", "local_correction", "source_revision"]
    change_note: Text
    environment_ref: AccessReference
    received_at: AwareDatetime | None = None
    previous_id: PositiveInt | None = None
    mapping_ids: list[PositiveInt] = Field(min_length=1, max_length=120)
    quality_ids: list[PositiveInt] = Field(min_length=1, max_length=32)
    caliber_ids: list[PositiveInt] = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def unique_versions(self):
        for values in (self.mapping_ids, self.quality_ids, self.caliber_ids):
            if len(set(values)) != len(values):
                raise ValueError("每类组件版本不得重复")
            values.sort()
        if self.received_at is not None:
            self.received_at = self.received_at.astimezone(UTC)
        return self


def release_period(request, periods):
    starts = [period["data_from"] for period in periods if period["data_from"]]
    ends = [period["data_until"] for period in periods if period["data_until"]]
    start = max(starts, default=None)
    end = min(ends, default=None)
    requested_start, requested_end = request["data_from"], request["data_until"]
    if (requested_start and start and requested_start < start) or (requested_end and end and requested_end > end):
        raise HTTPException(422, "组合适用期超出组件适用期的交集")
    start, end = requested_start or start, requested_end or end
    if start and end and start > end:
        raise HTTPException(422, "组件没有共同的适用期")
    return {"data_from": start, "data_until": end}


class StandardReleases(FoundationService):
    def rows(self):
        return select(StandardReleaseBundle).where(StandardReleaseBundle.tenant_id == self.tenant_id)

    def metrics(self):
        return MetricService(self.db, self.tenant_id, self.user_id)

    async def visible(self):
        metrics = self.metrics()
        accessible = (
            select(MetricDefinition.id)
            .join(Resource, and_(MetricDefinition.tenant_id == Resource.tenant_id, MetricDefinition.resource_id == Resource.id))
            .where(MetricDefinition.tenant_id == self.tenant_id, await metrics.visibility(await metrics.staff_scope()))
        )
        hidden_dependency = select(StandardReleaseMetric.id).where(
            StandardReleaseMetric.tenant_id == self.tenant_id,
            StandardReleaseMetric.bundle_id == StandardReleaseBundle.id,
            StandardReleaseMetric.metric_definition_id.not_in(accessible),
        )
        return self.rows().where(~hidden_dependency.exists())

    async def require_release_view(self):
        if not await self.can_manage(RELEASE_REVIEW):
            await require_standard_view(self)

    async def record(self, bundle_id, *, lock=False):
        await self.require_release_view()
        query = (await self.visible()).where(StandardReleaseBundle.id == bundle_id)
        if lock:
            query = query.with_for_update(of=StandardReleaseBundle).execution_options(populate_existing=True)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "本医院没有可查阅的发布组合")
        return row

    async def list(self, offset, dataset_id, scope_code, status=None):
        await self.require_release_view()
        model = StandardReleaseBundle
        query = await self.visible()
        if dataset_id is not None:
            query = query.where(model.dataset_id == dataset_id)
        if scope_code is not None:
            query = query.where(model.scope_code == scope_code)
        if status is not None:
            query = query.where(model.status == status)
        query = query.with_only_columns(*(getattr(model, name) for name in FIELDS))
        rows = (await self.db.execute(query.order_by(model.id.desc()).offset(offset).limit(51))).all()
        return {"items": [public(row, *FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def detail(self, bundle_id):
        return public(await self.record(bundle_id), *FIELDS, "snapshot")

    async def load_versions(self, model, ids):
        rows = list(await self.db.scalars(select(model).where(model.tenant_id == self.tenant_id, model.id.in_(ids)).order_by(model.id)))
        if len(rows) != len(ids):
            raise HTTPException(404, "本医院没有所选的组件版本")
        return rows

    @staticmethod
    def check_versions(target, mappings, quality, caliber):
        if any(row.dataset_id != target.dataset_id or row.dataset_version_id != target.id for row in (*mappings, *quality, *caliber)):
            raise HTTPException(409, "映射、质控和口径须引用同一数据集版本")
        if any(row.kind != "quality" for row in quality) or any(row.kind != "caliber" for row in caliber):
            raise HTTPException(422, "组件类型与组合槽位不匹配")
        if (
            len({(row.source_id, row.table_key) for row in mappings}) != len(mappings)
            or len({row.code for row in quality}) != len(quality)
            or len({row.metric_definition_id for row in caliber}) != len(caliber)
        ):
            raise HTTPException(409, "组合包含同一组件的多个版本")
        mapped_tables = {row.table_key for row in mappings}
        needed = {item["table_key"] for group, items in (("rules", quality), ("bindings", caliber)) for row in items for item in row.snapshot["definition"][group]}
        if needed - mapped_tables:
            raise HTTPException(422, "质控和口径使用的表须包含对应映射")
        for row in mappings:
            if row.snapshot["target_sha256"] != target.sha256:
                raise HTTPException(409, "映射固定的数据集摘要不一致")
        for row in (*quality, *caliber):
            if row.snapshot["dataset"]["sha256"] != target.sha256:
                raise HTTPException(409, "质控或口径固定的数据集摘要不一致")
        return sorted(mapped_tables)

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
        target = await self.scoped(StandardDatasetVersion, data.dataset_version_id, StandardDatasetVersion.dataset_id == data.dataset_id)
        scope = (StandardReleaseBundle.dataset_id == data.dataset_id, StandardReleaseBundle.scope_code == data.scope_code, StandardReleaseBundle.code == data.code)
        request = data.model_dump(mode="json")
        existing = await self.db.scalar(self.rows().where(*scope, StandardReleaseBundle.version == data.version))
        if existing is not None:
            existing = await self.record(existing.id)
            if existing.snapshot["definition"] != request:
                raise HTTPException(409, "发布组合版本已冻结")
            return public(existing, *FIELDS, "snapshot")
        if data.previous_id is not None:
            previous = await self.db.scalar((await self.visible()).where(*scope, StandardReleaseBundle.id == data.previous_id))
            if previous is None:
                raise HTTPException(404, "未找到同范围的前一发布组合")
        mappings = await self.load_versions(StandardMappingVersion, data.mapping_ids)
        quality = await self.load_versions(StandardGovernanceVersion, data.quality_ids)
        caliber = await self.load_versions(StandardGovernanceVersion, data.caliber_ids)
        tables = self.check_versions(target, mappings, quality, caliber)
        for row in caliber:
            await self.metrics().definition(row.metric_definition_id)
        pins = target.snapshot.get("code_sets", {})
        keys = set()
        for row in (*mappings, *quality, *caliber):
            references = row.snapshot.get("code_sets", {})
            if any(pins.get(key) != value for key, value in references.items()):
                raise HTTPException(409, "组件代码集版本与数据集不一致")
            keys.update(references)
        codes = await self.load_versions(StandardCodeSetVersion, [int(key) for key in keys]) if keys else []
        if any(row.sha256 != pins[str(row.id)]["sha256"] for row in codes):
            raise HTTPException(409, "代码集版本摘要不一致")
        periods = [
            target.snapshot["definition"],
            *(row.snapshot["period"] for row in (*quality, *caliber)),
            *(row.snapshot["definition"] for row in codes),
        ]
        frozen = {
            "definition": request,
            "period": release_period(request, periods),
            "tables": tables,
            "dataset": dict(public(target, "id", "version", "sha256", "source_id", "source_revision"), source=target.snapshot["source"]),
            "code_sets": [dict(public(row, "id", "code_set_id", "version", "sha256", "source_id", "source_revision"), source=row.snapshot["source"]) for row in codes],
            "mappings": [public(row, "id", "version", "sha256", "source_id", "source_revision", "table_key") for row in mappings],
            "quality": [dict(public(row, "id", "version", "sha256"), engine=row.snapshot["engine"]) for row in quality],
            "caliber": [public(row, "id", "version", "sha256", "metric_definition_id", "metric_version_id") for row in caliber],
        }
        row = StandardReleaseBundle(
            tenant_id=self.tenant_id,
            dataset_id=dataset.id,
            dataset_version_id=target.id,
            previous_id=data.previous_id,
            scope_code=data.scope_code,
            code=data.code,
            version=data.version,
            status="draft",
            snapshot=frozen,
            sha256=snapshot_hash(frozen),
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.db.add_all([StandardReleaseMetric(tenant_id=self.tenant_id, bundle_id=row.id, metric_definition_id=item.metric_definition_id) for item in caliber])
        self.audit("integration.standard.release_draft", row.id, dataset_version_id=target.id, sha256=row.sha256)
        return public(row, *FIELDS, "snapshot")
