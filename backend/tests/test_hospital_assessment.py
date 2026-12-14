import asyncio
import os
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore
from test_hospital_metrics import count_formula

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.custody import hospital_date
from app.plugin.module_hospital.archive.extraction_worker import claim_extraction, process_extraction
from app.plugin.module_hospital.archive.index_model import ArchiveIndex, ArchiveKnowledgeChunk
from app.plugin.module_hospital.archive.indexing import normalized_text
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService, digest
from app.plugin.module_hospital.archive.storage import ArchiveStorageError, S3Storage
from app.plugin.module_hospital.assessment import dossier as dossier_module
from app.plugin.module_hospital.assessment import knowledge as knowledge_module
from app.plugin.module_hospital.assessment.controller import AssessmentRouter
from app.plugin.module_hospital.assessment.importer import parse_standard
from app.plugin.module_hospital.assessment.schema import ACCREDITATION, INSPECTION
from app.plugin.module_hospital.integration.standard_impact import StandardImpact
from app.plugin.module_hospital.metric.batch_model import MetricBatch
from app.plugin.module_hospital.metric.controller import MetricRouter
from app.plugin.module_hospital.metric.model import MetricDefinition, MetricVersion
from app.plugin.module_hospital.metric.run_model import MetricRun, MetricSnapshot
from app.plugin.module_hospital.model import Appointment, Campus, Grant, HospitalRole, Resource
from app.plugin.module_hospital.portal.controller import PortalRouter
from app.plugin.module_hospital.report.controller import ReportRouter
from app.plugin.module_hospital.report.model import HospitalReport, ReportMetricRun
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital

OUTPUTS = Path(__file__).resolve().parents[2] / "outputs"
DOCX = OUTPUTS / "巡查方案.docx"
XLSX = OUTPUTS / "山东省三级医院等级评审指标2025版.xlsx"


async def seal_fixture(db, definition, version, owner, campus, starts, ends, cutoff, count, previous=None):
    now = utcnow()
    batch = MetricBatch(
        tenant_id=definition.tenant_id, definition_id=definition.id, version_id=version.id,
        period="month", starts_on=starts, ends_on=ends, cutoff=cutoff, status="approved",
        revision=1, reason="已审核的月报", created_by=definition.created_by, created_at=now,
        request_key=cutoff.isoformat(), request_digest="f" * 64, reviewed_at=now,
        sealed_at=now, workflow=[], previous_id=previous,
    )
    db.add(batch)
    await db.flush()
    organisation = {"department_id": owner, "campus_id": campus, "department": "医务处", "campus": "主院区"}
    payload = {
        "parameters": {
            "period": batch.period, "starts_on": starts.isoformat(), "ends_on": ends.isoformat(),
            "cutoff": cutoff.isoformat(), "timezone": "Asia/Shanghai",
        },
        "rule": {"id": version.id, "number": version.number, "formula": version.formula},
        "rows": [{"organisation": organisation, "numerator": count, "denominator": None}],
    }
    snapshot = MetricSnapshot(
        tenant_id=definition.tenant_id, batch_id=batch.id, captured_at=now,
        content_digest=digest(payload), mapping_digest=digest(organisation), payload=payload,
    )
    db.add(snapshot)
    await db.flush()
    run = MetricRun(
        tenant_id=definition.tenant_id, snapshot_id=snapshot.id, status="succeeded",
        requested_by=definition.created_by, reason="已完成计算", request_key="seal", request_digest="b" * 64,
        rule_engine="fixture", attempts=1, queued_at=now, updated_at=now, finished_at=now,
        result={"numerator": count, "denominator": None, "value": str(count), "unit": "例"},
    )
    db.add(run)
    await db.flush()
    batch.sealed_run_id = run.id
    return batch.id, run.id, snapshot.id


