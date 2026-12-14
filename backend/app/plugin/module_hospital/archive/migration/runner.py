"""Stage a bounded set of originals and reconcile the frozen source inventory."""

from asyncio import to_thread
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.api.v1.module_platform.tenant.model import TenantModel
from app.config.setting import settings

from ...access import utcnow
from ...model import Campus, ResourceCampus
from ..extraction import ArchiveExtractionService
from ..extraction_schema import SUPPORTED_TYPES, ExtractionInput
from ..index_model import ArchiveKnowledgeChunk
from ..index_projection import projection_enabled
from ..indexing import IndexSourceError, snapshot_chunks, version_index
from ..model import Archive, ArchiveApproval, ArchiveCategory, ArchiveDirectory, ArchiveVersion
from ..schema import AppendVersionInput, ArchiveVersionInput, UploadInput
from ..service import digest
from ..workflow import detected_ocr_type
from .checks import access_mismatches
from .model import ArchiveMigrationBatch as Batch
from .model import ArchiveMigrationEntry as Entry
from .schema import SourceVersion

OFFICIAL = {"published", "frozen"}
CHUNK_FIELDS = (
    "ordinal", "chunk_key", "page_number", "page_label", "review_revision",
    "section", "start_offset", "end_offset", "content", "normalized",
)


def checked_source(root, expected):
    location = Path(expected["path"])
    if location.is_absolute() or ".." in location.parts:
        raise ValueError("原件路径超出源目录")
    path = (root / location).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("源目录内没有对应的普通文件")
    original = expected["original"]
    size = original["byte_size"]
    if size > settings.MAX_FILE_SIZE:
        raise ValueError("原件超过当前档案大小上限")
    with path.open("rb") as source:
        content = source.read(size + 1)
    if len(content) != size or sha256(content).hexdigest() != original["sha256"]:
        raise ValueError("源文件大小或 SHA-256 与清单不符")
    detected = detected_ocr_type(content)
    if detected and detected != original["media_type"]:
        raise ValueError("源文件格式与清单不符")
    return content


def selected_entries(tenant_id, batch_id, phase):
    query = select(Entry).where(Entry.tenant_id == tenant_id, Entry.batch_id == batch_id)
    if phase != "all":
        query = query.where(Entry.sample.is_(phase == "sample"))
    return query


def reference(entry):
    return {"document": entry.document_key, "source_revision": entry.source_revision, "sequence": entry.sequence, "version_id": entry.version_id}


