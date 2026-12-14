import asyncio
import json
import os
from datetime import UTC, timedelta
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import FastAPI
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_extraction import native_pdf
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore
from test_hospital_schedule import task

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import archive_storage
from app.plugin.module_hospital.archive.model import Archive, ArchiveCategory, ArchiveDirectory, ArchiveObject, ArchiveVersion
from app.plugin.module_hospital.assessment.model import AssessmentProject, AssessmentRound, Standard
from app.plugin.module_hospital.assessment.review_model import AssessmentEvent
from app.plugin.module_hospital.assessment.schema import INSPECTION
from app.plugin.module_hospital.meeting.controller import MeetingRouter
from app.plugin.module_hospital.model import Audit, Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


async def frozen_dossier(db, storage, tenant, owner, dept):
    now = utcnow()

    async def add(model, **values):
        row = model(tenant_id=tenant, **values)
        db.add(row)
        await db.flush()
        return row

    standard = await add(
        Standard, business_type=INSPECTION, title="现场试用", version="offline-fixture", source_name="fixture.docx", source_sha256="a" * 64, source_note="fixture", diagnostics={}, created_at=now
    )
    project_resource = await add(Resource, kind="assessment", key="field-project", name="现场应评", owner_dept_id=dept, classification=0, state="published")
    source = await add(Resource, kind="archive", key="field-doc", name="已脱敏材料", owner_dept_id=dept, classification=0, state="published")
    directory = await add(ArchiveDirectory, code="FIELD", name="应评档案")
    category = await add(ArchiveCategory, code="FIELD", name="应评材料")
    archive = await add(Archive)
    project = await add(AssessmentProject, standard_id=standard.id, resource_id=project_resource.id, trial=True, created_by=owner, request_key="project", request_digest="a" * 64, created_at=now)
    document = await add(
        ArchiveVersion,
        archive_id=archive.id,
        resource_id=source.id,
        directory_id=directory.id,
        category_id=category.id,
        version_no=1,
        organisation_snapshot={},
        created_by=owner,
        created_at=now,
        request_key="doc",
        request_digest="b" * 64,
    )
    archive.current_version_id = document.id
    round_row = await add(AssessmentRound, project_id=project.id, number=1, status="reviewed", cutoff=now.date(), revision=2)
    original = native_pdf()
    version = await storage.write("field-fixture", original, "application/pdf")
    await add(
        ArchiveObject,
        version_id=document.id,
        bucket=storage.bucket,
        object_key="field-fixture",
        location_digest="c" * 64,
        sha256=sha256(original).hexdigest(),
        byte_size=len(original),
        media_type="application/pdf",
        storage_version=version,
        created_at=now,
    )

    async def event(kind, action, revision, snapshot):
        return await add(AssessmentEvent, target_id=round_row.id, target_kind=kind, action=action, revision=revision, snapshot=snapshot, actor_id=owner, reason="冻结样本", created_at=now)

    submitted = await event("round", "submit", 1, {"standard_id": standard.id, "entries": []})
    approved = await event("round", "approve", 2, {"submission_id": submitted.id})
    supplement = await event("dossier", "supplement", 3, {"source_version_id": document.id})
    frozen = await event("dossier", "correct", 4, {"round_approval_id": approved.id, "submission_ids": [], "supplement_ids": [supplement.id]})
    return project, round_row, frozen, document, original


