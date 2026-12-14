import asyncio
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import HospitalAccessService, utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter
from app.plugin.module_hospital.archive.model import Archive, ArchiveCategory, ArchiveObject
from app.plugin.module_hospital.archive.schema import ConfirmedOriginal
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.model import Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_archive_catalog_version_and_original(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'archive.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    try:
        async with engine.begin() as connection:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant_id = await initialize_hospital(db, DEMO_CODE, "archive_admin", demo=True, passwords={})
            users = {row.username: row for row in await db.scalars(select(UserModel))}
            resources = {row.key: row for row in await db.scalars(select(Resource))}
            campuses = {row.code: row.id for row in await db.scalars(select(Campus))}
            archived_roles = {row.code: row.id for row in await db.scalars(select(HospitalRole))}
            other = TenantModel(code="HOSPOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            outsider = UserModel(tenant_id=other.id, username="archive_other", name="另一院人员", password="unused", is_superuser=True)
            foreign_category = ArchiveCategory(tenant_id=other.id, code="FOREIGN", name="另一院分类")
            viewer = UserModel(tenant_id=tenant_id, username="east_editor", name="东院区人员", password="unused")
            db.add_all([outsider, foreign_category, viewer])
            await db.flush()
            db.add(
                Grant(
                    tenant_id=tenant_id,
                    user_id=viewer.id,
                    role_id=archived_roles["archive_contributor"],
                    scope="campus",
                    scope_id=campuses["EAST"],
                    effect="allow",
                    max_classification=1,
                    reason="东院区范围验证",
                    starts_at=utcnow(),
                )
            )

        staff = users["hospital_demo_staff"]
        admin = users["archive_admin"]
        owner = resources["demo-cardio-v1"].owner_dept_id
        emergency = resources["demo-emergency-v1"].owner_dept_id
        app = FastAPI()
        handle_exception(app)
        app.include_router(ArchiveRouter, prefix="/hospital")
        app.state.redis = store = SessionStore()
        staff_auth = store.headers(staff, tenant_id)
        admin_auth = store.headers(admin, tenant_id)
        viewer_auth = store.headers(viewer, tenant_id)
        other_auth = store.headers(outsider, other.id)
        base = "/hospital"

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            directory_input = {"code": "QUALITY", "name": "医疗质量"}
            assert (await client.post(f"{base}/archives/directories", headers=staff_auth, json=directory_input)).status_code == 403
            directory = await client.post(f"{base}/archives/directories", headers=admin_auth, json=directory_input)
            assert directory.status_code == 200, directory.text
            directory_id = directory.json()["data"]["id"]
            child = await client.post(
                f"{base}/archives/directories",
                headers=admin_auth,
                json={"code": "POLICY", "name": "制度", "parent_id": directory_id},
            )
            assert child.status_code == 200
            category = await client.post(f"{base}/archives/categories", headers=admin_auth, json={"code": "RULE", "name": "制度文件"})
            assert category.status_code == 200
            category_id = category.json()["data"]["id"]
            directories = await client.get(f"{base}/archives/directories", headers=staff_auth)
            assert directories.json()["data"][1]["parent_id"] == directory_id

            data = {
                "title": "心内科医疗质量制度",
                "directory_id": child.json()["data"]["id"],
                "category_id": category_id,
                "owner_dept_id": owner,
                "campus_ids": [campuses["MAIN"], campuses["EAST"], campuses["MAIN"]],
                "classification": 1,
                "responsible_user_id": admin.id,
                "retention_years": 10,
                "formed_on": "2026-11-25",
                "valid_from": "2026-12-01",
                "valid_until": "2028-12-01",
                "document_number": "质管〔2026〕01号",
                "paper_location": "A-01",
            }
            key = {"Idempotency-Key": "initial-draft"}
            post_headers = staff_auth | key
            endpoint = f"{base}/archives"
            for invalid, status in [
                ({"owner_dept_id": emergency}, 403),
                ({"category_id": foreign_category.id}, 404),
                ({"classification": 2}, 403),
                ({"valid_until": "2025-01-01"}, 422),
            ]:
                result = await client.post(endpoint, headers=post_headers, json=data | invalid)
                assert result.status_code == status, result.text

            if engine.dialect.name == "postgresql":
                created, replay = await asyncio.gather(
                    client.post(endpoint, headers=post_headers, json=data),
                    client.post(endpoint, headers=post_headers, json=data),
                )
            else:
                created = await client.post(endpoint, headers=post_headers, json=data)
                replay = await client.post(endpoint, headers=post_headers, json=data)
            assert created.status_code == replay.status_code == 200, (created.text, replay.text)
            version = created.json()["data"]
            assert replay.json()["data"] == version
            assert (await client.post(endpoint, headers=post_headers, json=data | {"title": "另一请求"})).status_code == 409
            detail_path = f"{base}/archive-versions/{version['id']}"
            history_path = f"{base}/archives/{version['archive_id']}/versions"
            assert (await client.get(detail_path, headers=other_auth)).status_code == 404
            assert (await client.get(history_path, headers=other_auth)).json()["data"] == []
            assert (await client.get(detail_path, headers=viewer_auth)).status_code == 200

            appended = await client.post(
                history_path,
                headers=staff_auth | {"Idempotency-Key": "version-2"},
                json=data | {"base_version_id": version["id"], "title": "心内科医疗质量制度修订", "retention_years": None, "retention_permanent": True},
            )
            assert appended.status_code == 200, appended.text
            latest = appended.json()["data"]
            history = (await client.get(history_path, headers=staff_auth)).json()["data"]
            assert [item["version_no"] for item in history] == [2, 1]
            assert history[0]["base_version_id"] == version["id"]
            assert history[0]["retention_permanent"] is True
            assert history[1]["title"] == data["title"]
            assert history[1]["owner_dept_id"] == owner and history[1]["created_by"] == staff.id
            assert set(history[1]["campus_ids"]) == {campuses["MAIN"], campuses["EAST"]}
            if engine.dialect.name == "postgresql":
                revisions = await asyncio.gather(
                    *(
                        client.post(
                            history_path,
                            headers=staff_auth | {"Idempotency-Key": f"parallel-{branch}"},
                            json=data | {"base_version_id": latest["id"], "title": f"并发修订 {branch}"},
                        )
                        for branch in range(2)
                    )
                )
                assert all(response.status_code == 200 for response in revisions)
                assert sorted(response.json()["data"]["version_no"] for response in revisions) == [3, 4]

            original = ConfirmedOriginal(
                bucket="hospital-private",
                object_key=uuid4().hex,
                storage_version="1",
                sha256="AB" * 32,
                byte_size=120,
                media_type="application/pdf",
            )
            async with sessions.begin() as db:
                writer = ArchiveService(db, tenant_id, staff.id)
                object_id = await writer.register_original(version["id"], original)
                assert await writer.register_original(version["id"], original) == object_id
                with pytest.raises(HTTPException) as replace_error:
                    await writer.register_original(version["id"], original.model_copy(update={"byte_size": 50}))
                assert replace_error.value.status_code == 409
                await db.execute(update(Resource).where(Resource.id.in_([version["resource_id"], latest["resource_id"]])).values(state="published"))
                with pytest.raises(HTTPException) as published_error:
                    await writer.register_original(latest["id"], original.model_copy(update={"object_key": "new-object"}))
                assert published_error.value.status_code == 409
                assert await db.scalar(select(func.count()).select_from(Archive)) == 1
                assert await db.scalar(select(func.count()).select_from(ArchiveObject)) == 1
                db.add(
                    Grant(
                        tenant_id=tenant_id,
                        user_id=viewer.id,
                        role_id=archived_roles["archive_contributor"],
                        scope="campus",
                        scope_id=campuses["MAIN"],
                        effect="deny",
                        max_classification=0,
                        reason="多院区禁止验证",
                        starts_at=utcnow(),
                    )
                )

            async with sessions() as db:
                access = HospitalAccessService(db, tenant_id, viewer.id)
                assert not await access.batch_authorize("archive:view", [version["resource_id"], resources["demo-cardio-v1"].id])
            assert (await client.get(detail_path, headers=viewer_auth)).status_code == 404
            stored = (await client.get(detail_path, headers=staff_auth)).json()["data"]["original"]
            assert stored == {"sha256": "ab" * 32, "byte_size": 120, "media_type": "application/pdf"}
            assert (await client.get(history_path, headers=viewer_auth)).json()["data"] == []
    finally:
        await engine.dispose()