class ArchiveMigration:
    def __init__(self, sessions, storage, tenant_id, operator_id):
        self.sessions = sessions
        self.storage = storage
        self.tenant_id = tenant_id
        self.operator_id = operator_id

    def archives(self, db):
        return ArchiveExtractionService(db, self.tenant_id, self.operator_id, self.storage)

    async def require_operator(self, archives):
        if not any(grant.effect == "allow" for grant in await archives.grants("archive:edit")):
            raise HTTPException(403, "迁移执行账号须具有现行的本院档案编辑授权")

    @staticmethod
    async def scope_metadata(archives, version):
        await archives.scoped(ArchiveDirectory, version.metadata.directory_id)
        await archives.scoped(ArchiveCategory, version.metadata.category_id)
        await archives.department(version.metadata.owner_dept_id)
        for campus_id in version.metadata.campus_ids:
            await archives.scoped(Campus, campus_id, Campus.active.is_(True))
        for user_id in {probe.user_id for probe in version.access} | ({version.metadata.responsible_user_id} if version.metadata.responsible_user_id else set()):
            await archives.user(user_id)

    async def check(self, manifest, root, phase):
        errors = []
        count = 0
        async with self.sessions() as db:
            archives = self.archives(db)
            await self.require_operator(archives)
            for document in manifest.documents:
                if phase != "all" and document.sample != (phase == "sample"):
                    continue
                for version in document.versions:
                    count += 1
                    try:
                        await self.scope_metadata(archives, version)
                        await to_thread(checked_source, root, version.model_dump(mode="json"))
                    except (HTTPException, OSError, ValueError) as exc:
                        errors.append({
                            "document": document.key, "source_revision": version.revision,
                            "error": exc.detail if isinstance(exc, HTTPException) else str(exc) if isinstance(exc, ValueError) else "无法读取源文件",
                        })
        return {"phase": phase, "source": manifest.source, "batch": manifest.batch, "expected_versions": count, "errors": errors, "ok": not errors}

    async def batch(self, db, manifest, *, register=False):
        archives = self.archives(db)
        await self.require_operator(archives)
        fingerprint = digest(manifest.model_dump(mode="json"))
        if register:
            # Keep concurrent first runs from creating competing ledgers for the same source.
            await db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        batch = await db.scalar(select(Batch).where(
            Batch.tenant_id == self.tenant_id, Batch.source == manifest.source, Batch.batch_key == manifest.batch,
        ))
        if batch:
            if batch.manifest_sha256 != fingerprint or batch.created_by != self.operator_id:
                raise HTTPException(409, "迁移清单或执行账号与已登记批次不符")
            return batch.id
        if not register:
            raise HTTPException(404, "未登记迁移批次")
        batch = Batch(
            tenant_id=self.tenant_id, source=manifest.source, batch_key=manifest.batch,
            manifest_sha256=fingerprint, created_by=self.operator_id, created_at=utcnow(),
        )
        db.add(batch)
        await db.flush()
        entries = [
            Entry(
                tenant_id=self.tenant_id, source=manifest.source, batch_id=batch.id, document_key=document.key,
                source_revision=version.revision, sequence=sequence, sample=document.sample,
                expected=version.model_dump(mode="json"),
            )
            for document in manifest.documents
            for sequence, version in enumerate(document.versions, 1)
        ]
        db.add_all(entries)
        try:
            await db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "该源档案版本已在其他迁移批次登记，请继续原批次") from exc
        archives.audit("archive.migration.register", batch.id, manifest_sha256=fingerprint, version_count=len(entries))
        return batch.id

    async def eligible(self, db, batch_id, phase, limit):
        prev = aliased(Entry)
        previous_is_published = (
            select(prev.id)
            .join(ArchiveVersion, (ArchiveVersion.tenant_id == prev.tenant_id) & (ArchiveVersion.id == prev.version_id))
            .join(Archive, (Archive.tenant_id == ArchiveVersion.tenant_id) & (Archive.id == ArchiveVersion.archive_id))
            .where(
                prev.tenant_id == Entry.tenant_id, prev.batch_id == Entry.batch_id, prev.document_key == Entry.document_key,
                prev.sequence == Entry.sequence - 1, prev.stored_at.is_not(None), Archive.current_version_id == prev.version_id,
            ).correlate(Entry).exists()
        )
        rows = await db.scalars(
            selected_entries(self.tenant_id, batch_id, phase).where(
                Entry.stored_at.is_(None),
                or_(Entry.version_id.is_not(None), Entry.sequence == 1, previous_is_published),
            ).order_by(Entry.sequence, Entry.document_key).limit(limit)
        )
        return [(row.id, reference(row), row.expected) for row in rows]

    async def stage(self, manifest, root, phase, limit):
        if phase == "sample":
            preflight = await self.check(manifest, root, "sample")
            if not preflight["ok"]:
                return preflight
        async with self.sessions.begin() as db:
            batch_id = await self.batch(db, manifest, register=phase == "sample")
        if phase == "bulk":
            samples = await self.verify(manifest, "sample")
            if not samples["ok"]:
                raise HTTPException(409, "抽样档案尚未通过核对，请完成发布及索引后重新核对")
        async with self.sessions() as db:
            entries = await self.eligible(db, batch_id, phase, limit)
        imported, errors = [], []
        for entry_id, descriptor, expected in entries:
            try:
                content = await to_thread(checked_source, root, expected)
                await self.prepare(entry_id, batch_id)
                imported.append(await self.attach(entry_id, batch_id, content))
            except (HTTPException, OSError, ValueError) as exc:
                errors.append(dict(descriptor, error=exc.detail if isinstance(exc, HTTPException) else str(exc) if isinstance(exc, ValueError) else "无法读取源文件"))
        async with self.sessions() as db:
            remaining = await db.scalar(
                selected_entries(self.tenant_id, batch_id, phase).where(Entry.stored_at.is_(None)).with_only_columns(func.count(Entry.id))
            )
        return {"batch_id": batch_id, "phase": phase, "imported": imported, "errors": errors, "remaining": remaining, "ok": not errors}

    async def lock_entry(self, db, entry_id, batch_id):
        row = await db.scalar(select(Entry).where(
            Entry.tenant_id == self.tenant_id, Entry.id == entry_id, Entry.batch_id == batch_id,
        ).with_for_update())
        if row is None:
            raise HTTPException(404, "未找到源档案版本")
        return row

    async def parent(self, db, entry):
        if entry.sequence == 1:
            return None
        return await db.scalar(
            select(ArchiveVersion)
            .join(Entry, (Entry.tenant_id == ArchiveVersion.tenant_id) & (Entry.version_id == ArchiveVersion.id))
            .join(Archive, (Archive.tenant_id == ArchiveVersion.tenant_id) & (Archive.id == ArchiveVersion.archive_id))
            .where(
                Entry.tenant_id == self.tenant_id, Entry.batch_id == entry.batch_id, Entry.document_key == entry.document_key,
                Entry.sequence == entry.sequence - 1, Archive.current_version_id == ArchiveVersion.id,
            ).with_for_update(of=Archive)
        )

    async def prepare(self, entry_id, batch_id):
        # Commit the upload session before object I/O so retries reuse its key.
        async with self.sessions.begin() as db:
            archives = self.archives(db)
            await self.require_operator(archives)
            entry = await self.lock_entry(db, entry_id, batch_id)
            if entry.stored_at is not None:
                return
            await self.scope_metadata(archives, SourceVersion.model_validate(entry.expected))
            if entry.version_id is None:
                parent = await self.parent(db, entry)
                if entry.sequence > 1 and parent is None:
                    raise HTTPException(409, "请先发布前一个历史版本")
                metadata = entry.expected["metadata"]
                key = "history-migration:" + uuid4().hex
                if parent:
                    data = AppendVersionInput(**metadata, base_version_id=parent.id)
                    version = await archives.create_version(data, key, archive_id=parent.archive_id)
                else:
                    version = await archives.create_version(ArchiveVersionInput(**metadata), key)
                if version.version_no != entry.sequence:
                    raise HTTPException(409, "目标版本顺序已变化")
                entry.version_id = version.id
                await db.flush()
            else:
                version = await archives.scoped(ArchiveVersion, entry.version_id)
            await archives.resource_version(version.resource_id, "archive:edit", locked=True)
            if not await archives.authorize("archive:view", version.resource_id):
                raise HTTPException(403, "缺少迁移原件的查看授权")
            if await access_mismatches(db, self.tenant_id, version.resource_id, entry.expected, draft=True):
                raise HTTPException(409, "目标档案的查看或预览权限与迁移清单不符")
            if await archives.original(version.id) is not None:
                return
            if entry.upload_token:
                try:
                    await archives.get_upload(version.resource_id, entry.upload_token)
                    return
                except HTTPException as exc:
                    if exc.status_code != 410:
                        raise
            upload = await archives.begin_upload(version.resource_id, UploadInput(**entry.expected["original"]), "migration:" + uuid4().hex)
            entry.upload_token = upload.token

    async def attach(self, entry_id, batch_id, content):
        async with self.sessions.begin() as db:
            archives = self.archives(db)
            entry = await self.lock_entry(db, entry_id, batch_id)
            version = await archives.scoped(ArchiveVersion, entry.version_id)
            if not await archives.authorize("archive:view", version.resource_id):
                raise HTTPException(403, "缺少迁移原件的查看授权")
            if entry.stored_at is None:
                await archives.resource_version(version.resource_id, "archive:edit", locked=True)
                if await access_mismatches(db, self.tenant_id, version.resource_id, entry.expected, draft=True):
                    raise HTTPException(409, "目标档案的查看或预览权限与迁移清单不符")
                original = await archives.original(version.id)
                if original is None:
                    async def chunks():
                        yield content

                    await archives.put_upload(version.resource_id, entry.upload_token, chunks())
                    await archives.confirm_upload(version.resource_id, entry.upload_token)
                elif any(getattr(original, field) != expected for field, expected in entry.expected["original"].items()):
                    raise HTTPException(409, "目标原件与迁移清单不符")
                if entry.expected["original"]["media_type"] in SUPPORTED_TYPES:
                    await archives.start(version.resource_id, ExtractionInput())
                entry.stored_at = utcnow()
                entry.upload_token = None
                archives.audit("archive.migration.store", version.id, batch_id=batch_id, entry_id=entry.id, sha256=entry.expected["original"]["sha256"])
            return dict(reference(entry), archive_id=version.archive_id, resource_id=version.resource_id)

    async def verify(self, manifest, phase):
        async with self.sessions() as db:
            batch_id = await self.batch(db, manifest)
            entries = (await db.scalars(selected_entries(self.tenant_id, batch_id, phase).order_by(Entry.document_key, Entry.sequence))).all()
            # Materialize identifiers before the read-only session closes.
            targets = [(row.id, reference(row), row.stored_at is not None) for row in entries]
        lengths = {document.key: len(document.versions) for document in manifest.documents}
        results = []
        for entry_id, descriptor, stored in targets:
            outcome = await self.verify_entry(entry_id, lengths[descriptor["document"]])
            results.append(dict(descriptor, stored=stored, **outcome))
        selected = [document for document in manifest.documents if phase == "all" or document.sample == (phase == "sample")]
        expected_versions = sum(lengths[document.key] for document in selected)
        counts = {status: sum(row["status"] == status for row in results) for status in ("verified", "pending", "mismatch")}
        return {
            "batch_id": batch_id, "phase": phase, "expected_documents": len(selected), "expected_versions": expected_versions,
            "ledger_versions": len(results), "registered_originals": sum(row["stored"] for row in results),
            **counts, "ok": expected_versions == counts["verified"] == len(results), "entries": results,
        }

    async def verify_entry(self, entry_id, final_sequence):
        async with self.sessions() as db:
            archives = self.archives(db)
            entry = await archives.scoped(Entry, entry_id)
            if entry.version_id is None or entry.stored_at is None:
                return {"status": "pending", "issues": [{"check": "original_pending"}]}
            try:
                current = await archives.version(entry.version_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                return {"status": "mismatch", "issues": [{"check": "target_inaccessible"}]}
            version = await archives.scoped(ArchiveVersion, entry.version_id)
            issues = await self.verify_metadata(archives, entry, current, final_sequence)
            expected_original = entry.expected["original"]
            original = await archives.original(version.id)
            if original is None or any(getattr(original, field) != expected for field, expected in expected_original.items()):
                issues.append({"check": "original_metadata"})
            else:
                try:
                    await archives.verified_file(original)
                except HTTPException:
                    issues.append({"check": "stored_original_unreadable_or_changed"})
            official = current["state"] in OFFICIAL
            if current["state"] == "voided":
                issues.append({"check": "target_voided"})
            issues.extend(await access_mismatches(db, self.tenant_id, version.resource_id, entry.expected, draft=not official))
            index = await version_index(db, version) if official else None
            pending = []
            if not official:
                pending.append({"check": "publication_pending"})
            elif index is None or index.status == "queued":
                pending.append({"check": "index_pending"})
            else:
                problem, projection = await verify_index(db, index, original, entry.expected["expect_text"])
                if problem:
                    issues.append({"check": problem})
                if projection:
                    pending.append({"check": "index_projection_pending"})
            return {
                "archive_id": version.archive_id, "resource_id": version.resource_id, "sha256": expected_original["sha256"],
                "archive_state": current["state"], "index_state": index.status if index else None,
                "status": "mismatch" if issues else "pending" if pending else "verified", "issues": issues + pending,
            }

    async def verify_metadata(self, archives, entry, current, final_sequence):
        expected = ArchiveVersionInput(**entry.expected["metadata"]).model_dump()
        differences = [field for field, value in expected.items() if current[field] != value]
        campuses = (await archives.db.scalars(
            select(ResourceCampus.campus_id).where(ResourceCampus.tenant_id == self.tenant_id, ResourceCampus.resource_id == current["resource_id"])
            .order_by(ResourceCampus.campus_id)
        )).all()
        if list(campuses) != expected["campus_ids"]:
            differences.append("active_campus_scope")
        issues = [{"check": "metadata", "fields": differences}] if differences else []
        previous = await archives.db.scalar(
            select(Entry.version_id).where(
                Entry.tenant_id == self.tenant_id, Entry.batch_id == entry.batch_id, Entry.document_key == entry.document_key,
                Entry.sequence == entry.sequence - 1,
            )
        )
        if current["version_no"] != entry.sequence or current["base_version_id"] != previous or (entry.sequence > 1 and previous is None):
            issues.append({"check": "version_lineage"})
        if entry.sequence == final_sequence and current["state"] in OFFICIAL and not current["is_current"]:
            issues.append({"check": "current_version"})
        return issues


async def verify_index(db, index, original, expect_text):
    if index.status not in {"ready", "metadata_only"}:
        return "index_failed", False
    approval = await db.scalar(select(ArchiveApproval).where(
        ArchiveApproval.tenant_id == index.tenant_id, ArchiveApproval.version_id == index.version_id,
        ArchiveApproval.id == index.approval_id,
    ))
    if not approval or not original or approval.original_id != original.id or (approval.snapshot or {}).get("sha256") != original.sha256:
        return "index_original_mismatch", False
    try:
        expected = await snapshot_chunks(db, index)
    except (IndexSourceError, KeyError, TypeError, ValueError):
        return "index_approval_snapshot_invalid", False
    chunks = (await db.scalars(
        select(ArchiveKnowledgeChunk).where(ArchiveKnowledgeChunk.tenant_id == index.tenant_id, ArchiveKnowledgeChunk.index_id == index.id)
        .order_by(ArchiveKnowledgeChunk.ordinal)
    )).all()
    if len(expected) != index.chunk_count or len(chunks) != index.chunk_count or (expect_text and not chunks):
        return "index_chunk_count", False
    if (index.status == "ready") != bool(chunks) or any(
        getattr(actual, field) != getattr(source, field)
        for actual, source in zip(chunks, expected, strict=True)
        for field in CHUNK_FIELDS
    ):
        return "index_chunk_content", False
    return None, projection_enabled() and (
        index.projection != "ready" or index.projection_error or index.projected_ordinal != index.chunk_count
    )
