from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.cleanup import cleanup_expired
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.files import DOWNLOAD, PREVIEW, ArchiveFileService, upload_key
from app.plugin.module_hospital.archive.model import ArchiveObject, ArchiveUpload
from app.plugin.module_hospital.archive.schema import ArchiveVersionInput, CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import StoredBytes
from app.plugin.module_hospital.model import Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


class MemoryStorage:
    bucket = "fake-private-bucket"

    def __init__(self):
        self.objects = {}

    async def read(self, key, *, limit, version_id=None):
        content = self.objects.get(key)
        return StoredBytes(content[: limit + 1], "1") if content is not None else None

    async def write(self, key, content, media_type):
        assert key not in self.objects
        self.objects[key] = content
        return "1"

    async def remove(self, key, *, version_id=None):
        self.objects.pop(key, None)


class StorageProbe:
    def __init__(self, adapter):
        self.adapter = adapter
        self.on_read = None

    @property
    def bucket(self):
        return self.adapter.bucket

    async def read(self, key, *, limit, version_id=None):
        stored = await self.adapter.read(key, limit=limit, version_id=version_id)
        if self.on_read:
            callback, self.on_read = self.on_read, None
            await callback()
        return stored

    async def write(self, *args):
        return await self.adapter.write(*args)

    async def remove(self, *args, **kwargs):
        return await self.adapter.remove(*args, **kwargs)


