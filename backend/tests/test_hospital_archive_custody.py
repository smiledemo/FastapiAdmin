import asyncio
import os
from datetime import timedelta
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
from app.plugin.module_hospital.archive.custody import hospital_date
from app.plugin.module_hospital.archive.custody_model import ArchiveCustody
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.archive.workflow_worker import sweep_workflow
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_archive_loans_transfers_and_review_cycles(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_CUSTODY_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'custody.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    storage = MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    now = utcnow()
    today = hospital_date(now)
    validity = today + timedelta(days=3)
    next_review = today + timedelta(days=60)
    body = b"archive custody original"

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "custody_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "custody_admin"))
            writer = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="CUSTODYOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            keeper, receiver, outsider = (
                UserModel(tenant_id=tid, username=name, name=name, password="unused") for tid, name in ((tenant, "custody_keeper"), (tenant, "custody_receiver"), (other.id, "custody_outsider"))
            )
            db.add_all([keeper, receiver, outsider])
            await db.flush()
            roles = {r.code: r.id for r in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grants = [
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=owner, effect="allow", max_classification=1, reason="验收", starts_at=now)
                for user, role in ((keeper, "archive_custodian"), (receiver, "archive_custodian"), (keeper, "archive_reviewer"))
            ]
            db.add_all(grants)
            await db.flush()
            receiver_grant = grants[1].id
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="档案保管目录", code="CUSTODY"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="档案保管分类", code="CUSTODY"))
        author, custody, peer, cross = (store.headers(user, user.tenant_id) for user in (writer, keeper, receiver, outsider))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, path, headers=author, *, status=200, **kwargs):
                result = await client.request(method, "/hospital" + path, headers=headers, **kwargs)
                assert result.status_code == status, result.text
                return result.json()["data"] if status == 200 else None

            version = await call(
                "POST",
                "/archives",
                author | {"Idempotency-Key": "custody-v1"},
                json={
                    "title": "纸电档案",
                    "directory_id": directory,
                    "category_id": category,
                    "owner_dept_id": owner,
                    "classification": 0,
                    "paper_location": "旧柜 A",
                    "valid_until": validity.isoformat(),
                },
            )
            resource = f"/resources/{version['resource_id']}"
            details = f"/archive-versions/{version['id']}"
            records = details + "/custody"
            queue = "/archive-custody"
            upload = await call(
                "POST",
                resource + "/uploads",
                author | {"Idempotency-Key": "custody-u1"},
                json={
                    "sha256": sha256(body).hexdigest(),
                    "byte_size": len(body),
                    "media_type": "application/octet-stream",
                },
            )
            upload_path = resource + "/uploads/" + upload["upload_id"]
            await call("PUT", upload_path + "/content", content=body)
            await call("POST", upload_path + "/confirm")
            sent = await call("POST", details + "/submit", json={"reviewer_id": keeper.id, "revision": 0})
            await call("POST", f"/archive-approvals/{sent['approval']['id']}/decisions", custody, json={"decision": "approve", "reason": "确认", "revision": 1})
            await call("POST", details + "/publish", custody, json={"reason": "发布", "revision": 2})

            async def create(key, headers=author, status=200, **data):
                return await call("POST", records, headers | {"Idempotency-Key": key}, status=status, json={"reason": "业务核对", **data})

            async def act(row, action, headers=custody, status=200, **data):
                return await call(
                    "POST",
                    f"{queue}/{row['id']}/actions",
                    headers,
                    status=status,
                    json={"action": action, "revision": row["revision"], "note": "业务确认", **data},
                )

            loan_data = {"kind": "loan", "medium": "paper", "reviewer_id": keeper.id, "due_on": today.isoformat()}
            assert await call("GET", records, cross, status=404) is None
            assert not (await call("GET", queue, cross))["items"]
            assert {row["id"] for row in (await call("GET", records + "/reviewers"))["items"]} == {keeper.id, receiver.id}
            await create("loan-cross", cross, status=404, **loan_data)
            await create("self", custody, status=403, **loan_data)
            await create("expired", status=422, **dict(loan_data, due_on=(today - timedelta(days=1)).isoformat()))
            loan = await create("paper-one", **loan_data)
            assert (await create("paper-one", **loan_data))["id"] == loan["id"]
            await create("paper-one", status=409, **dict(loan_data, medium="electronic"))
            another = await create("paper-two", **loan_data)
            await act(loan, "approve", peer, status=404)
            approved = await act(loan, "approve")
            second_approved = await act(another, "approve")

            if postgres:
                responses = await asyncio.gather(
                    *(client.post("/hospital" + f"{queue}/{row['id']}/actions", headers=custody, json={"action": "issue", "revision": 1, "note": "发放"}) for row in (approved, second_approved))
                )
                assert sorted(result.status_code for result in responses) == [200, 409]
                issued = next(result.json()["data"] for result in responses if result.status_code == 200)
            else:
                issued = await act(approved, "issue")
                await act(second_approved, "issue", status=409)
            await act(issued, "return", author, status=404)
            await call("POST", resource + "/downloads", status=404, json={"purpose": "验收下载权限"})
            transfer_data = {"kind": "transfer", "reviewer_id": receiver.id, "destination": "新柜 B"}
            await create("forbidden-transfer", status=404, **transfer_data)
            transfer = await create("transfer", custody, **transfer_data)
            await act(transfer, "approve", peer, status=409)
            assert await sweep_workflow(sessions, now=now) == 2  # initial validity and loan due
            assert await sweep_workflow(sessions, now=now + timedelta(days=1)) == 2  # active overdue and unissued expired
            assert await sweep_workflow(sessions, now=now + timedelta(days=1)) == 0
            assert {"loan_due", "loan_overdue", "loan_expired"} <= {item["kind"] for item in await call("GET", "/archive-notifications")}
            assert (await act(issued, "return", peer))["closed_by"] == receiver.id

            assert (await act(transfer, "approve", peer))["status"] == "completed"
            assert (await call("GET", records, custody))["paper_location"] == "新柜 B"
            assert (await call("GET", details))["paper_location"] == "旧柜 A"
            assert (await call("GET", details))["original"]["sha256"] == sha256(body).hexdigest()

            overdue = await call("GET", queue, custody, params={"mode": "reviews"})
            assert [entry["version_id"] for entry in overdue["items"]] == [version["id"]]
            assert not (await call("GET", queue, params={"mode": "reviews"}))["items"]
            review_data = {"kind": "review", "reviewer_id": receiver.id}
            review = await create("review", custody, **review_data)
            await create("review-duplicate", custody, status=409, **review_data)
            async with sessions.begin() as db:
                grant = await db.get(Grant, receiver_grant)
                grant.revoked_at = utcnow()
            await act(review, "approve", peer, status=404)
            assert not (await call("GET", queue, peer))["items"]
            async with sessions.begin() as db:
                grant = await db.get(Grant, receiver_grant)
                grant.revoked_at = None
            await act(review, "approve", peer, status=422, outcome="retain", next_review_on=validity.isoformat())
            done = await act(review, "approve", peer, outcome="replace", next_review_on=next_review.isoformat())
            assert done["review_outcome"] == "replace"
            assert not (await call("GET", queue, custody, params={"mode": "reviews"}))["items"]
            page = await call("GET", records, custody)
            assert page["review_due_on"] == next_review.isoformat() and not page["can_review"]
            assert (await call("GET", details))["valid_until"] == validity.isoformat()
            assert await sweep_workflow(sessions, now=now + timedelta(days=32)) == 1
            assert await sweep_workflow(sessions, now=now + timedelta(days=32)) == 0

            void_loan = await create("void-loan", **dict(loan_data, due_on=(today + timedelta(days=4)).isoformat()))
            void_loan = await act(await act(void_loan, "approve"), "issue")
            electronic = await create("void-electronic", **dict(loan_data, medium="electronic"))
            await act(await act(electronic, "approve"), "issue")
            await call("POST", resource + "/downloads", status=404, json={"purpose": "验收电子借阅权限"})
            await call("POST", details + "/void", custody, json={"reason": "撤销利用", "revision": 3})
            await call("GET", details, status=404)
            await call("GET", records, custody, status=404)
            assert not (await call("GET", queue))["items"]
            recovery = (await call("GET", queue, peer))["items"]
            assert [row["id"] for row in recovery] == [void_loan["id"]] and recovery[0]["title"] is None
            assert (await act(recovery[0], "return", peer))["status"] == "completed"
            assert not (await call("GET", queue, peer))["items"]
            async with sessions.begin() as db:
                audit = await db.scalar(select(Audit).where(Audit.tenant_id == tenant, Audit.action == "archive.custody.return", Audit.target_id == void_loan["id"]))
                assert audit.actor_id == receiver.id and audit.details["version_id"] == version["id"]
                assert (await db.get(ArchiveCustody, electronic["id"])).status == "cancelled"
    finally:
        await engine.dispose()
