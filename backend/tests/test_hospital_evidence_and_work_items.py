import asyncio
import os
from datetime import UTC, timedelta
from hashlib import sha256

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.core.middlewares import CorrelationIdMiddleware
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.index_model import ArchiveIndex, ArchiveKnowledgeChunk
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.controller import FoundationRouter
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_evidence_work_items_and_filtered_audit(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_EVIDENCE_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'evidence.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.include_router(FoundationRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    storage = MemoryStorage()
    now = utcnow()
    chunk_key = "b" * 40

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "evidence_admin", "evidence_auditor", demo=True, passwords={})
            users = {u.username: u for u in await db.scalars(select(UserModel).where(UserModel.tenant_id == tenant))}
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            outsider_tenant = TenantModel(code="EVIDENCEOTHER", name="另一医院")
            db.add(outsider_tenant)
            await db.flush()
            reviewer, outsider = (UserModel(tenant_id=tid, username=name, name=name, password="unused") for tid, name in ((tenant, "evidence_reviewer"), (outsider_tenant.id, "evidence_outsider")))
            db.add_all([reviewer, outsider])
            await db.flush()
            roles = {r.code: r.id for r in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            db.add_all(
                [
                    Grant(tenant_id=tenant, user_id=reviewer.id, role_id=roles[code], scope="department", scope_id=owner, effect="allow", max_classification=1, reason="验收", starts_at=now)
                    for code in ("archive_reviewer", "archive_custodian")
                ]
            )
            db.add(Audit(tenant_id=outsider_tenant.id, actor_id=outsider.id, action="evidence.confirm", target_id=1, details={"other": True}, occurred_at=now))
            catalog = ArchiveService(db, tenant, users["evidence_admin"].id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="证据目录", code="EVIDENCE"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="证据分类", code="EVIDENCE"))

        writer, audit, admin, review, cross = (store.headers(user, user.tenant_id) for user in (users["hospital_demo_staff"], users["evidence_auditor"], users["evidence_admin"], reviewer, outsider))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, path, headers=writer, *, status=200, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=headers, **kwargs)
                assert response.status_code == status, response.text
                return response.json()["data"] if status == 200 else None

            async def draft(title):
                return await call(
                    "POST",
                    "/archives",
                    writer | {"Idempotency-Key": title.encode().hex()},
                    json={"title": title, "directory_id": directory, "category_id": category, "owner_dept_id": owner, "classification": 0},
                )

            async def upload(version, body):
                route = f"/resources/{version['resource_id']}/uploads"
                session = await call(
                    "POST",
                    route,
                    writer | {"Idempotency-Key": "evidence-file"},
                    json={
                        "sha256": sha256(body).hexdigest(),
                        "byte_size": len(body),
                        "media_type": "application/octet-stream",
                    },
                )
                route += "/" + session["upload_id"]
                await call("PUT", route + "/content", content=body)
                await call("POST", route + "/confirm")

            async def submit(version_path):
                result = await call("POST", version_path + "/submit", json={"revision": 0, "reviewer_id": reviewer.id})
                return result["approval"]["id"]

            async def decide(path, revision):
                return await call("POST", path, review, json={"action": "approve", "revision": revision, "reason": "已核对"})

            source = await draft("证据原档")
            target = await draft("待审核材料")
            source_path = f"/archive-versions/{source['id']}"
            target_path = f"/archive-versions/{target['id']}"
            await upload(source, b"source file")
            await upload(target, b"target file")
            source_approval = await submit(source_path)
            await decide(f"/work-items/{source_approval}/actions", 1)
            await call("POST", source_path + "/publish", review, json={"revision": 2, "reason": "发布"})
            async with sessions.begin() as db:
                index = await db.scalar(select(ArchiveIndex).where(ArchiveIndex.version_id == source["id"]))
                index.status = "ready"
                index.chunk_count = 1
                db.add(
                    ArchiveKnowledgeChunk(
                        tenant_id=tenant,
                        index_id=index.id,
                        ordinal=1,
                        chunk_key=chunk_key,
                        page_number=1,
                        page_label="第 1 页",
                        review_revision=2,
                        section="body",
                        start_offset=0,
                        end_offset=4,
                        content="档案正文",
                        normalized="档案正文",
                    )
                )

            body = {
                "target_kind": "archive",
                "target_id": target["id"],
                "target_revision": 0,
                "source_version_id": source["id"],
                "chunk_key": chunk_key,
                "reason": "关联工作要求",
            }
            evidence_path = "/evidence-references"
            request_headers = writer | {"Idempotency-Key": "evidence-chunk"}
            await call("POST", evidence_path, cross | {"Idempotency-Key": "cross"}, status=404, json=body)
            await call("POST", evidence_path, request_headers, status=422, json=dict(body, source_version_id=target["id"], chunk_key=None))
            reference = await call("POST", evidence_path, request_headers, json=body)
            assert reference["source"]["approval_id"] == source_approval
            assert reference["source"]["location"]["review_revision"] == 2
            assert (await call("POST", evidence_path, request_headers, json=body))["id"] == reference["id"]
            await call("POST", evidence_path, request_headers, status=409, json=dict(body, reason="不同理由"))
            await call("POST", evidence_path, writer | {"Idempotency-Key": "evidence-whole"}, json=dict(body, chunk_key=None))
            detail = f"{evidence_path}/{reference['id']}"
            await call("GET", detail, cross, status=404)
            assert (await call("GET", detail, review))["can_review"]
            confirm = detail + "/confirm"
            decision = {"decision": "confirm", "target_revision": 0}
            await call("POST", confirm, writer, status=404, json=decision)
            if postgres:
                responses = await asyncio.gather(*(client.post("/hospital" + confirm, headers=review, json=decision) for _ in range(2)))
                assert [r.status_code for r in responses] == [200, 200]
                assert responses[0].json()["data"]["reviewed_at"] == responses[1].json()["data"]["reviewed_at"]
            assert (await call("POST", confirm, review, json=decision))["status"] == "confirmed"

            await call("POST", confirm, review, status=409, json=dict(decision, decision="discard"))

            work_id = await submit(target_path)
            work = f"/work-items/{work_id}/actions"
            inbox = await call("GET", "/work-items", review, params={"status": "open"})
            assert [row["id"] for row in inbox["items"]] == [work_id]
            await call("POST", work, cross, status=404, json={"action": "start", "revision": 1})
            await call("POST", work, review, status=409, json={"action": "start", "revision": 0})
            started = await call("POST", work, review, json={"action": "start", "revision": 1})
            assert started["status"] == "in_progress"
            assert (await call("POST", work, review, json={"action": "start", "revision": 1}))["started_at"] == started["started_at"]
            await call("POST", work, review, status=404, json={"action": "remind", "revision": 1})
            if postgres:
                responses = await asyncio.gather(*(client.post("/hospital" + work, headers=writer, json={"action": "remind", "revision": 1}) for _ in range(2)))
                assert [r.status_code for r in responses] == [200, 200]
                assert responses[0].json()["data"]["reminded_at"] == responses[1].json()["data"]["reminded_at"]
            reminded = await call("POST", work, json={"action": "remind", "revision": 1})
            assert (await call("POST", work, json={"action": "remind", "revision": 1}))["reminded_at"] == reminded["reminded_at"]
            notices = await call("GET", "/archive-notifications", review)
            assert sum(entry["kind"] == "review_reminded" for entry in notices) == 1

            filters = {"target_kind": "archive", "target_id": target["id"]}
            page = await call("GET", evidence_path, review, params=filters)
            assert [item["id"] for item in page["items"]] == [reference["id"]]
            workflow = await call("GET", target_path + "/approvals", review)
            assert workflow[0]["snapshot"]["evidence_reference_ids"] == [reference["id"]]

            if postgres:
                responses = await asyncio.gather(*(client.post("/hospital" + work, headers=review, json={"action": "approve", "revision": 1, "reason": "已核对"}) for _ in range(2)))
                assert sorted(r.status_code for r in responses) == [200, 409]
            else:
                await decide(work, 1)
            assert not (await call("GET", "/work-items", review))["items"]
            rows = await call("GET", "/work-items", review, params={"status": "completed"})
            assert work_id in {item["id"] for item in rows["items"]}
            await call("POST", target_path + "/publish", review, json={"revision": 2, "reason": "发布"})

            async with sessions.begin() as db:
                deny = Grant(
                    tenant_id=tenant,
                    user_id=reviewer.id,
                    role_id=roles["archive_reviewer"],
                    scope="resource",
                    scope_id=source["resource_id"],
                    effect="deny",
                    max_classification=2,
                    reason="撤权",
                    starts_at=now,
                )
                db.add(deny)
                await db.flush()
                source_deny_id = deny.id
            hidden = await call("GET", detail, review)
            assert hidden["source"] is None and hidden["reason"] is None
            await call("POST", confirm, review, status=404, json=decision)
            async with sessions.begin() as db:
                deny = await db.get(Grant, source_deny_id)
                deny.scope_id = target["resource_id"]
            await call("GET", detail, review, status=404)
            await call("GET", evidence_path, review, status=404, params=filters)
            await call("POST", source_path + "/void", review, json={"revision": 3, "reason": "作废"})
            assert (await call("GET", detail))["source"] is None
            await call("POST", evidence_path, request_headers, status=404, json=body)

            audit_path = "/foundation/audit"
            query = {
                "action": "evidence.confirm",
                "target_id": reference["id"],
                "actor_id": reviewer.id,
                "from_at": (now - timedelta(minutes=1)).replace(tzinfo=UTC).isoformat(),
                "until_at": (now + timedelta(hours=1)).replace(tzinfo=UTC).isoformat(),
            }
            for viewer in (admin, writer, cross):
                await call("GET", audit_path, viewer, status=403, params=query)
            rows = await call("GET", audit_path, audit, params=query)
            assert len(rows) == 1 and rows[0]["details"]["source_approval_id"] == source_approval
            assert rows[0]["details"]["request_id"]
            assert len(await call("GET", audit_path, audit, params={"action": "evidence.confirm"})) == 1
            assert not await call("GET", audit_path, audit, params=dict(query, offset=1))
            await call("GET", audit_path, audit, status=422, params=dict(query, until_at=query["from_at"]))
    finally:
        await engine.dispose()
