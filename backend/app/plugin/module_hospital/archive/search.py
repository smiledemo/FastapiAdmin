"""Read archive search results through live resource permissions."""

from fastapi import HTTPException
from sqlalchemy import and_, case, false, func, or_, select

from app.api.v1.module_system.dept.model import DeptModel

from ..model import Campus, Resource, ResourceCampus
from ..service import public
from .index_model import ArchiveIndex, ArchiveKnowledgeChunk
from .index_projection import projection_enabled
from .indexing import normalized_text, queue_index, version_index
from .model import Archive, ArchiveApproval, ArchiveCategory, ArchiveDirectory, ArchiveVersion
from .service import ArchiveService, latest_approval

PAGE_SIZE = 25
SEARCH = "archive:search"
CHUNK_LOCATION_FIELDS = ("chunk_key", "page_number", "page_label", "review_revision", "section", "start_offset", "end_offset")


def snippet(chunk, terms):
    content = chunk.content
    starts = [chunk.normalized.find(term) for term in terms if term]
    hit = min((position for position in starts if position >= 0), default=0)
    start = min(max(0, hit - 65), max(0, len(content) - 210))
    end = start + 210
    return ("…" if start else "") + content[start:end] + ("…" if end < len(content) else "")


def chunk_location(chunk):
    return public(chunk, *CHUNK_LOCATION_FIELDS)


def index_metadata(row):
    if row is None:
        return {"status": "unindexed", "chunk_count": 0, "projection": "disabled"}
    enabled = projection_enabled()
    return dict(public(row, "status", "chunk_count", "approval_id", "updated_at", "error_code"), projection=("retrying" if row.projection_error else row.projection) if enabled else "disabled")


