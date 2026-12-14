import os
from hashlib import sha256

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_extraction import native_pdf
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.index_model import ArchiveIndex, ArchiveKnowledgeChunk
from app.plugin.module_hospital.archive.index_projection import COLLECTION, MilvusArchiveProjection, lexical_vector, projection_enabled
from app.plugin.module_hospital.archive.index_worker import backfill_indexes, project_one, rebuild_one
from app.plugin.module_hospital.archive.model import Archive, ArchiveExtraction, ArchiveProofread
from app.plugin.module_hospital.archive.schema import ArchiveVersionInput, CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage
from app.plugin.module_hospital.model import Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


class MemoryProjection:
    def __init__(self):
        self.records = {}
        self.fail_next = False

    def remove(self, tenant, version):
        self.records.pop((tenant, version), None)

    def upsert(self, tenant, version, approval, rows):
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("simulated projection outage")
        self.records.setdefault((tenant, version), {}).update({key: approval for key, _ in rows})


@pytest.mark.asyncio
async def test_search_approved_snapshot_filters_revocation_and_projection(tmp_path, monkeypatch):
    database = os.environ.get("HOSPITAL_INDEX_TEST_DATABASE_URL")
    engine = create_async_engine(database or f"sqlite+aiosqlite:///{tmp_path / 'search.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = S3Storage() if database else MemoryStorage()
    projection = MilvusArchiveProjection() if database and projection_enabled() else MemoryProjection()
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    raw = native_pdf()
    now = utcnow()

    try:
        async with engine.begin() as connection:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "index_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "index_admin"))
            writer = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            other = TenantModel(code="INDEXOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            reviewer, custodian, reader, outsider = (
                UserModel(tenant_id=tid, username=name, name=name, password="unused")
                for tid, name in ((tenant, "index_reviewer"), (tenant, "index_custodian"), (tenant, "index_reader"), (other.id, "index_other"))
            )
            db.add_all([reviewer, custodian, reader, outsider])
            db.add_all(
                [
                    HospitalRole(tenant_id=tenant, code="index_view_only", name="查看", actions=["archive:view"]),
                    HospitalRole(tenant_id=tenant, code="index_search_only", name="检索", actions=["archive:search"]),
                ]
            )
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grants = [
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=owner, effect="allow", max_classification=classification, reason="验收", starts_at=now)
                for user, role, classification in (
                    (reviewer, "archive_reviewer", 1),
                    (custodian, "archive_custodian", 1),
                    (reader, "index_view_only", 0),
                    (reader, "index_search_only", 0),
                )
            ]
            db.add_all(grants)
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="制度目录", code="INDEX"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="科室制度", code="INDEX"))
            await db.flush()
            search_grant = grants[-1].id
        auth, review, publish, view, cross = (store.headers(user, user.tenant_id) for user in (writer, reviewer, custodian, reader, outsider))
        fields = {
            "title": "门诊流程",
            "directory_id": directory,
            "category_id": category,
            "owner_dept_id": owner,
            "campus_ids": [campus],
            "classification": 0,
            "document_number": "ZD-26-20",
            "valid_from": "2026-01-01",
            "valid_until": "2028-01-01",
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def search(q="", *, headers=auth, **filters):
                response = await client.post("/hospital/archives/search", headers=headers, json=dict(filters, q=q))
                assert response.status_code == 200, response.text
                assert response.headers["cache-control"] == "private, no-store"
                return response.json()["data"]

            async def put_file(resource, data, kind):
                key = f"file-{resource}"
                opened = await client.post(
                    resource + "/uploads",
                    headers=auth | {"Idempotency-Key": key},
                    json={
                        "sha256": sha256(data).hexdigest(),
                        "byte_size": len(data),
                        "media_type": kind,
                    },
                )
                assert opened.status_code == 200, opened.text
                upload = resource + "/uploads/" + opened.json()["data"]["upload_id"]
                assert (await client.put(upload + "/content", headers=auth, content=data)).status_code == 200
                completed = await client.post(upload + "/confirm", headers=auth)
                assert completed.status_code == 200, completed.text
                return completed.json()["data"]["id"]

            async def publish_version(version_id):
                target = f"/hospital/archive-versions/{version_id}"
                submitted = await client.post(target + "/submit", headers=auth, json={"revision": 0, "reviewer_id": reviewer.id})
                assert submitted.status_code == 200, submitted.text
                approval_id = submitted.json()["data"]["approval"]["id"]
                decision = await client.post(
                    f"/hospital/archive-approvals/{approval_id}/decisions",
                    headers=review,
                    json={
                        "revision": 1,
                        "reason": "确认校对",
                        "decision": "approve",
                    },
                )
                assert decision.status_code == 200, decision.text
                final = await client.post(target + "/publish", headers=publish, json={"revision": 2, "reason": "发布"})
                assert final.status_code == 200, final.text
                return approval_id

            first = (await client.post("/hospital/archives", headers=auth | {"Idempotency-Key": "search-1"}, json=fields)).json()["data"]
            resource = f"/hospital/resources/{first['resource_id']}"
            original = await put_file(resource, raw, "application/pdf")
            async with sessions.begin() as db:
                job = ArchiveExtraction(
                    tenant_id=tenant,
                    version_id=first["id"],
                    original_id=original,
                    requested_by=writer.id,
                    status="ready",
                    attempt=1,
                    claims=1,
                    updated_at=now,
                    result={"page_count": 2, "pages": [{"number": n, "label": f"第 {n} 页", "fragments": [{"text": "机器专用串"}], "tables": [], "warnings": []} for n in (1, 2)]},
                )
                db.add(job)
                await db.flush()
                extraction_id = job.id
            approved_contents = [
                {"fragments": ["正式门诊流程复核摘要"], "tables": [[["护理", "查对用药"]]], "supplement": "应急预案"},
                {"fragments": ["档案进入复核归档运行"], "tables": [], "supplement": "追加证据"},
            ]
            for number, body in enumerate(approved_contents, 1):
                saved = await client.put(f"{resource}/extraction/pages/{number}", headers=auth, json=dict(body, revision=0))
                assert saved.status_code == 200, saved.text
            assert not (await search("门诊"))["items"]
            approved = await publish_version(first["id"])
            status = f"/hospital/archive-versions/{first['id']}/index"
            assert (await client.get(status, headers=auth)).json()["data"]["status"] == "queued"
            assert (await search("制度目录 ZD-26", mode="metadata"))["items"][0]["id"] == first["id"]
            assert not (await search("查对用药"))["items"]
            async with sessions.begin() as db:
                # A later revision would not be in the fixed approval snapshot.
                db.add(
                    ArchiveProofread(
                        tenant_id=tenant,
                        extraction_id=extraction_id,
                        page_number=1,
                        revision=2,
                        editor_id=writer.id,
                        reviewed_at=now,
                        content={"fragments": ["未批准串"], "tables": [], "supplement": "", "note": ""},
                    )
                )
            assert await rebuild_one(sessions)
            assert not await rebuild_one(sessions)
            async with sessions.begin() as db:
                # Newer confidential metadata must not crowd an authorized result off the first page.
                service = ArchiveService(db, tenant, writer.id)
                for number in range(26):
                    version = await service.create_version(ArchiveVersionInput(**fields), f"hidden-{number}")
                    restricted = await db.get(Resource, version.resource_id)
                    restricted.state = "published"
                    restricted.classification = 2
                    (await db.get(Archive, version.archive_id)).current_version_id = version.id
            scoped = await search("门诊", headers=view)
            assert [item["id"] for item in scoped["items"]] == [first["id"]] and not scoped["has_more"]
            assert not (await search("机器专用串"))["items"]
            assert not (await search("未批准串"))["items"]
            assert not (await search("%"))["items"]
            assert not (await search("门诊", headers=cross))["items"]
            found = (await search("门诊 查对用药", campus_id=campus, department_id=owner, classification=0, active_on="2027-01-01"))["items"]
            assert len(found) == 1 and found[0]["hit"]["review_revision"] == 1
            table_hit = (await search("查对用药", mode="body"))["items"][0]["hit"]
            assert (await search("查对用药 追加证据", mode="body"))["items"][0]["id"] == first["id"]
            assert table_hit["section"] == "table:1" and table_hit["review_revision"] == 1
            key = table_hit["chunk_key"]
            viewpoint = f"/hospital/archive-knowledge-chunks/{key}"
            chunk = (await client.get(viewpoint, headers=view)).json()["data"]
            assert chunk["approval_id"] == approved and chunk["version_id"] == first["id"] and chunk["page_number"] == 1
            assert chunk["content"] == "护理 │ 查对用药"
            assert (await client.get(viewpoint, headers=cross)).status_code == 404
            assert not (await search("查对用药", mode="metadata"))["items"]
            assert not (await search("门诊", active_on="2029-01-01"))["items"]
            options = (await client.get("/hospital/archives/search/options", headers=view)).json()["data"]
            assert [row["id"] for row in options["campuses"]] == [campus]
            if isinstance(projection, MemoryProjection):
                projection.fail_next = True
                assert await project_one(sessions, projection)
                assert not await project_one(sessions, projection)
                assert (await search("查对用药"))["items"]
                async with sessions.begin() as db:
                    await db.execute(update(ArchiveIndex).where(ArchiveIndex.version_id == first["id"]).values(retry_at=utcnow()))
            assert await project_one(sessions, projection)
            assert not await project_one(sessions, projection)
            if isinstance(projection, MilvusArchiveProjection):
                milvus = projection.client
                ids = milvus.search(
                    COLLECTION,
                    data=[lexical_vector("查对用药", tenant)],
                    anns_field="keyword_vector",
                    filter=f"tenant_id == {tenant} and version_id == {first['id']}",
                    output_fields=["chunk_key"],
                    limit=10,
                )[0]
                assert key in {result.get("chunk_key") or result.get("id") for result in ids}
                assert "content" not in {field["name"] for field in milvus.describe_collection(COLLECTION)["fields"]}
            else:
                assert projection.records[(tenant, first["id"])][key] == approved

            async with sessions.begin() as db:
                await db.execute(update(Grant).where(Grant.id == search_grant).values(revoked_at=utcnow()))
            assert not (await search("门诊", headers=view))["items"]
            assert (await client.get(viewpoint, headers=view)).status_code == 404
            assert (await client.get(f"/hospital/archive-versions/{first['id']}", headers=view)).status_code == 200
            assert not (await client.get("/hospital/archives/search/options", headers=view)).json()["data"]["campuses"]
            assert (await client.get(viewpoint, headers=auth)).status_code == 200
            assert (await client.post(status + "/rebuild", headers=auth)).status_code == 404
            assert (await client.post(status + "/rebuild", headers=publish)).status_code == 200
            assert (await client.get(viewpoint, headers=auth)).status_code == 404
            assert await rebuild_one(sessions)
            assert (await client.get(viewpoint, headers=auth)).status_code == 200

            second = (
                await client.post(
                    f"/hospital/archives/{first['archive_id']}/versions", headers=auth | {"Idempotency-Key": "search-2"}, json=dict(fields, title="门诊正式替代版本", base_version_id=first["id"])
                )
            ).json()["data"]
            await put_file(f"/hospital/resources/{second['resource_id']}", b"\0data", "application/octet-stream")
            await publish_version(second["id"])
            async with sessions.begin() as db:
                # A version published before 1.7 is picked up by backfill.
                item = await db.scalar(select(ArchiveIndex).where(ArchiveIndex.version_id == second["id"]))
                await db.delete(item)
            assert await backfill_indexes(sessions) == 1
            assert await rebuild_one(sessions)
            assert (await client.get(f"/hospital/archive-versions/{second['id']}/index", headers=auth)).json()["data"]["status"] == "metadata_only"
            assert [item["id"] for item in (await search("门诊"))["items"]] == [second["id"]]
            assert [item["id"] for item in (await search("查对用药", current_only=False))["items"]] == [first["id"]]

            response = await client.post(f"/hospital/archive-versions/{first['id']}/void", headers=publish, json={"revision": 3, "reason": "终止历史版利用"})
            assert response.status_code == 200, response.text
            assert (await client.get(viewpoint, headers=auth)).status_code == 404
            assert not (await search("查对用药", current_only=False))["items"]
            while await project_one(sessions, projection):
                pass
            if isinstance(projection, MilvusArchiveProjection):
                assert not projection.client.query(COLLECTION, filter=f"tenant_id == {tenant} and version_id == {first['id']}", output_fields=["chunk_key"])
            else:
                assert (tenant, first["id"]) not in projection.records
            async with sessions.begin() as db:
                index = await db.scalar(select(ArchiveIndex).where(ArchiveIndex.version_id == first["id"]))
                assert index.status == "withdrawn" and index.projection == "removed"
                assert await db.scalar(select(func.count()).select_from(ArchiveKnowledgeChunk).where(ArchiveKnowledgeChunk.index_id == index.id)) == 0
    finally:
        if isinstance(projection, MilvusArchiveProjection):
            projection.close()
        await engine.dispose()
