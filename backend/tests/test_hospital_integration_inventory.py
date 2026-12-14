import asyncio
import base64
import json
import os
from copy import deepcopy
from datetime import UTC, date, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import undefer
from test_hospital_archive_files import MemoryStorage
from test_hospital_assessment import seal_fixture
from test_hospital_foundation import SessionStore
from test_hospital_metrics import count_formula

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import INVENTORY_REVIEW, active_hospital, utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.custody import hospital_date
from app.plugin.module_hospital.archive.extraction_worker import claim_extraction, process_extraction
from app.plugin.module_hospital.archive.files import ArchiveFileService
from app.plugin.module_hospital.archive.model import ArchiveCategory, ArchiveDirectory
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage
from app.plugin.module_hospital.assessment import issue_workflow
from app.plugin.module_hospital.integration import controller, quality_service, standard_effective, standard_metric_check, standard_remediation, standard_trial, standard_warehouse
from app.plugin.module_hospital.integration.collector_adapter import CollectorConfig
from app.plugin.module_hospital.integration.collector_service import CollectionExecution
from app.plugin.module_hospital.integration.controller import CodeSetRouter, DatasetRouter, GovernanceRouter, InventoryRouter, MappingRouter, ReleaseRouter
from app.plugin.module_hospital.integration.model import (
    IntegrationCollectionBatch,
    IntegrationCollectionStream,
    IntegrationCollectorRun,
    IntegrationQualityRun,
    IntegrationReadAuthorization,
    StandardWarehouseRow,
)
from app.plugin.module_hospital.integration.quality_adapter import EngineResult, QualityError, QualitySnapshot, quality_snapshot
from app.plugin.module_hospital.integration.standard_datasets import snapshot_hash
from app.plugin.module_hospital.metric.model import MetricDefinition, MetricVersion
from app.plugin.module_hospital.metric.schema import Formula
from app.plugin.module_hospital.model import Audit, HospitalRole, Resource
from app.plugin.module_hospital.operations.controller import integration_samples
from app.plugin.module_hospital.operations.integration_recovery import reconciliation_fingerprint, submission_fingerprint
from app.plugin.module_hospital.portal.controller import PortalRouter
from app.plugin.module_hospital.report.controller import ReportRouter
from app.plugin.module_hospital.report.model import HospitalReport
from app.plugin.module_hospital.seed import DEMO_CODE, initial_grant, initialize_hospital


@pytest.mark.asyncio
async def test_discovery_inventory_scope_completeness_and_review(tmp_path, monkeypatch):
    postgres = os.environ.get("HOSPITAL_INVENTORY_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'inventory.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    app = FastAPI()
    app.include_router(PortalRouter, prefix="/hospital")
    app.include_router(InventoryRouter, prefix="/hospital")
    app.include_router(DatasetRouter, prefix="/hospital")
    app.include_router(CodeSetRouter, prefix="/hospital")
    app.include_router(MappingRouter, prefix="/hospital")
    app.include_router(GovernanceRouter, prefix="/hospital")
    app.include_router(ReleaseRouter, prefix="/hospital")
    app.include_router(controller.WarehouseRouter, prefix="/hospital")
    app.include_router(controller.SubmissionRouter, prefix="/hospital")
    app.include_router(controller.RemediationRouter, prefix="/hospital")
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.include_router(ReportRouter, prefix="/hospital")
    storage = S3Storage() if postgres and os.getenv("HOSPITAL_OPS_TEST_USE_S3") == "1" else MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    handle_exception(app)
    base = "/integration/inventory"

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "inventory_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.tenant_id == tenant, UserModel.username == "inventory_admin"))
            department = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="INVENTORYOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            editor, checker, foreign = [
                UserModel(tenant_id=owner, username=name, name=name, password="unused")
                for owner, name in ((tenant, "inventory_editor"), (tenant, "inventory_checker"), (other.id, "inventory_foreign"))
            ]
            db.add_all([editor, checker, foreign])
            foreign_role = HospitalRole(tenant_id=other.id, code="reader", name="联调复核", actions=[INVENTORY_REVIEW])
            db.add(foreign_role)
            secondary = UserModel(tenant_id=tenant, username="bundle_submitting", name="组合提交人", password="unused")
            release_reviewer = UserModel(tenant_id=tenant, username="bundle_reviewer", name="组合复核人", password="unused")
            db.add_all([secondary, release_reviewer])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            await initial_grant(db, tenant, editor.id, roles["integration_inventory_editor"])
            await initial_grant(db, tenant, editor.id, roles["integration_inventory_reviewer"])
            await initial_grant(db, tenant, checker.id, roles["integration_inventory_reviewer"])
            await initial_grant(db, other.id, foreign.id, foreign_role.id)
            await initial_grant(db, tenant, editor.id, roles["metric_viewer"])
            await initial_grant(db, tenant, editor.id, roles["metric_runner"])
            await initial_grant(db, tenant, editor.id, roles["integration_collector_operator"])
            await initial_grant(db, tenant, editor.id, roles["integration_quality_operator"])
            await initial_grant(db, tenant, editor.id, roles["integration_quality_reviewer"])
            await initial_grant(db, tenant, editor.id, roles["integration_submission_operator"])
            await initial_grant(db, tenant, editor.id, roles["integration_submission_reviewer"])
            await initial_grant(db, tenant, editor.id, roles["archive_contributor"])
            await initial_grant(db, tenant, release_reviewer.id, roles["integration_submission_reviewer"])
            await initial_grant(db, tenant, release_reviewer.id, roles["archive_reviewer"])
            await initial_grant(db, tenant, release_reviewer.id, roles["archive_custodian"])
            await initial_grant(db, tenant, secondary.id, roles["integration_submission_operator"])
            await initial_grant(db, tenant, editor.id, roles["integration_release_reviewer"])
            for user in (secondary, release_reviewer):
                await initial_grant(db, tenant, user.id, roles["metric_viewer"])
                await initial_grant(db, tenant, user.id, roles["integration_release_reviewer"])
            await initial_grant(db, tenant, secondary.id, roles["integration_inventory_editor"])
            archives = ArchiveService(db, tenant, admin.id)
            directory = await archives.create_catalog(ArchiveDirectory, DirectoryInput(name="省标复核档案", code="STD_HISTORY"))
            category = await archives.create_catalog(ArchiveCategory, CatalogInput(name="省标报告", code="STD_REPORT"))

            now = utcnow()
            metric_resource = Resource(tenant_id=tenant, kind="metric", key="gov-caliber", name="合成口径", owner_dept_id=department, classification=0, state="published")
            db.add(metric_resource)
            await db.flush()
            metric = MetricDefinition(tenant_id=tenant, resource_id=metric_resource.id, code="GOV-SYNTHETIC", responsible_id=editor.id,
                                      created_by=editor.id, created_at=now, request_key="gov-fixture", request_digest="a" * 64)
            db.add(metric)
            await db.flush()
            metric_versions = [
                MetricVersion(tenant_id=tenant, definition_id=metric.id, number=index, status=status, revision=0, active=index == 2,
                              formula=Formula.model_validate(dict(count_formula(), numerator=f"合成口径 {index}")).model_dump(mode="json"),
                              reason="合成验收", important=False,
                              created_by=editor.id, created_at=now, published_at=now if status == "published" else None,
                              request_key=f"gov-fixture-{index}", request_digest="b" * 64)
                for index, status in enumerate(("published", "published", "draft"), 1)
            ]
            db.add_all(metric_versions)
            await db.flush()
            first_batch, first_run, _ = await seal_fixture(
                db, metric, metric_versions[0], department, None, date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 1), 10,
            )
            _, second_run, _ = await seal_fixture(
                db, metric, metric_versions[0], department, None, date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 3), 14, first_batch,
            )

        write, review, outside, root = (store.headers(user, user.tenant_id) for user in (editor, checker, foreign, admin))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            flags = (await client.get("/hospital/portal/modules", headers=write)).json()["data"]
            assert all(flags[name] for name in ("collection", "quality", "qualityRun", "qualityFindings", "standardLibrary", "standardEdit", "releaseReview"))
            assert not flags["qualityRules"]
            flags = (await client.get("/hospital/portal/modules", headers=review)).json()["data"]
            assert flags["standardLibrary"] and not any(flags[name] for name in ("collection", "quality", "standardEdit", "releaseReview"))

            async def call(method, path="", headers=write, *, status=200, **kwargs):
                response = await client.request(method, "/hospital" + base + path, headers=headers, **kwargs)
                assert response.status_code == status, response.text
                if status == 200:
                    assert response.headers["cache-control"] == "private, no-store"
                    return response.json()["data"]
                return response.json()["msg"]

            async def action(record, name, headers=write, status=200):
                return await call("POST", f"/{record['id']}/actions", headers, status=status,
                                  json={"action": name, "revision": record["revision"], "reason": "隔离样例核对"})

            async def create(kind, code, details, headers=write, status=200):
                return await call("POST", "", headers, status=status,
                                  json={"entry": {"kind": kind, "code": code, "title": "联调摸底样例", "details": details}})

            initial = await call("GET", "/readiness")
            assert len(initial["sources"]) == 9 and not any(row["confirmed"] for row in initial["sources"])
            assert not initial["provincial_dataset"]["confirmed"]
            await call("GET", "/options", root, status=403)
            await call("GET", "/owners", review, status=403)
            assert [person["id"] for person in await call("GET", "/owners", params={"keyword": "inventory_checker"})] == [checker.id]
            assert department in {row["id"] for row in await call("GET", "/departments")}
            assert not (await call("GET", "", outside, params={"kind": "interface"}))["items"]

            sample = await call("POST", "/reference-sample")
            assert sample["group_code"] == "assessment_reference"
            assert (await call("POST", "/reference-sample"))["id"] == sample["id"]
            await create("standard", "REPORTING-FAKE", {"purpose": "provincial_dataset", "sha256": sample["details"]["sha256"]}, status=422)
            submitted = await action(sample, "submit")
            confirmed_sample = await action(submitted, "approve", review)
            assert confirmed_sample["status"] == "confirmed"
            assert not (await call("GET", "/readiness"))["provincial_dataset"]["confirmed"]
            assert (await call("GET", "/readiness"))["assessment_reference"]["confirmed"] == 1
            incomplete_standard = await create("standard", "REPORTING-PENDING", {"purpose": "provincial_dataset", "version": "联调"})
            assert "生效日期" in (await action(incomplete_standard, "submit", status=422))
            synthetic_standard = {
                "purpose": "provincial_dataset", "publisher": "联调机构", "version": "联调 1.0",
                "source_reference": "SYNTHETIC-REPORTING-TEST", "sha256": "c" * 64,
                "published_on": "2026-01-01", "effective_from": "2026-02-01", "scope": "联调样例",
            }
            await create("standard", "REPORTING-BAD-DATE", dict(synthetic_standard, effective_until="2026-01-01"), status=422)
            official_record = await create("standard", "REPORTING-TEST", synthetic_standard)
            official = await action(await action(official_record, "submit"), "approve", review)
            assert official["status"] == "confirmed"
            assert (await call("GET", "/readiness"))["provincial_dataset"]["confirmed"] == 1
            code_v1, code_v2 = await verify_code_sets(client, write, review, outside, official, confirmed_sample, bool(postgres))
            dataset_path, frozen, target_v2 = await verify_datasets(client, write, review, outside, official, confirmed_sample, bool(postgres), code_v1, code_v2)
            await action(official, "reopen", review)
            preserved = await client.get(f"{dataset_path}/{frozen['id']}", headers=review)
            assert preserved.json()["data"] == frozen
            assert (await call("GET", "/readiness"))["provincial_dataset"]["confirmed"] == 0

            partial = await create("interface", "HIS-VISIT", {"system": "HIS", "product": "示例 HIS"})
            await call("GET", f"/{partial['id']}", outside, status=404)
            assert "字段清单" in await action(partial, "submit", status=422)
            await create("interface", "HIS-OUTSIDE", {"system": "HIS", "owner_id": foreign.id}, status=404)
            await create("interface", "HIS-SECRET", {"system": "HIS", "password": "fixture"}, status=422)
            await create("interface", "HIS-BADKEY", {"system": "HIS", "primary_key": ["unknown"]}, status=422)
            fields = {
                "system": "HIS", "product": "示例 HIS", "vendor": "联调厂商", "source_version": "1.2",
                "protocol": "database", "topology": "read_replica", "interface_reference": "SAMPLE-01",
                "grain": "每次就诊", "fields": [
                    {"name": "visit_ref", "data_type": "varchar", "meaning": "脱敏就诊标识"},
                    {"name": "changed_at", "data_type": "timestamp", "meaning": "最后变更时间"},
                    {"name": "amount", "data_type": "decimal", "meaning": "合成金额"},
                    {"name": "display", "data_type": "varchar", "meaning": "合成展示字段"},
                ],
                "primary_key": ["visit_ref"], "encoding": "UTF-8，时间使用北京时间",
                "change_mode": "watermark", "deletion": "soft_delete",
                "frequency": "每日", "service_window": "02:00 至 03:00", "owner_id": editor.id,
                "department_id": department, "failure_policy": "停止并记录水位", "protection": "masked_record",
                "sample_reference": "MASKED-FIXTURE-1",
            }

            async def update(row, **details):
                return await call("PUT", f"/{row['id']}", json={
                    "revision": row["revision"],
                    "entry": {"kind": "interface", "code": row["code"], "title": row["title"], "details": details},
                })

            missing_watermark = await update(partial, **fields)
            assert missing_watermark["missing"] == ["水位字段"]
            edited = await update(missing_watermark, **fields, watermark_field="changed_at")
            assert not edited["missing"]
            await action(partial, "submit", status=409)
            pending = await action(edited, "submit")
            assert pending["status"] == "submitted"
            await action(pending, "approve", write, status=403)
            await action(pending, "approve", outside, status=404)
            if postgres:
                responses = await asyncio.gather(*(
                    client.post("/hospital" + base + f"/{pending['id']}/actions", headers=review,
                                json={"action": "approve", "revision": pending["revision"], "reason": "并发联调"}) for _ in range(2)
                ))
                assert sorted(response.status_code for response in responses) == [200, 409]
                approved = next(response.json()["data"] for response in responses if response.status_code == 200)
            else:
                approved = await action(pending, "approve", review)
            assert approved["status"] == "confirmed"
            assert (await call("GET", "/readiness"))["sources"][0]["confirmed"] == 1
            mapping_path, samples, expected, mapping_versions = await verify_mappings(client, write, review, outside, approved, frozen, target_v2, bool(postgres))
            governance_versions = await verify_governance(client, write, review, outside, frozen, target_v2, metric.id, metric_versions, bool(postgres))
            release, newer_release = await verify_release(client, write, review, outside, frozen, target_v2, mapping_versions, governance_versions, bool(postgres))
            secondary_headers = store.headers(secondary, tenant)
            release_reviewer_headers = store.headers(release_reviewer, tenant)
            denied = await client.get("/hospital/integration/standard-datasets/sources/shandong-2026", headers=release_reviewer_headers)
            assert denied.status_code == 403
            await verify_metric_trials(client, release, newer_release, write, secondary_headers, outside, metric.id, first_run, second_run, bool(postgres))
            first_trial, newer_trial, quality_sources = await verify_conversion_trials(
                client, sessions, monkeypatch, postgres, tenant, editor.id, approved, release, newer_release, write,
            )
            await verify_release_review(client, release, write, secondary_headers, release_reviewer_headers, review, outside, bool(postgres))
            ready, rejected, updated, different_day = await verify_effective(
                client, monkeypatch, release, newer_release, first_trial, newer_trial, write, secondary_headers,
                release_reviewer_headers, outside, bool(postgres), sessions, tenant, quality_sources,
            )
            original = await verify_submissions(
                client, ready, rejected, write, release_reviewer_headers, secondary_headers, outside, bool(postgres),
                secondary.id, release_reviewer.id, editor.id, monkeypatch, updated, different_day,
            )
            await verify_history_and_reports(
                client, sessions, monkeypatch, original, write, release_reviewer_headers, outside,
                directory, category, department, bool(postgres), storage, release_reviewer.id,
            )
            await verify_integration_monitoring(sessions, tenant)
            opened = await action(approved, "reopen", review)
            replay = await client.post(mapping_path + "/preview", headers=write, json=samples)
            assert replay.json()["data"] == expected
            assert opened["status"] == "draft"
            excluded = await create("interface", "LIS-LEGACY", {"system": "LIS"})
            assert (await action(await action(excluded, "submit_exclusion"), "approve", review))["status"] == "excluded"
            audit_rows = await call("GET", "/readiness")
            assert next(row for row in audit_rows["sources"] if row["code"] == "LIS")["excluded"] == 1

        async with sessions() as db:
            history = await db.scalars(select(Audit).where(
                Audit.tenant_id == tenant, Audit.action == "integration.inventory.approve", Audit.target_id == approved["id"],
            ))
            assert any(row.details["snapshot"]["details"]["watermark_field"] == "changed_at" for row in history)
    finally:
        await engine.dispose()


