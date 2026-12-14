import asyncio
import csv
import os
from datetime import timedelta
from io import StringIO

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore
from test_hospital_metrics import count_formula

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.service import digest
from app.plugin.module_hospital.metric.analysis_service import csv_value
from app.plugin.module_hospital.metric.controller import MetricRouter
from app.plugin.module_hospital.metric.model import MetricDefinition, MetricVersion
from app.plugin.module_hospital.metric.run_compute import ENGINE, MAX_ROWS, RunRejected, calculate
from app.plugin.module_hospital.metric.run_model import MetricRun
from app.plugin.module_hospital.metric.run_worker import claim_run, process_run
from app.plugin.module_hospital.model import Audit, Campus, Grant, HospitalRole, Organisation, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


@pytest.mark.asyncio
async def test_scoped_csv_manual_review_and_correction(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_METRIC_BATCHES_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'metric-batches.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(MetricRouter, prefix="/hospital")
    app.state.redis = store = SessionStore()

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "batch_admin", demo=True, passwords={})
            dept = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            other_dept = await db.scalar(select(Organisation.dept_id).where(Organisation.tenant_id == tenant, Organisation.dept_id != dept).limit(1))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            outside = TenantModel(code="BATCHOTHER", name="另一医院")
            db.add(outside)
            await db.flush()
            leader, author, peer, auditor, reader, stranger = [
                UserModel(tenant_id=tid, username="batch_" + name, name=name, password="fixture")
                for tid, name in ((tenant, "lead"), (tenant, "author"), (tenant, "peer"), (tenant, "auditor"), (tenant, "reader"), (outside.id, "outside"))
            ]
            db.add_all([leader, author, peer, auditor, reader, stranger])
            resource = Resource(tenant_id=tenant, kind="metric", key="batch-fixture", name="月度评估", owner_dept_id=dept, campus_id=campus, classification=1, state="published")
            db.add(resource)
            await db.flush()
            definition = MetricDefinition(
                tenant_id=tenant,
                resource_id=resource.id,
                code="BATCH-FIXTURE",
                responsible_id=leader.id,
                created_by=leader.id,
                created_at=utcnow(),
                request_key="definition",
                request_digest="x" * 64,
            )
            db.add(definition)
            await db.flush()
            formula = dict(count_formula(), kind="ratio", unit="%", denominator="应评人次", zero_denominator="error", ratio_scale="percent", precision=2, rounding="half_even")
            version = MetricVersion(
                tenant_id=tenant,
                definition_id=definition.id,
                status="published",
                number=1,
                revision=3,
                active=True,
                important=False,
                formula=formula,
                reason="测试已发布口径",
                created_by=leader.id,
                created_at=utcnow(),
                published_at=utcnow(),
                request_key="version",
                request_digest="y" * 64,
            )
            db.add(version)
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            for user, name in (
                (leader, "metric_collector"),
                (leader, "metric_batch_reviewer"),
                (leader, "metric_runner"),
                (leader, "metric_detail_reader"),
                (leader, "metric_result_exporter"),
                (author, "metric_reporter"),
                (author, "metric_batch_reviewer"),
                (peer, "metric_reporter"),
                (auditor, "metric_batch_reviewer"),
                (auditor, "metric_runner"),
                (auditor, "metric_result_exporter"),
                (reader, "metric_viewer"),
            ):
                db.add(
                    Grant(tenant_id=tenant, user_id=user.id, role_id=roles[name], scope="resource", scope_id=resource.id, starts_at=utcnow(), effect="allow", max_classification=1, reason="批次联调")
                )
            db.add(
                Grant(
                    tenant_id=tenant,
                    user_id=peer.id,
                    role_id=roles["metric_detail_reader"],
                    scope="department",
                    scope_id=dept,
                    starts_at=utcnow(),
                    effect="allow",
                    max_classification=1,
                    reason="仅钻取本归口科室",
                )
            )
        master, first, second, review, view, outsider = (store.headers(user, user.tenant_id) for user in (leader, author, peer, auditor, reader, stranger))

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
            root = f"/metrics/{definition.id}/batches"

            async def call(method, path, auth=master, *, status=200, key=None, binary=False, **kwargs):
                response = await client.request(method, "/hospital" + path, headers=auth | ({"Idempotency-Key": key} if key else {}) | kwargs.pop("headers", {}), **kwargs)
                assert response.status_code == status, response.text
                return (response.content if binary else response.json()["data"]) if status == 200 else None

            payload = {
                "version_id": version.id,
                "period": "month",
                "starts_on": "2026-10-01",
                "cutoff": "2026-11-06",
                "reason": "多科室月报",
                "assignments": [
                    {"campus_id": campus, "department_id": dept, "assignee_id": author.id},
                    {"campus_id": campus, "department_id": other_dept, "assignee_id": peer.id},
                ],
            }
            assert (await call("GET", root + "/organisations"))["departments"]
            assert (await call("GET", root + "/people", params={"keyword": "peer"}))["items"][0]["id"] == peer.id
            await call("POST", root, key="bad-period", status=422, json=dict(payload, starts_on="2026-10-02"))
            await call("POST", root, key="bad-cutoff", status=422, json=dict(payload, cutoff="2026-10-30"))
            await call("POST", root, key="bad-scope", status=422, json=dict(payload, assignments=payload["assignments"] * 2))
            batch = await call("POST", root, key="create", json=payload)
            assert batch == await call("POST", root, key="create", json=payload)
            assert batch["ends_on"] == "2026-10-31"
            await call("POST", root, key="duplicate", status=409, json=payload)
            path = root + f"/{batch['id']}"
            runs = f"/metrics/{definition.id}/runs"
            initial_run = {"batch_id": batch["id"], "reason": "首次计算"}
            await call("POST", runs, key="unapproved", status=409, json=initial_run)
            await call("GET", runs, view, status=404)
            await call("GET", runs, outsider, status=404)
            await call("GET", path, view, status=404)
            await call("GET", path, outsider, status=404)
            assert not (await call("GET", root, view))["items"]
            rows = (await call("GET", path))["rows"]
            one = next(row for row in rows if row["assignee_id"] == author.id)
            two = next(row for row in rows if row["assignee_id"] == peer.id)
            assert [row["id"] for row in (await call("GET", path, second))["rows"]] == [two["id"]]
            manual_path = path + f"/rows/{one['id']}"
            data = {"revision": 0, "source": "护理登记", "numerator": 8, "denominator": 20}
            await call("PUT", manual_path, second, status=404, json=data)
            await call("PUT", manual_path, first, status=422, json=dict(data, denominator=0))
            if postgres:
                replies = await asyncio.gather(*(client.put("/hospital" + manual_path, headers=first, json=data) for _ in range(2)))
                assert sorted(response.status_code for response in replies) == [200, 409]
            else:
                await call("PUT", manual_path, first, json=data)
            raw = await call("GET", path + "/template", second, binary=True)
            template = list(csv.reader(StringIO(raw.decode("utf-8-sig"))))
            assert len(template) == 2 and template[1][2] == str(two["id"])

            def file_bytes(entries):
                output = StringIO(newline="")
                writer = csv.writer(output)
                writer.writerow(template[0])
                writer.writerows(entries)
                return output.getvalue().encode("utf-8-sig")

            async def upload(entries, endpoint, key=None):
                return await call(
                    "POST",
                    path + endpoint,
                    second,
                    key=key,
                    params={"filename": "科室上报.csv"},
                    headers={"Content-Type": "text/csv"},
                    content=file_bytes(entries),
                )

            filled = [*template[1][:4], "0", "80", "月报, 已核对"]
            wrong = [str(batch["id"]), str(version.id), str(one["id"]), "0", "1", "2", "越范围"]
            check = await upload([filled, wrong], "/import/check")
            assert check["accepted"] == 1 and check["errors"][0]["line"] == 3
            rejected = await upload([filled, wrong], "/import", "bad-import")
            assert not rejected["committed"] and (await call("GET", path, second))["rows"][0]["numerator"] is None
            assert not (await upload([filled], "/import/check"))["errors"]
            imported = await upload([filled], "/import", "import")
            assert imported == await upload([filled], "/import", "import")
            assert imported["committed"]
            stale = await upload([filled], "/import", "stale")
            assert "新修订" in stale["errors"][0]["message"]
            current = await call("GET", path)
            assert current["totals"] == {"numerator": 8, "denominator": 100, "value": "8.00", "unit": "%"}
            assert all(row["provenance"]["mode"] in {"manual", "csv"} for row in current["rows"])

            async def act(route, action, auth, key, status=200):
                snapshot = await call("GET", route, auth)
                return await call(
                    "POST",
                    route + "/actions",
                    auth,
                    key=key,
                    status=status,
                    json={
                        "action": action,
                        "revision": snapshot["revision"],
                        "reason": "复核来源及截止日",
                    },
                )

            await act(path, "submit", master, "submit")
            await call("PUT", manual_path, first, status=409, json=dict(data, revision=1))
            await act(path, "approve", master, "self", status=409)
            await act(path, "approve", first, "contributor", status=409)
            await act(path, "return", review, "return")
            await act(path, "submit", master, "resubmit")
            await act(path, "approve", review, "release")
            assert [item["id"] for item in (await call("GET", runs + "/sources"))["items"]] == [batch["id"]]
            queued = await call("POST", runs, key="run", json=initial_run)
            assert queued["status"] == "queued"
            assert queued == await call("POST", runs, key="run", json=initial_run)
            await call("POST", runs, key="run", status=409, json=dict(initial_run, reason="不同请求"))
            run_path = runs + f"/{queued['id']}"
            if postgres:
                claims = await asyncio.gather(claim_run(sessions), claim_run(sessions))
                assert sum(claim is not None for claim in claims) == 1
                claim = next(claim for claim in claims if claim is not None)
            else:
                claim = await claim_run(sessions)
            assert claim.id == queued["id"]
            assert (await call("GET", run_path))["status"] == "running"
            await process_run(sessions, claim)
            stored = await call("GET", run_path)
            assert stored["status"] == "succeeded" and stored["result"] == dict(current["totals"], row_count=2)
            assert stored["rule"]["id"] == version.id and stored["parameters"]["cutoff"] == payload["cutoff"]
            assert stored["environment"]["engine"] == ENGINE and "rows" not in stored
            sealed_input = {"revision": (await call("GET", path))["revision"], "run_id": queued["id"], "reason": "核对正式月报"}
            await call("POST", path + "/correction", key="early-late", status=422, json={"reason": "未封账补报", "cutoff": "2026-11-10"})
            await call("POST", path + "/seal", review, key="no-seal", status=404, json=sealed_input)
            await call("POST", path + "/seal", key="wrong-run", status=422, json=dict(sealed_input, run_id=queued["id"] + 100))
            assert [item["id"] for item in (await call("GET", path + "/seal-options"))["items"]] == [queued["id"]]
            sealed = await call("POST", path + "/seal", key="seal", json=sealed_input)
            assert sealed["sealed_at"] and sealed["sealed_run_id"] == queued["id"]
            assert sealed == await call("POST", path + "/seal", key="seal", json=sealed_input)
            assert stored == await call("GET", run_path)
            correction = await call("POST", path + "/correction", key="correct", json={"reason": "修正第一科室计数"})
            assert correction["previous_id"] == batch["id"]
            assert correction["revision_kind"] == "sealed_revision" and not correction["sealed_at"]
            await call("POST", path + "/correction", key="duplicate-correction", status=409, json={"reason": "重复"})
            revised = root + f"/{correction['id']}"
            target = (await call("GET", revised, first))["rows"][0]
            await call("PUT", revised + f"/rows/{target['id']}", first, json=dict(data, numerator=9))
            await act(revised, "submit", master, "submit-correction")
            await act(revised, "approve", review, "approve-correction")
            assert (await call("GET", revised))["totals"]["value"] == "9.00"
            old = await call("GET", path)
            assert old["totals"]["value"] == "8.00" and old["successor_id"] == correction["id"]
            assert [event["action"] for event in old["history"]] == ["submit", "return", "submit", "approve", "seal"]
            replay = await call("POST", run_path + "/replay", key="replay", json={"reason": "固定来源复算"})
            assert replay["snapshot_id"] == stored["snapshot_id"]
            expired = await claim_run(sessions)
            async with sessions.begin() as db:
                (await db.get(MetricRun, expired.id)).lease_until = utcnow() - timedelta(seconds=1)
            reclaimed = await claim_run(sessions)
            assert reclaimed.token != expired.token
            await process_run(sessions, expired)
            assert (await call("GET", runs + f"/{replay['id']}"))["status"] == "running"
            await process_run(sessions, reclaimed)
            verified = await call("GET", runs + f"/{replay['id']}")
            assert verified["reproducible"] and verified["attempts"] == 2
            assert verified["snapshot_sha256"] == stored["snapshot_sha256"] and verified["mapping_sha256"] == stored["mapping_sha256"]
            after_correction = await call("POST", runs, key="after-correction", json=dict(initial_run, batch_id=correction["id"]))
            await process_run(sessions, await claim_run(sessions))
            assert after_correction["snapshot_id"] != stored["snapshot_id"]
            assert (await call("GET", runs + f"/{after_correction['id']}"))["result"]["value"] == "9.00"
            compared = await call("GET", runs + "/compare", params={"left_id": queued["id"], "right_id": after_correction["id"]})
            assert not compared["same_snapshot"] and compared["delta"] == {"numerator": 1, "denominator": 0, "value": "1.00"}
            await call("GET", runs + "/compare", outsider, status=404, params={"left_id": queued["id"], "right_id": after_correction["id"]})
            async with sessions.begin() as db:
                (await db.get(MetricVersion, version.id)).active = False
                await db.flush()
                updated = MetricVersion(
                    tenant_id=tenant,
                    definition_id=definition.id,
                    status="published",
                    number=2,
                    revision=3,
                    active=True,
                    important=True,
                    formula=dict(formula, precision=0),
                    reason="调整展示精度",
                    created_by=leader.id,
                    created_at=utcnow(),
                    published_at=utcnow(),
                    request_key="comparison-rule",
                    request_digest="z" * 64,
                )
                incompatible = MetricVersion(
                    tenant_id=tenant,
                    definition_id=definition.id,
                    status="published",
                    number=3,
                    revision=3,
                    active=False,
                    important=True,
                    formula=dict(formula, numerator="新增纳入对象"),
                    reason="调整统计对象",
                    created_by=leader.id,
                    created_at=utcnow(),
                    published_at=utcnow(),
                    request_key="other-rule",
                    request_digest="p" * 64,
                )
                db.add_all([updated, incompatible])
            await call("POST", run_path + "/backcast", key="invalid-rule", status=422, json={"version_id": incompatible.id, "reason": "试算不同统计对象"})
            recalc = await call("POST", run_path + "/backcast", key="latest-rule", json={"reason": "对照最新口径"})
            assert recalc["snapshot_id"] == stored["snapshot_id"] and recalc["version_id"] == updated.id and recalc["is_backcast"]
            await process_run(sessions, await claim_run(sessions))
            backcast_path = runs + f"/{recalc['id']}"
            updated_run = await call("GET", backcast_path)
            assert updated_run["result"]["value"] == "8" and updated_run["reproducible"] is None and updated_run["rule"]["sha256"]
            same_snapshot = await call("GET", runs + "/compare", params={"left_id": queued["id"], "right_id": recalc["id"]})
            assert same_snapshot["same_snapshot"] and same_snapshot["rule_changes"] == [{"field": "precision", "before": 2, "after": 0}]
            assert same_snapshot["delta"] == {"numerator": 0, "denominator": 0, "value": "0.00"}
            recalc_replay = await call("POST", backcast_path + "/replay", key="replay-new-rule", json={"reason": "复核新口径"})
            await process_run(sessions, await claim_run(sessions))
            assert (await call("GET", runs + f"/{recalc_replay['id']}"))["reproducible"]
            analysis_runs = f"/metrics/{definition.id}/analysis/runs"
            analysis = analysis_runs + f"/{queued['id']}"
            assert queued["id"] in [entry["id"] for entry in (await call("GET", analysis_runs, view))["items"]]
            await call("GET", analysis, outsider, status=404)
            overall = (await call("GET", analysis, view))["items"][0]
            assert overall["value"] == "8.00" and not overall["can_drill"]
            campuses = (await call("GET", analysis, view, params={"dimension": "campus"}))["items"]
            assert [(row["key"], row["value"]) for row in campuses] == [(f"{campus}:0", "8.00")]
            intersections = (await call("GET", analysis, view, params={"dimension": "campus_department"}))["items"]
            assert {row["key"] for row in intersections} == {f"{campus}:{dept}", f"{campus}:{other_dept}"}
            groups = (await call("GET", analysis, second, params={"dimension": "department"}))["items"]
            allowed = next(row for row in groups if row["key"] == f"0:{dept}")
            assert allowed["numerator"] == 8 and allowed["denominator"] == 20
            assert allowed["can_drill"] and not allowed["can_export"]
            assert not next(row for row in groups if row["key"] == f"0:{other_dept}")["can_drill"]
            drill_params = {"dimension": "department", "group": allowed["key"]}
            await call("GET", analysis + "/details", view, status=404, params=drill_params)
            await call("GET", analysis + "/details", second, status=404, params=dict(drill_params, group=f"0:{other_dept}"))
            detail = (await call("GET", analysis + "/details", second, params=drill_params))["items"][0]
            assert set(detail) == {"reference", "period", "campus", "department", "numerator", "denominator", "value"}
            assert detail["value"] == "40.00" and detail["reference"].startswith("R")
            export_body = {"reason": "院内汇总核验"}
            await call("POST", analysis + "/export", second, status=404, params=drill_params, json=export_body)
            await call("POST", analysis + "/export", review, status=404, params=drill_params, json=export_body)
            data_csv = await call("POST", analysis + "/export", master, params=drill_params, json=export_body, binary=True)
            assert list(csv.reader(StringIO(data_csv.decode("utf-8-sig"))))[1][-1] == "40.00"
            async with sessions.begin() as db:
                (await db.get(DeptModel, dept)).name = "调整后的科室名称"
                exports = await db.scalar(select(Audit).where(Audit.tenant_id == tenant, Audit.action == "metric.analysis.export"))
                assert exports.details["reason"] == export_body["reason"]
                db.add(
                    Grant(
                        tenant_id=tenant,
                        user_id=reader.id,
                        role_id=roles["metric_viewer"],
                        scope="department",
                        scope_id=other_dept,
                        starts_at=utcnow(),
                        effect="deny",
                        max_classification=1,
                        reason="限制另一科室结果",
                    )
                )
            scoped = await call("GET", analysis, view, params={"dimension": "department"})
            assert scoped["restricted"] and [row["department"] for row in scoped["items"]] == [allowed["department"]]

            await call(
                "POST",
                revised + "/seal",
                key="seal-revised",
                json={
                    "revision": (await call("GET", revised))["revision"],
                    "run_id": after_correction["id"],
                    "reason": "封账修订结果",
                },
            )
            small_batch = await call("POST", revised + "/correction", key="small-batch", json={"reason": "复核小样本", "cutoff": "2026-11-10"})
            assert small_batch["revision_kind"] == "late" and small_batch["cutoff"] == "2026-11-10"
            assert small_batch["version_id"] == version.id and (await call("GET", revised))["sealed_run_id"] == after_correction["id"]
            small_path = root + f"/{small_batch['id']}"
            small_row = next(row for row in (await call("GET", small_path, first))["rows"] if row["assignee_id"] == author.id)
            await call("PUT", small_path + f"/rows/{small_row['id']}", first, json=dict(data, numerator=2))
            await act(small_path, "submit", master, "small-submit")
            await act(small_path, "approve", review, "small-approve")
            small = await call("POST", runs, key="small-run", json=dict(initial_run, batch_id=small_batch["id"]))
            await process_run(sessions, await claim_run(sessions))
            masked = (await call("GET", runs + f"/{small['id']}"))["result"]
            assert masked["suppressed"] and all(masked[key] is None for key in ("value", "numerator", "denominator"))
            masked_comparison = await call("GET", runs + "/compare", params={"left_id": queued["id"], "right_id": small["id"]})
            assert masked_comparison["delta"] is None and "protected" in masked_comparison["reasons"]
            small_analysis = analysis_runs + f"/{small['id']}"
            assert (await call("GET", small_analysis, master))["items"][0]["suppressed"]
            campus_total = (await call("GET", small_analysis, master, params={"dimension": "campus"}))["items"][0]
            assert campus_total["suppressed"] and campus_total["numerator"] is None
            await call("GET", small_analysis + "/details", master, status=409, params=drill_params)
            await call("POST", small_analysis + "/export", master, status=409, params=drill_params, json=export_body)
            forbidden = await call("POST", run_path + "/replay", key="permission-check", json={"reason": "撤权验收"})
            async with sessions.begin() as db:
                grant = await db.scalar(select(Grant).where(Grant.user_id == leader.id, Grant.role_id == roles["metric_runner"]))
                grant.revoked_at = utcnow()
            await process_run(sessions, await claim_run(sessions))
            denied = await call("GET", runs + f"/{forbidden['id']}", review)
            assert denied["status"] == "failed" and denied["error_code"] == "access_changed"
            await call("GET", run_path, status=404)
    finally:
        await engine.dispose()


