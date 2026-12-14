import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import READ_AUTH_REQUEST, READ_AUTH_REVIEW
from app.plugin.module_hospital.integration import read_authorization
from app.plugin.module_hospital.integration.controller import InventoryRouter, ReadAuthorizationRouter
from app.plugin.module_hospital.integration.model import IntegrationInventory
from app.plugin.module_hospital.integration.schema import InterfaceDetails
from app.plugin.module_hospital.model import Audit, HospitalRole
from app.plugin.module_hospital.seed import DEMO_CODE, initial_grant, initialize_hospital


@pytest.mark.asyncio
async def test_source_read_authorization_lifecycle(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_INVENTORY_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'read-auth.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    app.include_router(InventoryRouter, prefix="/hospital")
    app.include_router(ReadAuthorizationRouter, prefix="/hospital")
    app.state.redis = store = SessionStore()
    handle_exception(app)
    base = "/hospital/integration/read-authorizations"
    now = datetime.now(UTC).replace(microsecond=0)
    clock = now
    monkeypatch.setattr(read_authorization, "utcnow", lambda: clock.replace(tzinfo=None))

    try:
        if not postgres:
            async with engine.begin() as connection:
                tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
                await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "read_auth_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.tenant_id == tenant, UserModel.username == "read_auth_admin"))
            other = TenantModel(code="READAUTHOTHER", name="只读授权隔离医院")
            db.add(other)
            await db.flush()
            requester, reviewer, foreign = [
                UserModel(tenant_id=owner, username=name, name=name, password="unused") for owner, name in ((tenant, "source_requester"), (tenant, "source_reviewer"), (other.id, "source_foreign"))
            ]
            foreign_role = HospitalRole(tenant_id=other.id, code="source_manager", name="隔离联调", actions=[READ_AUTH_REQUEST, READ_AUTH_REVIEW])
            db.add_all([requester, reviewer, foreign, foreign_role])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            await initial_grant(db, tenant, requester.id, roles["integration_read_auth_requester"])
            await initial_grant(db, tenant, requester.id, roles["integration_read_auth_reviewer"])
            await initial_grant(db, tenant, reviewer.id, roles["integration_read_auth_reviewer"])
            await initial_grant(db, tenant, reviewer.id, roles["integration_inventory_reviewer"])
            await initial_grant(db, other.id, foreign.id, foreign_role.id)
            payload = InterfaceDetails(
                system="HIS",
                product="合成访视系统",
                vendor="联调",
                source_version="1.0",
                fields=[{"name": name, "data_type": kind, "meaning": name} for name, kind in (("visit_ref", "text"), ("changed_at", "timestamp"), ("masked_code", "text"), ("unneeded", "text"))],
                interface_reference="IF-TEST",
                grain="每次就诊",
                encoding="UTF-8",
                primary_key=["visit_ref"],
                change_mode="watermark",
                watermark_field="changed_at",
                protocol="database",
                topology="read_replica",
                deletion="soft_delete",
                frequency="每日",
                service_window="每日 02:00 至 03:00",
                owner_id=admin.id,
                department_id=admin.dept_id,
                failure_policy="保留上次水位",
                sample_reference="SYNTHETIC-ROWS",
                protection="masked_record",
            ).model_dump(mode="json")
            interfaces = [
                IntegrationInventory(
                    tenant_id=tenant,
                    kind="interface",
                    code=code,
                    title=code,
                    group_code="HIS",
                    revision=2,
                    payload=details,
                    status=status,
                    exclusion=False,
                    last_editor_id=admin.id,
                    created_at=now.replace(tzinfo=None),
                    updated_at=now.replace(tzinfo=None),
                )
                for code, status, details in (
                    ("SYNTHETIC-ONLINE", "confirmed", payload),
                    ("SYNTHETIC-DRAFT", "draft", payload),
                    ("SYNTHETIC-OFFLINE", "confirmed", dict(payload, protocol="file", topology="offline_extract")),
                )
            ]
            db.add_all(interfaces)
            await db.flush()

        online, unconfirmed, offline = interfaces
        request_headers, review_headers, foreign_headers, admin_headers = (store.headers(user, user.tenant_id) for user in (requester, reviewer, foreign, admin))
        application = {
            "interface_id": online.id,
            "source_revision": 2,
            "target_ref": "TEST-VIEW",
            "fields": ["visit_ref", "changed_at", "masked_code"],
            "credential_ref": "cred:fixture-reader",
            "network_ref": "NET-TEST",
            "starts_at": (now + timedelta(minutes=1)).isoformat(),
            "ends_at": (now + timedelta(hours=1)).isoformat(),
            "timeout_seconds": 10,
            "max_rows_per_request": 200,
            "min_interval_seconds": 30,
            "reason": "脱敏测试",
        }

        async def resolve(**overrides):
            scope = {"tenant_id": tenant, "interface_id": online.id, "target_ref": "TEST-VIEW", "fields": ["masked_code"]}
            async with sessions() as db:
                return await read_authorization.require_read_scope(db, **(scope | overrides))

        async def denied(**overrides):
            with pytest.raises(HTTPException) as error:
                await resolve(**overrides)
            assert error.value.status_code == 403

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, path="", headers=request_headers, *, expected=200, **kwargs):
                result = await client.request(method, base + path, headers=headers, **kwargs)
                assert result.status_code == expected, result.text
                if expected == 200:
                    assert result.headers["cache-control"] == "private, no-store"
                    return result.json()["data"]

            async def act(row, action, headers=review_headers, *, expected=200, evidence=None):
                body = {"action": action, "revision": row["revision"], "reason": "隔离联调"}
                if evidence:
                    body["evidence_ref"] = evidence
                return await call("POST", f"/{row['id']}/actions", headers, expected=expected, json=body)

            await call("GET", headers=admin_headers, expected=403)
            await call("GET", "/sources", review_headers, expected=403)
            assert not (await call("GET", "/sources", foreign_headers))["items"]
            sources = (await call("GET", "/sources", params={"keyword": "ONLINE"}))["items"]
            assert [row["id"] for row in sources] == [online.id]
            assert sources[0]["required"] == ["visit_ref", "changed_at"]
            await call("POST", headers=foreign_headers, expected=404, json=application)
            await call("POST", expected=409, json=application | {"interface_id": unconfirmed.id})
            await call("POST", expected=409, json=application | {"source_revision": 1})
            for invalid in (
                {"fields": ["visit_ref", "changed_at", "unknown"]},
                {"fields": ["visit_ref"]},
                {"password": "synthetic-value"},
                {"network_ref": None},
                {"credential_ref": "postgresql://user:secret@localhost"},
                {"starts_at": now.replace(tzinfo=None).isoformat()},
                {"interface_id": offline.id},
            ):
                await call("POST", expected=422, json=application | invalid)

            if postgres:
                responses = await asyncio.gather(*(client.post(base, headers=request_headers, json=application) for _ in range(2)))
                assert sorted(response.status_code for response in responses) == [200, 409]
                pending = next(response.json()["data"] for response in responses if response.status_code == 200)
            else:
                pending = await call("POST", json=application)
            assert pending["effective_status"] == "pending"
            await denied()
            assert not (await call("GET", headers=foreign_headers))["items"]
            await act(pending, "approve", foreign_headers, expected=404, evidence="TEST-APPROVAL")
            await act(pending, "approve", request_headers, expected=403, evidence="TEST-APPROVAL")
            await act(pending, "approve", expected=422)
            if postgres:
                results = await asyncio.gather(
                    *(
                        client.post(
                            f"{base}/{pending['id']}/actions",
                            headers=review_headers,
                            json={"action": "approve", "revision": pending["revision"], "reason": "并发验证", "evidence_ref": "TEST-APPROVAL"},
                        )
                        for _ in range(2)
                    )
                )
                assert sorted(response.status_code for response in results) == [200, 409]
                approved = next(response.json()["data"] for response in results if response.status_code == 200)
            else:
                approved = await act(pending, "approve", evidence="TEST-APPROVAL")
            assert approved["effective_status"] == "scheduled"
            await denied()
            clock = now + timedelta(minutes=1)
            resolved = await resolve()
            assert resolved["authorization_id"] == approved["id"] and resolved["timeout_seconds"] == 10
            assert resolved["fields"] == ["masked_code"]
            await denied(fields=[])
            await denied(fields=["unneeded"])
            await denied(target_ref="ANOTHER-VIEW")
            await denied(tenant_id=other.id)
            await act(pending, "revoke", expected=409)
            assert (await act(approved, "revoke"))["effective_status"] == "revoked"
            await denied()

            second = await act(await call("POST", json=application), "approve", evidence="TEST-RENEWAL")
            assert second["effective_status"] == "active"
            clock = now + timedelta(hours=1)
            await denied()
            records = (await call("GET"))["items"]
            assert next(row for row in records if row["id"] == second["id"])["effective_status"] == "expired"

            later = application | {"ends_at": (now + timedelta(hours=2)).isoformat()}
            third = await act(await call("POST", json=later), "approve", evidence="TEST-THIRD")
            assert (await resolve())["authorization_id"] == third["id"]
            reopened = await client.post(
                f"/hospital/integration/inventory/{online.id}/actions", headers=review_headers, json={"action": "reopen", "revision": online.revision, "reason": "接口版本调整"}
            )
            assert reopened.status_code == 200, reopened.text
            await denied()
            assert (await call("GET"))["items"][0]["effective_status"] == "stale"

            offline_request = later | {"interface_id": offline.id, "credential_ref": None, "network_ref": None}
            pending_offline = await call("POST", json=offline_request)
            assert (await act(pending_offline, "withdraw", request_headers))["effective_status"] == "withdrawn"
            assert (await act(await call("POST", json=offline_request), "reject"))["effective_status"] == "rejected"

        async with sessions() as db:
            events = list(await db.scalars(select(Audit).where(Audit.tenant_id == tenant, Audit.target_id == approved["id"], Audit.action.startswith("integration.read_auth.")).order_by(Audit.id)))
            assert [row.action.rsplit(".", 1)[1] for row in events] == ["submit", "approve", "revoke"]
            assert events[1].details["evidence_ref"] == "TEST-APPROVAL"
            assert events[2].actor_id == reviewer.id
    finally:
        await engine.dispose()