async def verify_datasets(client, write, review, outside, official, sample, concurrent, code_v1, code_v2):
    base = "/hospital/integration/standard-datasets"

    async def call(method, suffix="", headers=write, *, status=200, **kwargs):
        response = await client.request(method, base + suffix, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    if (Path(__file__).resolve().parents[2] / "outputs" / "山东省2026数据标准来源目录.json").exists():
        catalog = await call("GET", "/sources/shandong-2026", review)
        assert len(catalog["tables"]) == 88 and len(catalog["value_sets"]) == 110
        assert sum(len(table["fields"]) for table in catalog["tables"]) == 3949
    dataset = await call("POST", json={"code": "VISIT", "title": "合成就诊数据集"})
    path = f"/{dataset['id']}/versions"
    assert (await call("GET", headers=outside))["items"] == []
    other = await call("POST", json={"code": "OTHER", "title": "其他合成数据集"})
    definition = {
        "version": "v1", "source_id": official["id"], "source_revision": official["revision"],
        "change_kind": "official_change", "change_note": "合成验收", "data_from": "2026-01-01", "tables": [{
            "key": "visit-table", "name": "visit", "title": "就诊", "grain": "一次就诊", "primary_key": ["visit-key"],
            "fields": [{"key": "visit-key", "name": "visit_ref", "title": "就诊标识", "meaning": "合成标识",
                        "data_type": "string", "length": 40, "required": True, "code_set_version_id": code_v1["id"]},
                       {"key": "amount", "name": "amount", "title": "金额", "meaning": "合成金额", "data_type": "decimal", "required": False, "precision": 5, "scale": 2},
                       {"key": "revision", "name": "modified_at", "title": "变更时间", "meaning": "合成变更时间", "data_type": "datetime", "required": False},
                       {"key": "trimmed", "name": "trimmed", "title": "规范展示", "meaning": "去除空白", "data_type": "string", "required": False},
                       {"key": "label", "name": "label", "title": "回退展示", "meaning": "按顺序选择", "data_type": "string", "required": False},
                       {"key": "flag", "name": "flag", "title": "固定标记", "meaning": "合成标记", "data_type": "boolean", "required": False}],
        }],
    }
    await call("POST", path, review, status=403, json=definition)
    await call("POST", path, outside, status=403, json=definition)
    await call("POST", path, status=409, json=definition | {"source_id": sample["id"], "source_revision": sample["revision"]})
    await call("POST", path, status=409, json=definition | {"source_revision": 0})
    invalid = deepcopy(definition)
    invalid["tables"][0]["fields"][1]["required_when"] = {"field": "visit-key", "values": ["UNKNOWN"]}
    await call("POST", path, status=422, json=invalid)
    invalid["tables"][0]["fields"][0]["code_set_version_id"] = code_v2["id"]
    invalid["tables"][0]["fields"][1]["required_when"]["values"] = ["09"]
    await call("POST", path, status=422, json=invalid)
    invalid["tables"][0]["fields"][1]["required_when"]["values"] = ["01"]
    invalid["data_from"] = "2027-01-01"
    await call("POST", path, status=422, json=invalid)
    invalid = deepcopy(definition)
    invalid["tables"][0]["fields"][0]["required"] = False
    await call("POST", path, status=422, json=invalid)
    for changes, expected in (
        ({"length": 1}, 422), ({"length": None, "data_type": "integer"}, 422), ({"code_set_version_id": 999999}, 404),
    ):
        invalid = deepcopy(definition)
        invalid["tables"][0]["fields"][0].update(changes)
        await call("POST", path, status=expected, json=invalid)
    if concurrent:
        frozen, repeated = await asyncio.gather(*(call("POST", path, json=definition) for _ in range(2)))
        assert repeated == frozen
    else:
        frozen = await call("POST", path, json=definition)
    replacement = deepcopy(definition)
    replacement["tables"][0]["fields"][0]["name"] = "renamed_ref"
    await call("POST", path, status=409, json=replacement)
    replacement.update(version="v2", previous_id=frozen["id"])
    replacement["tables"][0]["fields"][0]["code_set_version_id"] = code_v2["id"]
    await call("POST", f"/{other['id']}/versions", status=404, json=replacement)
    latest = await call("POST", path, json=replacement)
    assert latest["previous_id"] == frozen["id"] and latest["sha256"] != frozen["sha256"]
    assert latest["snapshot"]["definition"]["tables"][0]["fields"][0]["key"] == "visit-key"
    assert frozen["snapshot"]["code_sets"][str(code_v1["id"])]["sha256"] == code_v1["sha256"]
    assert latest["snapshot"]["code_sets"][str(code_v2["id"])]["sha256"] == code_v2["sha256"]
    assert (await call("GET", path, review))["items"][1]["id"] == frozen["id"]
    assert (await call("GET", path + f"/{frozen['id']}", review)) == frozen
    await call("GET", path + f"/{frozen['id']}", outside, status=404)
    return base + path, frozen, latest


async def verify_code_sets(client, write, review, outside, official, sample, concurrent):
    base = "/hospital/integration/standard-code-sets"

    async def call(method, suffix="", headers=write, *, status=200, **kwargs):
        response = await client.request(method, base + suffix, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    if (Path(__file__).resolve().parents[2] / "outputs" / "山东省2026值域复核清单.json").exists():
        prepared = await call("GET", "/sources/shandong-2026", review)
        assert len(prepared["candidates"]) + len(prepared["pending"]) == 110
        levels = next(item for item in prepared["candidates"] if "护理等级代码表" in item["file"])
        assert [entry["code"] for entry in levels["entries"]] == ["1", "2", "3", "4"]
    catalog = await call("POST", json={"code": "VISIT-CODE", "title": "合成就诊编码"})
    assert (await call("GET", headers=outside))["items"] == []
    path = f"/{catalog['id']}/versions"
    body = {
        "version": "v1", "source_id": official["id"], "source_revision": official["revision"], "change_note": "合成编码",
        "data_from": "2026-01-01", "entries": [
            {"code": "09", "title": "历史值"},
            {"code": "01", "title": "原含义", "data_until": "2026-12-31"},
        ],
    }
    await call("POST", path, review, status=403, json=body)
    await call("POST", path, status=409, json=body | {"source_id": sample["id"], "source_revision": sample["revision"]})
    await call("POST", path, status=422, json=body | {"entries": [body["entries"][0]] * 2})
    await call("POST", path, status=422, json=body | {"entries": [{"code": 1, "title": "编码应为字符串"}]})
    if concurrent:
        first, repeat = await asyncio.gather(*(call("POST", path, json=body) for _ in range(2)))
        assert first == repeat
    else:
        first = await call("POST", path, json=body)
    assert (await call("POST", path, json=body | {"entries": list(reversed(body["entries"]))})) == first
    newer = deepcopy(body)
    copy_path = f"/{catalog['id']}/versions/{first['id']}/editable-copy"
    await call("GET", copy_path, review, status=403)
    assert [e["code"] for e in (await call("GET", copy_path))["entries"]] == ["01", "09"]
    newer["entries"][0]["status"] = "retired"
    newer["entries"][1]["title"] = "修订含义"
    await call("POST", path, status=409, json=newer)
    newer.update(version="v2", previous_id=first["id"])
    second = await call("POST", path, json=newer)
    assert second["sha256"] != first["sha256"] and second["previous_id"] == first["id"]
    assert (await call("GET", path, review))["items"][1]["id"] == first["id"]

    async def validate(version, code, on):
        return await call("GET", f"{path}/{version['id']}/validate", review, params={"code": code, "on": on})

    near_boundary = await validate(first, "01", "2026-12-31")
    assert near_boundary["valid"] and near_boundary["entry"]["title"] == "原含义"
    assert (await validate(first, "01", "2027-01-01"))["reason"] == "outside_period"
    assert (await validate(first, "1", "2026-01-01"))["reason"] == "unknown"
    assert (await validate(second, "09", "2026-01-01"))["reason"] == "retired"
    assert (await validate(second, "01", "2026-12-31"))["entry"]["title"] == "修订含义"
    assert (await call("GET", f"{path}/{first['id']}/entries", review, params={"keyword": "原含义"}))["items"][0]["code"] == "01"
    await call("GET", f"{path}/{first['id']}/entries", outside, status=404)
    await call("GET", f"{path}/{first['id']}/validate", status=422, params={"code": "01"})
    return first, second


async def verify_mappings(client, write, review, outside, source, target, target_v2, concurrent):
    base = "/hospital/integration/standard-mappings"

    async def call(method, path="", heads=write, *, status=200, **kwargs):
        response = await client.request(method, base + path, headers=heads, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    body = {
        "version": "MAP-1", "source_id": source["id"], "source_revision": source["revision"],
        "dataset_id": target["dataset_id"], "dataset_version_id": target["id"], "table_key": "visit-table",
        "change_note": "合成映射验证",
        "rules": [
            {"target": "visit-key", "operation": "code_map", "sources": ["visit_ref"],
             "codes": [{"source": "A", "target": "01"}, {"source": "B", "target": "09"}]},
            {"target": "amount", "operation": "cast", "sources": ["amount"]},
            {"target": "revision", "operation": "copy", "sources": ["changed_at"]},
            {"target": "trimmed", "operation": "trim", "sources": ["display"]},
            {"target": "label", "operation": "coalesce", "sources": ["display", "visit_ref"]},
            {"target": "flag", "operation": "constant", "value": True},
        ],
    }
    await call("POST", heads=review, status=403, json=body)
    await call("POST", status=422, json=body | {"rules": body["rules"][1:]})
    await call("POST", status=409, json=body | {"source_revision": 0})
    for field, replacement in (("sources", ["unknown"]), ("codes", [{"source": "A", "target": "000"}])):
        invalid = deepcopy(body)
        invalid["rules"][0][field] = replacement
        await call("POST", status=422, json=invalid)
    if concurrent:
        first, repeated = await asyncio.gather(*(call("POST", json=body) for _ in range(2)))
        assert first == repeated
    else:
        first = await call("POST", json=body)
    path = f"/{first['id']}"
    assert (await call("GET", path, review)) == first
    await call("GET", path, outside, status=404)
    await call("POST", status=409, json=body | {"change_note": "改写旧版"})
    newer = await call("POST", json=body | {"version": "MAP-2", "previous_id": first["id"], "dataset_version_id": target_v2["id"]})
    assert newer["sha256"] != first["sha256"]
    samples = {"on": "2026-12-31", "rows": [
        {"visit_ref": "A", "amount": "12.20", "changed_at": "2026-12-31T10:20:30+08:00", "display": " 展示 "},
        {"visit_ref": "B"},
        {"visit_ref": " A"},
        {"visit_ref": "B", "amount": "12.205"},
        {},
    ]}
    expected = await call("POST", path + "/preview", json=samples)
    assert expected["accepted"] == 2
    assert expected["rows"][0]["data"] == {
        "visit_ref": "01", "amount": "12.20", "modified_at": "2026-12-31T02:20:30+00:00",
        "trimmed": "展示", "label": " 展示 ", "flag": True,
    }
    assert expected["rows"][1]["data"]["label"] == "B"
    assert expected["rows"][2]["errors"] == [{"field": "visit-key", "code": "unmapped_code"}]
    assert expected["rows"][3]["errors"] == [{"field": "amount", "code": "precision"}]
    assert expected["rows"][4]["errors"] == [{"field": "visit-key", "code": "required"}]
    changed = await call("POST", f"/{newer['id']}/preview", json=samples)
    assert changed["rows"][0]["data"]["renamed_ref"] == "01"
    assert changed["rows"][1]["errors"] == [{"field": "visit-key", "code": "retired_code"}]
    duplicate = await call("POST", path + "/preview", json=samples | {"rows": [{"visit_ref": "A"}] * 2})
    assert duplicate["accepted"] == 0 and all(row["errors"] == [{"field": None, "code": "duplicate_primary_key"}] for row in duplicate["rows"])
    await call("POST", path + "/preview", status=422, json=samples | {"on": "2025-12-31"})
    await call("POST", path + "/preview", status=422, json=samples | {"rows": [{"unknown": "A"}]})
    return base + path, samples, expected, (first, newer)


async def verify_governance(client, write, review, outside, dataset_v1, dataset_v2, metric_id, metric_versions, concurrent):
    base = "/hospital/integration/standard-governance-versions"

    async def call(method, path="", heads=write, *, status=200, **kwargs):
        response = await client.request(method, base + path, headers=heads, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    inputs = {"dataset_id": dataset_v1["dataset_id"], "dataset_version_id": dataset_v1["id"],
              "version": "v1", "change_kind": "official_change", "change_note": "合成验收"}
    body = dict(inputs, kind="quality", code="SYNTH-QUALITY", rules=[
        {"id": "Q1", "table_key": "visit-table", "field": "visit-key", "kind": "in_set", "values": ["01"]},
        {"id": "Q2", "table_key": "visit-table", "field": "amount", "kind": "between", "minimum": 0.01, "maximum": 100},
    ])
    invalid = deepcopy(body)
    invalid["rules"][0]["values"] = [1]
    await call("POST", status=422, json=invalid)
    await call("POST", status=422, json=body | {"data_from": "2025-01-01"})
    await call("POST", heads=review, status=403, json=body)
    if concurrent:
        quality, duplicate = await asyncio.gather(*(call("POST", json=body) for _ in range(2)))
        assert quality == duplicate
    else:
        quality = await call("POST", json=body)
    assert quality["snapshot"]["engine"]["name"] == "great_expectations"
    assert quality["snapshot"]["code_sets"] == dataset_v1["snapshot"]["code_sets"]
    assert (await call("GET", f"/{quality['id']}", review)) == quality
    await call("GET", f"/{quality['id']}", outside, status=404)
    await call("POST", status=409, json=body | {"change_note": "同版直接修改"})
    quality_next = await call("POST", json=body | {"version": "v2", "previous_id": quality["id"], "dataset_version_id": dataset_v2["id"], "data_until": "2026-12-31"})
    assert quality_next["snapshot"]["fields"]["Q1"]["name"] == "renamed_ref"

    caliber = dict(inputs, kind="caliber", code="SYNTH-SCOPE", metric_definition_id=metric_id, metric_version_id=metric_versions[0].id,
                   bindings=[
                       {"input": "evaluation_date", "table_key": "visit-table", "field": "revision"},
                       {"input": "encounter_id", "table_key": "visit-table", "field": "visit-key"},
                   ])
    await call("POST", status=404, json=caliber | {"metric_version_id": metric_versions[2].id})
    await call("POST", status=422, json=caliber | {"bindings": caliber["bindings"][1:]})
    await call("POST", status=404, json=caliber | {"previous_id": quality["id"]})
    registered = await call("POST", json=caliber)
    assert registered["snapshot"]["metric"]["formula"]["numerator"] == "合成口径 1"
    updated = await call("POST", json=caliber | {"version": "v2", "previous_id": registered["id"], "metric_version_id": metric_versions[1].id,
                                              "dataset_version_id": dataset_v2["id"]})
    assert updated["snapshot"]["metric"]["formula"]["numerator"] == "合成口径 2"
    assert updated["sha256"] != registered["sha256"]
    assert (await call("GET", f"/{registered['id']}")) == registered
    await call("GET", f"/{registered['id']}", review, status=404)
    assert (await call("GET", heads=review, params={"kind": "caliber"}))["items"] == []
    assert len((await call("GET", params={"kind": "caliber", "dataset_id": inputs["dataset_id"]}))["items"]) == 2
    return quality, quality_next, registered, updated


async def verify_release(client, write, review, outside, first, second, mappings, governance, concurrent):
    base = "/hospital/integration/standard-release-bundles"
    quality, quality_next, caliber, caliber_next = governance

    async def call(method, path="", heads=write, *, status=200, **kwargs):
        response = await client.request(method, base + path, headers=heads, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    body = {
        "dataset_id": first["dataset_id"], "dataset_version_id": first["id"], "scope_code": "DEMO-SCOPE",
        "code": "DEMO-BUNDLE", "version": "v1", "environment_ref": "LOCAL-TEST",
        "received_at": "2026-12-01T10:00:00+08:00", "change_kind": "official_change", "change_note": "合成验收",
        "mapping_ids": [mappings[0]["id"]], "quality_ids": [quality["id"]], "caliber_ids": [caliber["id"]],
    }
    await call("POST", heads=review, status=403, json=body)
    await call("POST", heads=outside, status=403, json=body)
    await call("POST", status=404, json=body | {"mapping_ids": [99999999]})
    await call("POST", status=409, json=body | {"mapping_ids": [mappings[1]["id"]]})
    await call("POST", status=422, json=body | {"quality_ids": [caliber["id"]]})
    await call("POST", status=422, json=body | {"quality_ids": [quality["id"]] * 2})
    await call("POST", status=422, json=body | {"data_from": "2025-12-31"})
    if concurrent:
        bundle, duplicate = await asyncio.gather(*(call("POST", json=body) for _ in range(2)))
        assert bundle == duplicate
    else:
        bundle = await call("POST", json=body)
    assert bundle["status"] == "draft"
    frozen = bundle["snapshot"]
    assert frozen["dataset"]["sha256"] == first["sha256"] and frozen["dataset"]["source"]["details"]["publisher"] == "联调机构"
    assert frozen["definition"]["received_at"] == "2026-12-01T02:00:00Z"
    assert frozen["code_sets"][0]["sha256"] == next(iter(first["snapshot"]["code_sets"].values()))["sha256"]
    assert frozen["mappings"][0]["sha256"] == mappings[0]["sha256"]
    assert frozen["quality"][0]["engine"] == {"name": "great_expectations", "version": "1.9.3"}
    assert frozen["caliber"][0]["metric_version_id"] == caliber["metric_version_id"]
    path = f"/{bundle['id']}"
    await call("GET", path, review, status=404)
    await call("GET", path, outside, status=404)
    assert (await call("GET", heads=review))["items"] == []
    await call("POST", status=409, json=body | {"environment_ref": "CHANGED"})
    next_body = body | {
        "version": "v2", "dataset_version_id": second["id"], "previous_id": bundle["id"],
        "mapping_ids": [mappings[1]["id"]], "quality_ids": [quality_next["id"]], "caliber_ids": [caliber_next["id"]],
    }
    await call("POST", status=404, json=next_body | {"scope_code": "OTHER-SCOPE"})
    await call("POST", status=422, json=next_body | {"data_until": "2027-01-01"})
    updated = await call("POST", json=next_body)
    assert updated["snapshot"]["period"]["data_until"] == "2026-12-31"
    assert updated["sha256"] != bundle["sha256"] and updated["previous_id"] == bundle["id"]
    assert (await call("GET", path)) == bundle
    listed = (await call("GET", params={"dataset_id": first["dataset_id"], "scope_code": "DEMO-SCOPE"}))["items"]
    assert [row["id"] for row in listed] == [updated["id"], bundle["id"]]
    compare_path = f"/{updated['id']}/compare"
    impact = await call("GET", compare_path)
    assert impact["comparable"], impact
    assert impact["baseline"]["id"] == bundle["id"]
    assert impact["basis"] == "mixed_changes"
    changes = impact["changes"]
    assert {"field", "code", "formula", "scope"} <= changes["counts"].keys()
    renamed = next(item for item in changes["items"] if item["key"] == ["visit-table", "visit-key"])
    assert renamed["after"]["name"] == "renamed_ref" and "name" in renamed["properties"]
    assert impact["impact"]["tables"] == ["visit-table"]
    assert impact["impact"]["source_fields"]["items"]
    assert impact["impact"]["indicator_references"]
    assert await call("GET", compare_path, params={"offset": 1}) == impact | {
        "changes": changes | {"items": changes["items"][1:], "offset": 1},
    }
    reversed_impact = await call("GET", path + "/compare", params={"baseline_id": updated["id"]})
    assert reversed_impact["baseline"]["id"] == updated["id"]
    await call("GET", path + "/compare", status=422)
    await call("GET", compare_path, review, status=404)
    await call("GET", compare_path, outside, status=404)
    await call("GET", path + "/timeline", review, status=404)
    timeline = (await call("GET", path + "/timeline"))["items"]
    assert [row["id"] for row in timeline] == [updated["id"], bundle["id"]]
    assert timeline[0]["period"] == updated["snapshot"]["period"]
    assert timeline[1]["received_at"] == "2026-12-01T02:00:00Z"
    other_scope = await call("POST", json=body | {"scope_code": "OTHER-SCOPE"})
    comparison = await call("GET", compare_path, params={"baseline_id": other_scope["id"]})
    assert not comparison["comparable"] and comparison["reason"] == "scope_mismatch"
    return bundle, updated


async def verify_metric_trials(client, baseline, newer, editor, reader, outside, metric_id, first_run, second_run, concurrent):
    base = "/hospital/integration/standard-release-bundles"
    path = f"{base}/{baseline['id']}/trials"
    headers = editor | {"Idempotency-Key": "frozen-metric-trial"}
    body = {
        "kind": "metric", "metric_id": metric_id, "before_run_id": first_run, "after_run_id": second_run,
        "reason": "对比补报固定口径",
    }

    async def call(method, url, heads=headers, status=200, **kwargs):
        response = await client.request(method, url, headers=heads, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    if concurrent:
        trial, retry = await asyncio.gather(*(call("POST", path, json=body) for _ in range(2)))
    else:
        trial = await call("POST", path, json=body)
        retry = await call("POST", path, json=body)
    assert trial == retry
    assert trial["evidence"]["basis"] == "data_change"
    assert trial["evidence"]["delta"] == {"numerator": 4, "denominator": None, "value": "4"}
    assert trial["evidence"]["before"]["input"]["sha256"] != trial["evidence"]["after"]["input"]["sha256"]
    assert (await call("GET", path))["items"][0]["id"] == trial["id"]
    detail = f"{path}/{trial['id']}"
    assert await call("GET", detail) == trial
    assert (await call("POST", detail + "/replay"))["status"] == "matched"
    await call("GET", detail, reader, status=404)
    await call("GET", detail, outside, status=404)
    await call("POST", path, json=body | {"reason": "改变幂等输入"}, status=409)
    await call("POST", path, reader | {"Idempotency-Key": "no-execution"}, json=body, status=404)
    changed = await call(
        "POST", f"{base}/{newer['id']}/trials", headers | {"Idempotency-Key": "rule-change"},
        json=body | {"after_run_id": first_run},
    )
    assert changed["evidence"]["basis"] == "rule_change" and not changed["evidence"]["comparable"]
    assert {"aggregate_inputs_changed", "metric_basis_incomparable"} <= {item["code"] for item in changed["evidence"]["issues"]}


async def verify_conversion_trials(client, sessions, monkeypatch, postgres, tenant, actor, source, baseline, newer, headers):
    now = utcnow()
    rows = {
        "9182001": [{"visit_ref": "A", "amount": 12, "display": "试算样例"}, {"visit_ref": "B", "amount": 8, "display": None}],
        "9182002": [{"visit_ref": "A", "amount": 13, "display": "试算样例"}],
    }
    fields = ["visit_ref", "amount", "changed_at", "display", "event_id"]
    if postgres:
        url = make_url(postgres)
        staging = {"host": url.host, "port": url.port, "database": url.database, "user": url.username, "password": url.password}
    else:
        staging = {"host": "127.0.0.1", "port": 15429, "database": "staging", "user": "tester", "password": "fixture"}
    config = CollectorConfig.model_validate({
        "endpoint": "http://127.0.0.1:18080", "engine_ref": "test-zeta",
        "bindings": [{
            "tenant_id": tenant, "interface_id": source["id"], "source_revision": source["revision"],
            "template": "trial", "version": "v1", "target_ref": "test", "credential_ref": "cred:test", "network_ref": "local",
            "source": staging | {"database": "different_source_database"}, "staging": staging,
            "source_schema": "source_data", "source_table": "visits", "staging_schema": "trial_staging",
            "columns": fields, "order_by": ["event_id"], "watermark": ["changed_at", "event_id"],
            "service_window": "全天", "timezone": "Asia/Shanghai", "window_start": "00:00", "window_end": "00:00",
        }],
    })
    binding = config.bindings[0]
    monkeypatch.setattr(standard_trial, "load_config", lambda _: config)
    monkeypatch.setattr(standard_warehouse, "load_config", lambda _: config)
    monkeypatch.setattr(standard_metric_check, "load_config", lambda _: config)
    lower = {"changed_at": "2026-10-01T00:00:00Z", "event_id": 0}
    upper = {"changed_at": "2026-11-01T00:00:00Z", "event_id": 0}
    artifacts = {}
    async with sessions.begin() as db:
        auth = IntegrationReadAuthorization(
            tenant_id=tenant, interface_id=source["id"], source_revision=source["revision"], revision=1,
            status="approved", terms={}, starts_at=now, ends_at=now + timedelta(hours=1),
            submitted_by=actor, created_at=now, updated_at=now,
        )
        stream = IntegrationCollectionStream(
            tenant_id=tenant, interface_id=source["id"], source_revision=source["revision"], template="trial", template_version="v1",
            binding_hash=CollectionExecution.binding_hash(binding), fields=fields, baseline=lower, baseline_evidence="TEST", watermark=upper,
            created_by=actor, created_at=now,
        )
        db.add_all((auth, stream))
        await db.flush()
        if postgres:
            await db.execute(text("CREATE SCHEMA trial_staging"))
        runs = []
        for external_id, records in rows.items():
            relation = f"trial_staging.snapshot_t{tenant}_r{external_id}"
            records = [dict(row, event_id=index, changed_at="2026-10-09T01:02:03+00:00") for index, row in enumerate(records, 1)]
            if postgres:
                await db.execute(text(f"CREATE TABLE {relation} (visit_ref text, amount numeric, display text, changed_at timestamptz, event_id bigint)"))
                await db.execute(
                    text(f"INSERT INTO {relation} SELECT * FROM json_to_recordset(CAST(:records AS json)) AS r(visit_ref text, amount numeric, display text, changed_at timestamptz, event_id bigint)"),
                    {"records": json.dumps(records)},
                )
            run = IntegrationCollectorRun(
                tenant_id=tenant, interface_id=source["id"], authorization_id=auth.id, submitted_by=actor,
                request_key=external_id, external_id=external_id, engine_ref=config.engine_ref, template_version="v1",
                binding_hash=stream.binding_hash, snapshot_ref=relation, request={"fields": fields, "lower": lower, "upper": upper},
                row_limit=100, row_count=len(records), status="succeeded", created_at=now, updated_at=now,
            )
            db.add(run)
            await db.flush()
            batch = IntegrationCollectionBatch(
                tenant_id=tenant, stream_id=stream.id, run_id=run.id, upper_evidence="TEST", disposition="committed", source_count=len(records),
            )
            db.add(batch)
            await db.flush()
            artifacts[external_id] = QualitySnapshot(external_id.zfill(64), [json.dumps(row).encode() for row in records],
                                                     [(row["changed_at"], str(row["event_id"])) for row in records])
            runs.append((batch.id, run))
    if not postgres:
        async def projected(binding, run, *, fields):
            return artifacts[run.external_id]

        monkeypatch.setattr(quality_service, "quality_snapshot", projected)
    quality_ids = []
    async with sessions.begin() as db:
        for batch_id, run in runs:
            snapshot = await quality_snapshot(binding, run) if postgres else artifacts[run.external_id]
            quality = IntegrationQualityRun(
                tenant_id=tenant, batch_id=batch_id, request_key="trial-input", rules_version="test",
                rules_hash="0" * 64, rules_snapshot={}, snapshot_hash=snapshot.digest, engine_version="1.9.3",
                status="passed", results=[], created_by=actor, created_at=now,
            )
            db.add(quality)
            await db.flush()
            quality_ids.append(quality.id)

    async def trial(bundle, key, before, after):
        body = {
            "kind": "conversion", "source_id": source["id"], "table_key": "visit-table", "on": "2026-10-09",
            "before_quality_id": before, "after_quality_id": after, "reason": "测试冻结转换",
        }
        path = f"/hospital/integration/standard-release-bundles/{bundle['id']}/trials"
        response = await client.post(path, headers=headers | {"Idempotency-Key": key}, json=body)
        assert response.status_code == 200, response.text
        assert "试算样例" not in response.text
        return path, response.json()["data"]

    first, second = quality_ids
    _, rule = await trial(newer, "conversion-rules", first, first)
    assert rule["evidence"]["basis"] == "rule_change"
    assert rule["evidence"]["delta"]["counts"] == {"unchanged": 1, "conversion_rejected": 1}
    assert rule["evidence"]["after"]["conversion"]["rejected"][0]["errors"][0]["code"] == "retired_code"
    path, records = await trial(baseline, "conversion-data", first, second)
    assert records["evidence"]["basis"] == "data_change"
    assert records["evidence"]["delta"]["counts"] == {"changed": 1, "only_before": 1}
    assert records["evidence"]["delta"]["items"][0]["changed_fields"] == ["amount"]
    _, mixed = await trial(newer, "conversion-mixed", first, second)
    assert mixed["evidence"]["basis"] == "mixed_changes"
    replay = f"{path}/{records['id']}/replay"
    assert (await client.post(replay, headers=headers)).json()["data"]["status"] == "matched"
    good_artifact = artifacts["9182002"]
    if postgres:
        async with sessions.begin() as db:
            await db.execute(text(f"UPDATE trial_staging.snapshot_t{tenant}_r9182002 SET amount = 99"))
    else:
        artifacts["9182002"] = QualitySnapshot("f" * 64, [], [])
    lost = (await client.post(replay, headers=headers)).json()["data"]
    assert lost["status"] == "unavailable" and lost["issues"][0]["code"] == "snapshot_digest_mismatch"
    saved = await client.get(f"{path}/{records['id']}", headers=headers)
    assert saved.json()["data"] == records
    if postgres:
        async with sessions.begin() as db:
            await db.execute(text(f"UPDATE trial_staging.snapshot_t{tenant}_r9182002 SET amount = 13"))
    else:
        artifacts["9182002"] = good_artifact
    gx_python = os.environ.get("HOSPITAL_TEST_QUALITY_PYTHON")
    if gx_python:
        monkeypatch.setattr(settings, "HOSPITAL_QUALITY_PYTHON", gx_python)
    else:
        class TestQualityEngine:
            def __init__(self, python):
                pass

            async def evaluate(self, rules, rows):
                results = []
                for rule in rules:
                    mask = bytearray((len(rows) + 7) // 8)
                    for index, raw in enumerate(rows):
                        value = json.loads(raw)[rule.field]
                        valid = value in rule.values if rule.kind == "in_set" else rule.minimum <= value <= rule.maximum
                        if not valid:
                            mask[index // 8] |= 1 << (index % 8)
                    results.append({
                        "id": rule.id, "element_count": len(rows), "unexpected_count": sum(item.bit_count() for item in mask),
                        "failure_mask": base64.b64encode(mask).decode(),
                    })
                return EngineResult(version="1.9.3", results=results)

        monkeypatch.setattr(standard_warehouse, "GXCoreAdapter", TestQualityEngine)
    return records["id"], rule["id"], [(batch_id, quality_id) for (batch_id, _), quality_id in zip(runs, quality_ids, strict=True)]


async def verify_effective(client, monkeypatch, baseline, newer, first_trial, newer_trial, editor, submitter, reviewer, outside, concurrent, sessions, tenant, quality_sources):
    base = "/hospital/integration/standard-release-bundles"
    prefix = f"{base}/effective/{baseline['dataset_id']}/{baseline['scope_code']}"
    real_now = utcnow()
    clock = real_now
    monkeypatch.setattr(standard_effective, "utcnow", lambda: clock)
    monkeypatch.setattr(controller, "utcnow", lambda: clock)

    async def call(method, path, headers=reviewer, status=200, **kwargs):
        response = await client.request(method, path, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    async def act(key, data, headers=reviewer, status=200):
        return await call("POST", prefix + "/actions", headers | {"Idempotency-Key": key}, status, json=data)

    async def resolve(on="2026-11-01", at=None):
        params = {"on": on}
        if at:
            params["at"] = at.replace(tzinfo=UTC).isoformat()
        return await call("GET", prefix + "/resolve", params=params)

    first = {
        "action": "publish", "revision": 0, "bundle_id": baseline["id"], "bundle_sha256": baseline["sha256"],
        "trial_id": first_trial, "data_from": "2026-01-01", "data_until": "2026-12-31",
        "reason": "已核对发布范围和试算记录", "evidence_ref": "FIXTURE-IMPACT-1",
    }
    second = first | {
        "revision": 1, "bundle_id": newer["id"], "bundle_sha256": newer["sha256"], "trial_id": newer_trial,
        "data_from": "2026-11-01", "evidence_ref": "FIXTURE-IMPACT-2",
    }
    assert (await resolve())["status"] == "unconfigured"
    await act("draft-cannot-publish", second | {"revision": 0}, status=409)
    await act("creator-cannot-publish", first, editor, 403)
    await act("trial-from-other-release", first | {"trial_id": newer_trial}, status=409)
    await act("wrong-range", first | {"data_from": "2025-12-31"}, status=422)
    await call("GET", prefix + "/history", outside, 404)
    original = await act("first-release", first)
    assert original == await act("first-release", first)
    await act("first-release", first | {"reason": "不能改写历史"}, status=409)
    original_resolution = await resolve()
    assert original_resolution["event"]["id"] == original["id"]
    assert original_resolution["manifest"] == baseline["snapshot"]
    pin_payload = {
        "effective_id": original["id"], "business_on": "2026-11-01", "purpose": "conversion",
        "input_ref": "FIXTURE-SNAPSHOT-43", "input_sha256": "a" * 64,
    }
    pin_headers = editor | {"Idempotency-Key": "original-run-pin"}
    pin = await call("POST", prefix + "/pins", pin_headers, json=pin_payload)
    assert pin["bundle_sha256"] == baseline["sha256"]
    warehouse = "/hospital/integration/standard-warehouse"
    prepare = {
        "dataset_id": baseline["dataset_id"], "scope_code": baseline["scope_code"], "effective_id": original["id"],
        "business_on": "2026-11-01",
    }
    bad_source, good_source = ({"collection_batch_id": batch_id, "quality_id": quality_id} for batch_id, quality_id in quality_sources)
    good_pin = await call("POST", warehouse + "/bindings", editor | {"Idempotency-Key": "warehouse-good-pin"}, json=prepare | good_source)
    bad_pin = await call("POST", warehouse + "/bindings", editor | {"Idempotency-Key": "warehouse-bad-pin"}, json=prepare | bad_source)

    newer_path = f"{base}/{newer['id']}/review-actions"
    for action, revision, author in (("submit", 0, submitter), ("approve", 1, reviewer)):
        await call("POST", newer_path, author | {"Idempotency-Key": f"effective-{action}"}, json={
            "action": action, "revision": revision, "bundle_sha256": newer["sha256"], "reason": "生效验收",
        })
    scheduled_at = real_now + timedelta(hours=2)
    second["execution_at"] = scheduled_at.replace(tzinfo=UTC).isoformat()
    if concurrent:
        responses = await asyncio.gather(*(
            client.post(prefix + "/actions", headers=reviewer | {"Idempotency-Key": key}, json=second)
            for key in ("schedule-a", "schedule-b")
        ))
        assert sorted(response.status_code for response in responses) == [200, 409]
        scheduled = next(response.json()["data"] for response in responses if response.status_code == 200)
    else:
        scheduled = await act("schedule-a", second)
    assert (await resolve())["event"]["id"] == original["id"]
    assert (await resolve(at=scheduled_at - timedelta(microseconds=1)))["bundle"]["id"] == baseline["id"]
    assert (await resolve(at=scheduled_at))["bundle"]["id"] == newer["id"]
    clock = scheduled_at + timedelta(minutes=1)
    assert (await resolve("2026-10-31"))["bundle"]["id"] == baseline["id"]
    assert (await resolve("2026-12-31"))["bundle"]["id"] == newer["id"]
    assert (await resolve("2027-01-01"))["status"] == "unconfigured"
    assert pin == await call("POST", prefix + "/pins", pin_headers, json=pin_payload)
    await call("POST", prefix + "/pins", editor | {"Idempotency-Key": "stale-pin"}, 409, json=pin_payload)
    second_pin = await call("POST", prefix + "/pins", editor | {"Idempotency-Key": "second-pin"}, json=pin_payload | {
        "effective_id": scheduled["id"], "input_ref": "FIXTURE-SNAPSHOT-44",
    })
    assert second_pin["bundle_sha256"] == newer["sha256"]
    mapping_id = baseline["snapshot"]["mappings"][0]["id"]
    payload = good_source | {"pin_id": good_pin["id"], "mapping_id": mapping_id}
    load_key = editor | {"Idempotency-Key": "warehouse-good"}
    if concurrent:
        loaded, duplicate = await asyncio.gather(*(call("POST", warehouse + "/batches", load_key, json=payload) for _ in range(2)))
    else:
        loaded = await call("POST", warehouse + "/batches", load_key, json=payload)
        duplicate = await call("POST", warehouse + "/batches", load_key, json=payload)
    assert loaded == duplicate
    assert loaded["status"] == "ready" and loaded["row_count"] == 1 and loaded["bundle_id"] == baseline["id"]
    assert loaded["evidence"]["boundary"] == "hospital_intermediate" and all(check["passed"] for check in loaded["evidence"]["target_quality"])
    await call("POST", warehouse + "/batches", load_key, 409, json=payload | {"quality_id": bad_source["quality_id"]})
    await call("POST", warehouse + "/batches", editor | {"Idempotency-Key": "warehouse-new-map"}, 409,
               json=payload | {"mapping_id": newer["snapshot"]["mappings"][0]["id"]})
    rejected = await call("POST", warehouse + "/batches", editor | {"Idempotency-Key": "warehouse-rejected"}, json=bad_source | {
        "pin_id": bad_pin["id"], "mapping_id": mapping_id,
    })
    assert rejected["status"] == "rejected" and rejected["row_count"] == 0 and rejected["output_sha256"] is None
    findings = await call("GET", f"{warehouse}/batches/{rejected['id']}/findings", editor)
    assert findings["total"] == 1 and findings["items"][0]["rule_id"] == "Q1"
    await call("GET", f"{warehouse}/batches/{loaded['id']}", outside, 403)
    async with sessions() as db:
        rows = list(await db.scalars(select(StandardWarehouseRow).where(StandardWarehouseRow.tenant_id == tenant)))
        assert len(rows) == 1 and rows[0].batch_id == loaded["id"] and rows[0].values["visit_ref"] == "01"
        assert loaded["output_sha256"] == snapshot_hash([{"ordinal": 1, "source_locator": rows[0].source_locator, "values": rows[0].values}])
    assert "values" not in loaded and "source_locator" not in loaded
    check_path = f"{warehouse}/batches/{loaded['id']}/metric-check"
    await call("GET", warehouse + "/metric-examples", reviewer, 403)
    examples = await call("GET", warehouse + "/metric-examples", editor)
    assert len(examples["items"]) == 10
    await call("POST", check_path, editor, 422, json=examples["items"][0]["definition"])
    test_definition = {
        "name": "测试编码纳排",
        "hospital": {"numerator": {"filters": [{"field": "visit_ref", "values": ["A"]}]}},
        "standard": {"numerator": {"filters": [{"field": "visit-key", "values": ["02"]}]}},
    }
    fields_path = f"{warehouse}/batches/{loaded['id']}/metric-fields"
    await call("GET", fields_path, reviewer, 403)
    choices = await call("GET", fields_path, editor)
    assert "visit_ref" in choices["hospital"] and choices["table"] == "visit-table"
    assert all(set(field) == {"key", "title", "data_type"} for field in choices["standard"])
    await call("POST", check_path, outside, 403, json=test_definition)
    await call("POST", check_path, reviewer, 403, json=test_definition)
    check = await call("POST", check_path, editor, json=test_definition)
    assert check["comparable"] and check["difference"]["numerator"] == "-1"
    assert check["findings"] == [{
        "row": 1, "part": "numerator", "kind": "inclusion_changed",
        "hospital_status": "included", "standard_status": "excluded",
        "hospital_fields": ["visit_ref"], "standard_fields": ["visit-key"],
        "mapping": [{"target": "visit-key", "operation": "code_map", "sources": ["visit_ref"]}],
    }]
    assert check["details"][0]["standard_causes"] == ["visit-key"]
    assert check["contexts"]["numerator"]["mapping"] == check["findings"][0]["mapping"]
    assert "source_locator" not in json.dumps(check)
    await call("POST", f"{warehouse}/batches/{rejected['id']}/metric-check", editor, 409, json=test_definition)

    async def replacement_warehouse(day, key):
        bound = await call("POST", warehouse + "/bindings", editor | {"Idempotency-Key": key + "-pin"}, json=prepare | good_source | {
            "effective_id": scheduled["id"], "business_on": day,
        })
        return await call("POST", warehouse + "/batches", editor | {"Idempotency-Key": key}, json=good_source | {
            "pin_id": bound["id"], "mapping_id": newer["snapshot"]["mappings"][0]["id"],
        })

    updated = await replacement_warehouse("2026-11-01", "updated-warehouse")
    different_day = await replacement_warehouse("2026-11-02", "different-day-warehouse")
    assert updated["status"] == different_day["status"] == "ready" and updated["bundle_id"] != loaded["bundle_id"]

    window = {"data_from": "2026-11-10", "data_until": "2026-11-20"}
    rollback = first | window | {"action": "rollback", "revision": 2, "trial_id": None, "evidence_ref": "FIXTURE-ROLLBACK"}
    result = await act("rollback", rollback)
    assert result["trial_id"] == original["trial_id"]
    assert (await resolve("2026-11-11"))["bundle"]["id"] == baseline["id"]
    assert (await resolve("2026-11-11", at=scheduled_at))["bundle"]["id"] == newer["id"]
    assert (await resolve("2026-11-21"))["bundle"]["id"] == newer["id"]
    clock += timedelta(minutes=1)
    disabled = await act("disable", rollback | {"action": "disable", "revision": 3})
    blocked = await resolve("2026-11-11")
    assert blocked["status"] == "disabled" and blocked["event"]["id"] == disabled["id"] and blocked["manifest"] is None
    assert (await resolve("2026-11-21"))["bundle"]["id"] == newer["id"]
    assert (await call("GET", f"{prefix}/pins/{pin['id']}", editor)) == pin
    assert (await call("GET", f"{prefix}/pins/{second_pin['id']}", editor)) == second_pin
    await call("GET", f"{prefix}/pins/{pin['id']}", reviewer, 404)
    history = await call("GET", prefix + "/history")
    assert history["revision"] == 4
    assert [event["action"] for event in history["items"]] == ["disable", "rollback", "publish", "publish"]
    return loaded, rejected, updated, different_day


async def verify_submissions(client, ready, rejected, operator, reviewer, reader, outside, concurrent, assignee_id, reviewer_id, escalator_id, monkeypatch, updated, different_day):
    base = "/hospital/integration/standard-submissions"
    package = b"original provincial package\x00fixture"
    package_hash = sha256(package).hexdigest()
    body = {
        "warehouse_id": ready["id"], "organisation_ref": "HOSP-FIXTURE", "channel_ref": "DEMO-PROVINCE",
        "package_name": "测试报送.bin", "package_sha256": package_hash, "package_size": len(package), "reason": "合成原件验收",
    }

    async def call(method, path="", headers=operator, *, status=200, key=None, binary=False, **kwargs):
        if key:
            headers = headers | {"Idempotency-Key": key}
        response = await client.request(method, base + path, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response if binary else response.json()["data"]

    await call("POST", status=409, key="source-rejected", json=body | {"warehouse_id": rejected["id"]})
    await call("GET", headers=outside, status=403)
    batch = await call("POST", key="submission-original", json=body)
    assert await call("POST", key="submission-original", json=body) == batch
    assert batch["warehouse_snapshot"]["output_sha256"] == ready["output_sha256"]
    path = f"/{batch['id']}"
    approve = {"action": "approve", "revision": 0, "reason": "确认原件与院端快照"}
    await call("POST", path + "/actions", reviewer, status=409, key="no-original", json=approve)
    await call("PUT", path + "/package", status=422, content=b"wrong bytes")
    stored = await call("PUT", path + "/package", content=package)
    assert stored["uploaded_at"] and await call("PUT", path + "/package", content=package) == stored
    await call("POST", path + "/actions", status=403, key="self-approval", json=approve)
    download = {"reason": "复核实际报送原件"}
    await call("POST", path + "/package/download", status=403, json=download)
    await call("POST", path + "/package/download", reader, status=403, json=download)
    original = await call("POST", path + "/package/download", reviewer, binary=True, json=download)
    assert original.content == package and original.headers["x-content-sha256"] == package_hash
    decision = await call("POST", path + "/actions", reviewer, key="review-original", json=approve)

    other = await call("POST", key="submission-other", json=body)
    other_path = f"/{other['id']}"
    await call("PUT", other_path + "/package", content=package)
    last_decision = await call("POST", other_path + "/actions", reviewer, key="review-other", json=approve)
    dispatch = {"action": "dispatch", "revision": 1, "reason": "线下正式通道登记", "occurred_at": last_decision["occurred_at"]}
    if concurrent:
        operations = await asyncio.gather(*(
            client.post(base + item + "/actions", headers=operator | {"Idempotency-Key": key}, json=dispatch | {"dispatch_ref": ref})
            for item, key, ref in ((path, "send-one", "UP-01"), (other_path, "send-two", "UP-02"))
        ))
        assert sorted(response.status_code for response in operations) == [200, 409]
        index = next(index for index, response in enumerate(operations) if response.status_code == 200)
        path, sent = (path, other_path)[index], operations[index].json()["data"]
    else:
        sent = await call("POST", path + "/actions", key="send-one", json=dispatch | {"dispatch_ref": "UP-01"})
        await call("POST", other_path + "/actions", status=409, key="send-two", json=dispatch | {"dispatch_ref": "UP-02"})
    assert sent["to_status"] == "submitted" and decision["to_status"] == "approved"
    waiting = await call("GET", path, reviewer)
    assert waiting["status"] == "submitted" and len(waiting["history"]) == 2
    expected = await call("GET", path + "/matches/requirements", reviewer)
    assert expected["warehouse_rows"] == 1 and expected["receipt"] is None
    unpaired = await call("POST", path + "/matches", reviewer, key="warehouse-only",
                          json={"mode": "warehouse_only", "reason": "仅核验已冻结院端结果"})
    assert unpaired["summary"] == {"hospital_rows": 1, "province_rows": None, "finding_count": 0, "limitation": "province_detail_unavailable"}
    await call("GET", path + "/matches", reader, status=403)

    receipt = b"acceptance-original"
    acceptance = {
        "revision": 2, "outcome": "accepted", "receipt_ref": "ACK-001", "dispatch_ref": sent["external_ref"],
        "package_sha256": package_hash, "checksum": sha256(receipt).hexdigest(), "occurred_at": sent["occurred_at"],
        "reported_rows": ready["row_count"],
        "artifact_name": "接收回执.bin",
    }
    await call("POST", path + "/receipts/final", reviewer, status=409, key="too-early",
               params=acceptance | {"outcome": "completed"}, content=receipt)
    await call("POST", path + "/receipts/acceptance", reviewer, status=409, key="wrong-batch",
               params=acceptance | {"dispatch_ref": "OTHER"}, content=receipt)
    await call("POST", path + "/receipts/acceptance", reviewer, status=422, key="mismatch", params=acceptance, content=b"changed")
    received = await call("POST", path + "/receipts/acceptance", reviewer, key="receipt-ok", params=acceptance, content=receipt)
    assert await call("POST", path + "/receipts/acceptance", reviewer, key="receipt-ok", params=acceptance, content=receipt) == received
    assert (await call("GET", path, reviewer))["status"] == "accepted"
    final = b"final-statistics-original"
    concluded = await call("POST", path + "/receipts/final", reviewer, key="final-result", content=final, params=acceptance | {
        "revision": 3, "outcome": "completed", "receipt_ref": "FINAL-101", "checksum": sha256(final).hexdigest(), "reported_rows": 0,
    })
    assert concluded["to_status"] == "completed" and concluded["evidence"]["reported_rows"] == 0
    assert received["evidence"]["artifact_name"] == "接收回执.bin"
    detail = await call("GET", path, reviewer)
    assert [event["kind"] for event in detail["history"]] == ["approve", "dispatch", "acceptance", "final"]
    assert detail["warehouse_snapshot"] == batch["warehouse_snapshot"] and "package" not in detail
    for event, content in ((received, receipt), (concluded, final)):
        saved = await call("POST", path + f"/receipts/{event['id']}/download", reviewer, binary=True, json=download)
        assert saved.content == content
    await verify_amendments(call, client, base, path, detail, updated, different_day, operator, reviewer, outside, concurrent)
    expected = await call("GET", path + "/matches/requirements", reviewer)
    province = {
        **expected["alignment"], "mode": "province_detail", "reason": "归口部门核对明细",
        "receipt_id": concluded["id"], "receipt_sha256": concluded["artifact_sha256"], "source_ref": "PROVINCE-LIST-101",
        "row_count": 2, "rows": [{"visit-key": "01", "amount": "14.00"}, {"visit-key": "09", "amount": "97.99"}],
    }
    await call("POST", path + "/matches", reviewer, status=422, key="wrong-period", json=province | {"business_on": "2026-11-02"})
    await call("POST", path + "/matches", reviewer, status=409, key="wrong-feedback", json=province | {"receipt_id": received["id"]})
    checked = await call("POST", path + "/matches", reviewer, key="detail-normal", json=province)
    assert await call("POST", path + "/matches", reviewer, key="detail-normal", json=province) == checked
    assert checked["summary"]["groups"] == {"field_difference": 1, "province_only": 1}
    assert checked["summary"]["receipt_reported_rows"] == 0 and checked["summary"]["province_rows"] == 2
    findings_path = path + f"/matches/{checked['id']}/findings"
    findings = await call("GET", findings_path, reviewer)
    assert findings["items"][0]["hospital_rows"] == [1] and "amount" in findings["items"][0]["fields"]
    assert "97.99" not in json.dumps(findings) and "14.00" not in json.dumps(findings)
    await call("GET", findings_path, outside, status=403)
    conflicting = await call("POST", path + "/matches", reviewer, key="detail-conflict",
                             json=province | {"rows": [{"visit-key": "01"}] * 2})
    assert conflicting["summary"]["groups"] == {"key_conflict": 1}
    exact = await call("POST", path + "/matches", reviewer, key="detail-identical", json=province | {
        "row_count": 1, "rows": [{
            "visit-key": "01", "amount": "13.00", "revision": "2026-10-09T01:02:03+00:00",
            "trimmed": "试算样例", "label": "试算样例", "flag": True,
        }],
    })
    assert exact["summary"]["groups"] == {"matched": 1} and exact["summary"]["finding_count"] == 0
    pairs_path = path + f"/matches/{exact['id']}/findings"
    assert (await call("GET", pairs_path, reviewer))["items"] == []
    pairs = (await call("GET", pairs_path, reviewer, params={"kind": "matched"}))["items"]
    assert pairs[0]["hospital_rows"] == pairs[0]["province_rows"] == [1]
    await call("POST", path + "/matches", reviewer, status=422, key="changed-historical-detail",
               params={"replay_of": checked["id"]}, json=province | {"rows": [{"visit-key": "99"}]})
    repeated_detail = await call("POST", path + "/matches", reviewer, key="replay-historical-detail",
                                 params={"replay_of": checked["id"]}, json=province)
    assert repeated_detail["id"] != checked["id"]
    assert repeated_detail["parameters"]["replay_of"] == checked["id"]
    assert repeated_detail["parameters"]["replay_result"] == "matched"
    assert repeated_detail["summary"] == checked["summary"]
    await verify_attributions(
        call, path, province, checked, conflicting, operator, reviewer, outside, concurrent, client, base,
        reader, assignee_id, reviewer_id, escalator_id, monkeypatch,
    )
    return detail


async def verify_history_and_reports(client, sessions, monkeypatch, original, operator, reviewer, outside,
                                     directory, category, department, concurrent, storage, reviewer_id):
    submission_path = f"/hospital/integration/standard-submissions/{original['id']}"
    path = submission_path + "/historical-runs"
    payload = {"reason": "按原报送执行绑定复现"}

    async def call(method, path, headers=operator, status=200, key=None, **kwargs):
        if key:
            headers = headers | {"Idempotency-Key": key}
        response = await client.request(method, path, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    assert (await call("GET", path, reviewer)) == {"can_replay": False, "has_more": False, "items": []}
    await call("POST", path, reviewer, status=403, key="review-only", json=payload)
    await call("GET", path, outside, status=403)
    if concurrent:
        first, second = await asyncio.gather(*(call("POST", path, key="historic-replay", json=payload) for _ in range(2)))
        assert first == second
    else:
        first = await call("POST", path, key="historic-replay", json=payload)
        assert await call("POST", path, key="historic-replay", json=payload) == first
    evidence = first["evidence"]
    assert evidence["warehouse"] == original["warehouse_snapshot"]
    assert evidence["conversion"]["status"] == "matched"
    assert evidence["conversion"]["output_sha256"] == original["warehouse_snapshot"]["output_sha256"]
    assert evidence["package_verified"] and [item["verified"] for item in evidence["receipts"]] == [True, True]
    assert evidence["province_limit"] == "reimport_details"
    assert (await call("GET", submission_path))["history"] == original["history"]
    await call("POST", path, status=409, key="historic-replay", json={"reason": "不同请求"})

    report_path = "/hospital/reports"
    today = hospital_date(utcnow())
    body = {
        "title": "十一月院省差异报告", "period": "month", "anchor": "2026-11-01", "cutoff": today.isoformat(),
        "directory_id": directory, "category_id": category, "owner_dept_id": department, "classification": 0,
        "advantages": "", "problems": "", "recommendations": "复核未覆盖批次", "reconciliation_submission_id": original["id"],
    }
    await call("POST", report_path, outside, status=403, key="report-no-rights", json=body)
    assert (await call("GET", report_path))["can_reconcile"]
    report = await call("POST", report_path, key="reconciliation-month", json=body)
    await call("POST", report_path, key="reconciliation-month", status=409, json=body | {"recommendations": "已变更"})
    assert (await call("POST", f"{report_path}/{report['version_id']}/attach"))["ready"]
    archive_path = f"/hospital/archive-versions/{report['version_id']}"
    archive = await call("GET", archive_path)
    async with sessions() as db:
        saved = await db.scalar(select(HospitalReport).options(undefer(HospitalReport.reconciliation_snapshot)).where(
            HospitalReport.version_id == report["version_id"],
        ))
        snapshot = saved.reconciliation_snapshot
        assert saved.sha256 == archive["original"]["sha256"]
        assert snapshot_hash(snapshot) in saved.body and "省端明细未覆盖 1 批" in saved.body
        entries = {row["id"]: row for row in snapshot["batches"]}
        assert len(entries) == 2 and entries[original["id"]]["match"]["mode"] == "province_detail"
        assert entries[original["id"]]["match"]["summary"]["finding_count"] == 0
        assert entries[original["id"]]["replay"]["id"] == first["id"]
        assert snapshot["remediations"] and any(task["status"] == "closed" for task in snapshot["remediations"])
        assert "97.99" not in saved.body
    claim = await claim_extraction(sessions)
    assert claim.resource_id == archive["resource_id"]
    await process_extraction(sessions, storage, claim)
    resource = f"/hospital/resources/{archive['resource_id']}"
    proof_path = resource + "/extraction/pages/1"
    fragments = [entry["text"] for entry in (await call("GET", proof_path))["page"]["fragments"]]
    await call("PUT", proof_path, json={"revision": 0, "fragments": fragments, "tables": []})
    approval = await call("POST", archive_path + "/submit", json={"revision": 0, "reviewer_id": reviewer_id})
    await call("POST", f"/hospital/archive-approvals/{approval['approval']['id']}/decisions", reviewer,
               json={"revision": 1, "decision": "approve", "reason": "院省证据与截止日已核对"})
    await call("POST", archive_path + "/publish", reviewer, json={"revision": 2, "reason": "发布院省差异报告"})
    download = await client.post(resource + "/downloads", headers=reviewer, json={"purpose": "查看院省报告"})
    assert download.status_code == 200 and download.content.startswith(b"%PDF") and download.headers.get("X-Archive-Trace")
    async with sessions() as db:
        frozen = await submission_fingerprint(
            db, saved.tenant_id, reviewer_id, original["id"], entries[original["id"]]["match"]["id"], first["id"],
        )
        assert frozen["warehouse"] == original["warehouse_snapshot"] and len(frozen["receipts"]) == 2
        assert frozen["match"]["sha256"] == entries[original["id"]]["match"]["sha256"]
        assert frozen["replay"]["sha256"] == first["sha256"]
        amendment = next(row for row in entries.values() if row["predecessor_id"] == original["id"])
        amended = await submission_fingerprint(db, saved.tenant_id, reviewer_id, amendment["id"])
        assert amended["root_submission_id"] == original["id"] == amended["predecessor"]["id"]
        assert amended["predecessor"]["package_sha256"] == original["package_sha256"]
        fingerprint = await reconciliation_fingerprint(ArchiveFileService(db, saved.tenant_id, reviewer_id, storage), report["version_id"])
        assert fingerprint["sources_sha256"] == snapshot_hash(snapshot) and fingerprint["sha256"] == saved.sha256
        batch = await db.get(IntegrationCollectionBatch, frozen["warehouse"]["collection_batch_id"])
        stream = await db.get(IntegrationCollectionStream, batch.stream_id)
        stream.watermark = {"test": "altered"}
        changed = await submission_fingerprint(db, saved.tenant_id, reviewer_id, original["id"])
        assert changed["stream_watermark_sha256"] != frozen["stream_watermark_sha256"]

    async def missing_snapshot(*args, **kwargs):
        raise QualityError("original_staging_binding_unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(standard_warehouse, "read_bound_snapshot", missing_snapshot)
        limited = await call("POST", path, key="snapshot-retired", json=payload)
    assert limited["evidence"]["conversion"]["status"] == "limited"
    assert "original_staging_binding_unavailable" in limited["evidence"]["conversion"]["reason"]
    assert [row["id"] for row in (await call("GET", path))["items"]] == [limited["id"], first["id"]]
    assert await call("POST", report_path, key="reconciliation-month", json=body) == report
    earlier = await call("POST", report_path, key="reconciliation-earlier", json=body | {
        "period": "custom", "through": "2026-11-01", "cutoff": "2026-11-30",
    })
    async with sessions() as db:
        saved, previous = (await db.scalars(select(HospitalReport).options(undefer(HospitalReport.reconciliation_snapshot)).where(
            HospitalReport.version_id.in_([report["version_id"], earlier["version_id"]]),
        ).order_by(HospitalReport.version_id))).all()
        assert saved.reconciliation_snapshot == snapshot
        assert previous.reconciliation_snapshot["batches"] == []


async def verify_integration_monitoring(sessions, tenant_id):
    async with sessions() as db:
        now = utcnow()
        active = select(TenantModel.id).where(active_hospital(now))
        runs = list(await db.scalars(select(IntegrationCollectorRun).where(IntegrationCollectorRun.tenant_id == tenant_id).order_by(IntegrationCollectorRun.id)))
        jobs = list(await db.scalars(select(IntegrationCollectionBatch).where(IntegrationCollectionBatch.tenant_id == tenant_id).order_by(IntegrationCollectionBatch.id)))
        checks = list(await db.scalars(select(IntegrationQualityRun).where(IntegrationQualityRun.tenant_id == tenant_id).order_by(IntegrationQualityRun.id)))
        runs[0].status, runs[0].created_at = "unknown", now - timedelta(minutes=16)
        runs[1].status, runs[1].updated_at = "failed", now - timedelta(minutes=2)
        jobs[0].disposition, jobs[0].finalized_at = "count_mismatch", now - timedelta(minutes=2)
        checks[0].status, checks[0].created_at = "error", now - timedelta(minutes=1)
        checks[1].status, checks[1].created_at = "rejected", now - timedelta(minutes=1)
        await db.flush()
        stats = [sample async for sample in integration_samples(db, active, now)]
        assert "hospital_collection_active 1" in stats and "hospital_collection_unknown 1" in stats
        assert "hospital_collection_oldest_active_seconds 960" in stats and "hospital_collection_failures_15m 1" in stats
        assert 'hospital_collection_watermark_blocks_15m{outcome="count_mismatch"} 1' in stats
        assert 'hospital_collection_quality_results_15m{outcome="error"} 1' in stats
        assert 'hospital_collection_quality_results_15m{outcome="rejected"} 1' in stats
        runs[1].updated_at = now - timedelta(minutes=16)
        await db.flush()
        assert "hospital_collection_failures_15m 0" in [sample async for sample in integration_samples(db, active, now)]
        tenant = await db.get(TenantModel, tenant_id)
        tenant.status = 1
        await db.flush()
        assert all(sample.endswith(" 0") for sample in [sample async for sample in integration_samples(db, active, now)])


async def verify_amendments(call, client, base, path, original, updated, different_day, operator, reviewer, outside, concurrent):
    payload = b"amended provincial package\x00fixture"
    draft = {
        "warehouse_id": updated["id"], "package_name": "更正报送.bin", "package_sha256": sha256(payload).hexdigest(),
        "package_size": len(payload), "reason": "提交修订后的院端核对结果",
        "amendment_kind": "correction", "amendment_evidence": "FIXTURE-CORRECTION-1",
    }
    await call("POST", path + "/amendments", outside, status=403, key="outsider", json=draft)
    await call("POST", path + "/amendments", status=422, key="different-business-date", json=draft | {"warehouse_id": different_day["id"]})
    proposed = await call("POST", path + "/amendments", key="amend-original", json=draft)
    assert (await call("POST", path + "/amendments", key="amend-original", json=draft)) == proposed
    assert proposed["predecessor_id"] == proposed["root_submission_id"] == original["id"]
    assert proposed["organisation_ref"] == original["organisation_ref"] and proposed["channel_ref"] == original["channel_ref"]
    assert proposed["warehouse_snapshot"]["bundle_id"] == updated["bundle_id"]
    assert original["warehouse_snapshot"]["bundle_id"] != updated["bundle_id"]
    alternative = await call("POST", path + "/amendments", key="amend-alternative", json=draft | {"reason": "独立拟稿的更正材料"})
    variants = [f"/{batch['id']}" for batch in (proposed, alternative)]
    approval = {"action": "approve", "revision": 0, "reason": "确认更正范围和归口凭证"}
    for child in variants:
        await call("PUT", child + "/package", content=payload)
        await call("POST", child + "/actions", status=403, key="amend-self-review", json=approval)
        decision = await call("POST", child + "/actions", reviewer, key="amend-review", json=approval)
        assert decision["evidence"]["predecessor_id"] == original["id"]
    dispatch = {"action": "dispatch", "revision": 1, "reason": "正式通道登记更正", "occurred_at": decision["occurred_at"]}
    if concurrent:
        responses = await asyncio.gather(*(
            client.post(base + child + "/actions", headers=operator | {"Idempotency-Key": "dispatch-amendment"},
                        json=dispatch | {"dispatch_ref": f"AMEND-{index}"})
            for index, child in enumerate(variants, 1)
        ))
        assert sorted(response.status_code for response in responses) == [200, 409]
        index = next(index for index, response in enumerate(responses) if response.status_code == 200)
        child, submitted = variants[index], responses[index].json()["data"]
    else:
        child = variants[0]
        submitted = await call("POST", child + "/actions", key="dispatch-amendment", json=dispatch | {"dispatch_ref": "AMEND-1"})
        await call("POST", variants[1] + "/actions", status=409, key="dispatch-amendment", json=dispatch | {"dispatch_ref": "AMEND-2"})
    await call("POST", path + "/amendments", status=409, key="stale-predecessor", json=draft)
    receipt = b"amendment receipt"
    acceptance = {
        "revision": 2, "outcome": "accepted", "receipt_ref": "AMEND-RECEIVED", "dispatch_ref": submitted["external_ref"],
        "package_sha256": draft["package_sha256"], "checksum": sha256(receipt).hexdigest(), "occurred_at": submitted["occurred_at"],
    }
    await call("POST", child + "/receipts/acceptance", reviewer, status=409, key="old-digest",
               params=acceptance | {"package_sha256": original["package_sha256"]}, content=receipt)
    await call("POST", child + "/receipts/acceptance", reviewer, key="amend-ack", params=acceptance, content=receipt)
    final = b"amendment finalized"
    await call("POST", child + "/receipts/final", reviewer, key="amend-final", params=acceptance | {
        "revision": 3, "outcome": "completed", "receipt_ref": "AMEND-FINAL", "checksum": sha256(final).hexdigest(),
    }, content=final)
    after = await call("GET", path, reviewer)
    assert after["history"] == original["history"] and after["status"] == original["status"]
    assert after["warehouse_snapshot"] == original["warehouse_snapshot"] and after["package_sha256"] == original["package_sha256"]
    assert [item["status"] for item in after["amendments"]].count("completed") == 1
    supplement = await call("POST", child + "/amendments", key="supplement", json=draft | {
        "amendment_kind": "supplement", "package_sha256": "a" * 64,
    })
    assert supplement["amendment_kind"] == "supplement"
    assert supplement["root_submission_id"] == original["id"] and supplement["predecessor_id"] == int(child.removeprefix("/"))


async def verify_attributions(call, path, province, matched, conflicting, proposer, reviewer, outside, concurrent, client, base,
                              assignee, assignee_id, reviewer_id, escalator_id, monkeypatch):
    prefix = path + f"/matches/{matched['id']}"
    cases = prefix + "/attributions"
    hints = await call("GET", prefix + "/attribution-hints", reviewer)
    assert hints["run_sha256"] == matched["sha256"]
    assert hints["items"][0]["finding_no"] == 1 and hints["items"][0]["rule"]["verified_observations"] == []
    conflict_hints = await call("GET", path + f"/matches/{conflicting['id']}/attribution-hints", reviewer)
    assert conflict_hints["items"][0]["rule"]["verified_observations"] == ["duplicate_primary_key"]
    body = {
        "run_sha256": matched["sha256"], "finding_nos": [2, 1], "category": "transformation",
        "evidence_ref": "FIXTURE-MAPPING-NOTE", "reason": "检查报送字段转换日志",
    }
    await call("POST", cases, outside, status=403, key="outside", json=body)
    await call("POST", cases, proposer, status=409, key="wrong-hash", json=body | {"run_sha256": "0" * 64})
    case = await call("POST", cases, proposer, key="first-case", json=body)
    assert (await call("POST", cases, proposer, key="first-case", json=body)) == case
    assert case["status"] == "pending" and case["finding_nos"] == [1, 2] and case["assessment"]["affected_metric_versions"]
    assert (await call("GET", prefix + "/attribution-hints", reviewer))["items"][0]["active_attribution_id"] == case["id"]
    await call("POST", cases, proposer, status=409, key="overlap", json=body | {"finding_nos": [1]})
    decision_path = cases + f"/{case['id']}/decision"
    decision = {"action": "return", "revision": 0, "note": "需分别检查来源证据"}
    await call("POST", decision_path, proposer, status=403, key="self-review", json=decision)
    returned = await call("POST", decision_path, reviewer, key="return", json=decision)
    assert returned["status"] == "returned" and returned["reviewed_by"] != returned["created_by"]
    assert await call("POST", decision_path, reviewer, key="return", json=decision) == returned
    replacement = await call("POST", cases, proposer, key="revised-case", json=body | {"finding_nos": [2], "category": "delay"})
    assert replacement["status"] == "pending"
    assert [item["id"] for item in (await call("GET", cases, reviewer))["items"]] == [replacement["id"], case["id"]]

    comparable = province | {"row_count": 1, "rows": [{
        "visit-key": "01", "amount": "14.00", "revision": "2026-10-09T01:02:03+00:00",
        "trimmed": "试算样例", "label": "试算样例", "flag": True,
    }]}
    earlier = await call("POST", path + "/matches", reviewer, key="explanation-run", json=comparable)
    later = await call("POST", path + "/matches", reviewer, key="reuse-run", json=comparable)
    explanation_cases = path + f"/matches/{earlier['id']}/attributions"
    reuse_path = path + f"/matches/{later['id']}/attribution-hints"
    explanation = body | {
        "run_sha256": earlier["sha256"], "finding_nos": [1], "category": "reasonable_caliber",
        "evidence_ref": "FIXTURE-CALIBER-42", "reason": "两侧金额统计范围已经业务核对",
        "applies_from": "2026-11-01",
    }
    await call("POST", explanation_cases, proposer, status=422, key="wrong-window", json=explanation | {"applies_from": "2026-11-02"})
    draft = await call("POST", explanation_cases, proposer, key="explanation", json=explanation)
    assert (await call("GET", reuse_path, reviewer))["items"][0]["explanations"] == []
    confirmation = {"action": "confirm", "revision": 0, "note": "核对凭据后同意说明适用范围"}
    confirm_path = explanation_cases + f"/{draft['id']}/decision"
    if concurrent:
        responses = await asyncio.gather(*(
            client.post(base + confirm_path, headers=reviewer | {"Idempotency-Key": key}, json=confirmation)
            for key in ("confirm-one", "confirm-two")
        ))
        assert sorted(response.status_code for response in responses) == [200, 409]
        confirmed = next(response.json()["data"] for response in responses if response.status_code == 200)
    else:
        confirmed = await call("POST", confirm_path, reviewer, key="confirm-one", json=confirmation)
    assert confirmed["status"] == "confirmed" and confirmed["assessment"]["explanation_scope"]["fields"] == ["amount"]
    reused = (await call("GET", reuse_path, reviewer))["items"][0]["explanations"]
    assert len(reused) == 1 and reused[0]["id"] == confirmed["id"]
    mismatched = await call("POST", path + "/matches", reviewer, key="outside-fields-run", json=comparable | {
        "rows": [comparable["rows"][0] | {"trimmed": "不同展示字段"}],
    })
    assert (await call("GET", path + f"/matches/{mismatched['id']}/attribution-hints", reviewer))["items"][0]["explanations"] == []
    root = await call("POST", cases + f"/{replacement['id']}/decision", reviewer, key="confirm-root", json=confirmation)
    repeat_path = path + f"/matches/{mismatched['id']}/attributions"
    repeat = await call("POST", repeat_path, proposer, key="new-occurrence", json=body | {
        "run_sha256": mismatched["sha256"], "finding_nos": [1], "category": "delay",
    })
    repeat = await call("POST", repeat_path + f"/{repeat['id']}/decision", reviewer, key="confirm-repeat", json=confirmation)
    fixed = await call("POST", path + "/matches", reviewer, key="remediation-rematch", json=comparable | {
        "rows": [comparable["rows"][0] | {"amount": "13.00"}],
    })
    await verify_remediation(
        client, root, repeat, confirmed, fixed, earlier, assignee, assignee_id, reviewer, reviewer_id, escalator_id, outside, concurrent, monkeypatch,
    )


async def verify_remediation(client, root, repeat, reasonable, fixed, unrelated, assignee, assignee_id, reviewer, reviewer_id, escalator_id, outside, concurrent, monkeypatch):
    base = "/hospital/integration/standard-remediation"

    async def call(method, path="", headers=reviewer, *, status=200, key=None, **kwargs):
        response = await client.request(method, base + path, headers=headers | ({"Idempotency-Key": key} if key else {}), **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    today = standard_remediation.hospital_date(utcnow())
    body = {
        "attribution_id": root["id"], "title": "核对报送时点", "measure": "重新核对来源批次及省端明细",
        "assignee_id": assignee_id, "reviewer_id": reviewer_id, "severity": "urgent", "due_on": today.isoformat(),
    }
    await call("POST", headers=assignee, status=403, key="unauthorized-dispatch", json=body)
    await call("POST", status=409, key="no-correction", json=body | {"attribution_id": reasonable["id"]})
    await call("POST", status=422, key="same-person", json=body | {"reviewer_id": assignee_id})
    created = await call("POST", key="new-remediation", json=body)
    assert await call("POST", key="new-remediation", json=body) == created
    await call("POST", status=409, key="duplicate", json=body)
    path = f"/{created['id']}"
    assert created["item_id"] is None and created["kind"] == "integration_gap"
    assert (await call("GET", headers=assignee, params={"mine": True}))["items"][0]["id"] == created["id"]
    await call("GET", path, outside, status=403)
    linked = await call("POST", path + "/occurrences", key="repeat", json={
        "attribution_id": repeat["id"], "revision": 0, "reason": "归口核对确认为同类延迟",
    })
    assert linked["revision"] == 1
    assert {row["attribution_id"] for row in (await call("GET", path))["sources"]} == {root["id"], repeat["id"]}

    async def act(action, revision, actor=reviewer, status=200, **kwargs):
        return await call("POST", path + "/actions", actor, status=status, key=f"{action}-{revision}", json={
            "action": action, "revision": revision, "reason": "合成整改联调证据", **kwargs,
        })

    await act("escalate", 1, status=409, escalated_to=escalator_id)
    with monkeypatch.context() as clock:
        clock.setattr(standard_remediation, "hospital_date", lambda _: today + timedelta(days=1))
        clock.setattr(issue_workflow, "hospital_date", lambda _: today + timedelta(days=1))
        escalated = await act("escalate", 1, escalated_to=escalator_id)
        assert escalated["escalated_to"] == escalator_id and escalated["overdue"]
    await act("submit", 2, assignee, 422, proof={"kind": "rematch", "run_id": unrelated["id"], "evidence_ref": "PREVIOUS-RUN"})
    pending = await act("submit", 2, assignee, proof={"kind": "false_positive", "evidence_ref": "INITIAL-PROOF"})
    assert pending["status"] == "pending_review"
    await act("close", 3, assignee, 409)
    sent_back = await act("return", 3)
    assert sent_back["attempt"] == 2 and sent_back["status"] == "in_progress"
    submitted = await act("submit", 4, assignee, proof={"kind": "rematch", "run_id": fixed["id"], "evidence_ref": "RERUN-EVIDENCE"})
    assert submitted["status"] == "pending_review"
    if concurrent:
        results = await asyncio.gather(*(
            client.post(base + path + "/actions", headers=reviewer | {"Idempotency-Key": key},
                        json={"action": "close", "revision": 5, "reason": "并发整改复核"})
            for key in ("close-one", "close-two")
        ))
        assert sorted(result.status_code for result in results) == [200, 409]
        closed = next(result.json()["data"] for result in results if result.status_code == 200)
    else:
        closed = await act("close", 5)
    assert closed["status"] == "closed" and closed["outcome"] == "rematch"
    detail = await call("GET", path)
    assert [event["action"] for event in detail["history"]] == ["close", "submit", "return", "submit", "escalate", "link_repeat", "dispatch"]
    proof = detail["history"][1]["evidence"]["proof"]
    assert proof["run_id"] == fixed["id"]
    assert {entry["run_id"] for entry in proof["comparison"]} == {source["run_id"] for source in detail["sources"]}
    assert all(entry["after"] == fixed["summary"]["finding_count"] for entry in proof["comparison"])


async def verify_release_review(client, bundle, creator, submitter, reviewer, inventory_reviewer, foreign, concurrent):
    base = "/hospital/integration/standard-release-bundles"
    path = f"{base}/{bundle['id']}"
    digest = bundle["sha256"]

    async def call(method, suffix, headers, *, status=200, **kwargs):
        response = await client.request(method, path + suffix, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        if status == 200:
            assert response.headers["cache-control"] == "private, no-store"
            return response.json()["data"]

    def body(action, revision, **kwargs):
        return {"action": action, "revision": revision, "bundle_sha256": digest, "reason": "合成审批验收", **kwargs}

    async def act(headers, payload, key, status=200):
        return await call("POST", "/review-actions", headers | {"Idempotency-Key": key}, status=status, json=payload)

    await call("GET", "/review-history", foreign, status=404)
    await act(creator, body("publish", 0), "blocked-publish", 422)
    await act(submitter, body("submit", 0, bundle_sha256="0" * 64), "wrong-digest", 409)
    submitted = await act(submitter, body("submit", 0), "submit-1")
    assert submitted["to_status"] == "pending_review" and submitted["revision"] == 1
    listed = await client.get(base, headers=reviewer, params={"status": "pending_review"})
    assert [row["id"] for row in listed.json()["data"]["items"]] == [bundle["id"]]
    for account in (creator, submitter, inventory_reviewer):
        await act(account, body("approve", 1), "blocked-approval", 403)
    returned = await act(reviewer, body("return", 1, evidence_ref="REVIEW-1"), "return-1")
    assert returned["to_status"] == "returned" and returned["evidence_ref"] == "REVIEW-1"
    await act(reviewer, body("approve", 1), "stale-approval", 409)
    await act(creator, body("submit", 2), "submit-2")
    await act(submitter, body("withdraw", 3), "blocked-withdrawal", 403)
    assert (await act(creator, body("withdraw", 3), "withdraw-1"))["to_status"] == "draft"
    await act(submitter, body("submit", 4), "submit-3")
    payload = body("approve", 5, evidence_ref="REVIEW-2")
    if concurrent:
        responses = await asyncio.gather(*(
            client.post(path + "/review-actions", headers=reviewer | {"Idempotency-Key": key}, json=payload)
            for key in ("approve-a", "approve-b")
        ))
        assert sorted(response.status_code for response in responses) == [200, 409]
        index = next(idx for idx, response in enumerate(responses) if response.status_code == 200)
        key = ("approve-a", "approve-b")[index]
        approved = responses[index].json()["data"]
    else:
        key = "approve-a"
        approved = await act(reviewer, payload, key)
    assert (await act(reviewer, payload, key)) == approved
    await act(reviewer, payload | {"reason": "同键异参"}, key, 409)
    assert approved["to_status"] == "approved" and approved["revision"] == 6
    state = await call("GET", "", reviewer)
    assert state["status"] == "approved" and state["snapshot"] == bundle["snapshot"] and state["sha256"] == digest
    history = (await call("GET", "/review-history", reviewer))["items"]
    assert [event["action"] for event in history] == ["approve", "submit", "withdraw", "submit", "return", "submit"]
    assert all(event["bundle_sha256"] == digest for event in history)
    assert (await act(reviewer, body("return", 1, evidence_ref="REVIEW-1"), "return-1")) == returned