@pytest.mark.asyncio
async def test_mobile_dispatch_arrival_and_encrypted_frozen_packet(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_FIELD_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'field.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(MeetingRouter, prefix="/hospital")
    storage = MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "field_admin", demo=True, passwords={})
            dept = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            outside = TenantModel(code="FIELDOTHER", name="另一医院")
            db.add(outside)
            await db.flush()
            owner, expert, observer, outsider = [
                UserModel(tenant_id=tid, username=name, name=name, password="fixture")
                for tid, name in ((tenant, "field_owner"), (tenant, "field_expert"), (tenant, "field_observer"), (outside.id, "field_outsider"))
            ]
            db.add_all([owner, expert, observer, outsider])
            await db.flush()
            project, round_row, frozen, document, original = await frozen_dossier(db, storage, tenant, owner.id, dept)
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}

            def grant(user, role, scope, scope_id, **values):
                row = Grant(
                    tenant_id=tenant, user_id=user.id, role_id=roles[role], scope=scope, scope_id=scope_id, starts_at=utcnow(), effect="allow", max_classification=0, reason="现场联调", **values
                )
                db.add(row)
                return row

            for user, role in ((owner, "meeting_organizer"), (owner, "review_coordinator"), (owner, "archive_reviewer"), (expert, "meeting_attendee"), (observer, "meeting_attendee")):
                grant(user, role, "department", dept)
            until = utcnow() + timedelta(hours=1)
            for resource_id in (project.resource_id, document.resource_id):
                grant(expert, "external_expert", "resource", resource_id, ends_at=until)
            download = grant(expert, "archive_reviewer", "resource", document.resource_id, action="archive:download", ends_at=until)
        owner_auth, expert_auth, observer_auth, outsider_auth = (store.headers(user, user.tenant_id) for user in (owner, expert, observer, outsider))

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:

            async def call(method, path, auth=owner_auth, *, status=200, key=None, binary=False, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=auth | ({"Idempotency-Key": key} if key else {}), **kwargs)
                assert response.status_code == status, response.text if not binary else status
                return (response if binary else response.json()["data"]) if status == 200 else None

            now = utcnow().replace(tzinfo=UTC)
            meeting = await call(
                "POST",
                "/meetings",
                key="mobile-meeting",
                json={
                    "title": "手机现场应评",
                    "owner_dept_id": dept,
                    "location": "总院",
                    "project_id": project.id,
                    "classification": 0,
                    "starts_at": now.isoformat(),
                    "ends_at": (now + timedelta(hours=2)).isoformat(),
                    "agenda": [{"title": "核查", "minutes": 30}],
                },
            )
            path = f"/meetings/{meeting['id']}"
            mobile = "/meetings/field/mobile"
            notices = "/meetings/schedule-notices"
            schedule = path + "/field-schedule"
            assignments = path + "/field-assignments"
            await call("PUT", path + "/roster", json={"revision": 0, "participants": [{"user_id": expert.id}, {"user_id": observer.id}]})
            await call("POST", path + "/actions", json={"revision": 1, "action": "schedule", "reason": "排定"})
            await call("POST", path + "/actions", json={"revision": 2, "action": "start", "reason": "开始"})
            assert not (await call("GET", mobile + "/meetings", outsider_auth))["items"]
            assert not (await call("GET", mobile + "/decisions", expert_auth))["items"]
            assert (await call("GET", mobile + "/meetings", expert_auth))["items"][0]["can_check_in"]
            signed = await call("POST", path + "/check-in", expert_auth)
            assert signed["status"] == "present" and signed == await call("POST", path + "/check-in", expert_auth)

            plan = {"sites": [{"key": "site", "name": "核查室", "campus_id": campus}], "tasks": [task("visit", expert.id, now.isoformat(), "site")]}
            await call("POST", schedule, key="initial", json=dict(plan, reason="初次排定"))
            notice = (await call("GET", notices + "/inbox", expert_auth))["items"][0]
            assert notice["needs_reply"] and notice["unread"]
            reply = f"{notices}/{notice['id']}/reply"
            await call("POST", reply, observer_auth, status=404, json={"response": "confirmed"})
            read = await call("POST", f"{notices}/{notice['id']}/read", expert_auth)
            followup = schedule + f"/dispatch/{notice['id']}/followup"
            await call("POST", followup, json={"action": "remind", "reason": "请确认"})
            pending = (await call("GET", notices + "/inbox", expert_auth, params={"unread": True}))["items"][0]
            assert pending["reminded_at"] and pending["read_at"] == read["read_at"]
            await call("POST", reply, expert_auth, status=422, json={"response": "unavailable"})
            response = {"response": "unavailable", "note": "原时段无法到场"}
            assert await call("POST", reply, expert_auth, json=response) == await call("POST", reply, expert_auth, json=response)
            assert not (await call("GET", notices + "/inbox", expert_auth, params={"unread": True}))["items"]
            await call("POST", followup, json={"action": "escalate", "reason": "跟进"})
            assert (await call("GET", notices + "/inbox", expert_auth, params={"unread": True}))["items"][0]["escalated_at"]
            await call("GET", schedule + "/1/dispatch", observer_auth, status=404)
            assert (await call("GET", schedule + "/1/dispatch"))["items"][0]["response_note"] == response["note"]

            plan["tasks"][0]["start"] = (now + timedelta(minutes=10)).isoformat()
            await call("POST", schedule, key="shift", json=dict(plan, base_version=1, reason="调度后延"))
            await call("POST", assignments + "/1/visit/arrive", expert_auth, status=409)
            assert (await call("GET", assignments, expert_auth))[0]["can_arrive"]
            await call("POST", assignments + "/2/visit/arrive", observer_auth, status=404)
            arrival = await call("POST", assignments + "/2/visit/arrive", expert_auth)
            assert arrival == await call("POST", assignments + "/2/visit/arrive", expert_auth)
            latest = (await call("GET", notices + "/inbox", expert_auth))["items"][0]
            assert latest["number"] == 2
            await call("POST", f"{notices}/{latest['id']}/reply", expert_auth, json={"response": "confirmed"})
            plan["tasks"].append(task("remote", observer.id, (now + timedelta(hours=1)).isoformat()))
            await call("POST", schedule, key="insert", json=dict(plan, base_version=2, reason="插入其他人员的任务"))
            assert (await call("GET", assignments, expert_auth))[0]["arrived_at"] == arrival["arrived_at"]

            packet_admin = path + "/field-packets"
            params = {"round_id": round_row.id, "dossier_id": frozen.id}
            assert (await call("GET", packet_admin + "/versions"))["versions"][0]["id"] == frozen.id
            assert (await call("GET", packet_admin + "/sources", params=params))["items"][0]["id"] == document.id
            payload = dict(params, recipient_id=expert.id, source_ids=[document.id], hours=24, reason="现场核查范围", desensitized=True)
            await call("POST", packet_admin, key="unreviewed", status=422, json=dict(payload, desensitized=False))
            await call("POST", packet_admin, key="unrelated", status=422, json=dict(payload, source_ids=[document.id + 10]))
            await call("POST", packet_admin, key="outsider", status=404, json=dict(payload, recipient_id=outsider.id))
            packet = await call("POST", packet_admin, key="issue", json=payload)
            assert packet["expires_at"] == until.replace(tzinfo=UTC).isoformat()
            assert packet == await call("POST", packet_admin, key="issue", json=payload)
            assert (await call("GET", mobile + "/packets", expert_auth))["items"][0]["can_claim"]
            assert not (await call("GET", mobile + "/packets", observer_auth))["items"]
            packet_path = mobile + f"/packets/{packet['id']}"
            key = os.urandom(32)
            payload_key = {"key": key.hex()}
            for auth in (observer_auth, outsider_auth):
                await call("POST", packet_path + "/claim", auth, status=404, json=payload_key)
            await call("POST", packet_path + "/cleanup", expert_auth, status=409)
            first = await call("POST", packet_path + "/claim", expert_auth, binary=True, json=payload_key)
            assert first.headers["cache-control"] == "private, no-store"
            content = first.content
            assert content[:4] == b"HMP1" and original not in content
            with pytest.raises(InvalidTag):
                AESGCM(key).decrypt(content[4:16], content[16:-1], b"HMP1")
            with ZipFile(BytesIO(AESGCM(key).decrypt(content[4:16], content[16:], b"HMP1"))) as zipped:
                manifest = json.loads(zipped.read("材料清单.json"))
                protected = zipped.read(manifest["材料"][0]["文件"])
                assert manifest["冻结版本编号"] == frozen.id and manifest["领取人"].startswith("field_expert")
                assert manifest["材料"][0]["sha256"] == sha256(protected).hexdigest() and protected != original
                pdf = PdfReader(BytesIO(protected))
                assert pdf.metadata["/ArchiveTrace"] == manifest["水印追踪码"] and all(len(page.images) == 1 for page in pdf.pages)
            if postgres:
                consecutive = await asyncio.gather(*(call("POST", packet_path + "/claim", expert_auth, binary=True, json=payload_key) for _ in range(2)))
                assert len({row.content[4:16] for row in [first, *consecutive]}) == 3
            async with sessions.begin() as db:
                (await db.get(Grant, download.id)).ends_at = utcnow() - timedelta(seconds=1)
            assert not (await call("GET", mobile + "/packets", expert_auth))["items"][0]["can_claim"]
            await call("POST", packet_path + "/claim", expert_auth, status=404, json=payload_key)
            await call("POST", packet_admin + f"/{packet['id']}/revoke", json={"reason": "现场结束，回收材料"})
            await call("POST", packet_path + "/claim", expert_auth, status=409, json=payload_key)
            clean = await call("POST", packet_path + "/cleanup", expert_auth)
            assert clean == await call("POST", packet_path + "/cleanup", expert_auth)
            ledger = (await call("GET", packet_admin))["items"][0]
            assert ledger["claim_count"] == (3 if postgres else 1) and ledger["cleaned_at"] == clean["cleaned_at"]
            async with sessions() as db:
                entries = list(await db.scalars(select(Audit).where(Audit.tenant_id == tenant, Audit.action == "meeting.packet.claim")))
                assert len(entries) == ledger["claim_count"]
            assert storage.objects == {"field-fixture": original}
    finally:
        await engine.dispose()
