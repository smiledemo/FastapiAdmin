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
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.assessment.model import AssessmentProject, AssessmentRound, RoundItem, Standard, StandardNode
from app.plugin.module_hospital.assessment.review_model import AssessmentIssue
from app.plugin.module_hospital.assessment.schema import INSPECTION
from app.plugin.module_hospital.controller import FoundationRouter
from app.plugin.module_hospital.meeting.controller import MeetingRouter
from app.plugin.module_hospital.model import Audit, Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.portal.controller import PortalRouter
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_meeting_plan_attendance_project_links_and_fixed_archives(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_MEETING_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'meeting.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(MeetingRouter, prefix="/hospital")
    app.include_router(PortalRouter, prefix="/hospital")
    app.include_router(FoundationRouter, prefix="/hospital")
    app.include_router(ArchiveRouter, prefix="/hospital")
    storage = MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))

        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "meeting_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "meeting_admin"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            other = TenantModel(code="MEETINGOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            organizer, recorder, attendee, unlisted, outsider = [
                UserModel(tenant_id=tid, name=name, username=name, password="fixture")
                for tid, name in ((tenant, "meeting_organizer"), (tenant, "meeting_recorder"), (tenant, "meeting_attendee"), (tenant, "meeting_unlisted"), (other.id, "meeting_outsider"))
            ]
            db.add_all([organizer, recorder, attendee, unlisted, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grants = {}
            for user, code in (
                (organizer, "meeting_organizer"),
                (recorder, "meeting_recorder"),
                (attendee, "meeting_attendee"),
                (unlisted, "meeting_attendee"),
                (organizer, "assessment_contributor"),
                (recorder, "assessment_contributor"),
                (organizer, "archive_contributor"),
                (recorder, "archive_reviewer"),
                (recorder, "archive_custodian"),
            ):
                grant = Grant(
                    tenant_id=tenant,
                    user_id=user.id,
                    role_id=roles[code],
                    scope="department",
                    scope_id=owner,
                    effect="allow",
                    max_classification=1,
                    reason="会议测试",
                    starts_at=utcnow(),
                )
                db.add(grant)
                grants[(user.id, code)] = grant
            service = ArchiveService(db, tenant, admin.id)
            directory = await service.create_catalog(ArchiveDirectory, DirectoryInput(code="MEET", name="会议档案"))
            category = await service.create_catalog(ArchiveCategory, CatalogInput(code="MEET", name="会议材料"))
            standard = Standard(
                tenant_id=tenant,
                business_type=INSPECTION,
                title="巡查标准",
                version="测试第一版",
                source_name="样例",
                source_sha256="a" * 64,
                source_note="样例",
                diagnostics={},
                created_at=utcnow(),
            )
            resource = Resource(
                tenant_id=tenant,
                kind="assessment",
                key="meeting-linked-project",
                name="巡查项目",
                owner_dept_id=owner,
                campus_id=campus,
                classification=1,
                state="draft",
                created_by=organizer.id,
            )
            db.add_all([standard, resource])
            await db.flush()
            project = AssessmentProject(
                tenant_id=tenant,
                standard_id=standard.id,
                resource_id=resource.id,
                trial=True,
                created_by=organizer.id,
                request_key="meeting-project",
                request_digest="b" * 64,
                created_at=utcnow(),
            )
            node, other_node = [StandardNode(tenant_id=tenant, standard_id=standard.id, key=str(i), code=str(i), title=f"条目 {i}", actionable=True, position=i, source={}) for i in (1, 2)]
            db.add_all([project, node, other_node])
            await db.flush()
            round_row = AssessmentRound(
                tenant_id=tenant,
                project_id=project.id,
                number=1,
                cutoff=date(2026, 12, 30),
                status="preparation",
            )
            db.add(round_row)
            await db.flush()
            item = RoundItem(tenant_id=tenant, round_id=round_row.id, node_id=node.id, revision=0)
            db.add(item)
            await db.flush()
            issue = AssessmentIssue(
                tenant_id=tenant,
                item_id=item.id,
                kind="inspection_finding",
                title="样例发现",
                finding="说明",
                measure="补充",
                assignee_id=organizer.id,
                reviewer_id=recorder.id,
                created_by=organizer.id,
                due_on=date(2026, 12, 30),
                status="assigned",
                revision=0,
                attempt=1,
                request_key="sample-issue",
                request_digest="e" * 64,
                created_at=utcnow(),
            )
            db.add(issue)
            await db.flush()
            recorder_project_grant = grants[(recorder.id, "assessment_contributor")].id
            attendee_grant = grants[(attendee.id, "meeting_attendee")].id

        owner_auth, recorder_auth, attendee_auth, unlisted_auth, outsider_auth = (store.headers(user, user.tenant_id) for user in (organizer, recorder, attendee, unlisted, outsider))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, route, auth=owner_auth, status=200, **kwargs):
                response = await client.request(method, "/hospital" + route, headers=auth, **kwargs)
                assert response.status_code == status, response.text
                return response.json()["data"] if status == 200 else None

            assert (await call("GET", "/meetings/options"))["departments"][0]["id"] == owner
            assert not (await call("GET", "/meetings/options", attendee_auth))["can_create"]
            modules = await call("GET", "/portal/modules")
            assert modules["archive"] and modules["scan"] and modules["knowledge"] and modules["inspection"] and modules["meetings"]
            assert not modules["accreditation"] and not modules["metrics"]
            response = await client.get("/hospital/portal/modules", headers=outsider_auth)
            assert response.status_code == 200 and response.headers["Cache-Control"] == "private, no-store"
            assert not any(response.json()["data"].values())
            assert not (await call("GET", "/portal/modules", attendee_auth))["meetings"]
            plan = {
                "title": "质量巡查准备会",
                "location": "总院会议室",
                "owner_dept_id": owner,
                "campus_id": campus,
                "classification": 1,
                "project_id": project.id,
                "starts_at": "2026-12-01T09:00:00+08:00",
                "ends_at": "2026-12-01T10:00:00+08:00",
                "agenda": [{"title": "材料核对", "minutes": 20}, {"title": "现场分工", "minutes": 15}],
            }
            create_key = owner_auth | {"Idempotency-Key": "meeting-plan"}
            await call("POST", "/meetings", attendee_auth | {"Idempotency-Key": "no-permission"}, status=403, json=plan)
            await call("POST", "/meetings", create_key, status=422, json=dict(plan, classification=0))
            await call("POST", "/meetings", create_key, status=422, json=dict(plan, ends_at=plan["starts_at"]))
            await call("POST", "/meetings", create_key, status=422, json=dict(plan, agenda=[{"title": "时长冲突", "minutes": 61}]))
            new = await call("POST", "/meetings", create_key, json=plan)
            assert new == await call("POST", "/meetings", create_key, json=plan)
            await call("POST", "/meetings", create_key, status=409, json=dict(plan, title="另一会议"))
            assert new["starts_at"].startswith("2026-12-01T01:00")
            path = f"/meetings/{new['id']}"
            await call("GET", path, outsider_auth, status=404)
            await call("POST", path + "/actions", status=409, json={"action": "schedule", "reason": "待确认", "revision": 0})
            available = await call("GET", path + "/people", params={"keyword": "meeting_recorder"})
            assert [person["id"] for person in available["items"]] == [recorder.id]
            lineup = {
                "revision": 0,
                "participants": [
                    {"user_id": organizer.id, "role": "host"},
                    {"user_id": recorder.id},
                    {"user_id": attendee.id, "required": False},
                ],
            }
            await call("PUT", path + "/roster", json=dict(lineup, participants=[{"user_id": outsider.id}]), status=422)
            await call("PUT", path + "/roster", json=lineup)
            await call("GET", path, attendee_auth, status=404)
            edit = {field: plan[field] for field in ("title", "location", "starts_at", "ends_at")}
            edit["agenda"] = [{"title": "现场分工", "minutes": 15, "presenter_id": organizer.id}, {"title": "材料核对", "minutes": 20}]
            await call("PUT", path + "/plan", json=dict(edit, revision=1))
            await call("PUT", path + "/roster", status=422, json={"revision": 2, "participants": [{"user_id": recorder.id}]})

            archive = await call(
                "POST",
                "/archives",
                owner_auth | {"Idempotency-Key": "meeting-archive"},
                json={
                    "title": "已审核的现场照片",
                    "directory_id": directory,
                    "category_id": category,
                    "owner_dept_id": owner,
                    "classification": 1,
                    "campus_ids": [campus],
                },
            )
            payload = b"synthetic archive bytes"
            source_path = f"/resources/{archive['resource_id']}"
            upload = await call(
                "POST",
                source_path + "/uploads",
                owner_auth | {"Idempotency-Key": "meeting-upload"},
                json={
                    "sha256": sha256(payload).hexdigest(),
                    "byte_size": len(payload),
                    "media_type": "application/octet-stream",
                },
            )
            upload_path = source_path + f"/uploads/{upload['upload_id']}"
            await call("PUT", upload_path + "/content", content=payload)
            await call("POST", upload_path + "/confirm")
            archive_path = f"/archive-versions/{archive['id']}"
            submitted = await call("POST", archive_path + "/submit", json={"revision": 0, "reviewer_id": recorder.id})
            await call(
                "POST",
                f"/archive-approvals/{submitted['approval']['id']}/decisions",
                recorder_auth,
                json={
                    "revision": 1,
                    "decision": "approve",
                    "reason": "核对照片",
                },
            )
            await call("POST", archive_path + "/publish", recorder_auth, json={"revision": 2, "reason": "正式发布"})
            accessible = await call("GET", "/foundation/resources")
            assert next(row for row in accessible if row["id"] == archive["resource_id"])["version_id"] == archive["id"]
            assert not await call("GET", "/foundation/resources", outsider_auth)
            attachment = {"source_version_id": archive["id"], "reason": "核查资料"}
            attach_auth = owner_auth | {"Idempotency-Key": "agenda-attachment"}
            added = await call("POST", path + "/attachments", attach_auth, json=attachment)
            assert added == await call("POST", path + "/attachments", attach_auth, json=attachment)
            assert added["source"]["approval_id"] == submitted["approval"]["id"]

            async def transition(action, revision, auth=owner_auth, status=200):
                return await call("POST", path + "/actions", auth, status=status, json={"action": action, "revision": revision, "reason": "完成会议安排"})

            await transition("schedule", 2)
            assert not (await call("GET", "/meetings", unlisted_auth))["items"]
            assert (await call("GET", "/meetings", attendee_auth, params={"mine": True}))["items"][0]["id"] == new["id"]
            await call("POST", path + "/check-in", attendee_auth, status=409)
            await transition("start", 3, attendee_auth, status=404)
            await transition("start", 3)
            await call("PUT", path + "/plan", status=409, json=dict(edit, revision=4))
            await call("PUT", path + "/roster", status=409, json=dict(lineup, revision=4))
            if postgres:
                replies = await asyncio.gather(*(client.post("/hospital" + path + "/check-in", headers=attendee_auth) for _ in range(2)))
                assert [reply.status_code for reply in replies] == [200, 200]
                assert replies[0].json() == replies[1].json()
            else:
                assert (await call("POST", path + "/check-in", attendee_auth)) == (await call("POST", path + "/check-in", attendee_auth))
            own = await call("GET", path, attendee_auth)
            assert own["project"] is None and own["agenda"][0]["title"] == "现场分工"
            assert "status" not in own["participants"][0] and own["participants"][-1]["status"] == "present"
            assert (await call("GET", "/portal/modules", attendee_auth))["meetings"]
            assert not (await call("GET", "/portal/modules", unlisted_auth))["meetings"]
            await call("GET", archive_path, attendee_auth, status=404)
            assert (await call("GET", path + "/attachments", attendee_auth))["items"][0]["source"] is None
            await call("POST", path + "/check-in", unlisted_auth, status=404)
            record_body = {
                "kind": "photo",
                "location": "病区走廊",
                "content": "现场设备与检查要点核对结果",
                "round_id": round_row.id,
                "node_id": node.id,
                "issue_id": issue.id,
                "attachment": attachment,
            }
            record_auth = recorder_auth | {"Idempotency-Key": "field-photo"}
            await call("POST", path + "/records", attendee_auth | {"Idempotency-Key": "forbidden-record"}, status=404, json=record_body)
            await call("POST", path + "/records", record_auth, status=404, json=dict(record_body, node_id=other_node.id))
            await call("POST", path + "/records", record_auth, status=404, json=dict(record_body, attachment={"source_version_id": 999999, "reason": "无效来源"}))
            assert not (await call("GET", path + "/records"))["items"]
            added_record = await call("POST", path + "/records", record_auth, json=record_body)
            assert added_record == await call("POST", path + "/records", record_auth, json=record_body)
            evidence = (await call("GET", path + "/records", recorder_auth))["items"][0]
            assert evidence["link"]["issue_id"] == issue.id and evidence["attachments"][0]["source"]["version_id"] == archive["id"]
            masked = (await call("GET", path + "/records", attendee_auth))["items"][0]
            assert masked["link"] is None and masked["attachments"][0]["reason"] is None
            await transition("finish", 4)
            await call("POST", path + "/records", recorder_auth | {"Idempotency-Key": "late"}, status=409, json=record_body)
            assert added_record == await call("POST", path + "/records", record_auth, json=record_body)
            attendance = path + f"/attendance/{attendee.id}"
            await call("PUT", attendance, status=409, json={"revision": 0, "status": "excused", "reason": "旧版本"})
            corrected = await call("PUT", attendance, json={"revision": 1, "status": "excused", "reason": "现场核对改为请假"})
            assert corrected["status"] == "excused" and corrected["checked_at"] is None
            await call("POST", path + "/check-in", attendee_auth, status=409)

            draft = await call("POST", "/meetings", owner_auth | {"Idempotency-Key": "cancelled-draft"}, json=dict(plan, title="未排定会议"))
            draft_path = f"/meetings/{draft['id']}"
            await call("PUT", draft_path + "/roster", json={"revision": 0, "participants": [{"user_id": attendee.id}]})
            cancelled = await call("POST", draft_path + "/actions", json={"revision": 1, "action": "cancel", "reason": "计划取消"})
            assert cancelled["status"] == "cancelled"
            await call("GET", draft_path, attendee_auth, status=404)
            assert not (await call("GET", "/meetings", attendee_auth, params={"status": "cancelled"}))["items"]

            async with sessions.begin() as db:
                for grant_id in (recorder_project_grant, attendee_grant):
                    grant = await db.get(Grant, grant_id)
                    grant.revoked_at = utcnow()
                audits = list(await db.scalars(select(Audit).where(Audit.tenant_id == tenant, Audit.action == "meeting.attendance").order_by(Audit.id)))
                assert [(event.details["previous"], event.details["status"]) for event in audits] == [("pending", "present"), ("present", "excused")]
            await call("GET", path, attendee_auth, status=404)
            assert (await call("GET", path + "/records", recorder_auth))["items"][0]["link"] is None
            assert (await call("GET", path, recorder_auth))["project"] is None
            assert not (await call("GET", "/portal/modules", recorder_auth))["knowledge"]
            assert not (await call("GET", "/portal/modules", attendee_auth))["meetings"]
            await call("POST", archive_path + "/void", recorder_auth, json={"revision": 3, "reason": "来源撤下"})
            assert (await call("GET", path + "/records"))["items"][0]["attachments"][0]["source"] is None
    finally:
        await engine.dispose()
