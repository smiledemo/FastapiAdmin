import asyncio
import os

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.model import Appointment, Audit, BusinessUnit, Campus, Grant
from app.plugin.module_hospital.rollout.controller import RolloutRouter
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_ordered_rollout_and_independent_handoff(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_ROLLOUT_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'rollout.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    app.state.redis = store = SessionStore()
    app.include_router(RolloutRouter, prefix="/hospital")
    handle_exception(app)

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "rollout_admin", "rollout_auditor", demo=True, passwords={})
            users = {user.username: user for user in await db.scalars(select(UserModel).where(UserModel.tenant_id == tenant))}
            admin, auditor, pilot = (users[name] for name in ("rollout_admin", "rollout_auditor", "hospital_demo_staff"))
            depts = {dept.code: dept.id for dept in await db.scalars(select(DeptModel).where(DeptModel.tenant_id == tenant))}
            cardio, emergency, lab = (depts[name] for name in ("HOSP_CARDIO", "HOSP_EMERGENCY", "HOSP_LAB"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            center = await db.scalar(select(BusinessUnit.id).where(BusinessUnit.tenant_id == tenant, BusinessUnit.code == "CHEST_PAIN"))
            ward = await db.scalar(select(BusinessUnit.id).where(BusinessUnit.tenant_id == tenant, BusinessUnit.code == "CARDIO_MAIN"))
            foreign = TenantModel(code="ROLLOUTOTHER", name="外院")
            db.add(foreign)
            await db.flush()
            others = [
                UserModel(tenant_id=owner, username=name, name=name, password="unused", is_superuser=superuser)
                for owner, name, superuser in (
                    (tenant, "emergency_staff", False), (tenant, "lab_staff", False),
                    (tenant, "operations_receiver", False), (foreign.id, "outsider", True),
                )
            ]
            db.add_all(others)
            await db.flush()
            emer_staff, lab_staff, receiver, outsider = others
            appointments = [
                Appointment(tenant_id=tenant, user_id=member.id, dept_id=dept, campus_id=campus, post="试用人员",
                            is_primary=True, starts_at=utcnow())
                for member, dept in ((emer_staff, emergency), (lab_staff, lab))
            ]
            db.add_all(appointments)
            await db.flush()
            lab_appointment_id = appointments[1].id
            grants = await db.scalar(select(func.count(Grant.id)))

        admin_headers, audit_headers, pilot_headers, receiver_headers, outside_headers = (
            store.headers(user, user.tenant_id) for user in (admin, auditor, pilot, receiver, outsider)
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            base = "/hospital/rollouts"

            async def call(method, path="", *, headers=admin_headers, status=200, **kwargs):
                result = await client.request(method, base + path, headers=headers, **kwargs)
                assert result.status_code == status, result.text
                if status == 200:
                    assert result.headers["cache-control"] == "private, no-store"
                    return result.json()["data"]
                return None

            assert await call("GET", "/capabilities", headers=receiver_headers) == {"visible": False, "manage": False}
            available = await call("GET", "/targets")
            assert [row["id"] for row in available["unit"]] == [center]
            await call("GET", f"/targets/unit/{ward}/departments", status=404)
            assert {row["id"] for row in await call("GET", f"/targets/campus/{campus}/departments")} == {cardio, emergency, lab}
            plan = {"title": "胸痛中心推广", "code": "CHEST-1", "scope_kind": "unit", "scope_id": center,
                    "pilot_department_ids": [cardio]}
            await call("POST", headers=audit_headers, json=plan, status=403)
            rollout = await call("POST", json=plan)
            await call("POST", json=plan, status=409)
            root = f"/{rollout['id']}"
            assert {row["id"] for row in (await call("GET", root, headers=audit_headers))["departments"]} == {cardio, emergency, lab}
            assert await call("GET", headers=outside_headers) == []
            await call("GET", root, headers=outside_headers, status=404)
            await call("GET", root, headers=pilot_headers, status=404)
            roster = await call("GET", root + "/attendees", params={"keyword": "lab_staff"})
            assert [(row["user_id"], row["dept_id"]) for row in roster] == [(lab_staff.id, lab)]

            def batch_data(name, departments, attendees):
                return {"name": name, "department_ids": departments, "attendee_ids": attendees}

            batches = root + "/batches"
            await call("POST", batches, json=batch_data("缺少首批", [lab], [lab_staff.id]), status=422)
            await call("POST", batches, json=batch_data("外院账号", [cardio], [outsider.id]), status=422)
            first = await call("POST", batches, json=batch_data("试点", [cardio], [pilot.id]))
            await call("POST", batches, json=batch_data("缺一科", [emergency, lab], [emer_staff.id]), status=422)
            second = await call("POST", batches, json=batch_data("急诊", [emergency], [emer_staff.id]))
            await call("POST", batches, json=batch_data("重复科室", [emergency], [emer_staff.id]), status=409)
            third = await call("POST", batches, json=batch_data("检验", [lab], [lab_staff.id]))
            assert [first["sequence"], second["sequence"], third["sequence"]] == [1, 2, 3]

            async def act(batch, action, status=200):
                return await call("POST", f"{batches}/{batch['id']}/actions", status=status,
                                  json={"action": action, "reference": f"EVID-{action}"})

            await act(first, "launch", 409)
            await act(first, "train")
            await act(second, "train")
            await act(second, "launch", 409)
            if postgres:
                results = await asyncio.gather(*(
                    client.post(base + f"{batches}/{first['id']}/actions", headers=admin_headers,
                                json={"action": "launch", "reference": "parallel release"}) for _ in range(2)
                ))
                assert sorted(result.status_code for result in results) == [200, 409]
            else:
                await act(first, "launch")
            await act(first, "pause")
            await act(first, "verify", 409)
            await act(first, "resume")
            await act(first, "verify")
            await act(second, "launch")
            await act(second, "verify")

            handoff = {key: f"REF-{key}" for key in ("runbook", "on_call", "monitoring", "recovery",
                                                     "business_acceptance", "training_support")}
            handoff["receiver_id"] = receiver.id
            handoff_path = root + "/handoff"
            await call("POST", handoff_path, json=handoff, status=409)
            await act(third, "train")
            async with sessions.begin() as db:
                appointment = await db.get(Appointment, lab_appointment_id)
                appointment.revoked_at = utcnow()
            await act(third, "launch", 409)
            await act(third, "reopen")
            async with sessions.begin() as db:
                appointment = await db.get(Appointment, lab_appointment_id)
                appointment.revoked_at = None
            await call("PUT", f"{batches}/{third['id']}", json=batch_data("检验复训", [lab], [lab_staff.id]))
            await act(third, "train")
            await act(third, "launch")
            await act(third, "verify")
            await call("POST", handoff_path, json=dict(handoff, receiver_id=admin.id), status=422)
            await call("POST", handoff_path, json=dict(handoff, receiver_id=outsider.id), status=404)
            await call("POST", handoff_path, json=handoff)
            pending = await call("GET", root, headers=receiver_headers)
            assert pending["can_accept"] and pending["batches"][0]["roster"] == []
            assert (await call("GET", "/capabilities", headers=receiver_headers))["visible"]
            old = {"reference": "ACK-1", "submitted_at": pending["handoff"]["submitted_at"]}
            await call("POST", handoff_path + "/accept", json=old, status=403)
            await call("POST", handoff_path + "/withdraw", json={"reference": "交接单更新"})
            await call("GET", root, headers=receiver_headers, status=404)
            await call("POST", handoff_path, json=dict(handoff, on_call="UPDATED"))
            await call("POST", handoff_path + "/accept", headers=receiver_headers, json=old, status=409)
            submitted = (await call("GET", root, headers=receiver_headers))["handoff"]["submitted_at"]
            receipt = {"reference": "ACK-2", "submitted_at": submitted}
            assert (await call("POST", handoff_path + "/accept", headers=receiver_headers, json=receipt))["status"] == "accepted"
            await call("POST", handoff_path + "/accept", headers=receiver_headers, json=receipt, status=409)
            archived = await call("GET", root, headers=audit_headers)
            assert archived["handoff"]["receipt"] == "ACK-2" and archived["batches"][2]["status"] == "verified"

        async with sessions() as db:
            assert await db.scalar(select(func.count(Grant.id))) == grants
            actions = set(await db.scalars(select(Audit.action).where(Audit.tenant_id == tenant, Audit.target_id == rollout["id"])))
            assert {"rollout.pause", "rollout.reopen", "rollout.handoff_withdraw", "rollout.handoff_accept"} <= actions
    finally:
        await engine.dispose()