@pytest.mark.asyncio
async def test_archive_file_authorization_and_storage(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'files.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = StorageProbe(MemoryStorage())
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = session_store = SessionStore()
    writer = PdfWriter()
    writer.add_blank_page(400, 300)
    output = BytesIO()
    writer.write(output)
    original = output.getvalue()
    derivative = b"%PDF-1.7 test trusted watermarked derivative"

    try:
        async with engine.begin() as connection:
            tables = [t for t in MappedBase.metadata.tables.values() if t.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant_id = await initialize_hospital(db, DEMO_CODE, "file_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "file_admin"))
            staff = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            other = TenantModel(code="FILEOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            outsider = UserModel(tenant_id=other.id, username="file_other", name="外院超管", password="unused", is_superuser=True)
            colleague = UserModel(tenant_id=tenant_id, username="file_review", name="档案员", password="unused")
            db.add_all([outsider, colleague])
            await db.flush()
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            reviewer_role = await db.scalar(select(HospitalRole.id).where(HospitalRole.code == "archive_reviewer", HospitalRole.tenant_id == tenant_id))
            db.add(
                Grant(
                    tenant_id=tenant_id,
                    user_id=colleague.id,
                    role_id=reviewer_role,
                    scope="department",
                    scope_id=owner,
                    effect="allow",
                    max_classification=1,
                    reason="联调授权",
                    starts_at=utcnow(),
                )
            )
            catalog = ArchiveService(db, tenant_id, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="制度目录", code="POLICY"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="制度", code="RULE"))
            writer = ArchiveService(db, tenant_id, staff.id)
            data = ArchiveVersionInput(title="测试文件", directory_id=directory, category_id=category, owner_dept_id=owner)
            version = await writer.create_version(data, "file-version")
            expired_version = await writer.create_version(data, "expired-file-version")

        staff_auth = session_store.headers(staff, tenant_id)
        review_auth = session_store.headers(colleague, tenant_id)
        other_auth = session_store.headers(outsider, other.id)
        resource_id = version.resource_id
        endpoint = f"/hospital/resources/{resource_id}"
        description = {"byte_size": len(original), "sha256": sha256(original).hexdigest(), "media_type": "application/pdf"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            begin = await client.post(endpoint + "/uploads", headers=staff_auth | {"Idempotency-Key": "file-1"}, json=description)
            assert begin.status_code == 200, begin.text
            token = begin.json()["data"]["upload_id"]
            upload = f"{endpoint}/uploads/{token}"
            assert (await client.put(upload + "/content", headers=other_auth, content=original)).status_code == 404
            assert (await client.put(upload + "/content", headers=review_auth, content=original)).status_code == 404
            assert (await client.post(upload + "/confirm", headers=staff_auth)).status_code == 409
            assert (await client.put(upload + "/content", headers=staff_auth, content=original + b"x")).status_code == 413
            assert (await client.put(upload + "/content", headers=staff_auth, content=b"x" * len(original))).status_code == 422
            assert (await client.put(upload + "/content", headers=staff_auth, content=original)).status_code == 200
            assert (await client.put(upload + "/content", headers=staff_auth, content=original)).status_code == 200
            confirmed = await client.post(upload + "/confirm", headers=staff_auth)
            assert confirmed.status_code == 200, confirmed.text
            result = confirmed.json()["data"]
            assert set(result) == {"id", "version_id", "resource_id"}
            assert (await client.post(upload + "/confirm", headers=staff_auth)).json()["data"] == result
            assert (await client.get(endpoint + "/preview", headers=staff_auth)).status_code == 200
            assert (await client.get(endpoint + "/preview", headers=other_auth)).status_code == 404

            async with sessions.begin() as db:
                writer = ArchiveFileService(db, tenant_id, staff.id, storage)
                assert await writer.read_original_for_processing(resource_id) == (original, "application/pdf")
                with pytest.raises(HTTPException) as forbidden:
                    await writer.register_rendition(resource_id, PREVIEW, original, "application/pdf", expires_at=datetime.now(UTC) + timedelta(hours=1))
                assert forbidden.value.status_code == 422
                await writer.register_rendition(resource_id, PREVIEW, derivative, "application/pdf", expires_at=datetime.now(UTC) + timedelta(hours=1))
                await db.execute(update(Resource).where(Resource.id == resource_id).values(state="published"))
                reviewer = ArchiveFileService(db, tenant_id, colleague.id, storage)
                assert await reviewer.read_original_for_rendition(resource_id, DOWNLOAD) == (original, "application/pdf")
                await reviewer.register_rendition(resource_id, DOWNLOAD, derivative, "application/pdf", expires_at=datetime.now(UTC) + timedelta(hours=1))

            preview = await client.get(endpoint + "/preview", headers=staff_auth)
            assert preview.content not in {derivative, original}
            assert PdfReader(BytesIO(preview.content)).metadata.get("/ArchiveTrace") == preview.headers["X-Archive-Trace"]
            assert preview.headers["Cache-Control"] == "private, no-store"
            assert preview.headers["Content-Disposition"].startswith("inline")
            assert (await client.get(endpoint + "/preview", headers=review_auth)).status_code == 200
            assert (await client.post(endpoint + "/downloads", headers=staff_auth, json={"purpose": "联调"})).status_code == 404
            download = await client.post(endpoint + "/downloads", headers=review_auth, json={"purpose": "联调"})
            assert download.content not in {derivative, original} and download.headers["Content-Disposition"].startswith("attachment")
            assert "location" not in download.headers

            async def revoke_after_storage_read():
                async with sessions.begin() as db:
                    await db.execute(update(Grant).where(Grant.user_id == staff.id).values(revoked_at=utcnow()))

            expired_endpoint = f"/hospital/resources/{expired_version.resource_id}/uploads"
            pending = await client.post(expired_endpoint, headers=staff_auth | {"Idempotency-Key": "to-expire"}, json=description)
            pending_token = pending.json()["data"]["upload_id"]
            pending_path = f"{expired_endpoint}/{pending_token}"
            assert (await client.put(pending_path + "/content", headers=staff_auth, content=original)).status_code == 200
            async with sessions.begin() as db:
                session = await db.scalar(select(ArchiveUpload).where(ArchiveUpload.token == pending_token))
                session.expires_at = utcnow() - timedelta(seconds=1)
                pending_key = upload_key(session)
            assert (await client.post(pending_path + "/confirm", headers=staff_auth)).status_code == 410
            async with sessions.begin() as db:
                assert await cleanup_expired(db, storage) == 1
                confirmed_original = await db.get(ArchiveObject, result["id"])
                assert await storage.read(pending_key, limit=len(original)) is None
                assert (await storage.read(confirmed_original.object_key, limit=len(original))).content == original

            storage.on_read = revoke_after_storage_read
            assert (await client.get(endpoint + "/preview", headers=staff_auth)).status_code == 404
            async with sessions() as db:
                access = ArchiveFileService(db, tenant_id, staff.id, storage)
                with pytest.raises(HTTPException) as worker_denied:
                    await access.read_original_for_processing(resource_id)
                assert worker_denied.value.status_code == 404
    finally:
        await engine.dispose()
