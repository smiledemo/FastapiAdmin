import asyncio
import os
from datetime import date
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
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.disposition import retention_date
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory, ArchiveObject
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.assessment.review_model import AssessmentEvent
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def test_anniversary_uses_end_of_february_and_excludes_unknown_periods():
    assert retention_date(date(2024, 2, 29), 1, False) == date(2025, 2, 28)
    assert retention_date(date(2024, 2, 29), 4, False) == date(2028, 2, 29)
    assert retention_date(date(2024, 2, 29), 100000, False) is None
    assert retention_date(None, 1, False) is None
    assert retention_date(date(2024, 1, 1), None, True) is None


@pytest.mark.asyncio
async def test_disposition_hold_transfer_and_destruction_approval(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_DISPOSAL_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'disposal.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.state.redis = store = SessionStore()
    storage = MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    handle_exception(app)
    payload = b"archive disposition fixture"
    checksum = sha256(payload).hexdigest()

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant_id = await initialize_hospital(db, DEMO_CODE, "disposal_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "disposal_admin"))
            writer = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant_id, Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="DISPOSALOTHER", name="外院")
            db.add(other)
            await db.flush()
            keeper, reviewer, foreign = [
                UserModel(tenant_id=tenant, username=name, name=name, password="unused")
                for tenant, name in ((tenant_id, "disposal_keeper"), (tenant_id, "disposal_reviewer"), (other.id, "disposal_foreign"))
            ]
            db.add_all([keeper, reviewer, foreign])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant_id))}
            reviewer_grant = Grant(
                tenant_id=tenant_id, user_id=reviewer.id, role_id=roles["archive_custodian"], scope="department",
                scope_id=owner, effect="allow", max_classification=1, reason="测试", starts_at=utcnow(),
            )
            db.add(reviewer_grant)
            for user, role in ((keeper, "archive_custodian"), (keeper, "archive_reviewer"), (keeper, "archive_manifest_exporter")):
                db.add(Grant(tenant_id=tenant_id, user_id=user.id, role_id=roles[role], scope="department",
                             scope_id=owner, effect="allow", max_classification=1, reason="测试", starts_at=utcnow()))
            catalog = ArchiveService(db, tenant_id, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(code="DISPOSAL", name="处置档案"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(code="DISPOSAL", name="保管年限"))
            reviewer_grant_id = reviewer_grant.id

        author, manager, peer, outsider = (store.headers(person, person.tenant_id) for person in (writer, keeper, reviewer, foreign))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ledger = "/archive-dispositions"

            async def call(method, path, headers=manager, *, status=200, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=headers, **kwargs)
                assert response.status_code == status, response.text
                if status != 200:
                    return None
                return response if path.endswith("/manifest") else response.json()["data"]

            def version_path(row):
                return f"/archive-versions/{row['id']}"

            async def register(key, *, archive=True, base=None, **metadata):
                data = {"title": key, "directory_id": directory, "category_id": category, "owner_dept_id": owner,
                        "classification": 0, "formed_on": "2010-02-28", "retention_years": 5, **metadata}
                path = "/archives"
                if base:
                    path = f"/archives/{base['archive_id']}/versions"
                    data["base_version_id"] = base["id"]
                request_key = sha256(key.encode()).hexdigest()
                row = await call("POST", path, author | {"Idempotency-Key": request_key}, json=data)
                if not archive:
                    return row
                upload = await call("POST", f"/resources/{row['resource_id']}/uploads", author | {"Idempotency-Key": request_key},
                                    json={"sha256": checksum, "byte_size": len(payload), "media_type": "application/octet-stream"})
                upload_path = f"/resources/{row['resource_id']}/uploads/{upload['upload_id']}"
                await call("PUT", upload_path + "/content", author, content=payload)
                await call("POST", upload_path + "/confirm", author)
                detail = version_path(row)
                sent = await call("POST", detail + "/submit", author, json={"reviewer_id": keeper.id, "revision": 0})
                await call("POST", f"/archive-approvals/{sent['approval']['id']}/decisions",
                           json={"decision": "approve", "revision": 1, "reason": "确认"})
                await call("POST", detail + "/publish", json={"revision": 2, "reason": "发布"})
                await call("POST", detail + "/archive", json={"revision": 3, "reason": "归档"})
                return row

            async def submit(row, key, kind, *, status=200, **values):
                data = {"kind": kind, "reviewer_id": reviewer.id, "reason": "核对", "basis": "依据-1", **values}
                return await call("POST", version_path(row) + "/disposition", manager | {"Idempotency-Key": key}, status=status, json=data)

            async def act(record, action, headers=peer, *, status=200):
                return await call("POST", f"{ledger}/{record['id']}/actions", headers, status=status,
                                  json={"action": action, "revision": record["revision"], "note": "凭据-7"})

            source = await register("=到期原件", paper_location="旧库 A")
            later = await register("永久归档", base=source, retention_years=None, retention_permanent=True)
            protected = await register("已引用档案")
            future = await register("保管期限未到", formed_on="2025-01-01", retention_years=80)
            draft = await register("引用草稿", archive=False)
            original_details = await call("GET", version_path(source))
            assert original_details["can_dispose"]
            assert not (await call("GET", version_path(source), author))["can_dispose"]
            await call("GET", version_path(source) + "/disposition", outsider, status=404)
            assert await call("GET", ledger, outsider) == {"items": [], "has_more": False}
            assert {item["version_id"] for item in (await call("GET", ledger))["items"]} == {source["id"], protected["id"]}
            assert (await call("GET", ledger, params={"version_id": future["id"]}))["items"] == []
            manifest = await call("POST", ledger + "/manifest", json={"purpose": "核对到期清单"})
            assert manifest.headers["cache-control"] == "private, no-store"
            assert "'=到期原件" in manifest.content.decode("utf-8-sig")
            await call("POST", ledger + "/manifest", outsider, status=403, json={"purpose": "核对到期清单"})
            await call("POST", ledger + "/manifest", peer, status=403, json={"purpose": "核对到期清单"})
            due = {"policy_due_on": "2015-02-28"}
            await submit(source, "policy-early", "destroy", status=409, policy_due_on="2015-02-27")
            await submit(later, "permanent", "destroy", status=409, **due)
            await submit(future, "future", "destroy", status=409, **due)
            await submit(source, "same", "destroy", status=403, reviewer_id=keeper.id, **due)

            # A disposition hold applies across immutable versions and may coexist with a different case.
            hold = await submit(later, "hold-child", "hold", basis="INV-1")
            second = await submit(source, "hold-base", "hold", basis="INV-2")
            await submit(source, "already-held", "hold", status=409, basis="INV-1")
            assert (await call("GET", version_path(source) + "/disposition"))["is_held"]
            await call("POST", version_path(source) + "/void", status=409, json={"reason": "不可作废", "revision": 4})
            await submit(source, "blocked", "destroy", status=409, **due)
            await act(hold, "release", manager, status=409)
            await act(hold, "release")
            await submit(source, "still-held", "transfer", status=409, destination="中心库")
            await act(second, "release")

            transfer = await submit(source, "transfer", "transfer", destination="中心库", paper_destination="新库 B")
            assert (await submit(source, "transfer", "transfer", destination="中心库", paper_destination="新库 B"))["id"] == transfer["id"]
            await act(transfer, "approve", manager, status=409)
            transfer = await act(transfer, "approve")
            await act(transfer, "complete", manager, status=409)
            assert (await act(transfer, "complete"))["snapshot"]["sha256"] == checksum
            details = await call("GET", version_path(source) + "/disposition")
            assert details["paper_location"] == "新库 B" and details["custodian"] == "中心库"
            assert (await call("GET", version_path(source)))["owner_dept_id"] == owner

            # Protect a frozen dossier's source even when it is stored inside an event snapshot.
            async with sessions.begin() as db:
                db.add(AssessmentEvent(tenant_id=tenant_id, target_kind="dossier", target_id=700, revision=1, action="supplement",
                                       actor_id=keeper.id, reason="冻结补充取证", snapshot={"source_version_id": protected["id"]}, created_at=utcnow()))
            assert (await call("GET", version_path(protected) + "/disposition"))["is_protected"]
            await submit(protected, "protected", "destroy", status=409, **due)

            candidate = await submit(source, "destroy", "destroy", **due)
            notifications = await call("GET", "/archive-notifications", peer)
            assert any(row["target_kind"] == "archive_disposition" and row["target_id"] == candidate["id"] for row in notifications)
            archive_reference = {"target_kind": "archive", "target_id": draft["id"], "target_revision": 0,
                                 "source_version_id": source["id"], "reason": "核对归档版本"}
            if postgres:
                async with sessions.begin() as db:
                    await db.execute(select(Resource.id).where(Resource.id == source["resource_id"]).with_for_update())
                    await call("POST", "/evidence-references", author | {"Idempotency-Key": "during-disposition"},
                               status=409, json=archive_reference)
            approved = await act(candidate, "approve")
            await call("POST", "/evidence-references", author | {"Idempotency-Key": "after-disposition"},
                       status=409, json=archive_reference)
            late_hold = await submit(source, "late-hold", "hold", basis="INV-3")
            await act(approved, "complete", manager, status=409)
            await act(late_hold, "release")
            async with sessions.begin() as db:
                grant = await db.get(Grant, reviewer_grant_id)
                grant.revoked_at = utcnow()
            await act(approved, "complete", manager, status=409)
            async with sessions.begin() as db:
                grant = await db.get(Grant, reviewer_grant_id)
                grant.revoked_at = None
            if postgres:
                responses = await asyncio.gather(*(
                    client.post("/hospital" + f"{ledger}/{approved['id']}/actions", headers=manager,
                                json={"action": "complete", "revision": 1, "note": "签署销毁凭据"}) for _ in range(2)
                ))
                assert sorted(response.status_code for response in responses) == [200, 409]
            else:
                assert (await act(approved, "complete", manager))["status"] == "completed"
            await call("GET", version_path(source), author, status=404)
            assert (await call("GET", version_path(later), author))["is_current"]
            closed = await call("GET", ledger, params={"mode": "closed", "version_id": source["id"]})
            assert any(row["kind"] == "destroy" and row["status"] == "completed" and row["snapshot"]["sha256"] == checksum for row in closed["items"])
            await call("GET", ledger, author, status=404, params={"mode": "closed", "version_id": source["id"]})

        async with sessions() as db:
            original = await db.scalar(select(ArchiveObject).where(ArchiveObject.version_id == source["id"]))
            assert (await storage.read(original.object_key, limit=original.byte_size)).content == payload
            actions = set(await db.scalars(select(Audit.action).where(Audit.tenant_id == tenant_id)))
            assert {"archive.disposition.complete", "archive.disposition.release", "archive.disposition.manifest"} <= actions
    finally:
        await engine.dispose()
