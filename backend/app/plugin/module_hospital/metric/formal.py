"""Published, sealed metric provenance shared by assessment and reporting."""

from sqlalchemy import and_, select, tuple_

from ..archive.service import ArchiveService
from ..model import Resource
from .analysis_result import run_result, snapshot_rows, visible_row
from .batch_model import MetricBatch
from .model import MetricDefinition
from .run_model import MetricRun, MetricSnapshot


class FormalMetrics(ArchiveService):
    async def readings(self, classification, cutoff, *, ids=None, before=None, limit=50, organisation=None, windows=None, include_protected=False):
        query = (
            select(MetricRun, MetricSnapshot, MetricBatch, MetricDefinition, Resource)
            .join(MetricBatch, and_(MetricBatch.tenant_id == MetricRun.tenant_id, MetricBatch.sealed_run_id == MetricRun.id))
            .join(MetricSnapshot, and_(MetricSnapshot.tenant_id == MetricRun.tenant_id, MetricSnapshot.id == MetricRun.snapshot_id, MetricSnapshot.batch_id == MetricBatch.id))
            .join(MetricDefinition, and_(MetricDefinition.tenant_id == MetricBatch.tenant_id, MetricDefinition.id == MetricBatch.definition_id))
            .join(Resource, and_(Resource.tenant_id == MetricDefinition.tenant_id, Resource.id == MetricDefinition.resource_id))
            .where(
                MetricRun.tenant_id == self.tenant_id, MetricRun.status == "succeeded", MetricBatch.status == "approved", MetricBatch.sealed_at.is_not(None),
                MetricBatch.cutoff <= cutoff, Resource.classification <= classification, Resource.state == "published",
                await self.scope_query("metric:summary"),
            )
        )
        if ids is not None:
            query = query.where(MetricRun.id.in_(ids))
        if before is not None:
            query = query.where(MetricRun.id < before)
        if organisation is not None:
            department, campus = organisation
            query = query.where(Resource.owner_dept_id == department, Resource.campus_id == campus)
        if windows:
            query = query.where(
                tuple_(MetricBatch.starts_on, MetricBatch.ends_on).in_(windows),
            )
        rows = (await self.db.execute(query.order_by(MetricRun.id.desc()).limit(limit + 1))).all()
        grants = await self.grants("metric:summary")
        result = {}
        for run, snapshot, batch, definition, resource in rows[:limit]:
            entries = snapshot_rows(snapshot)
            if not entries or any(not visible_row(row, resource, grants) for row in entries):
                continue
            if organisation is not None and any(
                (row["organisation"]["department_id"], row["organisation"]["campus_id"]) != organisation for row in entries
            ):
                continue
            values = run_result(run, snapshot, resource, grants, grants)
            if not values or (not include_protected and values["value"] is None):
                continue
            rule = snapshot.payload["rule"]
            result[run.id] = {
                "definition_id": definition.id, "run_id": run.id, "snapshot_id": snapshot.id, "batch_id": batch.id,
                "version_id": rule["id"], "version_number": rule["number"], "sha256": snapshot.content_digest,
                "code": definition.code, "name": resource.name, "cutoff": batch.cutoff.isoformat(),
                "starts_on": batch.starts_on.isoformat(), "ends_on": batch.ends_on.isoformat(),
                "mapping_sha256": snapshot.mapping_digest, "sealed_at": batch.sealed_at.isoformat() + "Z",
                **values,
            }
        return result, rows[limit - 1][0].id if len(rows) > limit else None
