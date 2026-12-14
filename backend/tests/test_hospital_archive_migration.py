import os
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage

from app.api.v1.module_system.user.model import UserModel
from app.core.base_model import MappedBase
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.extraction import ArchiveExtractionService
from app.plugin.module_hospital.archive.extraction_schema import ProofreadInput
from app.plugin.module_hospital.archive.extraction_worker import claim_extraction, process_extraction
from app.plugin.module_hospital.archive.index_model import ArchiveKnowledgeChunk
from app.plugin.module_hospital.archive.index_worker import rebuild_one
from app.plugin.module_hospital.archive.migration.model import ArchiveMigrationBatch, ArchiveMigrationEntry
from app.plugin.module_hospital.archive.migration.runner import ArchiveMigration
from app.plugin.module_hospital.archive.migration.schema import MigrationManifest
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory, ArchiveObject
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.archive.storage import ArchiveStorageError
from app.plugin.module_hospital.archive.workflow import ArchiveWorkflowService
from app.plugin.module_hospital.archive.workflow_schema import ApprovalDecision, SubmitApproval, WorkflowReason
from app.plugin.module_hospital.model import Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital

OUTPUTS = Path(__file__).resolve().parents[2] / "outputs"


@pytest.mark.asyncio
async def test_sample_before_bulk_and_verify_archive_migration(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_ARCHIVE_MIGRATION_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'archive-migration.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage = MemoryStorage()
    root = tmp_path / "source"
    root.mkdir()
    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "migration_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.tenant_id == tenant, UserModel.username == "migration_admin"))
            author, reviewer, publisher, outsider = [
                UserModel(tenant_id=tenant, name=name, username="migration_" + name, password="unused")
                for name in ("author", "reviewer", "publisher", "outsider")
            ]
            db.add_all([author, reviewer, publisher, outsider])
            await db.flush()
            department = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            for user, role in ((author, "archive_contributor"), (reviewer, "archive_reviewer"), (publisher, "archive_custodian")):
                db.add(Grant(
                    tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department",
                    scope_id=department, effect="allow", max_classification=1, starts_at=utcnow(), reason="历史档案迁移样本",
                ))
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(code="LEGACY", name="历史档案"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(code="LEGACY", name="归档制度"))

        migration = ArchiveMigration(sessions, storage, tenant, author.id)
        access = [
            {"user_id": author.id, "allow": ["view", "search", "preview"]},
            {"user_id": reviewer.id, "allow": ["view", "search", "preview", "download", "print"]},
            {"user_id": outsider.id, "allow": []},
        ]

        def source_version(revision, name, content, media_type="text/plain", **changes):
            return {
                "revision": revision, "path": name,
                "original": {"sha256": sha256(content).hexdigest(), "byte_size": len(content), "media_type": media_type},
                "metadata": {
                    "title": name, "directory_id": directory, "category_id": category, "owner_dept_id": department,
                    "campus_ids": [campus], "classification": 1, "formed_on": "2014-03-20", "document_number": "档2014-42", **changes,
                },
                "expect_text": media_type != "application/octet-stream",
                "access": access,
            }

        original = b"Archive sample from 2014\nCurrent safeguard requires source verification."
        revised = b"Archive sample revised in 2016\nThe second revision has different contents."
        bulk_text = b"Another bulk archive with independently approved text."
        bulk_raw = b"Format handled by metadata-only search."
        for name, content in (("first.txt", original), ("second.txt", revised), ("bulk.txt", bulk_text), ("bulk.dat", bulk_raw)):
            (root / name).write_bytes(content)
        data = {
            "source": "legacy-vault", "batch": "accepted-inventory", "documents": [
                {"key": "A-17", "sample": True, "versions": [
                    source_version("2014a", "first.txt", original), source_version("2016b", "second.txt", revised, formed_on="2016-12-20"),
                ]},
                {"key": "B-18", "versions": [source_version("1", "bulk.txt", bulk_text)]},
                {"key": "C-19", "versions": [source_version("1", "bulk.dat", bulk_raw, "application/octet-stream")]},
            ],
        }
        manifest = MigrationManifest.model_validate(data)
        preflight = await migration.check(manifest, root, "sample")
        assert preflight["ok"] and preflight["expected_versions"] == 2
        async with sessions() as db:
            assert await db.scalar(select(func.count(ArchiveMigrationBatch.id))) == 0

        # These supplied standards exercise format detection without changing the source files.
        samples = [
            ("巡查方案.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ("山东省三级医院等级评审指标2025版.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ]
        if all((OUTPUTS / name).is_file() for name, _ in samples):
            standards = MigrationManifest.model_validate({
                "source": "standards", "batch": "preflight", "documents": [
                    {"key": str(pos), "sample": True, "versions": [source_version("1", name, (OUTPUTS / name).read_bytes(), mime)]}
                    for pos, (name, mime) in enumerate(samples, 1)
                ],
            })
            assert (await migration.check(standards, OUTPUTS, "sample"))["ok"]

        (root / "first.txt").write_bytes(b"wrong content")
        rejected = await migration.stage(manifest, root, "sample", 1)
        assert not rejected["ok"] and "SHA-256" in rejected["errors"][0]["error"]
        (root / "first.txt").write_bytes(original)
        outside = tmp_path / "external.txt"
        outside.write_bytes(bulk_text)
        (root / "outside.txt").symlink_to(outside)
        unsafe = MigrationManifest.model_validate({
            "source": "test", "batch": "symlink", "documents": [
                {"key": "outside", "sample": True, "versions": [source_version("1", "outside.txt", bulk_text)]},
            ],
        })
        assert not (await migration.check(unsafe, root, "all"))["ok"]

        write = storage.write

        async def interrupted(*args):
            await write(*args)
            raise ArchiveStorageError()

        monkeypatch.setattr(storage, "write", interrupted)
        failed = await migration.stage(manifest, root, "sample", 1)
        assert not failed["ok"] and failed["remaining"] == 2 and len(storage.objects) == 1
        async with sessions() as db:
            assert await db.scalar(select(func.count(ArchiveObject.id))) == 0
            first_version_id = await db.scalar(select(ArchiveMigrationEntry.version_id).where(ArchiveMigrationEntry.source_revision == "2014a"))
        monkeypatch.setattr(storage, "write", write)
        staged = await migration.stage(manifest, root, "sample", 1)
        assert staged["ok"] and staged["imported"][0]["version_id"] == first_version_id and len(storage.objects) == 1
        assert (await migration.stage(manifest, root, "sample", 50))["remaining"] == 1
        with pytest.raises(HTTPException, match="抽样档案尚未通过"):
            await migration.stage(manifest, root, "bulk", 1)

        async def review(staged, *, text=True):
            version_id, resource_id = staged["version_id"], staged["resource_id"]
            if text:
                await process_extraction(sessions, storage, await claim_extraction(sessions))
            async with sessions.begin() as db:
                intake = ArchiveExtractionService(db, tenant, author.id, storage)
                if text:
                    result = await intake.page(resource_id, 1)
                    await intake.save_page(resource_id, 1, ProofreadInput(
                        revision=0, fragments=[item["text"] for item in result["page"]["fragments"]], tables=[],
                    ))
                service = ArchiveWorkflowService(db, tenant, author.id, storage)
                result = await service.submit(version_id, SubmitApproval(revision=0, reviewer_id=reviewer.id))
                approval_id = result["approval"]["id"]
            async with sessions.begin() as db:
                service = ArchiveWorkflowService(db, tenant, reviewer.id, storage)
                await service.decide(approval_id, ApprovalDecision(revision=1, decision="approve", reason="核对原件及校对页"))

        async def publish(item):
            async with sessions.begin() as db:
                service = ArchiveWorkflowService(db, tenant, publisher.id, storage)
                await service.transition(item["version_id"], "publish", WorkflowReason(revision=2, reason="迁移出版核对"))
            assert await rebuild_one(sessions)

        first = staged["imported"][0]
        await review(first)
        async with sessions.begin() as db:
            wrong_grant = Grant(
                tenant_id=tenant, user_id=outsider.id, role_id=roles["archive_reviewer"], scope="department",
                scope_id=department, effect="allow", max_classification=1, starts_at=utcnow(), reason="模拟权限漂移",
            )
            db.add(wrong_grant)
            await db.flush()
            wrong_grant_id = wrong_grant.id
        with pytest.raises(HTTPException, match="权限与历史迁移清单不符"):
            await publish(first)
        async with sessions.begin() as db:
            service = ArchiveService(db, tenant, author.id)
            assert (await service.version(first_version_id))["state"] == "draft"
            (await db.get(Grant, wrong_grant_id)).revoked_at = utcnow()
        await publish(first)
        second = (await migration.stage(manifest, root, "sample", 1))["imported"][0]
        assert second["archive_id"] == first["archive_id"] and second["sequence"] == 2
        await review(second)
        await publish(second)
        samples_checked = await migration.verify(manifest, "sample")
        assert samples_checked["ok"] and samples_checked["verified"] == 2
        assert all(row["index_state"] == "ready" for row in samples_checked["entries"])

        async with sessions.begin() as db:
            chunk = await db.scalar(select(ArchiveKnowledgeChunk).where(ArchiveKnowledgeChunk.tenant_id == tenant).order_by(ArchiveKnowledgeChunk.id).limit(1))
            chunk_id, saved_content = chunk.id, chunk.content
            chunk.content = "different from the approval"
        mismatch = await migration.verify(manifest, "sample")
        assert mismatch["entries"][0]["issues"][0]["check"] == "index_chunk_content"
        with pytest.raises(HTTPException, match="抽样档案尚未通过"):
            await migration.stage(manifest, root, "bulk", 1)
        async with sessions.begin() as db:
            (await db.get(ArchiveKnowledgeChunk, chunk_id)).content = saved_content

        part = await migration.stage(manifest, root, "bulk", 1)
        assert len(part["imported"]) == 1 and part["remaining"] == 1
        await review(part["imported"][0])
        await publish(part["imported"][0])
        rest = await migration.stage(manifest, root, "bulk", 1)
        await review(rest["imported"][0], text=False)
        await publish(rest["imported"][0])
        assert (await migration.stage(manifest, root, "bulk", 1))["imported"] == []
        final = await migration.verify(manifest, "all")
        assert final["ok"] and final["expected_documents"] == 3 and final["verified"] == 4
        assert final["entries"][-1]["index_state"] == "metadata_only"
        with pytest.raises(HTTPException, match="其他迁移批次"):
            await migration.stage(MigrationManifest.model_validate(dict(data, batch="duplicate")), root, "sample", 1)

        async with sessions() as db:
            original_row = await db.scalar(select(ArchiveObject).where(ArchiveObject.version_id == first_version_id))
        storage.objects[original_row.object_key] = b"tampered"
        assert (await migration.verify(manifest, "all"))["entries"][0]["issues"][0]["check"] == "stored_original_unreadable_or_changed"
    finally:
        await engine.dispose()
