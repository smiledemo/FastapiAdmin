import asyncio
import os
from copy import deepcopy

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.controller import FoundationRouter
from app.plugin.module_hospital.metric.controller import MetricRouter
from app.plugin.module_hospital.model import Audit, Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def count_formula():
    return {
        "kind": "count",
        "unit": "人次",
        "direction": "neutral",
        "numerator": "已完成评估的人次",
        "inclusion": "纳入已签字的评估",
        "exclusion": "排除作废记录",
        "dedupe_keys": ["encounter_id"],
        "nulls": "error",
        "anomalies": "负数退回核验",
        "business_date": "evaluation_date",
        "periods": ["month", "quarter"],
        "dimensions": ["campus", "department"],
        "cutoff_rule": "次月五日封账",
        "late_rule": "封账后补报须说明",
        "source_note": "护理评估登记簿",
        "mapping_note": "按评估日期的院区科室归属",
        "references": [
            {"system": "assessment", "edition": "本地验收版", "code": "3.1"},
            {"system": "national", "edition": "样例 1", "code": "N1"},
            {"system": "provincial", "edition": "样例 1", "code": "P1"},
            {"system": "operations", "edition": "样例 1", "code": "O1"},
        ],
    }


@pytest.mark.asyncio
async def test_metric_registry_review_release_and_rollback(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_METRICS_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'metrics.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(MetricRouter, prefix="/hospital")
    app.include_router(FoundationRouter, prefix="/hospital")
    app.state.redis = store = SessionStore()

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "metric_admin", demo=True, passwords={})
            department_id = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            other = TenantModel(code="METRICOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            editor, reviewer, peer, publisher, viewer, outsider = [
                UserModel(tenant_id=tid, username=f"metric_{name}", name=name, password="fixture")
                for tid, name in ((tenant, "editor"), (tenant, "reviewer"), (tenant, "peer"), (tenant, "publisher"), (tenant, "viewer"), (other.id, "outsider"))
            ]
            db.add_all([editor, reviewer, peer, publisher, viewer, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grants = [
                (editor, "metric_editor"),
                (editor, "metric_reviewer"),
                (editor, "metric_publisher"),
                (reviewer, "metric_reviewer"),
                (peer, "metric_reviewer"),
                (publisher, "metric_publisher"),
                (viewer, "metric_viewer"),
            ]
            db.add_all(
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=department_id, starts_at=utcnow(), effect="allow", max_classification=1, reason="指标联调")
                for user, role in grants
            )
        edit, review, second, publish, view, outside = (store.headers(user, user.tenant_id) for user in (editor, reviewer, peer, publisher, viewer, outsider))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:

            async def call(method, route, auth=edit, *, key=None, status=200, **kwargs):
                response = await client.request(method, "/hospital" + route, headers=auth | ({"Idempotency-Key": key} if key else {}), **kwargs)
                assert response.status_code == status, response.text
                if status == 200 and method == "GET" and route.startswith("/metrics"):
                    assert response.headers.get("cache-control") == "private, no-store"
                return response.json()["data"] if status == 200 else None

            path = "/metrics"
            formula = count_formula()
            create = {
                "code": "ASSESS-CNT",
                "name": "护理评估",
                "department_id": department_id,
                "campus_id": campus,
                "responsible_id": editor.id,
                "classification": 1,
                "formula": formula,
                "reason": "建立字典",
            }
            assert (await call("GET", path + "/options"))["can_create"]
            assert not (await call("GET", path + "/options", view))["can_create"]
            assert (await call("GET", path + "/people", params={"keyword": "editor"}))[0]["id"] == editor.id
            await call("POST", path, view, key="denied", status=403, json=create)
            await call("POST", path, key="bad-tz", status=422, json=dict(create, formula=dict(formula, timezone="Unknown/Nope")))
            await call("POST", path, key="bad-count", status=422, json=dict(create, formula=dict(formula, precision=2)))
            await call("POST", path, key="bad-dim", status=422, json=dict(create, formula=dict(formula, dimensions=["campus", "campus"])))
            await call("POST", path, key="bad-scope", status=403, json=dict(create, classification=2))
            number = (await call("POST", path, key="create", json=create))["id"]
            assert (await call("POST", path, key="create", json=create))["id"] == number
            await call("POST", path, key="same-code", status=409, json=dict(create, code="assess-cnt"))
            definition = path + f"/{number}"
            versions = definition + "/versions"
            assert not (await call("GET", path, view))["items"]
            hidden = await call("GET", "/foundation/resources", view, params={"action": "metric:summary"})
            assert all(item["name"] != create["name"] for item in hidden)
            await call("GET", definition, view, status=404)
            await call("GET", definition, outside, status=404)
            draft = (await call("GET", definition))["working"]
            version = versions + f"/{draft['id']}"
            event = 0

            async def action(route, act, auth=edit, *, revision=None, status=200, key=None):
                nonlocal event
                event += 1
                if revision is None:
                    revision = (await call("GET", route, auth))["revision"]
                return await call("POST", route + "/actions", auth, key=key or f"action-{event}", status=status, json={"revision": revision, "action": act, "reason": "核对样例并记录依据"})

            saved = await call("PUT", version, key="edit-draft", json={"revision": 0, "formula": formula, "reason": "核对", "important": False})
            assert saved["revision"] == 1
            await action(version, "submit")
            assert (await call("GET", path, review, params={"pending": True}))["items"][0]["id"] == number
            await action(version, "approve", status=409)
            returned = await action(version, "return", review)
            assert returned["status"] == "draft"
            await action(version, "submit")
            assert (await action(version, "approve", review))["status"] == "approved"
            await action(version, "publish", edit, status=409)
            released = await action(version, "publish", publish, key="publish-first")
            assert await action(version, "publish", publish, revision=released["revision"] - 1, key="publish-first") == released
            first = await call("GET", version, view)
            assert first["active"] and first["published_at"] and "events" not in first
            assert first["formula"]["references"][0]["code"] == "3.1"

            ratio = deepcopy(formula)
            ratio.update(kind="ratio", unit="%", denominator="应评估人数", zero_denominator="null", ratio_scale="percent", precision=2, rounding="half_even", threshold="95.25")
            await call("POST", versions, key="invalid-ratio", status=422, json={"formula": dict(ratio, denominator=None), "reason": "分母校验"})
            if postgres:
                operations = await asyncio.gather(
                    *(client.post("/hospital" + versions, headers=edit | {"Idempotency-Key": key}, json={"formula": ratio, "reason": "修订样例口径"}) for key in ("race-a", "race-b"))
                )
                assert sorted(row.status_code for row in operations) == [200, 409]
                update = next(row.json()["data"] for row in operations if row.status_code == 200)
            else:
                update = await call("POST", versions, key="new-ratio", json={"formula": ratio, "reason": "修订样例口径"})
            assert update["important"]
            next_path = versions + f"/{update['id']}"
            assert (await call("GET", definition, view))["working"] is None
            await call("GET", next_path, view, status=404)
            await action(next_path, "submit")
            assert (await action(next_path, "approve", review))["status"] == "pending_review"
            await action(next_path, "approve", review, status=409)
            await action(next_path, "withdraw")
            await action(next_path, "submit")
            assert (await action(next_path, "approve", second))["status"] == "pending_review"
            assert (await action(next_path, "approve", review))["status"] == "approved"
            await action(next_path, "publish", publish)
            assert (await call("GET", next_path, view))["formula"]["threshold"] == "95.25"
            assert (await call("GET", version, view))["formula"] == first["formula"]
            await call("PUT", version, key="immutable", status=409, json={"revision": first["revision"], "formula": ratio, "reason": "禁止改写", "important": False})

            rolled = await call("POST", definition + "/rollback", key="rollback", json={"version_id": draft["id"], "reason": "恢复第一版"})
            rollback_path = versions + f"/{rolled['id']}"
            assert rolled["important"] and rolled["rollback_from"] == draft["id"]
            assert (await call("GET", definition, view))["active"]["id"] == update["id"]
            await action(rollback_path, "submit")
            await action(rollback_path, "approve", review)
            await action(rollback_path, "approve", second)
            await action(rollback_path, "publish", publish)
            assert (await call("GET", rollback_path, view))["formula"] == first["formula"]
            assert (await call("GET", definition, view))["active"]["id"] == rolled["id"]
            assert len((await call("GET", definition, view))["versions"]) == 3
            await call("POST", path, key="same-name", json=dict(create, code="ASSESS-LOCAL"))
            assert len((await call("GET", path, params={"keyword": create["name"]}))["items"]) == 2
            async with sessions() as db:
                audits = list(await db.scalars(select(Audit).where(Audit.tenant_id == tenant, Audit.action == "metric.definition.publish")))
                assert len(audits) == 3
    finally:
        await engine.dispose()
