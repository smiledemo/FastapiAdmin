import asyncio
import base64
import json
import os
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import COLLECTOR_RUN, QUALITY_FINDINGS, QUALITY_RULES, QUALITY_RUN, utcnow
from app.plugin.module_hospital.integration import collector_service, controller, quality_service
from app.plugin.module_hospital.integration.collector_adapter import SeaTunnelCollector
from app.plugin.module_hospital.integration.model import IntegrationCollectorRun, IntegrationInventory, IntegrationReadAuthorization
from app.plugin.module_hospital.integration.quality_adapter import EngineResult, QualityError, QualitySnapshot
from app.plugin.module_hospital.model import Audit, HospitalRole
from app.plugin.module_hospital.seed import DEMO_CODE, initial_grant, initialize_hospital


@pytest.mark.asyncio
async def test_collector_run_keeps_identity_across_lost_submission_response(tmp_path, monkeypatch):
    database = os.environ.get("HOSPITAL_INVENTORY_TEST_DATABASE_URL")
    engine = create_async_engine(database or f"sqlite+aiosqlite:///{tmp_path / 'collector.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    app.include_router(controller.CollectorRouter, prefix="/hospital")
    app.include_router(controller.WatermarkRouter, prefix="/hospital")
    app.include_router(controller.QualityRouter, prefix="/hospital")
    app.state.redis = store = SessionStore()
    handle_exception(app)
    base = "/hospital/integration/collector-runs"
    try:
        if not database:
            async with engine.begin() as connection:
                tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
                await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant_id = await initialize_hospital(db, DEMO_CODE, "collector_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.tenant_id == tenant_id, UserModel.username == "collector_admin"))
            outside = TenantModel(code="COLLECTOROUTSIDE", name="采集测试隔离医院")
            db.add(outside)
            await db.flush()
            operator = UserModel(tenant_id=tenant_id, username="collector_operator", name="联调操作员", password="unused")
            foreign = UserModel(tenant_id=outside.id, username="collector_foreign", name="另一院操作员", password="unused")
            other_role = HospitalRole(tenant_id=outside.id, code="collector", name="采集操作员", actions=[COLLECTOR_RUN, QUALITY_RUN, QUALITY_RULES, QUALITY_FINDINGS])
            db.add_all([operator, foreign, other_role])
            await db.flush()
            role = await db.scalar(select(HospitalRole.id).where(HospitalRole.tenant_id == tenant_id, HospitalRole.code == "integration_collector_operator"))
            await initial_grant(db, tenant_id, operator.id, role)
            for name, user in (
                ("integration_quality_reviewer", admin),
                ("integration_quality_rule_manager", admin),
                ("integration_quality_operator", operator),
            ):
                quality_role = await db.scalar(
                    select(HospitalRole.id).where(
                        HospitalRole.tenant_id == tenant_id,
                        HospitalRole.code == name,
                    )
                )
                await initial_grant(db, tenant_id, user.id, quality_role)
            await initial_grant(db, outside.id, foreign.id, other_role.id)
            now = utcnow()
            fields = ["event_id", "changed_at", "masked_code"]
            interfaces = [
                IntegrationInventory(
                    tenant_id=tenant_id,
                    kind="interface",
                    code=code,
                    title=code,
                    group_code="HIS",
                    status="confirmed",
                    revision=2,
                    payload={},
                    exclusion=False,
                    last_editor_id=admin.id,
                    created_at=now,
                    updated_at=now,
                )
                for code in ("COLLECTOR-TEST-1", "COLLECTOR-TEST-2")
            ]
            db.add_all(interfaces)
            await db.flush()
            for source in interfaces:
                db.add(
                    IntegrationReadAuthorization(
                        tenant_id=tenant_id,
                        interface_id=source.id,
                        source_revision=2,
                        revision=1,
                        status="approved",
                        terms={
                            "target_ref": "readonly-view",
                            "credential_ref": "cred:fixture",
                            "network_ref": "isolated",
                            "protocol": "database",
                            "topology": "read_replica",
                            "service_window": "全天",
                            "fields": fields,
                            "timeout_seconds": 12,
                            "max_rows_per_request": 2,
                            "min_interval_seconds": 60,
                        },
                        starts_at=now - timedelta(hours=1),
                        ends_at=now + timedelta(hours=1),
                        submitted_by=operator.id,
                        reviewed_by=admin.id,
                        evidence_ref="FIXTURE-RO",
                        created_at=now,
                        updated_at=now,
                    )
                )

        sensitive = "fixture-password-not-for-response"
        source_profile = {"host": "127.0.0.1", "port": 15421, "database": "source", "user": "reader", "password": sensitive}
        staging_profile = {"host": "127.0.0.1", "port": 15422, "database": "staging", "user": "writer", "password": sensitive}
        config = tmp_path / "collector.json"
        config.touch(mode=0o600)
        config.write_text(
            json.dumps(
                {
                    "endpoint": "http://127.0.0.1:18080",
                    "engine_ref": "fixture-zeta",
                    "bindings": [
                        {
                            "tenant_id": tenant_id,
                            "interface_id": source.id,
                            "source_revision": 2,
                            "target_ref": "readonly-view",
                            "credential_ref": "cred:fixture",
                            "network_ref": "isolated",
                            "template": "events",
                            "version": "v1",
                            "source": source_profile,
                            "source_schema": "source_data",
                            "source_table": "events",
                            "staging": staging_profile,
                            "staging_schema": "staging",
                            "columns": fields,
                            "order_by": ["event_id"],
                            "watermark": ["changed_at", "event_id"],
                            "service_window": "全天",
                            "timezone": "Asia/Shanghai",
                            "window_start": "00:00",
                            "window_end": "00:00",
                        }
                        for source in interfaces
                    ],
                }
            )
        )
        monkeypatch.setattr(settings, "HOSPITAL_COLLECTOR_CONFIG_FILE", str(config))
        engine_jobs = {}
        submits = []

        async def provider(request):
            if request.url.path == "/submit-job":
                job = request.url.params["jobId"]
                name = request.url.params["jobName"]
                config_body = json.loads(request.content)
                query = config_body["source"][0]["query"]
                assert 'FROM "source_data"."events"' in query and "LIMIT 2" in query and "> (" in query and "<= (" in query
                assert "read_only%3Don" in config_body["source"][0]["url"]
                assert config_body["sink"][0]["table"].endswith(job)
                async with sessions() as db:
                    saved = await db.scalar(select(IntegrationCollectorRun).where(IntegrationCollectorRun.external_id == job))
                    assert saved and saved.status == "submitting"
                submits.append(job)
                engine_jobs[job] = {"jobId": job, "jobName": name, "jobStatus": "RUNNING"}
                if len(submits) == 1:
                    raise httpx.ReadTimeout("simulated lost accept", request=request)
                return httpx.Response(200, json={"jobId": job, "jobName": name})
            if request.url.path == "/stop-job":
                job = json.loads(request.content)["jobId"]
                engine_jobs[job]["jobStatus"] = "CANCELED"
                return httpx.Response(200, json={"jobId": job})
            job = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=engine_jobs.get(job, {"jobId": job}))

        monkeypatch.setattr(controller, "SeaTunnelCollector", lambda config: SeaTunnelCollector(config, httpx.MockTransport(provider)))
        operator_headers, outside_headers, admin_headers = (store.headers(user, user.tenant_id) for user in (operator, foreign, admin))
        body = {
            "interface_id": interfaces[0].id,
            "request_key": "run-v1",
            "template": "events",
            "fields": fields,
            "lower": {"changed_at": "2026-01-01T00:00:00Z", "event_id": 1},
            "upper": {"changed_at": "2026-01-01T00:00:00Z", "event_id": 4},
        }
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, path="", headers=operator_headers, *, status=200, **kwargs):
                response = await client.request(method, base + path, headers=headers, **kwargs)
                assert response.status_code == status, response.text
                assert sensitive not in response.text
                if status == 200:
                    assert response.headers["cache-control"] == "private, no-store"
                    return response.json()["data"]

            await call("POST", headers=admin_headers, status=403, json=body)
            await call("POST", status=422, json=body | {"sql": "SELECT something"})
            await call("POST", status=422, json=body | {"fields": ["event_id", "changed_at", "unapproved"]})
            await call("POST", status=422, json=body | {"upper": body["lower"]})
            if database:
                results = await asyncio.gather(*(call("POST", json=body) for _ in range(2)))
                run = next(row for row in results if row["status"] == "unknown")
                assert len({row["id"] for row in results}) == 1
            else:
                run = await call("POST", json=body)
            assert run["status"] == "unknown" and run["snapshot_ref"] is None
            run_path = f"/{run['id']}"
            assert (await call("POST", json=body))["id"] == run["id"] and len(submits) == 1
            await call("POST", status=409, json=body | {"fields": fields[:2]})
            await call("POST", status=409, json=body | {"request_key": "another-run"})
            await call("GET", run_path, outside_headers, status=404)
            await call("POST", run_path + "/cancel", outside_headers, status=404)
            await call("GET", run_path + "/result", status=409)
            assert (await call("POST", run_path + "/sync"))["status"] == "running"
            engine_jobs[run["external_id"]].update(jobStatus="FINISHED", metrics={"SinkWriteCount": "2"})
            assert (await call("POST", run_path + "/sync"))["status"] == "succeeded"
            engine_jobs.clear()
            result = await call("GET", run_path + "/result")
            assert result["row_count"] == 2 and result["at_read_limit"] and result["snapshot_ref"]
            assert result["request"]["upper"]["event_id"] == 4 and result["log_ref"].endswith(run["external_id"])
            await call("POST", status=409, json=body | {"request_key": "rate-limited"})

            other = await call("POST", json=body | {"interface_id": interfaces[1].id, "request_key": "cancel-me"})
            assert (await call("POST", f"/{other['id']}/cancel"))["status"] == "canceling"
            assert (await call("POST", f"/{other['id']}/sync"))["status"] == "canceled"
            async with sessions.begin() as db:
                authorization = await db.scalar(select(IntegrationReadAuthorization).where(IntegrationReadAuthorization.interface_id == interfaces[1].id))
                authorization.status = "revoked"
            await call("POST", status=403, json=body | {"interface_id": interfaces[1].id, "request_key": "revoked"})

            batches = await verify_watermark(client, call, body, operator_headers, outside_headers, engine_jobs, submits, config, monkeypatch, bool(database))
            await verify_quality(client, batches, admin_headers, operator_headers, outside_headers, tenant_id, body, tmp_path, monkeypatch, bool(database))

        async with sessions() as db:
            actions = set(await db.scalars(select(Audit.action).where(Audit.tenant_id == tenant_id, Audit.target_id == run["id"])))
            assert {"integration.collector.submit", "integration.collector.unknown", "integration.collector.succeeded"} <= actions
    finally:
        await engine.dispose()