class ArchiveSearchService(ArchiveService):
    async def search_scope(self):
        return and_(await self.scope_query(SEARCH), await self.scope_query("archive:view"))

    async def options(self):
        visible = (
            select(ArchiveVersion.directory_id, ArchiveVersion.category_id, Resource.owner_dept_id, Resource.id, Resource.campus_id)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(ArchiveVersion.tenant_id == self.tenant_id, await self.search_scope())
            .subquery()
        )
        campus = select(ResourceCampus.campus_id).join(visible, visible.c.id == ResourceCampus.resource_id).where(ResourceCampus.tenant_id == self.tenant_id)
        filters = {
            "directories": (ArchiveDirectory, ArchiveDirectory.id.in_(select(visible.c.directory_id))),
            "categories": (ArchiveCategory, ArchiveCategory.id.in_(select(visible.c.category_id))),
            "departments": (DeptModel, DeptModel.id.in_(select(visible.c.owner_dept_id))),
            "campuses": (Campus, or_(Campus.id.in_(campus), Campus.id.in_(select(visible.c.campus_id)))),
        }
        data = {}
        for key, (model, condition) in filters.items():
            rows = await self.db.scalars(select(model).where(model.tenant_id == self.tenant_id, condition).order_by(model.name, model.id))
            data[key] = [public(row, "id", "name") for row in rows]
        return data

    async def search(self, data, *, version_ids=None):
        terms = list(dict.fromkeys(normalized_text(data.q).split()))
        if len(terms) > 8:
            raise HTTPException(422, "最多支持八个关键词")
        metadata = (
            Resource.name,
            ArchiveVersion.document_number,
            ArchiveVersion.paper_location,
            ArchiveDirectory.name,
            ArchiveCategory.name,
            DeptModel.name,
            ArchiveVersion.organisation_snapshot["department"]["name"].as_string(),
        )
        chunks = (
            select(ArchiveKnowledgeChunk.id)
            .where(
                ArchiveKnowledgeChunk.index_id == ArchiveIndex.id,
                ArchiveKnowledgeChunk.tenant_id == ArchiveVersion.tenant_id,
                ArchiveIndex.status == "ready",
            )
            .correlate(ArchiveVersion, ArchiveIndex)
        )
        matchers = [ArchiveKnowledgeChunk.normalized.contains(term, autoescape=True) for term in terms]
        hit = (
            chunks.where(or_(false(), *matchers)).order_by(sum(case((matcher, 1), else_=0) for matcher in matchers).desc(), ArchiveKnowledgeChunk.ordinal).limit(1).scalar_subquery()
            if matchers and data.mode != "metadata"
            else None
        )
        query = (
            select(ArchiveVersion, Resource, Archive.current_version_id, ArchiveIndex, hit.label("hit") if hit is not None else false().label("hit"))
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .join(Archive, and_(Archive.id == ArchiveVersion.archive_id, Archive.tenant_id == ArchiveVersion.tenant_id))
            .join(ArchiveDirectory, and_(ArchiveDirectory.id == ArchiveVersion.directory_id, ArchiveDirectory.tenant_id == ArchiveVersion.tenant_id))
            .join(ArchiveCategory, and_(ArchiveCategory.id == ArchiveVersion.category_id, ArchiveCategory.tenant_id == ArchiveVersion.tenant_id))
            .join(DeptModel, and_(DeptModel.id == Resource.owner_dept_id, DeptModel.tenant_id == Resource.tenant_id))
            .outerjoin(ArchiveIndex, and_(ArchiveIndex.version_id == ArchiveVersion.id, ArchiveIndex.tenant_id == ArchiveVersion.tenant_id))
            .where(ArchiveVersion.tenant_id == self.tenant_id, await self.search_scope())
        )
        if version_ids is not None:
            query = query.where(ArchiveVersion.id.in_(version_ids))
        for term, matcher in zip(terms, matchers, strict=True):
            candidates = []
            if data.mode != "body":
                candidates.extend(func.lower(field).contains(term, autoescape=True) for field in metadata)
            if data.mode != "metadata":
                candidates.append(chunks.where(matcher).exists())
            query = query.where(or_(*candidates))
        if data.mode == "body" and not terms:
            query = query.where(ArchiveIndex.status == "ready")
        for value, field in (
            (data.directory_id, ArchiveVersion.directory_id),
            (data.category_id, ArchiveVersion.category_id),
            (data.department_id, Resource.owner_dept_id),
            (data.classification, Resource.classification),
            (data.state, Resource.state),
        ):
            if value is not None:
                query = query.where(field == value)
        if data.current_only:
            query = query.where(Archive.current_version_id == ArchiveVersion.id)
        if data.campus_id is not None:
            campus = (
                select(ResourceCampus.id)
                .where(
                    ResourceCampus.tenant_id == self.tenant_id,
                    ResourceCampus.resource_id == Resource.id,
                    ResourceCampus.campus_id == data.campus_id,
                )
                .correlate(Resource)
            )
            query = query.where(or_(Resource.campus_id == data.campus_id, campus.exists()))
        if data.active_on:
            query = query.where(
                or_(ArchiveVersion.valid_from.is_(None), ArchiveVersion.valid_from <= data.active_on),
                or_(ArchiveVersion.valid_until.is_(None), ArchiveVersion.valid_until >= data.active_on),
            )
        rows = (await self.db.execute(query.order_by(ArchiveVersion.id.desc()).offset(data.offset).limit(PAGE_SIZE + 1))).all()
        matched = [chunk_id for _, _, _, _, chunk_id in rows[:PAGE_SIZE] if chunk_id]
        snippets = {}
        if matched:
            # Recheck the document policy when loading text after the paginated query.
            chunk_rows = await self.db.scalars(self.visible_chunks(await self.search_scope()).where(ArchiveKnowledgeChunk.id.in_(matched)))
            snippets = {item.id: dict(chunk_location(item), snippet=snippet(item, terms)) for item in chunk_rows}
        visible = await self.batch_authorize(SEARCH, [resource.id for _, resource, _, _, _ in rows[:PAGE_SIZE]])
        viewable = await self.batch_authorize("archive:view", [resource.id for _, resource, _, _, _ in rows[:PAGE_SIZE]])
        return {
            "items": [
                dict(
                    public(version, "id", "archive_id", "version_no", "directory_id", "category_id", "document_number", "valid_from", "valid_until"),
                    title=resource.name,
                    resource_id=resource.id,
                    state=resource.state,
                    classification=resource.classification,
                    is_current=version.id == current_id,
                    index=index_metadata(index),
                    hit=snippets.get(chunk_id),
                )
                for version, resource, current_id, index, chunk_id in rows[:PAGE_SIZE]
                if resource.id in visible and resource.id in viewable
            ],
            "has_more": len(rows) > PAGE_SIZE,
        }

    def visible_chunks(self, scope):
        return (
            select(ArchiveKnowledgeChunk)
            .join(ArchiveIndex, and_(ArchiveIndex.id == ArchiveKnowledgeChunk.index_id, ArchiveIndex.tenant_id == ArchiveKnowledgeChunk.tenant_id))
            .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveIndex.version_id, ArchiveVersion.tenant_id == ArchiveIndex.tenant_id))
            .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
            .where(ArchiveKnowledgeChunk.tenant_id == self.tenant_id, ArchiveIndex.status == "ready", scope)
        )

    async def chunk(self, chunk_key):
        row = (
            await self.db.execute(
                self.visible_chunks(await self.search_scope())
                .add_columns(ArchiveVersion.id, ArchiveVersion.resource_id, ArchiveVersion.version_no, ArchiveIndex.approval_id, Resource.name)
                .where(ArchiveKnowledgeChunk.chunk_key == chunk_key)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "未找到可查看的档案知识片段")
        chunk, version_id, resource_id, version_no, approval_id, title = row
        if not await self.authorize(SEARCH, resource_id) or not await self.authorize("archive:view", resource_id):
            raise HTTPException(404, "未找到可查看的档案知识片段")
        return dict(chunk_location(chunk), content=chunk.content, version_id=version_id, resource_id=resource_id, version_no=version_no, approval_id=approval_id, title=title)

    async def status(self, version_id):
        data = await self.version(version_id)
        row = await self.db.scalar(select(ArchiveIndex).where(ArchiveIndex.version_id == version_id, ArchiveIndex.tenant_id == self.tenant_id))
        can_rebuild = False
        if data["state"] in {"published", "frozen"} and not (row and row.status == "queued") and await self.authorize("archive:publish", data["resource_id"]):
            approval = await self.db.scalar(latest_approval(self.tenant_id, version_id).with_only_columns(ArchiveApproval.status))
            can_rebuild = approval == "approved"
        return dict(index_metadata(row), can_rebuild=can_rebuild)

    async def rebuild(self, version_id):
        query = (
            select(ArchiveVersion, Resource.state)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(ArchiveVersion.id == version_id, ArchiveVersion.tenant_id == self.tenant_id, await self.scope_query("archive:publish"), await self.scope_query("archive:view"))
            .with_for_update(of=(ArchiveVersion, Resource))
        )
        result = (await self.db.execute(query)).one_or_none()
        if result is None:
            raise HTTPException(404, "未找到可维护索引的档案版本")
        version, state = result
        if not await self.authorize("archive:publish", version.resource_id) or not await self.authorize("archive:view", version.resource_id):
            raise HTTPException(404, "未找到可维护索引的档案版本")
        approval = await self.db.scalar(latest_approval(self.tenant_id, version.id))
        if state not in {"published", "frozen"} or approval is None or approval.status != "approved":
            raise HTTPException(409, "仅已正式发布的版本可重建索引")
        existing = await version_index(self.db, version)
        if existing and existing.status == "queued" and existing.approval_id == approval.id:
            return index_metadata(existing)
        row = await queue_index(self.db, version, approval.id, rebuild=True)
        self.audit("archive.index.rebuild", version.id, approval_id=approval.id)
        return index_metadata(row)
