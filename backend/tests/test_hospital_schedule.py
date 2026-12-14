import asyncio
import os
from copy import deepcopy
from hashlib import sha256

import httpx
import pytest
from fastapi import FastAPI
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
from app.plugin.module_hospital.archive.controller import archive_storage
from app.plugin.module_hospital.meeting.controller import MeetingRouter
from app.plugin.module_hospital.model import Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def at(hour, minute=0):
    return f"2026-12-30T{hour:02}:{minute:02}:00+08:00"


def task(key, person, start, site=None, **values):
    return {
        "key": key,
        "title": key,
        "minutes": 30,
        "start": start,
        "site": site,
        "staff": [{"user_id": person, "mode": "onsite" if site else "remote"}],
        **values,
    }


@pytest.mark.asyncio
async def test_field_schedule_windows_dependencies_cross_meeting_and_history(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_SCHEDULE_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'schedule.db'}")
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
            tenant = await initialize_hospital(db, DEMO_CODE, "schedule_admin", demo=True, passwords={})
            dept = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            main, east = (await db.scalars(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code.in_(("MAIN", "EAST"))).order_by(Campus.id))).all()
            outside = TenantModel(code="SCHEDULEOTHER", name="另一医院")
            db.add(outside)
            await db.flush()
            organizer, expert, observer, outsider = [
                UserModel(tenant_id=tid, username=name, name=name, password="fixture")
                for tid, name in ((tenant, "schedule_owner"), (tenant, "schedule_expert"), (tenant, "schedule_observer"), (outside.id, "schedule_outsider"))
            ]
            db.add_all([organizer, expert, observer, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            for user, role in ((organizer, "meeting_organizer"), (expert, "meeting_attendee"), (observer, "meeting_attendee")):
                db.add(Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=dept, starts_at=utcnow(), effect="allow", max_classification=1, reason="排程联调"))
        owner_auth, expert_auth, observer_auth, outsider_auth = (store.headers(user, user.tenant_id) for user in (organizer, expert, observer, outsider))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:

            async def call(method, path, auth=owner_auth, *, key=None, status=200, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=auth | ({"Idempotency-Key": key} if key else {}), **kwargs)
                assert response.status_code == status, response.text
                return response.json()["data"] if status == 200 else None

            async def meeting(key):
                row = await call(
                    "POST",
                    "/meetings",
                    key=sha256(key.encode()).hexdigest(),
                    json={
                        "title": key,
                        "owner_dept_id": dept,
                        "location": "总院",
                        "starts_at": at(8),
                        "ends_at": at(18),
                        "agenda": [{"title": "核查", "minutes": 15}],
                    },
                )
                path = f"/meetings/{row['id']}"
                await call("PUT", path + "/roster", json={"revision": 0, "participants": [{"user_id": expert.id}, {"user_id": observer.id}]})
                await call("POST", path + "/actions", json={"revision": 1, "action": "schedule", "reason": "排定"})
                return path + "/field-schedule"

            primary, secondary = await meeting("现场安排甲"), await meeting("现场安排乙")
            assert (await call("GET", primary + "/options"))["members"][0]["id"] == expert.id
            assert (await call("GET", primary, outsider_auth, status=404)) is None
            sites = [
                {"key": "a", "name": "会议室 A", "campus_id": main, "windows": [{"start": at(9), "end": at(12)}]},
                {"key": "b", "name": "会场 B", "campus_id": east},
            ]
            plan = {
                "sites": sites,
                "default_travel_minutes": 40,
                "availability": [{"user_id": expert.id, "windows": [{"start": at(9), "end": at(12)}]}],
                "tasks": [
                    task("prepare", expert.id, at(9), "a", predecessors=["visit"]),
                    task("visit", expert.id, at(9, 15), "a", predecessors=["prepare"]),
                    task("brief", expert.id, at(8, 40)),
                ],
            }
            conflicts = (await call("POST", primary + "/check", json=plan))["conflicts"]
            assert {"cycle", "dependency_time", "person_overlap", "venue_overlap", "person_window"} <= {row["code"] for row in conflicts}
            await call("POST", primary, key="conflict", status=409, json=dict(plan, reason="待调整"))
            assert (await call("GET", primary))["version"] is None
            plan["tasks"] = [
                task("prepare", expert.id, at(9), "a"),
                task("visit", expert.id, at(9, 50), "b", predecessors=["prepare"]),
            ]
            travel = (await call("POST", primary + "/check", json=plan))["conflicts"]
            assert [(row["code"], row["required_minutes"]) for row in travel] == [("travel", 40)]
            plan["tasks"][1]["start"] = at(10, 15)
            assert await call("POST", primary + "/check", json=plan) == {"conflicts": [], "order": ["prepare", "visit"]}
            initial = await call("POST", primary, key="first", json=dict(plan, reason="确认初版"))
            assert initial == await call("POST", primary, key="first", json=dict(plan, reason="确认初版"))
            personal = await call("GET", primary, expert_auth)
            assert len(personal["plan"]["tasks"]) == 2 and personal["plan"]["availability"] == []
            assert not (await call("GET", primary, observer_auth))["plan"]["tasks"]
            await call("GET", primary, expert_auth, status=404, params={"number": 1})

            duplicate = {
                "sites": [{"key": "other", "name": " 会议室 Ａ ", "campus_id": main}],
                "tasks": [task("private", observer.id, at(9, 5), "other")],
            }
            found = (await call("POST", secondary + "/check", json=duplicate))["conflicts"]
            assert found == [{"code": "venue_overlap", "task": "private", "other_task": None, "external": True}]
            remote = {"tasks": [task("remote", expert.id, at(9, 31), minutes=28)]}
            assert any(row["code"] == "travel" and row["external"] for row in (await call("POST", secondary + "/check", json=remote))["conflicts"])
            incompatible = deepcopy(plan)
            incompatible["tasks"][0]["staff"][0]["user_id"] = outsider.id
            assert any(row["code"] == "unavailable_person" for row in (await call("POST", primary + "/check", json=incompatible))["conflicts"])

            next_plan = deepcopy(plan)
            next_plan["tasks"][1]["staff"][0]["user_id"] = observer.id
            next_plan["tasks"][1]["start"] = at(10, 45)
            current = await call("POST", primary, key="revised", json=dict(next_plan, base_version=1, reason="替换现场成员并延后"))
            assert current["number"] == 2
            await call("POST", primary, key="stale", status=409, json=dict(plan, base_version=1, reason="旧客户端"))
            original = await call("GET", primary, params={"number": 1})
            assert original["plan"]["tasks"][1]["staff"][0]["user_id"] == expert.id
            assert not original["version"]["active"]
            assert [row["number"] for row in (await call("GET", primary + "/history"))["items"]] == [2, 1]
            assert [row["key"] for row in (await call("GET", primary, observer_auth))["plan"]["tasks"]] == ["visit"]
            inbox = "/meetings/schedule-notices"
            affected = (await call("GET", inbox + "/inbox", observer_auth, params={"unread": True}))["items"]
            assert [row["number"] for row in affected] == [2]
            expert_messages = (await call("GET", inbox + "/inbox", expert_auth))["items"]
            assert {row["number"] for row in expert_messages} == {1, 2}
            receipt = inbox + f"/{affected[0]['id']}/read"
            await call("POST", receipt, expert_auth, status=404)
            assert await call("POST", receipt, observer_auth) == await call("POST", receipt, observer_auth)
            assert not (await call("GET", inbox + "/inbox", observer_auth, params={"unread": True}))["items"]

            if postgres:
                third, fourth = await meeting("并发安排甲"), await meeting("并发安排乙")
                shared = {"tasks": [task("shared", observer.id, at(15))], "reason": "同一时段碰撞"}
                replies = await asyncio.gather(*(client.post("/hospital" + route, headers=owner_auth | {"Idempotency-Key": "race"}, json=shared) for route in (third, fourth)))
                assert sorted(row.status_code for row in replies) == [200, 409]
    finally:
        await engine.dispose()
