import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel
from app.common.enums import RedisInitKeyConfig
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.base_schema import JWTPayloadSchema
from app.core.exceptions import handle_exception
from app.core.security import create_access_token
from app.plugin.module_hospital.access import HospitalAccessService
from app.plugin.module_hospital.controller import FoundationRouter
from app.plugin.module_hospital.model import Appointment, Audit, Grant, GrantRequest, HospitalRole, Organisation, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


class SessionStore:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def exists(self, key):
        return key in self.data

    async def ttl(self, key):
        return -1

    def headers(self, user, tenant_id):
        session_id = uuid4().hex
        self.data[f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"] = json.dumps(
            {
                "session_id": session_id,
                "user_id": user.id,
                "user_name": user.username,
                "tenant_id": tenant_id,
            }
        )
        self.data[f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}"] = "online"
        token = create_access_token(JWTPayloadSchema(sub=session_id, exp=datetime.now(UTC) + timedelta(minutes=10)))
        return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_seed_and_authorization_through_api(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'foundation.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    try:
        async with engine.begin() as conn:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await conn.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant_id = await initialize_hospital(db, DEMO_CODE, "test_hospital_admin", "test_hospital_auditor", demo=True, passwords={})
            users = {row.username: row for row in await db.scalars(select(UserModel))}
            captured_count = await db.scalar(select(func.count()).select_from(Grant))
            appointment_id = await db.scalar(select(Appointment.id).where(Appointment.is_primary.is_(True)))
            roles = {r.code: r for r in await db.scalars(select(HospitalRole))}
            resources = {r.key: r for r in await db.scalars(select(Resource))}
            other_tenant = TenantModel(code="HOSPOTHER", name="另一医院")
            db.add(other_tenant)
            await db.flush()
            other_user = UserModel(tenant_id=other_tenant.id, username="hospital_demo_staff", name="另一医院人员", password="unused", is_superuser=True)
            db.add(other_user)
            other_dept = DeptModel(tenant_id=other_tenant.id, code="OTHER", name="另一院科室", status=0)
            db.add(other_dept)
            await db.flush()
            db.add(Organisation(tenant_id=other_tenant.id, dept_id=other_dept.id, kind="clinical"))
            staff = users["hospital_demo_staff"]
            now = datetime.now(UTC).replace(tzinfo=None)
            db.add_all(
                [
                    Grant(
                        tenant_id=tenant_id, user_id=staff.id, role_id=roles[role].id, scope=scope,
                        scope_id=scope_id, effect="allow", max_classification=1, reason="矩阵验证", starts_at=now,
                    )
                    for role, scope, scope_id in [
                        ("metric_viewer", "hospital", None),
                        ("metric_analyst", "department", resources["demo-cardio-v1"].owner_dept_id),
                    ]
                ]
            )
            for key, owner in (
                ("cardio", resources["demo-cardio-v1"].owner_dept_id),
                ("emergency", resources["demo-emergency-v1"].owner_dept_id),
                ("mismatched", other_dept.id),
            ):
                db.add(Resource(tenant_id=tenant_id, kind="metric", key=key, name=key, owner_dept_id=owner, classification=1, state="published"))

        async with sessions.begin() as db:
            assert await initialize_hospital(db, DEMO_CODE, "test_hospital_admin", "test_hospital_auditor", demo=True) == tenant_id
            assert await db.scalar(select(func.count()).select_from(Grant)) == captured_count + 2

        app = FastAPI()
        handle_exception(app)
        app.include_router(FoundationRouter, prefix="/hospital")
        app.state.redis = store = SessionStore()
        base = "/hospital/foundation"
        staff = users["hospital_demo_staff"]
        staff_auth = store.headers(staff, tenant_id)
        admin_auth = store.headers(users["test_hospital_admin"], tenant_id)
        audit_auth = store.headers(users["test_hospital_auditor"], tenant_id)
        other_auth = store.headers(other_user, other_user.tenant_id)
        wrong_tenant = store.headers(other_user, tenant_id)
        cardio = resources["demo-cardio-v1"]

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get(f"{base}/resources")).status_code in {401, 403}
            response = await client.get(f"{base}/overview", headers=admin_auth)
            assert response.status_code == 200
            departments = response.json()["data"]["departments"]
            assert len(departments) == 9
            root = next(item for item in departments if item["kind"] == "hospital")
            emergency = next(item for item in departments if item["code"] == "HOSP_EMERGENCY")
            update = await client.patch(
                f"{base}/departments/{emergency['id']}",
                headers=admin_auth,
                json={"name": "急诊医学科", "parent_id": root["id"]},
            )
            assert update.status_code == 200
            cycle = await client.patch(
                f"{base}/departments/{emergency['id']}",
                headers=admin_auth,
                json={"name": "急诊医学科", "parent_id": emergency["id"]},
            )
            assert cycle.status_code == 422
            assert (await client.get(f"{base}/overview", headers=staff_auth)).status_code == 403
            assert (await client.get(f"{base}/overview", headers=other_auth)).status_code == 403
            assert (await client.get(f"{base}/overview", headers=wrong_tenant)).status_code == 403
            assert (await client.get(f"{base}/audit", headers=admin_auth)).status_code == 403
            audit = await client.get(f"{base}/audit", headers=audit_auth)
            assert audit.status_code == 200
            assert any(item["action"] == "department.update" and item["details"]["before"]["name"] == "急诊科" for item in audit.json()["data"])
            audit_page = f"{base}/audit/page"
            assert (await client.get(audit_page, headers=admin_auth)).status_code == 403
            assert (await client.get(audit_page, headers=wrong_tenant)).status_code == 403
            assert (await client.get(audit_page, headers=audit_auth, params={
                "from_at": "2026-01-02T00:00:00Z", "until_at": "2026-01-01T00:00:00Z",
            })).status_code == 422
            event = {
                "action": "test.pagination", "actor_id": staff.id, "occurred_at": datetime(2026, 1, 1),
                "details": {"before": {"name": "原值"}, "after": {"name": "新值"}},
            }
            async with sessions.begin() as db:
                for target in range(1, 51):
                    db.add(Audit(tenant_id=tenant_id, target_id=target, **event))
                db.add(Audit(tenant_id=other_user.tenant_id, target_id=999, **event))
            params = {"action": event["action"]}
            exact = await client.get(audit_page, headers=audit_auth, params=params)
            assert exact.headers["cache-control"] == "private, no-store"
            assert exact.json()["data"]["next_before_id"] is None
            assert len(exact.json()["data"]["items"]) == 50
            async with sessions.begin() as db:
                db.add(Audit(tenant_id=tenant_id, target_id=51, **event))
            head = (await client.get(audit_page, headers=audit_auth, params=params)).json()["data"]
            assert [row["target_id"] for row in head["items"]] == list(range(51, 1, -1))
            async with sessions.begin() as db:
                db.add(Audit(tenant_id=tenant_id, target_id=52, **event))
            older = (await client.get(audit_page, headers=audit_auth, params={
                **params, "before_id": head["next_before_id"],
            })).json()["data"]
            assert [row["target_id"] for row in older["items"]] == [1]
            assert older["next_before_id"] is None
            previous = (await client.get(audit_page, headers=audit_auth, params={
                **params, "before_id": head["items"][0]["id"] + 1,
            })).json()["data"]
            assert previous == head
            response = await client.get(f"{base}/resources", headers=staff_auth)
            assert [row["id"] for row in response.json()["data"]] == [cardio.id]
            assert (await client.get(f"{base}/resources", headers=admin_auth)).json()["data"] == []
            assert (await client.get(f"{base}/resources?action=archive:download", headers=staff_auth)).json()["data"] == []

            summary = await client.get(f"{base}/resources?action=metric:summary", headers=staff_auth)
            export = await client.get(f"{base}/resources?action=metric:export", headers=staff_auth)
            assert [row["name"] for row in summary.json()["data"]] == ["cardio", "emergency"]
            assert [row["name"] for row in export.json()["data"]] == ["cardio"]

            request_body = {
                "resource_id": cardio.id,
                "action": "archive:download",
                "reason": "审批联调",
                "ends_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            }
            assert (await client.post(f"{base}/grant-requests", headers=other_auth, json=request_body)).status_code == 404
            submitted = await client.post(f"{base}/grant-requests", headers=staff_auth, json=request_body)
            assert submitted.status_code == 200, submitted.text
            request_id = submitted.json()["data"]["id"]
            replay = await client.post(f"{base}/grant-requests", headers=staff_auth, json=request_body)
            assert replay.json()["data"]["id"] == request_id
            assert (await client.get(f"{base}/grant-requests", headers=other_auth)).json()["data"] == []
            decision_url = f"{base}/grant-requests/{request_id}/decision"
            decision = {"decision": "approve", "reason": "同意限时下载"}
            assert (await client.post(decision_url, headers=staff_auth, json=decision)).status_code == 403
            if engine.dialect.name == "postgresql":
                decisions = await asyncio.gather(
                    client.post(decision_url, headers=admin_auth, json=decision),
                    client.post(decision_url, headers=admin_auth, json=decision),
                )
                approved, repeated = sorted(decisions, key=lambda item: item.status_code)
            else:
                approved = await client.post(decision_url, headers=admin_auth, json=decision)
                repeated = await client.post(decision_url, headers=admin_auth, json=decision)
            assert approved.status_code == 200, approved.text
            approved_grant = approved.json()["data"]["grant_id"]
            assert repeated.status_code == 409
            download = await client.get(f"{base}/resources?action=archive:download", headers=staff_auth)
            assert [row["id"] for row in download.json()["data"]] == [cardio.id]
            assert (await client.get(f"{base}/resources?action=archive:print", headers=staff_auth)).json()["data"] == []
            with monkeypatch.context() as clock:
                clock.setattr(
                    "app.plugin.module_hospital.access.utcnow",
                    lambda: (datetime.now(UTC) + timedelta(hours=2)).replace(tzinfo=None),
                )
                assert (await client.get(f"{base}/resources?action=archive:download", headers=staff_auth)).json()["data"] == []
            request_list = await client.get(f"{base}/grant-requests", headers=staff_auth)
            assert request_list.json()["data"][0]["status"] == "approved"

            grant = {
                "user_id": staff.id,
                "role_id": roles["archive_contributor"].id,
                "scope": "resource",
                "scope_id": cardio.id,
                "effect": "deny",
                "reason": "联调显式禁止",
            }
            response = await client.post(f"{base}/grants", headers=admin_auth, json=grant)
            assert response.status_code == 200, response.text
            grant_id = response.json()["data"]["id"]
            assert (await client.get(f"{base}/resources", headers=staff_auth)).json()["data"] == []
            assert (await client.get(f"{base}/resources?action=archive:download", headers=staff_auth)).json()["data"] == []
            response = await client.patch(f"{base}/grants/{grant_id}/revoke", headers=admin_auth, json={"reason": "解除禁止"})
            assert response.status_code == 200
            assert len((await client.get(f"{base}/resources", headers=staff_auth)).json()["data"]) == 1

            response = await client.patch(f"{base}/appointments/{appointment_id}/revoke", headers=admin_auth, json={"reason": "岗位调整"})
            assert response.status_code == 200
            assert (await client.get(f"{base}/resources", headers=staff_auth)).json()["data"] == []
            assert (await client.get(f"{base}/resources?action=archive:download", headers=staff_auth)).json()["data"] == []
            revoked = await client.patch(f"{base}/grants/{approved_grant}/revoke", headers=admin_auth, json={"reason": "联调撤权"})
            assert revoked.status_code == 200
        async with sessions() as db:
            access = HospitalAccessService(db, tenant_id, staff.id)
            assert not await access.authorize("archive:view", cardio.id)
            assert not await HospitalAccessService(db, tenant_id, 0).authorize("archive:view", cardio.id)
            assert await db.scalar(select(func.count()).select_from(GrantRequest)) == 1
            assert await db.scalar(select(Resource.owner_dept_id).where(Resource.id == cardio.id)) == cardio.owner_dept_id
            actual_user = await dependencies._load_user_from_db(db, staff.id, staff.username)
            assert any(menu.route_name == "HospitalFoundation" for role in actual_user.roles for menu in role.menus)
    finally:
        await engine.dispose()