def test_snapshot_engine_rejects_tampering_row_limits_cutoff_and_timeout():
    source = {"rule": {"formula": count_formula()}, "parameters": {"cutoff": "2026-11-01", "ends_on": "2026-10-31"}, "rows": [{"numerator": 5, "denominator": None}]}
    assert calculate(source, digest(source), ENGINE) == {"numerator": 5, "denominator": None, "value": "5", "unit": "人次", "row_count": 1}
    with pytest.raises(RunRejected, match="snapshot_mismatch"):
        calculate(source, "0" * 64, ENGINE)
    with pytest.raises(RunRejected, match="engine_unavailable"):
        calculate(source, digest(source), "unknown")
    with pytest.raises(RunRejected, match="timeout"):
        calculate(source, digest(source), ENGINE, seconds=0)
    excessive = dict(source, rows=source["rows"] * (MAX_ROWS + 1))
    with pytest.raises(RunRejected, match="row_limit"):
        calculate(excessive, digest(excessive), ENGINE)
    invalid = dict(source, parameters=dict(source["parameters"], cutoff="2026-10-01"))
    with pytest.raises(RunRejected, match="snapshot_invalid"):
        calculate(invalid, digest(invalid), ENGINE)
    assert csv_value(" =1+1") == "' =1+1"