@pytest.mark.skipif(not DOCX.exists() or not XLSX.exists(), reason="需提供项目山东联调样例")
@pytest.mark.asyncio
async def test_assessment_material_preparation_and_sample_import(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_ASSESSMENT_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'assessment.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.include_router(AssessmentRouter, prefix="/hospital")
    app.include_router(ReportRouter, prefix="/hospital")
    app.include_router(MetricRouter, prefix="/hospital")
    app.include_router(PortalRouter, prefix="/hospital")
    storage = S3Storage() if postgres and os.getenv("HOSPITAL_OPS_TEST_USE_S3") == "1" else MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "assessment_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "assessment_admin"))
            staff = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "MAIN"))
            other_campus = await db.scalar(select(Campus.id).where(Campus.tenant_id == tenant, Campus.code == "EAST"))
            other = TenantModel(code="ASSESSOTHER", name="评审联调外院")
            db.add(other)
            await db.flush()
            manager, reviewer, backup, hospital_reviewer, outsider = (
                UserModel(tenant_id=tid, username=key, name=key, password="unused")
                for tid, key in (
                    (tenant, "assessment_manager"),
                    (tenant, "assessment_reviewer"),
                    (tenant, "assessment_backup"),
                    (tenant, "assessment_hospital_reviewer"),
                    (other.id, "assessment_other"),
                )
            )
            db.add_all([manager, reviewer, backup, hospital_reviewer, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            permissions = [
                (manager, "assessment_standard_manager", "hospital", None),
                (manager, "review_coordinator", "department", owner),
                (staff, "assessment_contributor", "department", owner),
                (reviewer, "assessment_contributor", "department", owner),
                (reviewer, "archive_reviewer", "department", owner),
                (reviewer, "archive_custodian", "department", owner),
                (backup, "assessment_contributor", "department", owner),
                (hospital_reviewer, "assessment_round_reviewer", "department", owner),
                (hospital_reviewer, "archive_reviewer", "department", owner),
            ]
            grants = [
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles[code], scope=scope, scope_id=scope_id, reason="山东样例联调", starts_at=utcnow(), effect="allow", max_classification=1)
                for user, code, scope, scope_id in permissions
            ]
            db.add_all(grants)
            await db.flush()
            coordinator_grant = grants[3].id
            metric_resource = Resource(
                tenant_id=tenant, kind="metric", key="assessment-formal", name="正式质量计数",
                owner_dept_id=owner, campus_id=campus, classification=0, state="published",
            )
            db.add(metric_resource)
            await db.flush()
            metric_definition = MetricDefinition(
                tenant_id=tenant, resource_id=metric_resource.id, code="Q3", responsible_id=staff.id,
                created_by=staff.id, created_at=utcnow(), request_key="metric", request_digest="a" * 64,
            )
            db.add(metric_definition)
            await db.flush()
            metric_version = MetricVersion(
                tenant_id=tenant, definition_id=metric_definition.id, status="published", number=1, revision=1,
                active=True, important=False, formula=count_formula(), reason="测试口径", created_by=staff.id,
                created_at=utcnow(), published_at=utcnow(), request_key="metric-version", request_digest="b" * 64,
            )
            db.add(metric_version)
            await db.flush()
            _, prior_run_id, _ = await seal_fixture(
                db, metric_definition, metric_version, owner, campus, date(2026, 9, 1), date(2026, 9, 30), date(2026, 10, 5), 10,
            )
            batch_id, run_id, snapshot_id = await seal_fixture(
                db, metric_definition, metric_version, owner, campus, date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 5), 12,
            )
            metric_grants = [
                Grant(tenant_id=tenant, user_id=user.id, role_id=roles["metric_viewer"], scope="department",
                      scope_id=owner, reason="引用正式指标", starts_at=utcnow(), effect="allow", max_classification=1)
                for user in (staff, manager, reviewer, hospital_reviewer)
            ]
            db.add_all(metric_grants)
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(code="ASSESS", name="评审证据目录"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(code="ASSESS", name="评审证据分类"))

        author, leader, checker, substitute, hospital_auth, outsider_auth = (store.headers(user, user.tenant_id) for user in (staff, manager, reviewer, backup, hospital_reviewer, outsider))
        raw_docx, raw_xlsx = DOCX.read_bytes(), XLSX.read_bytes()
        tree = parse_standard(raw_docx, INSPECTION)
        merged = next(row for row in tree.nodes if row["actionable"] and row["code"] == "1.4")
        assert merged["source"]["rows"] == [6, 7] and merged["source"]["path_codes"][:1] == ["1.4.1"]
        assert len([row for row in tree.nodes if row["actionable"] and row["code"] == "1.4"]) == 1
        assert tree.diagnostics["tables"][0]["name"] == "医院党建巡查内部工作表"

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def call(method, route, auth=leader, *, status=200, **kwargs):
                response = await client.request(method, "/hospital" + route, headers=auth, **kwargs)
                assert response.status_code == status, response.text
                return response.json()["data"] if status == 200 else None

            inspection = f"/assessments/{INSPECTION}"
            accreditation = f"/assessments/{ACCREDITATION}"
            metadata = {"version": "山东试用", "title": "样例标准", "source_note": "院内样例，待确认"}
            await call("POST", inspection + "/standards", author, status=403, data=metadata, files={"file": (DOCX.name, raw_docx)})
            docx = await call("POST", inspection + "/standards", data=metadata, files={"file": (DOCX.name, raw_docx)})
            assert docx["source_sha256"] == sha256(raw_docx).hexdigest()
            xlsx = await call("POST", accreditation + "/standards", data=metadata, files={"file": (XLSX.name, raw_xlsx)})
            assert xlsx["diagnostics"]["sheets"][0]["items"] == 1500 and xlsx["diagnostics"]["hidden_sheets"] == 1
            assert xlsx["diagnostics"]["unlabelled_cells"] == ["最新!N319", "最新!N320"]
            assert not (await call("GET", inspection + "/standards", outsider_auth))["items"]

            options = {"title": "巡查项目", "owner_dept_id": owner, "classification": 0, "cutoff": date(2026, 12, 30).isoformat(), "campus_ids": [campus]}
            key = leader | {"Idempotency-Key": "assessment-project"}
            await call("POST", inspection + "/projects", key, status=404, json=dict(options, standard_id=xlsx["id"]))
            await call("POST", inspection + "/projects", key, status=409, json=dict(options, standard_id=docx["id"], trial=False))
            project = await call("POST", inspection + "/projects", key, json=dict(options, standard_id=docx["id"]))
            assert (await call("POST", inspection + "/projects", key, json=dict(options, standard_id=docx["id"])))["id"] == project["id"]
            project_path = f"{inspection}/projects/{project['id']}"
            detail = await call("GET", project_path)
            assert detail["trial"] and detail["standard"]["id"] == docx["id"]
            await call("GET", project_path, outsider_auth, status=404)
            await call("GET", project_path.replace(inspection, accreditation), status=404)
            round_id = detail["rounds"][0]["id"]
            round_path = project_path + f"/rounds/{round_id}"
            root = (await call("GET", round_path + "/nodes"))["items"]
            assert root[0]["title"] == "医院党建巡查内部工作表"
            assert (await call("GET", round_path + "/nodes", params={"parent": root[0]["key"]}))["items"]
            nodes = (await call("GET", round_path + "/nodes", params={"keyword": "13.3"}))["items"]
            node = next(row for row in nodes if row["code"] == "13.3")
            node_path = round_path + f"/nodes/{node['id']}"
            roles_body = {"primary_id": staff.id, "collaborator_ids": [manager.id], "reviewer_id": reviewer.id, "substitute_id": backup.id, "submission_order": 4, "due_on": "2027-01-12"}
            assignment = {"items": [{"node_id": node["id"], "revision": 0}], "responsibilities": roles_body}
            if postgres:
                results = await asyncio.gather(*(client.post("/hospital" + round_path + "/assign", headers=leader, json=assignment) for _ in range(2)))
                assert sorted(response.status_code for response in results) == [200, 409]
            else:
                await call("POST", round_path + "/assign", json=assignment)
                await call("POST", round_path + "/assign", status=409, json=assignment)
            assert (await call("GET", round_path + "/nodes", params={"assigned": True}))["items"][0]["responsibilities"]["submission_order"] == 4
            remind_key = leader | {"Idempotency-Key": "reminder"}
            reminder_data = {"node_ids": [node["id"]], "reason": "准备制度材料"}
            assert (await call("POST", round_path + "/remind", remind_key, json=reminder_data))["delivered"] == 3
            assert (await call("POST", round_path + "/remind", remind_key, json=reminder_data))["delivered"] == 3
            reminder = (await call("GET", inspection + "/reminders", checker))["items"][0]
            assert reminder["node_id"] == node["id"]
            read_path = f"{inspection}/reminders/{reminder['id']}/read"
            await call("POST", read_path, author, status=404)
            assert await call("POST", read_path, checker) == await call("POST", read_path, checker)

            archive = await call(
                "POST",
                "/archives",
                author | {"Idempotency-Key": "assessment-archive"},
                json={
                    "title": "医疗质量制度",
                    "directory_id": directory,
                    "category_id": category,
                    "owner_dept_id": owner,
                    "classification": 0,
                    "campus_ids": [campus],
                    "valid_from": "2025-01-01",
                    "valid_until": "2026-12-31",
                },
            )
            archive_path = f"/archive-versions/{archive['id']}"
            resource = f"/resources/{archive['resource_id']}"
            raw = b"authoritative archive"
            upload = await call(
                "POST",
                resource + "/uploads",
                author | {"Idempotency-Key": "evidence-file"},
                json={
                    "sha256": sha256(raw).hexdigest(),
                    "byte_size": len(raw),
                    "media_type": "application/octet-stream",
                },
            )
            upload_path = resource + "/uploads/" + upload["upload_id"]
            await call("PUT", upload_path + "/content", author, content=raw)
            await call("POST", upload_path + "/confirm", author)
            submitted = await call("POST", archive_path + "/submit", author, json={"revision": 0, "reviewer_id": reviewer.id})
            await call("POST", f"/archive-approvals/{submitted['approval']['id']}/decisions", checker, json={"revision": 1, "decision": "approve", "reason": "核实"})
            await call("POST", archive_path + "/publish", checker, json={"revision": 2, "reason": "发布"})

            requirements = node_path + "/materials"
            await call("POST", requirements, status=422, json={"revision": 1, "title": "其他院区", "campus_id": other_campus})
            rule = await call("POST", requirements, json={"revision": 1, "title": "医疗质量规范", "valid_from": "2025-01-01", "campus_id": campus})
            alt1 = await call("POST", requirements, json={"revision": 2, "title": "落实台账", "choice_group": "落实材料"})
            await call("POST", requirements, json={"revision": 3, "title": "质量记录", "choice_group": "落实材料"})
            impossible = await call("POST", requirements, json={"revision": 4, "title": "更早资料", "valid_from": "2024-01-01", "choice_group": "落实材料"})
            assert (await call("GET", node_path))["material_state"] == "missing"
            matches = await call("GET", f"{requirements}/{rule['id']}/suggestions", author)
            assert [match["version_id"] for match in matches] == [archive["id"]]
            assert not await call("GET", f"{requirements}/{impossible['id']}/suggestions", author)
            await call("GET", f"{requirements}/{rule['id']}/suggestions", outsider_auth, status=404)
            evidence_body = {"source_version_id": archive["id"], "reason": "支撑医疗质量制度"}
            evidence_key = author | {"Idempotency-Key": "evidence-1"}
            await call("POST", f"{requirements}/{impossible['id']}/evidence", evidence_key, status=422, json=evidence_body)
            evidence = await call("POST", f"{requirements}/{rule['id']}/evidence", evidence_key, json=evidence_body)
            assert evidence["source"]["approval_id"] == submitted["approval"]["id"]
            assert evidence["id"] == (await call("POST", f"{requirements}/{rule['id']}/evidence", evidence_key, json=evidence_body))["id"]
            decision = node_path + f"/evidence/{evidence['id']}/decision"
            await call("POST", decision, substitute, status=404, json={"decision": "confirm"})
            await call("POST", decision, author, status=404, json={"decision": "confirm"})
            assert (await call("POST", decision, checker, json={"decision": "confirm"}))["status"] == "confirmed"
            evidence2 = await call("POST", f"{requirements}/{alt1['id']}/evidence", evidence_key, json=evidence_body)
            await call("POST", node_path + f"/evidence/{evidence2['id']}/decision", checker, json={"decision": "confirm"})
            ready = await call("GET", node_path, checker)
            assert ready["material_state"] == "ready" and ready["conclusion"] is None
            assert not (await call("GET", round_path + "/nodes", checker, params={"gaps": True, "keyword": "13.3"}))["items"]
            redacted = await call("GET", node_path, substitute)
            assert redacted["material_state"] == "missing" and redacted["requirements"][0]["evidence"][0]["source"] is None
            await call("POST", node_path + "/substitute", json={"revision": 5, "reason": "原审查人休假"})
            await call("POST", decision, checker, status=404, json={"decision": "confirm"})
            await call("POST", decision, substitute, status=404, json={"decision": "confirm"})
            await call("PUT", node_path + "/conclusion", author, status=422, json={"revision": 6, "conclusion": "compliant", "note": "不得跨类型"})
            await call("PUT", node_path + "/conclusion", author, json={"revision": 6, "conclusion": "B+", "note": "人工草拟"})
            assert (await call("GET", node_path))["conclusion"] == "B+"

            # Reset the substitute after the preparation-permission checks and enter the new review workflow.
            current = await call("GET", node_path, author)
            await call("POST", round_path + "/assign", json={"items": [{"node_id": node["id"], "revision": current["revision"]}], "responsibilities": roles_body})
            current = await call("GET", node_path, author)
            metric_input = {
                "revision": current["revision"],
                "source_version_id": archive["id"],
                "reading": {"code": "Q1", "value": "70.25", "unit": "%", "definition": "QD-2026", "cutoff": "2026-12-01"},
            }
            await call("POST", node_path + "/metrics", author, json=metric_input)
            await call("POST", node_path + "/metrics", author, status=409, json=metric_input)
            updated = await call("GET", node_path, author)
            csv_data = {
                "revision": updated["revision"],
                "source_version_id": archive["id"],
                "csv_text": "指标编码,数值,单位,口径标识,截止日期\nQ1,71.5,%,QD-2026,2026-12-15\nQ2,4,例,QD-2026,2026-12-15",
            }
            await call("POST", node_path + "/metrics/import", author, status=422, json=dict(csv_data, csv_text=csv_data["csv_text"].replace("71.5", "=1+2")))
            assert (await call("POST", node_path + "/metrics/import", author, json=csv_data))["count"] == 2
            metric_rows = (await call("GET", node_path + "/metrics", author))["items"]
            assert [(row["code"], row["value"], row["version"]) for row in metric_rows] == [("Q1", "71.5", 2), ("Q2", "4", 1)]
            history = (await call("GET", node_path + "/metrics", author, params={"history": True}))["items"]
            assert any(row["version"] == 1 and row["value"] == "70.25" for row in history)
            assert (await call("GET", node_path + "/metrics", substitute))["items"][0]["value"] is None

            official = node_path + "/metrics/official"
            candidates = (await call("GET", official, author))["items"]
            assert candidates[0]["run_id"] == run_id and candidates[0]["snapshot_id"] == snapshot_id
            assert not (await call("GET", official, substitute))["items"]
            await call("GET", official, outsider_auth, status=404)
            revision = (await call("GET", node_path + "/workflow", author))["revision"]
            linked = {"revision": revision, "run_id": run_id}
            await call("POST", official, author, status=404, json=dict(linked, run_id=run_id + 1000))
            await call("POST", official, author, json=linked)
            await call("POST", official, author, status=409, json=linked)

            async def do_item(action, auth, status=200):
                current = await call("GET", node_path + "/workflow", auth)
                return await call(
                    "POST",
                    node_path + "/workflow",
                    auth,
                    status=status,
                    json={
                        "revision": current["revision"],
                        "action": action,
                        "reason": "记录依据",
                    },
                )

            await do_item("submit", author)
            submitted_state = await call("GET", node_path + "/workflow", checker)
            event_id = submitted_state["history"][0]["id"]
            snapshot_url = node_path + f"/submissions/{event_id}"
            frozen = await call("GET", snapshot_url, checker)
            assert frozen["conclusion"] == "B+" and frozen["metrics"][0]["version"] == 2
            assert frozen["metrics"][-1]["run_source"]["run_id"] == run_id
            assert frozen["metrics"][-1]["run_source"]["definition_id"] == metric_definition.id
            assert frozen["metrics"][-1]["value"] == "12"
            source = frozen["metrics"][-1]["run_source"]
            run_path = f"/metrics/{source['definition_id']}/analysis/runs/{source['run_id']}"
            assert (await call("GET", run_path, checker))["items"][0]["value"] == "12"
            await call("GET", run_path, substitute, status=404)
            await call("GET", run_path, outsider_auth, status=404)
            await call("GET", snapshot_url, outsider_auth, status=404)
            await call("PUT", node_path + "/conclusion", author, status=409, json={"revision": submitted_state["revision"], "conclusion": "A", "note": "尝试越过锁定"})
            await do_item("department_approve", author, status=409)
            await do_item("department_return", checker)
            assert (await call("GET", node_path + "/workflow", author))["state"] == "draft"
            await do_item("submit", author)
            if postgres:
                current = await call("GET", node_path + "/workflow", checker)
                responses = await asyncio.gather(
                    *(
                        client.post(
                            "/hospital" + node_path + "/workflow",
                            headers=checker,
                            json={
                                "revision": current["revision"],
                                "action": "department_approve",
                                "reason": "科室核对",
                            },
                        )
                        for _ in range(2)
                    )
                )
                assert sorted(response.status_code for response in responses) == [200, 409]
            else:
                await do_item("department_approve", checker)
            assert all(row["reviewed_by"] == reviewer.id for row in (await call("GET", node_path + "/metrics", checker))["items"])
            people = await call("GET", project_path + "/round-reviewers")
            assert [person["id"] for person in people["items"]] == [hospital_reviewer.id]

            async def submit_round(status=200, person=hospital_reviewer):
                current = await call("GET", round_path + "/workflow")
                return await call(
                    "POST",
                    round_path + "/submit",
                    status=status,
                    json={
                        "revision": current["revision"],
                        "reviewer_id": person.id,
                        "reason": "科室审核汇总",
                    },
                )

            await submit_round(status=422, person=reviewer)
            await submit_round()
            await call("POST", round_path + "/decision", checker, status=404, json={"revision": 1, "decision": "approve", "reason": "非院级人员"})
            await call("POST", round_path + "/decision", hospital_auth, json={"revision": 1, "decision": "return", "reason": "补齐结论说明"})
            assert (await call("GET", node_path + "/workflow", author))["state"] == "draft"
            await do_item("submit", author)
            await do_item("department_approve", checker)
            await submit_round()
            reviewed_round = await call("POST", round_path + "/decision", hospital_auth, json={"revision": 3, "decision": "approve", "reason": "院级核对完成"})
            assert reviewed_round["status"] == "reviewed"
            assert (await call("GET", snapshot_url, checker))["metrics"][0]["version"] == 2

            async with sessions.begin() as db:
                _, revised_run_id, _ = await seal_fixture(
                    db, metric_definition, metric_version, owner, campus,
                    date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 12), 18, batch_id,
                )
            assert (await call("GET", official, author))["items"][0]["run_id"] == revised_run_id
            assert (await call("GET", snapshot_url, checker))["metrics"][-1]["value"] == "12"
            await call("POST", official, author, status=409, json=dict(linked, run_id=revised_run_id))

            report_body = {
                "title": "十月质量报告", "period": "month", "anchor": "2026-10-15", "cutoff": "2026-11-05",
                "directory_id": directory, "category_id": category, "owner_dept_id": owner,
                "campus_id": campus, "classification": 0, "advantages": "经人工核对", "problems": "", "recommendations": "继续核对",
            }
            report_key = author | {"Idempotency-Key": "assessment-report"}
            report = await call("POST", "/reports", report_key, json=report_body)
            assert report == await call("POST", "/reports", report_key, json=report_body)
            await call("POST", "/reports", report_key, status=409, json=dict(report_body, problems="变更请求"))
            report_id = report["version_id"]
            report_archive = f"/archive-versions/{report_id}"
            assert not (await call("GET", "/reports", outsider_auth))["items"]
            assert (await call("GET", "/reports", author))["items"][0]["can_attach"]
            attach = f"/reports/{report_id}/attach"
            await call("POST", attach, outsider_auth, status=404)
            original_write = storage.write

            async def unavailable(*args, **kwargs):
                raise ArchiveStorageError()

            monkeypatch.setattr(storage, "write", unavailable)
            await call("POST", attach, author, status=503)
            monkeypatch.setattr(storage, "write", original_write)
            assert (await call("POST", attach, author))["ready"]
            assert (await call("POST", attach, author))["ready"]
            assert not (await call("GET", "/reports", author))["items"][0]["can_attach"]
            report_version = await call("GET", report_archive, author)
            async with sessions.begin() as db:
                frozen_report = await db.scalar(select(HospitalReport).where(HospitalReport.version_id == report_id))
                assert frozen_report.sha256 == report_version["original"]["sha256"]
                assert f"运行 #{run_id} · 批次 #{batch_id} · 快照 #{snapshot_id}" in frozen_report.body
                assert f"运行 #{revised_run_id} ·" not in frozen_report.body
                assert "环比 +2 例" in frozen_report.body
                linked_runs = await db.scalars(select(ReportMetricRun.run_id).where(ReportMetricRun.version_id == report_id))
                assert set(linked_runs) == {run_id, prior_run_id}
                impact = StandardImpact(db, tenant, reviewer.id)
                versions = [(metric_definition.id, metric_version.id)]
                assert all(not page["items"] for page in (await impact.metric_lineage(versions)).values())
                runner_grant = Grant(
                    tenant_id=tenant, user_id=reviewer.id, role_id=roles["metric_runner"], scope="department", scope_id=owner,
                    reason="影响分析验收", starts_at=utcnow(), effect="allow", max_classification=1,
                )
                db.add(runner_grant)
                await db.flush()
                lineage = await impact.metric_lineage(versions)
                assert {row["id"] for row in lineage["metric_runs"]["items"]} == {run_id, prior_run_id, revised_run_id}
                assert [row["id"] for row in lineage["assessment_rounds"]["items"]] == [round_id]
                assert [row["version_id"] for row in lineage["reports"]["items"]] == [report_id]
                await db.delete(runner_grant)
            await process_extraction(sessions, storage, await claim_extraction(sessions))
            report_resource = f"/resources/{report_version['resource_id']}"
            proof_path = report_resource + "/extraction/pages/1"
            fragments = [entry["text"] for entry in (await call("GET", proof_path, author))["page"]["fragments"]]
            await call("PUT", proof_path, author, json={"revision": 0, "fragments": fragments, "tables": []})
            approval = await call("POST", report_archive + "/submit", author, json={"revision": 0, "reviewer_id": reviewer.id})
            await call("POST", f"/archive-approvals/{approval['approval']['id']}/decisions", checker,
                       json={"revision": 1, "decision": "approve", "reason": "数字与来源已核对"})
            await call("POST", report_archive + "/publish", checker, json={"revision": 2, "reason": "发布统计报告"})
            delivery = await client.post("/hospital" + report_resource + "/downloads", headers=checker, json={"purpose": "验收报告"})
            assert delivery.status_code == 200 and delivery.content.startswith(b"%PDF")
            assert delivery.headers.get("X-Archive-Trace")
            assert (await call("GET", "/reports", checker))["items"][0]["state"] == "published"

            today = hospital_date(utcnow()).isoformat()
            daily = await call(
                "POST", "/reports", author | {"Idempotency-Key": "assessment-report-daily"},
                json=dict(report_body, title="本日自评报告", period="day", anchor=today, cutoff=today),
            )
            async with sessions.begin() as db:
                today_report = await db.scalar(select(HospitalReport).where(HospitalReport.version_id == daily["version_id"]))
                assert "自评提交条目数（条目去重）  1" in today_report.body
                assert "院级通过轮次数  1" in today_report.body
                assert "应归档份数（已有登记，按形成日或登记日）  1" in today_report.body

            issue_body = {
                "title": "医疗质量管理巡查发现",
                "finding": "登记表未覆盖全部环节",
                "measure": "补充登记并复核",
                "assignee_id": staff.id,
                "reviewer_id": reviewer.id,
                "due_on": (hospital_date(utcnow()) + timedelta(days=10)).isoformat(),
            }
            issue_key = leader | {"Idempotency-Key": "inspection-issue"}
            issue = await call("POST", node_path + "/issues", issue_key, json=issue_body)
            assert issue["kind"] == "inspection_finding"
            assert (await call("POST", node_path + "/issues", issue_key, json=issue_body))["id"] == issue["id"]
            issue_path = node_path + f"/issues/{issue['id']}"
            assert (await call("GET", round_path + "/issues", author, params={"mine": True}))["items"][0]["id"] == issue["id"]

            async def issue_action(action, auth, status=200):
                current = await call("GET", issue_path, auth)
                return await call(
                    "POST",
                    issue_path + "/actions",
                    auth,
                    status=status,
                    json={
                        "revision": current["revision"],
                        "action": action,
                        "reason": "整改核查",
                    },
                )

            await issue_action("submit", author, status=409)
            await issue_action("start", author)
            await call("POST", issue_path + "/proofs", author | {"Idempotency-Key": "proof"}, json=evidence_body)
            await issue_action("submit", author)
            await issue_action("close", author, status=409)
            await issue_action("return", checker)
            await call("POST", issue_path + "/proofs", author | {"Idempotency-Key": "proof"}, status=409, json=evidence_body)
            await call("POST", issue_path + "/proofs", author | {"Idempotency-Key": "proof-v2"}, json=evidence_body)
            await issue_action("submit", author)
            closed = await issue_action("close", checker)
            assert closed["status"] == "closed" and closed["closed_at"]
            assert [row["status"] for row in (await call("GET", issue_path))["proofs"]] == ["confirmed", "discarded"]
            assert not (await call("GET", round_path + "/issues"))["items"]

            report_path = project_path + "/round-report"
            first_report = await call("GET", report_path, params={"round_ids": round_id})
            first_reading = next(entry for entry in first_report["items"] if entry["id"] == node["id"])["readings"][0]
            assert first_reading["conclusion"] == "B+" and not first_reading["issues"]
            creation = project_path + "/rounds"
            history_body = {"mode": "history", "cutoff": "2027-01-01", "source_round_id": round_id, "reason": "整改后复评"}
            history_key = leader | {"Idempotency-Key": "assessment-followup"}
            followup = await call("POST", creation, history_key, json=history_body)
            assert followup == await call("POST", creation, history_key, json=history_body)
            await call("POST", creation, history_key, status=409, json=dict(history_body, reason="另一轮"))
            await call("POST", creation, outsider_auth | {"Idempotency-Key": "other-hospital"}, status=404, json=history_body)
            second_path = creation + f"/{followup['id']}"
            second_item = second_path + f"/nodes/{node['id']}"
            copy = await call("GET", second_item)
            assert copy["requirements"] and all(not rule["evidence"] for rule in copy["requirements"])
            assert copy["conclusion"] is None and copy["responsibilities"]["due_on"] == "2027-01-01"
            linked = (await call("GET", second_path + "/issues", params={"status": "all"}))["items"][0]
            assert (linked["id"], linked["origin_round_id"]) == (issue["id"], round_id)
            await call("POST", second_item + "/issues", issue_key, status=409, json=issue_body)

            partial = await call(
                "POST", creation, leader | {"Idempotency-Key": "assessment-partial"},
                json=dict(history_body, mode="partial", node_ids=[node["id"]]),
            )
            partial_path = creation + f"/{partial['id']}"
            assert (await call("GET", partial_path + "/workflow"))["item_count"] == 1
            other_nodes = await call("GET", project_path + "/round-scope")
            other_node = next(row["id"] for row in other_nodes["items"] if row["id"] != node["id"])
            await call("GET", partial_path + f"/nodes/{other_node}", status=404)
            revision = await call(
                "POST", creation, leader | {"Idempotency-Key": "assessment-revision"},
                json=dict(history_body, mode="revision", cutoff=first_report["rounds"][0]["cutoff"]),
            )
            assert (await call("GET", creation + f"/{revision['id']}/nodes/{node['id']}"))["conclusion"] == "B+"

            async def finalize(path, conclusion, node_id=node["id"], item_revision=0):
                item = path + f"/nodes/{node_id}"
                await call("PUT", item + "/conclusion", author, json={"revision": item_revision, "conclusion": conclusion, "note": "新一轮结果"})
                await call("POST", item + "/workflow", author, json={"revision": item_revision + 1, "action": "submit", "reason": "新一轮填报"})
                await call("POST", item + "/workflow", checker, json={"revision": item_revision + 2, "action": "department_approve", "reason": "核对结论"})
                await call("POST", path + "/submit", json={"revision": 0, "reviewer_id": hospital_reviewer.id, "reason": "送审"})
                await call("POST", path + "/decision", hospital_auth, json={"revision": 1, "decision": "approve", "reason": "定稿"})

            await finalize(second_path, "A")
            await finalize(partial_path, "not_applicable")
            comparison = await call("GET", report_path, params={"round_ids": [partial["id"], round_id, followup["id"]]})
            assert comparison["common_scope"] and len(comparison["items"]) == 1
            assert comparison["items"][0]["changes"] == ["improved", "not_applicable"]
            assert comparison["items"][0]["readings"][1]["issues"][0]["status"] == "closed"
            assert await call("GET", report_path, params={"round_ids": round_id}) == first_report
            await call("GET", report_path, params={"round_ids": [round_id, revision["id"]]}, status=409)

            dossier_path = round_path + "/dossier"
            async def dossier_action(action, expected, status=200, **extra):
                return await call("POST", dossier_path, status=status, json={"revision": expected, "action": action, "reason": "现场材料核对", **extra})

            frozen_pack = await dossier_action("freeze", 0)
            await dossier_action("freeze", 0, status=409)
            await dossier_action("record", 1)
            await dossier_action("supplement", 2, node_id=node["id"], source_version_id=archive["id"])
            await dossier_action("confirm", 3, status=409)
            corrected = await dossier_action("correct", 3)
            await dossier_action("confirm", 4)
            assert (await dossier_action("archive", 5))["status"] == "archived"
            first_pack_path = dossier_path + f"/{frozen_pack['id']}/nodes/{node['id']}"
            corrected_path = dossier_path + f"/{corrected['id']}/nodes/{node['id']}"
            assert not (await call("GET", first_pack_path))["supplements"]
            assert (await call("GET", corrected_path))["supplements"][0]["source"]["version_id"] == archive["id"]
            assert (await call("GET", corrected_path, substitute))["supplements"][0]["source"] is None
            await call("GET", corrected_path, outsider_auth, status=404)
            async with sessions.begin() as db:
                expert = UserModel(tenant_id=tenant, username="assessment_expert", name="试点评审专家", password="unused")
                db.add(expert)
                await db.flush()
                expert_access = Grant(
                    tenant_id=tenant, user_id=expert.id, role_id=roles["external_expert"], scope="resource",
                    scope_id=project["resource_id"], reason="项目材料核对", starts_at=utcnow(),
                    ends_at=utcnow() + timedelta(hours=1), effect="allow", max_classification=0,
                )
                db.add(expert_access)
                await db.flush()
                expert_grant_id = expert_access.id
            expert_auth = store.headers(expert, tenant)
            visible_pack = await call("GET", corrected_path, expert_auth)
            assert visible_pack["item"]["conclusion"] == "B+" and visible_pack["supplements"][0]["source"] is None
            await call("POST", dossier_path, expert_auth, status=404, json={"revision": 6, "action": "correct", "reason": "仅调阅权限"})
            async with sessions.begin() as db:
                grant = await db.get(Grant, expert_grant_id)
                grant.ends_at = utcnow() - timedelta(seconds=1)
            await call("GET", corrected_path, expert_auth, status=404)

            alternate = await call("POST", inspection + "/standards", data=dict(metadata, version="山东更正样例"), files={"file": (DOCX.name, raw_docx)})
            alternate_project = await call("POST", inspection + "/projects", leader | {"Idempotency-Key": "alternate-project"}, json=dict(options, standard_id=alternate["id"]))
            alternate_path = f"{inspection}/projects/{alternate_project['id']}"
            alternate_round_id = (await call("GET", alternate_path))["rounds"][0]["id"]
            alternate_node = (await call("GET", alternate_path + "/round-scope", params={"keyword": "13.3"}))["items"][0]
            mapping_path = project_path + "/standard-mappings"
            proposal = await call("POST", mapping_path, json={
                "other_project_id": alternate_project["id"], "pairs": [{"left": node["id"], "right": alternate_node["id"]}], "reason": "核对新旧条款",
            })
            mapping_item = mapping_path + f"/{proposal['id']}"
            mapped_params = {"left_round_id": round_id, "right_round_id": alternate_round_id}
            await call("GET", mapping_item + "/report", params=mapped_params, status=409)
            await call("POST", mapping_item + "/confirm", checker, json={"reason": "无院级权限"}, status=404)
            assert (await call("GET", mapping_item, hospital_auth))["can_confirm"]
            await call("POST", mapping_item + "/confirm", hospital_auth, json={"reason": "独立核对完成"})
            assert (await call("GET", mapping_item))["confirmation"]["actor_id"] == hospital_reviewer.id
            await call("GET", mapping_path, outsider_auth, status=404)
            await call("GET", mapping_item + "/report", params=mapped_params, status=409)
            alternate_round = alternate_path + f"/rounds/{alternate_round_id}"
            await call("POST", alternate_round + "/assign", json={"items": [{"node_id": alternate_node["id"], "revision": 0}], "responsibilities": roles_body})
            await finalize(alternate_round, "A", node_id=alternate_node["id"], item_revision=1)
            mapped = await call("GET", mapping_item + "/report", params=mapped_params)
            assert [row["version"] for row in mapped["standards"]] == [metadata["version"], alternate["version"]]
            assert mapped["items"][0]["change"] == "incomparable" and mapped["items"][0]["right"]["conclusion"] == "A"

            monkeypatch.setattr(knowledge_module, "hospital_date", lambda _: date(2026, 11, 28))
            knowledge_path = project_path + "/knowledge"
            knowledge_body = {
                "round_id": round_id, "node_id": node["id"], "evidence_id": evidence["id"],
                "title": "医疗质量制度知识", "review_due": "2026-12-30", "reason": "条目知识审核", "sharing": "project",
            }
            entry = await call("POST", knowledge_path, json=knowledge_body)
            entry_path = knowledge_path + f"/{entry['id']}/actions"
            personal = "/assessments/personal-knowledge"
            favorite_path = personal + f"/favorites/entries/{entry['id']}"
            follow_path = personal + f"/subscriptions/projects/{project['id']}"
            query = {"q": "医疗质量制度", "business_type": INSPECTION, "project_id": project["id"]}
            assert not (await call("GET", knowledge_path))["items"]
            await call("PUT", favorite_path, checker, status=404)
            assert not (await call("POST", personal + "/search", checker, json=query))["items"]
            await call("GET", knowledge_path, substitute, params={"gallery": False}, status=404)
            await call("POST", entry_path, json={"action": "publish", "reason": "申请者不能自己发布"}, status=404)
            await call("POST", entry_path, hospital_auth, json={"action": "publish", "reason": "已核对来源版本"})
            assert (await call("GET", knowledge_path, checker))["items"][0]["id"] == entry["id"]
            assert not (await call("GET", knowledge_path, substitute))["items"]
            assert not (await call("POST", personal + "/search", outsider_auth, json=query))["items"]
            assert not (await call("POST", personal + "/search", substitute, json=query))["items"]
            await call("PUT", favorite_path, substitute, status=404)
            await call("PUT", follow_path, outsider_auth, status=404)
            if postgres:
                copies = await asyncio.gather(*(call("PUT", favorite_path, checker) for _ in range(2)))
                favorite = copies[0]
                assert copies[1]["id"] == favorite["id"]
            else:
                favorite = await call("PUT", favorite_path, checker)
            assert (await call("PUT", favorite_path, checker))["id"] == favorite["id"]
            assert not (await call("GET", personal + "/favorites", substitute))["items"]
            await call("DELETE", personal + f"/favorites/{favorite['id']}", substitute)
            assert (await call("GET", personal + "/favorites", checker))["items"][0]["entry"]["id"] == entry["id"]
            assert (await call("POST", personal + "/search", checker, json=query))["items"][0]["favorite_id"] == favorite["id"]
            following = await call("PUT", follow_path, checker)
            await call("PUT", follow_path, substitute)
            assert (await call("PUT", follow_path, checker))["id"] == following["id"]
            assert not (await call("GET", personal + "/updates", checker))["items"]
            saved = await call("POST", personal + "/searches", checker, json={"name": "Quality", "filters": query})
            assert (await call("POST", personal + "/searches", checker, json={"name": "quality", "filters": query}))["id"] == saved["id"]
            await call("POST", personal + "/searches", checker, status=409, json={"name": "QUALITY", "filters": {"q": "不同条件"}})
            assert (await call("GET", personal + "/searches", checker))["items"][0]["filters"] == query
            assert not (await call("GET", personal + "/searches", substitute))["items"]
            await call("POST", entry_path, checker, json={"action": "feedback", "reason": "补充适用日期说明"})
            assert (await call("GET", knowledge_path, params={"gallery": False}))["items"][0]["feedback"][0]["reason"] == "补充适用日期说明"
            new_entry = await call("POST", knowledge_path, json=dict(knowledge_body, revises_id=entry["id"], title="修订后的医疗质量制度知识"))
            await call("POST", knowledge_path + f"/{new_entry['id']}/actions", hospital_auth, json={"action": "publish", "reason": "复核更正"})
            assert [row["id"] for row in (await call("GET", knowledge_path))["items"]] == [new_entry["id"]]
            assert [row["id"] for row in (await call("GET", personal + "/updates", checker))["items"]] == [new_entry["id"]]
            assert not (await call("GET", personal + "/updates", substitute))["items"]
            assert (await call("GET", personal + "/favorites", checker))["items"][0]["entry"] is None
            updated_favorite = await call("PUT", personal + f"/favorites/entries/{new_entry['id']}", checker)
            async with sessions.begin() as db:
                for prior in grants[4:6]:
                    (await db.get(Grant, prior.id)).revoked_at = utcnow()
            assert not (await call("POST", personal + "/search", checker, json=saved["filters"]))["items"]
            assert not (await call("GET", personal + "/updates", checker))["items"]
            assert all(row["entry"] is None for row in (await call("GET", personal + "/favorites", checker))["items"])
            async with sessions.begin() as db:
                for prior in grants[4:6]:
                    (await db.get(Grant, prior.id)).revoked_at = None
            assert (await call("POST", personal + "/search", checker, json=saved["filters"]))["items"][0]["id"] == new_entry["id"]
            department_entry = await call("POST", knowledge_path, json=dict(knowledge_body, title="仅科室共享笔记", sharing="department"))
            await call("POST", knowledge_path + f"/{department_entry['id']}/actions", hospital_auth,
                       json={"action": "publish", "reason": "按科室共享"})
            department_query = {"q": "仅科室共享笔记"}
            assert not (await call("POST", personal + "/search", checker, json=department_query))["items"]
            async with sessions.begin() as db:
                posting = Appointment(tenant_id=tenant, user_id=reviewer.id, dept_id=owner, campus_id=campus,
                                      post="科室审核", is_primary=False, starts_at=utcnow())
                db.add(posting)
                await db.flush()
                posting_id = posting.id
            assert [row["id"] for row in (await call("POST", personal + "/search", checker, json=department_query))["items"]] == [department_entry["id"]]
            async with sessions.begin() as db:
                (await db.get(Appointment, posting_id)).revoked_at = utcnow()
            assert not (await call("POST", personal + "/search", checker, json=department_query))["items"]

            content = "医疗质量制度规定各科室按月登记并核对。"
            async with sessions.begin() as db:
                index = await db.scalar(select(ArchiveIndex).where(ArchiveIndex.version_id == archive["id"]))
                index.status, index.chunk_count = "ready", 1
                db.add(ArchiveKnowledgeChunk(
                    tenant_id=tenant, index_id=index.id, ordinal=1, chunk_key="b" * 40,
                    page_number=1, page_label="第 1 页", review_revision=1, section="text",
                    start_offset=0, end_offset=len(content), content=content, normalized=normalized_text(content),
                ))
            found = await call("POST", node_path + "/material-search", json={"q": "医疗质量"})
            assert [row["id"] for row in found["items"]] == [archive["id"]]
            question = {"question": "医疗质量制度", "active_on": "2026-12-01"}
            monkeypatch.delenv("HOSPITAL_ASSESSMENT_RAG_MODEL", raising=False)
            answer = await call("POST", node_path + "/material-question", json=question)
            assert answer["mode"] == "extractive" and answer["citations"][0]["quote"] == content
            assert not (await call("POST", node_path + "/material-question", substitute, json=question))["citations"]
            expired = await call("POST", node_path + "/material-question", json=dict(question, active_on="2027-01-01"))
            assert not expired["citations"] and any("不适用" in hint for hint in expired["hints"])
            monkeypatch.setenv("HOSPITAL_ASSESSMENT_RAG_MODEL", "fixture")
            async def unavailable(*_):
                raise TimeoutError
            monkeypatch.setattr(dossier_module, "select_quotes", unavailable)
            answer = await call("POST", node_path + "/material-question", json=question)
            assert answer["citations"][0]["quote"] == content and any("暂不可用" in hint for hint in answer["hints"])
            original = answer["citations"][0]
            assert (await call("POST", node_path + "/material-search", json={"q": "医疗质量"}))["items"][0]["id"] == original["version_id"]
            assert (await call("GET", "/archive-knowledge-chunks/" + original["chunk_key"]))["content"] == content
            await call("GET", "/archive-knowledge-chunks/" + original["chunk_key"], substitute, status=404)
            assert (await call("GET", archive_path))["original"]["sha256"] == sha256(raw).hexdigest()
            fallback_delivery = await client.get("/hospital" + report_resource + "/preview", headers=checker)
            assert fallback_delivery.status_code == 200 and fallback_delivery.headers.get("X-Archive-Trace")

            async def select_fixture(message, excerpts, model):
                assert message == question["question"] and excerpts == [content] and model == "fixture"
                return [1]
            monkeypatch.setattr(dossier_module, "select_quotes", select_fixture)
            assert (await call("POST", node_path + "/material-question", json=question))["prompt_version"] == "assessment-clause-quotes-v1"
            monkeypatch.setattr(knowledge_module, "hospital_date", lambda _: date(2026, 12, 30))
            assert not (await call("GET", knowledge_path))["items"]
            assert not (await call("GET", personal + "/updates", checker))["items"]
            assert not (await call("POST", personal + "/search", checker, json=query))["items"]
            await call("DELETE", personal + f"/favorites/{favorite['id']}", checker)
            assert [row["id"] for row in (await call("GET", personal + "/favorites", checker))["items"]] == [updated_favorite["id"]]

            accreditation_project = await call(
                "POST", accreditation + "/projects", leader | {"Idempotency-Key": "accreditation-trial"},
                json=dict(options, standard_id=xlsx["id"], title="评审多轮样例"),
            )
            accreditation_path = f"{accreditation}/projects/{accreditation_project['id']}"
            accreditation_id = (await call("GET", accreditation_path))["rounds"][0]["id"]
            accreditation_round = accreditation_path + f"/rounds/{accreditation_id}"
            clause = (await call("GET", accreditation_path + "/round-scope"))["items"][0]
            await call("POST", accreditation_round + "/assign", json={"items": [{"node_id": clause["id"], "revision": 0}], "responsibilities": roles_body})
            await finalize(accreditation_round, "gap", node_id=clause["id"], item_revision=1)
            gap = await call("POST", accreditation_round + f"/nodes/{clause['id']}/issues", leader | {"Idempotency-Key": "accreditation-gap"}, json=issue_body)
            assert gap["kind"] == "accreditation_gap"
            accreditation_ids = [accreditation_id]
            for mode, conclusion, selected in (("history", "compliant", []), ("partial", "not_applicable", [clause["id"]])):
                next_round = await call(
                    "POST", accreditation_path + "/rounds", leader | {"Idempotency-Key": f"accreditation-{mode}"},
                    json={"mode": mode, "source_round_id": accreditation_id, "node_ids": selected, "cutoff": "2027-01-01", "reason": "评审复评"},
                )
                accreditation_ids.append(next_round["id"])
                await finalize(accreditation_path + f"/rounds/{next_round['id']}", conclusion, node_id=clause["id"])
            accreditation_report = await call("GET", accreditation_path + "/round-report", params={"round_ids": accreditation_ids})
            assert accreditation_report["items"][0]["changes"] == ["incomparable", "not_applicable"]
            assert accreditation_report["items"][0]["readings"][1]["issues"][0]["id"] == gap["id"]

            async with sessions.begin() as db:
                metric_grant = await db.get(Grant, metric_grants[1].id)
                metric_grant.revoked_at = utcnow()
                grant = await db.get(Grant, coordinator_grant)
                grant.revoked_at = utcnow()
            redacted_metric = (await call("GET", snapshot_url))["metrics"][-1]
            assert redacted_metric["value"] is None and redacted_metric["run_source"] is None
            await call("GET", run_path, status=404)
            hidden = (await call("GET", inspection + "/reminders", checker))["items"][0]
            assert hidden["project_id"] is None and hidden["title"] is None
            modules = await call("GET", "/portal/modules", checker)
            assert modules["inspection_inbox"] and not modules["inspection"]
            assert modules["knowledge"]
            await call("GET", node_path, checker, status=404)
            assert (await call("GET", personal + "/subscriptions", checker))["items"][0]["project"] is None
            await call("DELETE", personal + f"/subscriptions/{following['id']}", checker)
            await call("DELETE", personal + f"/searches/{saved['id']}", checker)
            assert not (await call("GET", personal + "/searches", checker))["items"]
            await call("POST", archive_path + "/void", checker, json={"revision": 3, "reason": "来源作废"})
            assert (await call("GET", node_path))["material_state"] == "missing"
            assert (await call("GET", issue_path))["proofs"][0]["source"] is None
            assert (await call("GET", snapshot_url))["metrics"][0]["value"] is None
            assert not (await call("POST", node_path + "/material-question", json=question))["citations"]
            assert (await call("GET", round_path + "/nodes", params={"gaps": True, "keyword": "13.3"}))["items"][0]["id"] == node["id"]
            await call("POST", f"{accreditation}/standards/{xlsx['id']}/release", json={"reason": "适用范围已确认"})
            formal = await call("POST", accreditation + "/projects", leader | {"Idempotency-Key": "accreditation-project"}, json=dict(options, standard_id=xlsx["id"], title="正式评审", trial=False))
            assert not formal["trial"]
    finally:
        await engine.dispose()
