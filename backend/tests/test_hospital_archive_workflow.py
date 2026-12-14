import asyncio
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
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
from app.plugin.module_hospital.archive.files import DOWNLOAD, PREVIEW, ArchiveFileService
from app.plugin.module_hospital.archive.model import Archive, ArchiveApproval, ArchiveExtraction, ArchiveObject
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage, StoredBytes
from app.plugin.module_hospital.archive.workflow_worker import sweep_workflow
from app.plugin.module_hospital.model import Grant, GrantRequest, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


class StorageProbe:
    def __init__(self, storage):
        self.storage = storage
        self.corrupt_key = None

    @property
    def bucket(self):
        return self.storage.bucket

    async def read(self, key, **options):
        result = await self.storage.read(key, **options)
        if result and key == self.corrupt_key:
            return StoredBytes(b"x" * len(result.content), result.version_id)
        return result

    async def write(self, *args):
        return await self.storage.write(*args)

    async def remove(self, *args, **kwargs):
        await self.storage.remove(*args, **kwargs)


@pytest.mark.asyncio
async def test_workflow_approval_publication_archival_void_and_notifications(tmp_path, monkeypatch):
    database = os.environ.get("HOSPITAL_WORKFLOW_TEST_DATABASE_URL")
    engine = create_async_engine(database or f"sqlite+aiosqlite:///{tmp_path / 'workflow.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = StorageProbe(S3Storage() if database else MemoryStorage())
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    review_reason = "核对提交材料"
    raw = native_pdf()
    now = utcnow()

    async def upload(client, version, headers, key, data=raw, media_type="application/pdf"):
        resource = f"/hospital/resources/{version['resource_id']}"
        metadata = {"sha256": sha256(data).hexdigest(), "byte_size": len(data), "media_type": media_type}
        session = (await client.post(resource + "/uploads", headers=headers | {"Idempotency-Key": key}, json=metadata)).json()["data"]
        target = resource + "/uploads/" + session["upload_id"]
        assert (await client.put(target + "/content", headers=headers, content=data)).status_code == 200
        response = await client.post(target + "/confirm", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["data"]["id"], resource

    try:
        async with engine.begin() as connection:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "flow_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "flow_admin"))
            writer = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="FLOWOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            reviewer, peer, custodian = [
                UserModel(tenant_id=tenant, username=key, name=name, password="unused") for key, name in (("flow_reviewer", "审核员"), ("flow_peer", "其他审核员"), ("flow_custodian", "发布归档员"))
            ]
            outsider = UserModel(tenant_id=other.id, username="flow_other", name="外院人员", password="unused")
            db.add_all([reviewer, peer, custodian, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            db.add_all(
                [
                    Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=owner, effect="allow", max_classification=1, reason="验收", starts_at=now)
                    for user, role in ((reviewer, "archive_reviewer"), (peer, "archive_reviewer"), (custodian, "archive_custodian"))
                ]
            )
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="审批目录", code="FLOW"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="审批分类", code="FLOW"))

        writer_auth, review_auth, peer_auth, custodian_auth = [store.headers(user, tenant) for user in (writer, reviewer, peer, custodian)]
        other_auth = store.headers(outsider, other.id)
        draft = {"title": "归档流程验收", "directory_id": directory, "category_id": category, "owner_dept_id": owner}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            v1 = (await client.post("/hospital/archives", headers=writer_auth | {"Idempotency-Key": "draft1"}, json=draft)).json()["data"]
            base = f"/hospital/archive-versions/{v1['id']}"
            workflow = base + "/workflow"
            submit = base + "/submit"
            form = {"reviewer_id": reviewer.id, "revision": 0}
            inbox = "/hospital/archives/approval-inbox"
            notifications = "/hospital/archive-notifications"
            assert (await client.post(submit, headers=writer_auth, json=form)).status_code == 409
            assert (await client.get(base + "/reviewers", headers=other_auth)).status_code == 404
            candidates = (await client.get(base + "/reviewers", headers=writer_auth, params={"keyword": "审核员"})).json()["data"]["items"]
            assert {item["id"] for item in candidates} == {reviewer.id, peer.id}
            original_id, resource = await upload(client, v1, writer_auth, "file1")
            assert (await client.post(submit, headers=writer_auth, json=form)).status_code == 409
            async with sessions.begin() as db:
                original = await db.get(ArchiveObject, original_id)
                original_key = original.object_key
                db.add(
                    ArchiveExtraction(
                        tenant_id=tenant,
                        version_id=v1["id"],
                        original_id=original_id,
                        requested_by=writer.id,
                        status="ready",
                        attempt=1,
                        claims=1,
                        updated_at=now,
                        result={"page_count": 2, "pages": [{"number": page, "label": f"第 {page} 页", "fragments": [{"text": "原文"}], "warnings": []} for page in (1, 2)]},
                    )
                )
            proof = {"revision": 0, "fragments": ["核对后的文档"], "tables": []}
            assert (await client.put(resource + "/extraction/pages/1", headers=writer_auth, json=proof)).status_code == 200
            assert (await client.post(submit, headers=writer_auth, json=form)).status_code == 409
            assert (await client.put(resource + "/extraction/pages/2", headers=writer_auth, json=proof)).status_code == 200
            assert (await client.post(submit, headers=writer_auth, json=dict(form, reviewer_id=writer.id))).status_code == 403
            assert (await client.post(submit, headers=writer_auth, json=dict(form, reviewer_id=outsider.id))).status_code == 422

            async def send():
                return await client.post(submit, headers=writer_auth, json=form)

            if database:
                first, replay = await asyncio.gather(send(), send())
                assert sorted((first.status_code, replay.status_code)) == [200, 409]
                if replay.status_code == 200:
                    first = replay
            else:
                first = await send()
                assert (await send()).status_code == 409
            assert first.status_code == 200, first.text
            state = first.json()["data"]
            first_id = state["approval"]["id"]
            assert state["state"] == "pending_review"
            assert (await client.put(resource + "/extraction/pages/2", headers=writer_auth, json=proof)).status_code == 409
            review_page = (await client.get(resource + "/extraction/pages/2", headers=review_auth)).json()["data"]
            assert not review_page["can_review"] and review_page["review"]["fragments"] == proof["fragments"]
            assert (await client.get(resource + "/extraction/pages/2", headers=peer_auth)).status_code == 404
            decision = f"/hospital/archive-approvals/{first_id}/decisions"
            proposal = {"revision": state["revision"], "decision": "approve", "reason": review_reason}
            assert (await client.post(decision, headers=peer_auth, json=proposal)).status_code == 403
            assert len((await client.get(inbox, headers=review_auth)).json()["data"]) == 1
            due = datetime.fromisoformat(state["approval"]["due_at"]).replace(tzinfo=None)
            if database:
                counters = await asyncio.gather(*(sweep_workflow(sessions, now=due - timedelta(hours=4)) for _ in range(2)))
                assert sum(counters) == 1
            else:
                assert await sweep_workflow(sessions, now=due - timedelta(hours=4)) == 1
            assert await sweep_workflow(sessions, now=due - timedelta(hours=3)) == 0
            notices = (await client.get(notifications, headers=review_auth)).json()["data"]
            assert {item["kind"] for item in notices} == {"submitted", "review_due"}
            notice_url = f"{notifications}/{notices[0]['id']}/read"
            assert (await client.post(notice_url, headers=peer_auth)).status_code == 404
            read = (await client.post(notice_url, headers=review_auth)).json()["data"]
            assert (await client.post(notice_url, headers=review_auth)).json()["data"] == read

            async with sessions.begin() as db:
                await db.execute(update(Grant).where(Grant.user_id == reviewer.id).values(revoked_at=utcnow()))
            assert (await client.post(decision, headers=review_auth, json=proposal)).status_code == 404
            assert (await client.get(inbox, headers=review_auth)).json()["data"] == []
            redacted = (await client.get(notifications, headers=review_auth)).json()["data"]
            assert all(item["title"] is None and item["version_id"] is None for item in redacted)
            async with sessions.begin() as db:
                await db.execute(update(Grant).where(Grant.user_id == reviewer.id).values(revoked_at=None))

            assert await sweep_workflow(sessions, now=due + timedelta(minutes=1)) == 1
            assert (await client.post(decision, headers=review_auth, json=proposal)).status_code == 409
            state = (await client.get(workflow, headers=writer_auth)).json()["data"]
            assert state["approval"]["status"] == "expired" and state["state"] == "draft"

            async def resubmit(current):
                response = await client.post(submit, headers=writer_auth, json=dict(form, revision=current["revision"]))
                assert response.status_code == 200, response.text
                return response.json()["data"]

            async def decide(current, action, owner_headers):
                path = f"/hospital/archive-approvals/{current['approval']['id']}/decisions"
                response = await client.post(path, headers=owner_headers, json={"revision": current["revision"], "decision": action, "reason": review_reason})
                assert response.status_code == 200, response.text
                return response.json()["data"]

            state = await decide(await resubmit(state), "return", review_auth)
            state = await decide(await resubmit(state), "withdraw", writer_auth)
            state = await decide(await resubmit(state), "approve", review_auth)
            assert state["state"] == "approved"
            history = (await client.get(base + "/approvals", headers=writer_auth)).json()["data"]
            assert history[0]["snapshot"]["proofread"] == [[1, 1], [2, 1]]
            assert history[0]["snapshot"]["sha256"] == sha256(raw).hexdigest()
            assert [item["status"] for item in history] == [
                "approved",
                "withdrawn",
                "returned",
                "expired",
            ]

            async def change(path, action, revision, headers=custodian_auth):
                return await client.post(path + "/" + action, headers=headers, json={"revision": revision, "reason": review_reason})

            assert (await change(base, "publish", state["revision"], review_auth)).status_code == 404
            storage.corrupt_key = original_key
            assert (await change(base, "publish", state["revision"])).status_code == 409
            storage.corrupt_key = None
            published = (await change(base, "publish", state["revision"])).json()["data"]
            assert published["state"] == "published" and published["is_current"]
            archived = (await change(base, "archive", published["revision"])).json()["data"]
            assert archived["state"] == "archived" and archived["is_current"]
            assert (await client.get(base, headers=writer_auth)).json()["data"]["can_append"]

            today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
            response = await client.post(
                f"/hospital/archives/{v1['archive_id']}/versions",
                headers=writer_auth | {"Idempotency-Key": "draft2"},
                json=dict(draft, base_version_id=v1["id"], valid_until=(today + timedelta(days=2)).isoformat()),
            )
            assert response.status_code == 200, response.text
            v2 = response.json()["data"]
            base2 = f"/hospital/archive-versions/{v2['id']}"
            original2, resource2 = await upload(client, v2, writer_auth, "file2", b"\0\x01opaque", "application/octet-stream")
            approved2 = await decide((await client.post(base2 + "/submit", headers=writer_auth, json=form)).json()["data"], "approve", review_auth)
            published2 = (await change(base2, "publish", approved2["revision"])).json()["data"]
            assert published2["is_current"] and not (await client.get(base, headers=writer_auth)).json()["data"]["is_current"]
            assert await sweep_workflow(sessions, now=utcnow()) == 1
            assert await sweep_workflow(sessions, now=utcnow()) == 0
            assert await sweep_workflow(sessions, now=utcnow() + timedelta(days=4)) == 1
            assert {"validity_due", "validity_expired"} <= {item["kind"] for item in (await client.get(notifications, headers=writer_auth)).json()["data"]}

            async with sessions.begin() as db:
                expires_at = datetime.now(UTC) + timedelta(hours=1)
                file_service = ArchiveFileService(db, tenant, reviewer.id, storage)
                await file_service.register_rendition(v2["resource_id"], PREVIEW, raw + b" preview", "application/pdf", expires_at=expires_at)
                await file_service.register_rendition(v2["resource_id"], DOWNLOAD, raw + b" download", "application/pdf", expires_at=expires_at)
                db.add(
                    GrantRequest(
                        tenant_id=tenant,
                        user_id=writer.id,
                        resource_id=v2["resource_id"],
                        action=DOWNLOAD,
                        reason="验收",
                        status="pending",
                        created_at=utcnow(),
                        ends_at=utcnow() + timedelta(hours=1),
                    )
                )
            # An unsupported file type must fail closed even when a historical derivative exists.
            assert (await client.get(resource + "/preview", headers=review_auth)).status_code == 200
            assert (await client.get(resource2 + "/preview", headers=review_auth)).status_code == 409
            assert (await client.post(resource2 + "/downloads", headers=review_auth, json={"purpose": "核验"})).status_code == 409
            voided = (await change(base2, "void", published2["revision"])).json()["data"]
            assert voided["state"] == "voided" and not voided["is_current"]
            assert (await client.get(base2, headers=writer_auth)).status_code == 404
            assert (await client.get(resource2 + "/preview", headers=review_auth)).status_code == 404
            assert (await client.post(resource2 + "/downloads", headers=review_auth, json={"purpose": "核验"})).status_code == 404
            async with sessions.begin() as db:
                assert (await db.get(Archive, v1["archive_id"])).current_version_id is None
                request = await db.scalar(select(GrantRequest).where(GrantRequest.resource_id == v2["resource_id"]))
                assert request.status == "invalidated"
                original = await db.get(ArchiveObject, original2)
                assert (await storage.read(original.object_key, limit=original.byte_size)).content == b"\0\x01opaque"
            restored = (await change(base, "publish", archived["revision"])).json()["data"]
            assert restored["state"] == "archived" and restored["is_current"]

            v3 = (await client.post("/hospital/archives", headers=writer_auth | {"Idempotency-Key": "draft3"}, json=draft)).json()["data"]
            await upload(client, v3, writer_auth, "file3", b"\0\x02opaque", "application/octet-stream")
            base3 = f"/hospital/archive-versions/{v3['id']}"
            pending = (await client.post(base3 + "/submit", headers=writer_auth, json=form)).json()["data"]
            assert (await change(base3, "void", pending["revision"])).json()["data"]["approval"]["status"] == "invalidated"
            assert (await client.get(inbox, headers=review_auth)).json()["data"] == []
            async with sessions.begin() as db:
                assert (await db.get(ArchiveApproval, pending["approval"]["id"])).status == "invalidated"
    finally:
        await engine.dispose()
