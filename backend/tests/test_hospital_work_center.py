import asyncio
import os
from datetime import datetime, timedelta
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
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.archive.workflow_worker import sweep_workflow
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_unified_work_responsibilities_escalation_and_notice_receipts(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_WORK_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'work.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = MemoryStorage()
    app = FastAPI()
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    handle_exception(app)
    now = utcnow()

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "work_admin", demo=True, passwords={})
            staff = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            admin = await db.scalar(select(UserModel).where(UserModel.username == "work_admin"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="WORKOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            reviewer, alternate, collaborator1, collaborator2, outsider = (
                UserModel(tenant_id=tid, username=name, name=name, password="unused")
                for tid, name in ((tenant, "work_review"), (tenant, "work_alternate"), (tenant, "work_peer1"), (tenant, "work_peer2"), (other.id, "work_other"))
            )
            db.add_all([reviewer, alternate, collaborator1, collaborator2, outsider])
            await db.flush()
            roles = {role.code: role.id for role in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grants = [
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=owner, max_classification=1, effect="allow", reason="验收", starts_at=now)
                for user, role in (
                    (staff, "archive_reviewer"),
                    (reviewer, "archive_reviewer"),
                    (reviewer, "archive_custodian"),
                    (alternate, "archive_reviewer"),
                    (alternate, "archive_custodian"),
                    (alternate, "archive_watermark_approver"),
                    (collaborator1, "archive_contributor"),
                    (collaborator2, "archive_contributor"),
                )
            ]
            db.add_all(grants)
            await db.flush()
            alternate_approval_grant = grants[3].id
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(code="WORK", name="任务目录"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(code="WORK", name="任务分类"))

        owner_auth, review_auth, alt_auth, peer1, peer2, cross = (store.headers(user, user.tenant_id) for user in (staff, reviewer, alternate, collaborator1, collaborator2, outsider))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, path, auth=owner_auth, *, status=200, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=auth, **kwargs)
                assert response.status_code == status, response.text
                return response.json()["data"] if status == 200 else None

            async def make_draft(key):
                version = await call(
                    "POST",
                    "/archives",
                    owner_auth | {"Idempotency-Key": key.encode().hex()},
                    json={
                        "title": key,
                        "directory_id": directory,
                        "category_id": category,
                        "owner_dept_id": owner,
                        "classification": 0,
                    },
                )
                resource = f"/resources/{version['resource_id']}"
                original = b"workflow source"
                upload = await call(
                    "POST",
                    resource + "/uploads",
                    owner_auth | {"Idempotency-Key": "original"},
                    json={
                        "sha256": sha256(original).hexdigest(),
                        "byte_size": len(original),
                        "media_type": "application/octet-stream",
                    },
                )
                endpoint = resource + "/uploads/" + upload["upload_id"]
                await call("PUT", endpoint + "/content", content=original)
                await call("POST", endpoint + "/confirm")
                return f"/archive-versions/{version['id']}", resource

            published, resource = await make_draft("正式版本")
            state = await call("POST", published + "/submit", json={"revision": 0, "reviewer_id": reviewer.id})
            await call("POST", f"/archive-approvals/{state['approval']['id']}/decisions", review_auth, json={"revision": 1, "reason": "审核", "decision": "approve"})
            await call("POST", published + "/publish", review_auth, json={"revision": 2, "reason": "发布"})
            custody = await call(
                "POST",
                published + "/custody",
                owner_auth | {"Idempotency-Key": "loan"},
                json={
                    "kind": "loan",
                    "reviewer_id": alternate.id,
                    "medium": "electronic",
                    "reason": "借阅",
                    "due_on": (hospital_date(now) + timedelta(days=10)).isoformat(),
                },
            )
            exemption = await call(
                "POST",
                resource + "/watermark-exemptions",
                owner_auth | {"Idempotency-Key": "watermark"},
                json={
                    "reviewer_id": alternate.id,
                    "purpose": "复核使用",
                },
            )
            target, _ = await make_draft("协同版本")
            options = await call("GET", target + "/reviewers", params={"role": "collaborator"})
            assert {person["id"] for person in options["items"]} == {collaborator1.id, collaborator2.id}
            assignment = {"revision": 0, "reviewer_id": reviewer.id, "substitute_id": alternate.id, "collaborator_ids": [collaborator1.id, collaborator2.id]}
            await call("POST", target + "/submit", status=422, json=dict(assignment, substitute_id=outsider.id))
            await call("POST", target + "/submit", status=422, json=dict(assignment, collaborator_ids=[collaborator1.id, collaborator1.id]))
            status = await call("POST", target + "/submit", json=assignment)
            item_id = status["approval"]["id"]
            item = f"/work-items/{item_id}/actions"
            decision = f"/archive-approvals/{item_id}/decisions"

            async def items(auth, **params):
                return (await call("GET", "/work-items", auth, params=params))["items"]

            async def action(auth, label, revision, *, status=200):
                return await call("POST", item, auth, status=status, json={"action": label, "revision": revision, "reason": "业务核对"})

            assert {row["kind"] for row in await items(alt_auth)} == {"custody", "watermark_exemption"}
            assert [row["work_id"] for row in await items(alt_auth, kind="custody")] == [f"custody:{custody['id']}"]
            focused_custody = await call("GET", published + "/custody", alt_auth, params={"record_id": custody["id"]})
            assert [row["id"] for row in focused_custody["items"]] == [custody["id"]]
            focused = await call("GET", "/archive-watermark-exemptions/inbox", alt_auth, params={"exemption_id": exemption["id"]})
            assert [row["id"] for row in focused] == [exemption["id"]]
            assert not await items(cross, responsibility="substitute")
            assert (await items(alt_auth, responsibility="substitute"))[0]["is_assignee"] is False
            assert (await items(peer1, responsibility="collaborator"))[0]["can_collaborate"] is True
            assert (await items(peer2, responsibility="collaborator"))[0]["can_collaborate"] is False
            await action(peer2, "collaborate", 1, status=409)
            await action(alt_auth, "start", 1, status=404)
            await action(review_auth, "approve", 1, status=409)
            await action(owner_auth, "remind", 1)
            await action(review_auth, "start", 1)

            if postgres:
                confirmed = await asyncio.gather(*(action(peer1, "collaborate", 1) for _ in range(2)))
                assert confirmed[0] == confirmed[1]
            else:
                await action(peer1, "collaborate", 1)
                await action(peer1, "collaborate", 1)
            assert (await items(peer1, responsibility="collaborator", status="completed"))[0]["id"] == item_id

            notices1 = await call("GET", "/notifications", peer1)
            notices2 = await call("GET", "/notifications", peer2)
            assigned1 = next(row for row in notices1 if row["kind"] == "collaboration_assigned")
            assigned2 = next(row for row in notices2 if row["kind"] == "collaboration_assigned")
            assert assigned1["id"] != assigned2["id"]
            assert assigned1["delivered_at"] == assigned2["delivered_at"] and assigned1["target_id"] == item_id
            read_url = f"/notifications/{assigned1['id']}/read"
            await call("POST", read_url, peer2, status=404)
            assert await call("POST", read_url, peer1) == await call("POST", read_url, peer1)
            assert (await call("GET", f"/notifications/{assigned2['id']}", peer2))["read_at"] is None

            due = datetime.fromisoformat(status["approval"]["due_at"]).replace(tzinfo=None)
            assert await sweep_workflow(sessions, now=due - timedelta(hours=4)) == 1
            if postgres:
                competing = await asyncio.gather(*(client.post("/hospital" + item, headers=owner_auth, json={"action": "escalate", "revision": 2, "reason": "审核人离岗"}) for _ in range(2)))
                assert sorted(result.status_code for result in competing) == [200, 409]
            else:
                await action(owner_auth, "escalate", 2)
                await action(owner_auth, "escalate", 2, status=409)
            assert await sweep_workflow(sessions, now=due - timedelta(hours=3)) == 1
            assert await sweep_workflow(sessions, now=due - timedelta(hours=2)) == 0
            assert not await items(review_auth, kind="archive_approval")
            assert {row["kind"] for row in await items(alt_auth)} == {"archive_approval", "custody", "watermark_exemption"}
            await call("POST", decision, review_auth, status=403, json={"decision": "approve", "revision": 3, "reason": "处理"})
            alt_notice = next(row for row in await call("GET", "/notifications", alt_auth) if row["kind"] == "review_escalated")
            async with sessions.begin() as db:
                grant = await db.get(Grant, alternate_approval_grant)
                grant.revoked_at = utcnow()
            hidden = await call("GET", f"/notifications/{alt_notice['id']}", alt_auth)
            assert hidden["version_id"] is None and hidden["target_id"] is None and hidden["title"] is None
            await action(alt_auth, "approve", 3, status=404)
            assert not await items(alt_auth, kind="archive_approval")
            async with sessions.begin() as db:
                grant = await db.get(Grant, alternate_approval_grant)
                grant.revoked_at = None
            await action(peer2, "collaborate", 3)
            await action(alt_auth, "return", 4)

            current = await call("POST", target + "/submit", json={"revision": 5, "reviewer_id": reviewer.id})
            assert current["approval"]["id"] != item_id
            old = await call("GET", target + "/workflow", params={"approval_id": item_id})
            assert old["reference_only"] and old["actions"] == [] and old["approval"]["id"] == item_id
            assert old["approval"]["reviewer_id"] == reviewer.id
            assert old["approval"]["active_reviewer_id"] == old["approval"]["decided_by"] == alternate.id
            assert [member["user_id"] for member in old["approval"]["collaborators"]] == [collaborator1.id, collaborator2.id]
            assert all(member["completed_at"] for member in old["approval"]["collaborators"])

            async with sessions.begin() as db:
                events = list(await db.scalars(select(Audit).where(Audit.tenant_id == tenant, Audit.target_id == item_id, Audit.action.like("work_item.%"))))
                assert sorted(event.action for event in events) == ["work_item.collaborate", "work_item.collaborate", "work_item.escalate", "work_item.remind", "work_item.start"]
    finally:
        await engine.dispose()