async def verify_watermark(client, run_call, direct_input, operator, outside, jobs, submissions, config, monkeypatch, concurrent):
    base = "/hospital/integration/collection-streams"
    initial = direct_input["lower"]
    now = utcnow() + timedelta(minutes=2)
    monkeypatch.setattr(collector_service, "utcnow", lambda: now)

    async def call(method, path="", *, status=200, headers=operator, **kwargs):
        response = await client.request(method, base + path, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    init = {key: direct_input[key] for key in ("interface_id", "template", "fields")}
    init.update(baseline=initial, baseline_evidence="SOURCE-BASELINE")
    stream = await call("POST", json=init)
    stream_path = f"/{stream['id']}"
    batches = stream_path + "/batches"
    baseline = stream["baseline"]
    assert (await call("POST", json=init))["id"] == stream["id"]
    await call("POST", status=409, json=init | {"baseline_evidence": "OTHER-EVIDENCE"})
    await call("GET", stream_path, status=404, headers=outside)
    await call("GET", batches, status=404, headers=outside)
    assert (await call("GET", headers=outside))["items"] == []

    def body(key, upper_id, timestamp=initial["changed_at"]):
        return {"request_key": key, "upper": {"changed_at": timestamp, "event_id": upper_id}, "upper_evidence": "SOURCE-SEALED"}

    async def verify_cursor(cursor):
        assert (await call("GET", stream_path))["watermark"] == cursor

    async def terminal(batch, state, *, read=None, written=None):
        job = jobs[batch["external_id"]]
        job["jobStatus"] = state
        if written is not None:
            job["metrics"] = {"SinkWriteCount": str(written)}
            if read is not None:
                job["metrics"]["SourceReceivedCount"] = str(read)
        return await run_call("POST", f"/{batch['run_id']}/sync")

    await call("POST", batches, status=422, json=body("bad-upper", 1))
    await call("POST", batches, status=422, json=body("future-upper", 4, "2099-01-01T00:00:00Z"))
    start = body("managed-first", 4)
    before = len(submissions)
    if concurrent:
        first, second = await asyncio.gather(call("POST", batches, json=start), call("POST", batches, json=start))
        assert first["id"] == second["id"]
    else:
        first = await call("POST", batches, json=start)
    assert len(submissions) == before + 1
    assert first["lower"] == baseline and first["disposition"] == "open"
    await call("POST", batches, status=409, json=body("parallel-window", 9))
    await call("POST", batches, status=404, headers=outside, json=body("foreign", 9))
    assert (await terminal(first, "FINISHED", written=1))["status"] == "unknown"
    await verify_cursor(baseline)
    if concurrent:
        duplicate_sync = await asyncio.gather(*(terminal(first, "FINISHED", read=1, written=1) for _ in range(2)))
        assert all(summary["watermark_disposition"] == "committed" for summary in duplicate_sync)
    else:
        assert (await terminal(first, "FINISHED", read=1, written=1))["watermark_disposition"] == "committed"
    checkpoint = first["upper"]
    await verify_cursor(checkpoint)
    saved = await call("POST", batches, json=body("managed-first", 4, "2026-01-01T08:00:00+08:00"))
    assert saved["id"] == first["id"] and saved["snapshot_ref"] and saved["source_count"] == 1
    await call("POST", batches, status=409, json=body("managed-first", 5))

    for suffix, state, read, written, outcome in (
        ("cap", "FINISHED", 2, 2, "read_limit"),
        ("mismatch", "FINISHED", 2, 1, "count_mismatch"),
        ("failed", "FAILED", None, None, "failed"),
        ("cancel", "CANCELED", None, None, "canceled"),
    ):
        now += timedelta(minutes=2)
        batch = await call("POST", batches, json=body(f"managed-{suffix}", 8))
        assert batch["lower"] == checkpoint
        if state == "CANCELED":
            assert (await run_call("POST", f"/{batch['run_id']}/cancel"))["status"] == "canceling"
        result = await terminal(batch, state, read=read, written=written)
        assert result["watermark_disposition"] == outcome and result["snapshot_ref"] is None
        detail = await run_call("GET", f"/{batch['run_id']}")
        assert detail["snapshot_ref"] is None
        await run_call("GET", f"/{batch['run_id']}/result", status=409)
        await verify_cursor(checkpoint)

    now += timedelta(minutes=2)
    empty = await call("POST", batches, json=body("managed-empty", 6))
    assert empty["lower"] == checkpoint
    assert (await terminal(empty, "FINISHED", read=0, written=0))["watermark_disposition"] == "committed"
    await verify_cursor(empty["upper"])
    assert [row["disposition"] for row in (await call("GET", batches))["items"]] == [
        "committed",
        "canceled",
        "failed",
        "count_mismatch",
        "read_limit",
        "committed",
    ]
    assert (await run_call("GET"))["items"][0]["watermark_disposition"] == "committed"
    reports = []

    async def compare(binding, candidate, reference):
        reports.append((candidate.id, reference.id if reference else None))
        if reference is None:
            return {"outcome": "recovered"}
        return {"outcome": "different", "added": 0, "missing": 0, "changed": 1}

    monkeypatch.setattr(collector_service, "compare_snapshots", compare)
    now += timedelta(minutes=2)
    historical = f"{batches}/{first['id']}/replays"
    replay_input = {"request_key": "historical-replay", "reason": "核对原区间"}
    await call("POST", historical, status=404, headers=outside, json=replay_input)
    await call("POST", historical, status=422, json=replay_input | {"upper": first["upper"]})
    before = len(submissions)
    if concurrent:
        replay, duplicate = await asyncio.gather(*(call("POST", historical, json=replay_input) for _ in range(2)))
        assert replay["id"] == duplicate["id"]
    else:
        replay = await call("POST", historical, json=replay_input)
    assert len(submissions) == before + 1 and replay["replay_of_id"] == first["id"]
    assert (replay["lower"], replay["upper"]) == (first["lower"], first["upper"])
    assert (await call("POST", historical, json=replay_input))["id"] == replay["id"]
    await call("POST", historical, status=409, json=replay_input | {"reason": "不同说明"})
    replay_path = f"{batches}/{replay['id']}"
    await call("POST", replay_path + "/reconcile", status=409)
    await terminal(replay, "FINISHED", read=1, written=1)
    assert (await call("GET", replay_path))["disposition"] == "open"
    if concurrent:
        a, b = await asyncio.gather(*(call("POST", replay_path + "/reconcile") for _ in range(2)))
        assert a == b
    else:
        a = await call("POST", replay_path + "/reconcile")
    assert a["disposition"] == "verified" and a["reconciliation"]["changed"] == 1 and len(reports) == 1
    assert a["reconciliation"]["baseline_batch_id"] == first["id"] and a["snapshot_ref"] is None
    await verify_cursor(empty["upper"])
    assert (await call("GET", f"{batches}/{first['id']}"))["snapshot_ref"] == saved["snapshot_ref"]

    now += timedelta(minutes=2)
    failed = await call("POST", batches, json=body("recovery-original", 9))
    await terminal(failed, "FAILED")
    now += timedelta(minutes=2)
    recovery = await call("POST", f"{batches}/{failed['id']}/replays", json={"request_key": "recover-window", "reason": "重采失败区间"})
    await terminal(recovery, "FINISHED", read=1, written=1)
    await verify_cursor(empty["upper"])
    recovered = await call("POST", f"{batches}/{recovery['id']}/reconcile")
    assert recovered["disposition"] == "committed" and recovered["reconciliation"]["outcome"] == "recovered"
    assert (await call("GET", f"{batches}/{failed['id']}"))["disposition"] == "failed"
    await verify_cursor(failed["upper"])

    before_config = config.read_text()
    revised = json.loads(before_config)
    revised["bindings"][0]["version"] = "v2"
    config.write_text(json.dumps(revised))
    await call("POST", batches, status=409, json=body("changed-template", 10))
    await call("POST", historical, status=409, json=replay_input | {"request_key": "wrong-version"})
    await verify_cursor(failed["upper"])
    config.write_text(before_config)
    return first, replay, empty, recovered


async def verify_quality(client, batches, operator, collector, outsider, tenant_id, source, tmp_path, monkeypatch, concurrent):
    first, replay, empty, recovered = batches
    config = tmp_path / "quality.json"
    config.touch(mode=0o600)
    profile = {
        "tenant_id": tenant_id,
        "interface_id": source["interface_id"],
        "template": source["template"],
        "template_version": "v1",
        "source_revision": 2,
        "rules_version": "q1",
        "rules": [{"id": "required", "field": "masked_code", "kind": "not_null", "max_unexpected": 0}],
    }
    config.write_text(json.dumps({"profiles": [profile]}))
    monkeypatch.setattr(settings, "HOSPITAL_QUALITY_CONFIG_FILE", str(config))
    snapshots = {first["run_id"]: "a" * 64, empty["run_id"]: "b" * 64, recovered["run_id"]: "c" * 64}
    evaluated = []

    async def snapshot(binding, run, rules=None):
        rows = [] if not run.row_count else [b'{"masked_code":null}' if run.id == recovered["run_id"] else b'{"masked_code":"GOOD"}']
        locators = [("2026-01-01T00:00:00+00:00", "9007199254740993")] if rows else []
        return QualitySnapshot(snapshots[run.id], rows, locators)

    class Adapter:
        def __init__(self, python):
            self.available = python != "/test/unavailable"

        async def evaluate(self, rules, rows):
            if not self.available:
                raise QualityError("quality_engine_unavailable")
            evaluated.append(rows)
            positions = [index for index, row in enumerate(rows) if json.loads(row)["masked_code"] is None]
            mask = bytes([sum(1 << index for index in positions)]) if rows else b""
            return EngineResult.model_validate(
                {
                    "version": "1.9.3",
                    "results": [{"id": rule.id, "element_count": len(rows), "unexpected_count": len(positions), "failure_mask": base64.b64encode(mask).decode()} for rule in rules],
                }
            )

    monkeypatch.setattr(quality_service, "quality_snapshot", snapshot)
    monkeypatch.setattr(controller, "GXCoreAdapter", Adapter)

    async def call(method, batch, suffix="", *, status=200, headers=operator, **kwargs):
        response = await client.request(method, f"/hospital/integration/quality/batches/{batch['id']}/runs{suffix}", headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            assert '"GOOD"' not in response.text
            return response.json()["data"]

    picker = "/hospital/integration/quality/streams"
    streams = (await client.get(picker, headers=operator)).json()["data"]["items"]
    assert any(row["id"] == first["stream_id"] for row in streams)
    assert all(set(row) == {"id", "template", "template_version", "fields"} for row in streams)
    committed_path = f"{picker}/{first['stream_id']}/batches"
    available = (await client.get(committed_path, headers=operator)).json()["data"]["items"]
    assert first["id"] in {row["id"] for row in available}
    assert replay["id"] not in {row["id"] for row in available}
    assert (await client.get(committed_path, headers=outsider)).status_code == 404

    request = {"request_key": "quality-first", "rules_version": "q1"}
    await call("POST", first, status=404, headers=outsider, json=request)
    await call("POST", replay, status=409, json=request)
    await call("POST", first, status=422, json=request | {"snapshot_ref": "staging.example"})
    if concurrent:
        passed, repeated = await asyncio.gather(*(call("POST", first, json=request) for _ in range(2)))
        assert passed == repeated
    else:
        passed = await call("POST", first, json=request)
    assert len(evaluated) == 1 and passed["status"] == "passed"
    assert (await call("POST", first, json=request))["id"] == passed["id"]
    assert (await call("GET", first))["items"] == [passed]
    check = f"/{passed['id']}"
    assert (await call("GET", first, check + "/release"))["eligible"]
    await call("GET", empty, check + "/release", status=404)
    for batch, diagnostic in ((empty, "quality_empty_snapshot"), (recovered, None)):
        rejected = await call("POST", batch, json=request)
        assert rejected["status"] == "rejected" and rejected["diagnostic"] == diagnostic
        await call("GET", batch, f"/{rejected['id']}/release", status=409)
    snapshots[first["run_id"]] = "d" * 64
    await call("GET", first, check + "/release", status=409)
    snapshots[first["run_id"]] = "a" * 64
    with monkeypatch.context() as offline:
        offline.setattr(settings, "HOSPITAL_QUALITY_PYTHON", "/test/unavailable")
        error = await call("POST", first, json=request | {"request_key": "engine-unavailable"})
        assert error["status"] == "error" and error["diagnostic"] == "quality_engine_unavailable"
        await call("GET", first, f"/{error['id']}/release", status=409)
    profile["rules"][0]["max_unexpected"] = 1
    config.write_text(json.dumps({"profiles": [profile]}))
    await call("POST", recovered, status=409, json=request | {"request_key": "changed-rule"})
    await call("GET", first, check + "/release", status=409)
    assert (await call("GET", first, check))["status"] == "passed"

    rules_path = f"/hospital/integration/quality/streams/{first['stream_id']}/rules"

    async def rules(method, suffix="", *, status=200, headers=operator, **kwargs):
        response = await client.request(method, rules_path + suffix, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            return response.json()["data"]

    v2 = {"version": "q2", "rules": profile["rules"]}
    await rules("POST", status=403, headers=collector, json=v2)
    await rules("POST", status=404, headers=outsider, json=v2)
    await rules("POST", status=422, json=v2 | {"rules": [profile["rules"][0] | {"field": "missing"}]})
    await rules("POST", status=409, json=v2 | {"version": "q1"})
    draft = await rules("POST", json=v2)
    assert draft["status"] == "draft"
    assert (await rules("GET", headers=collector))["items"] == []

    async def publish(row, **kwargs):
        return await rules("POST", f"/{row['id']}/publish", json={"profile_hash": row["profile_hash"]}, **kwargs)

    if concurrent:
        published, repeated_publish = await asyncio.gather(publish(draft), publish(draft))
        assert published == repeated_publish
    else:
        published = await publish(draft)
    assert published["status"] == "active"
    assert (await publish(draft))["id"] == draft["id"]
    await call("POST", recovered, status=409, json=request | {"request_key": "outdated"})
    monkeypatch.setattr(settings, "HOSPITAL_QUALITY_CONFIG_FILE", "")
    accepted = await call("POST", recovered, json={"request_key": "managed-q2", "rules_version": "q2"})
    assert accepted["status"] == "passed" and accepted["findings_available"]
    assert accepted["results"] == [{"id": "required", "element_count": 1, "unexpected_count": 1, "max_unexpected": 1, "passed": True}]
    suffix = f"/{accepted['id']}/findings"
    await call("GET", recovered, suffix, status=403, headers=collector, params={"rule_id": "required"})
    await call("GET", recovered, suffix, status=404, headers=outsider, params={"rule_id": "required"})
    findings = await call("GET", recovered, suffix, params={"rule_id": "required"})
    assert findings["total"] == 1 and not findings["has_more"]
    assert findings["items"][0]["event_id"] == "9007199254740993"
    assert (await call("GET", recovered, suffix, params={"rule_id": "required", "offset": 1}))["items"] == []
    rerun = await call("POST", recovered, json={"request_key": "managed-q2-again", "rules_version": "q2"})
    repeated = await call("GET", recovered, f"/{rerun['id']}/findings", params={"rule_id": "required"})
    assert repeated["items"][0]["finding_ref"] == findings["items"][0]["finding_ref"]
    v3 = await rules("POST", json=v2 | {"version": "q3"})
    assert (await publish(v3))["status"] == "active"
    assert [(row["version"], row["status"]) for row in (await rules("GET"))["items"]] == [("q3", "active"), ("q2", "retired")]
    await publish(draft, status=409)
    await call("GET", recovered, f"/{accepted['id']}/release", status=409)
    assert (await call("GET", recovered, suffix, params={"rule_id": "required"})) == findings
