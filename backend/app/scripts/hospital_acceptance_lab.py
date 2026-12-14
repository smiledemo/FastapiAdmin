"""Initialize a disposable, synthetic hospital acceptance database and runtime configuration."""

import argparse
import asyncio
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from shlex import quote

import asyncpg
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel, TenantUserModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel, UserRolesModel
from app.config.setting import settings
from app.core.base_model import MappedBase
from app.core.database import async_db_session, async_engine
from app.plugin.module_hospital.integration.collection_watermark import CollectionStreamInput, WatermarkLedger
from app.plugin.module_hospital.integration.collector_adapter import CollectorConfig, load_config
from app.plugin.module_hospital.integration.collector_service import CollectionExecution
from app.plugin.module_hospital.integration.quality_adapter import GXCoreAdapter, QualityProfiles, load_profiles
from app.plugin.module_hospital.integration.quality_rules import PublishInput, QualityRuleRegistry, RuleSetInput
from app.plugin.module_hospital.integration.read_authorization import ReadAuthorizationService, require_read_scope
from app.plugin.module_hospital.integration.schema import InventoryAction, InventoryInput, ReadAuthorizationAction, ReadAuthorizationInput
from app.plugin.module_hospital.integration.service import IntegrationInventoryService
from app.plugin.module_hospital.integration.standard_datasets import DatasetInput, DatasetVersionInput, StandardDatasets
from app.plugin.module_hospital.model import HospitalRole
from app.plugin.module_hospital.seed import ensure, initial_grant, initialize_hospital, menu_role
from app.scripts.initialize import InitializeData
from app.utils.hash_bcrpy_util import PwdUtil
from app.utils.import_util import ImportUtil

REPO = Path(__file__).resolve().parents[3]
TENANT = "SIMACCEPTANCE"
DATABASE = "hospital_acceptance_lab"
SOURCE, STAGING = "sim_source", "sim_staging"
EDITOR, REVIEWER, RECEIVER = "sim_data_operator", "sim_data_reviewer", "sim_ops_receiver"
FIELDS = {
    "event_id": ("bigint", "变更事件号"),
    "changed_at": ("timestamptz", "事件时间"),
    "visit_ref": ("text", "合成就诊标识"),
    "amount": ("numeric", "合成金额"),
    "operation": ("text", "变更类型"),
}
BASELINE = {"changed_at": "2026-11-01T00:00:00Z", "event_id": 0}
UPPER = {"changed_at": "2026-11-01T00:01:00Z", "event_id": 3}
INVALID_UPPER = {"changed_at": "2026-11-01T00:02:00Z", "event_id": 4}


def write(target, data):
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
        stream.write(data)


def save_json(target, data):
    write(target, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def prepare(args):
    target = args.target
    quality_python = args.quality_python
    if quality_python and not Path(quality_python).is_file():
        raise ValueError("无法找到指定的 GX Python")
    target.mkdir(mode=0o700)
    values = {
        "SERVER_PORT": args.api_port,
        "DATABASE_NAME": DATABASE,
        "DATABASE_PORT": args.pg_port,
        "REDIS_PORT": args.redis_port,
        "HOSPITAL_S3_PORT": args.s3_port,
        "MINIO_ENDPOINT": f"127.0.0.1:{args.s3_port}",
        "YUXI_USER_DATA_DIR": target / "user-data",
        "HOSPITAL_COLLECTOR_CONFIG_FILE": target / "collector.json",
        "HOSPITAL_QUALITY_CONFIG_FILE": target / "quality.json",
        "HOSPITAL_QUALITY_PYTHON": quality_python or "",
        "SIM_ZETA_PORT": args.zeta_port,
    }
    for name in ("SECRET_KEY", "DATABASE_PASSWORD", "REDIS_PASSWORD", "MINIO_SECRET_KEY",
                 "HOSPITAL_ARCHIVE_S3_SECRET_KEY", "HOSPITAL_OPS_TOKEN"):
        values[name] = secrets.token_hex(24)
    template = (REPO / "docker/hospital-dev.env.example").read_text().splitlines()
    lines = []
    for line in template:
        key, sep, original = line.partition("=")
        lines.append(f"{key}={quote(str(values.pop(key, original)))}" if sep and not key.startswith("#") else line)
    lines.extend(f"{key}={quote(str(value))}" for key, value in values.items())
    write(target / "hospital.env", "\n".join(lines) + "\n")


async def connection(database, user=None, password=None):
    return await asyncpg.connect(
        host="127.0.0.1", port=settings.DATABASE_PORT, database=database,
        user=user or settings.DATABASE_USER, password=password or settings.DATABASE_PASSWORD, timeout=5,
    )


async def init_source():
    reader_password, writer_password = (secrets.token_hex(24) for _ in range(2))
    admin = await connection(DATABASE)
    try:
        # All identifiers are fixed and both passwords consist only of generated hex digits.
        for name, password in (("sim_reader", reader_password), ("sim_writer", writer_password)):
            exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", name)
            action = "ALTER" if exists else "CREATE"
            await admin.execute(f"{action} ROLE {name} LOGIN PASSWORD '{password}'")
        for name in (SOURCE, STAGING):
            if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
                await admin.execute(f"CREATE DATABASE {name}")
    finally:
        await admin.close()
    source = await connection(SOURCE)
    try:
        await source.execute("""
            REVOKE CONNECT ON DATABASE sim_source FROM PUBLIC;
            GRANT CONNECT ON DATABASE sim_source TO sim_reader;
            CREATE SCHEMA IF NOT EXISTS source_data;
            CREATE TABLE IF NOT EXISTS source_data.visit_events (
                event_id bigint PRIMARY KEY, changed_at timestamptz NOT NULL,
                visit_ref text NOT NULL, amount numeric(12,2) NOT NULL, operation text NOT NULL, internal_note text
            );
            INSERT INTO source_data.visit_events VALUES
                (1, '2026-11-01 00:00Z', 'SIM-001', 12.50, 'insert', 'synthetic-restricted'),
                (2, '2026-11-01 00:01Z', 'SIM-001', 13.50, 'update', 'synthetic-restricted'),
                (3, '2026-11-01 00:01Z', 'SIM-002', 0, 'delete', 'synthetic-restricted'),
                (4, '2026-11-01 00:02Z', 'SIM-003', -1, 'invalid', 'synthetic-restricted')
            ON CONFLICT (event_id) DO NOTHING;
            GRANT USAGE ON SCHEMA source_data TO sim_reader;
            GRANT SELECT(event_id, changed_at, visit_ref, amount, operation) ON source_data.visit_events TO sim_reader;
        """)
    finally:
        await source.close()
    stage = await connection(STAGING)
    try:
        await stage.execute("""
            REVOKE CONNECT ON DATABASE sim_staging FROM PUBLIC;
            GRANT CONNECT ON DATABASE sim_staging TO sim_writer;
            CREATE SCHEMA IF NOT EXISTS staging AUTHORIZATION sim_writer;
        """)
    finally:
        await stage.close()
    return reader_password, writer_password


async def verify_source(password, rules):
    reader = await connection(SOURCE, "sim_reader", password)
    try:
        visible = await reader.fetch("SELECT event_id, operation, amount FROM source_data.visit_events ORDER BY event_id")
        for query in ("SELECT internal_note FROM source_data.visit_events", "UPDATE source_data.visit_events SET amount=0"):
            try:
                await reader.execute(query)
            except asyncpg.InsufficientPrivilegeError:
                continue
            raise AssertionError("模拟源账号权限超出字段级只读范围")
    finally:
        await reader.close()
    summary = {"visible_rows": len(visible), "restricted_column_blocked": True, "source_write_blocked": True}
    if settings.HOSPITAL_QUALITY_PYTHON:
        rows = [json.dumps(dict(row, amount=float(row["amount"]))).encode() for row in visible]
        result = await GXCoreAdapter(settings.HOSPITAL_QUALITY_PYTHON).evaluate(rules, rows)
        counts = [item.unexpected_count for item in result.results]
        if counts != [0, 0, 1, 1]:
            raise AssertionError(f"模拟源质控结果与预期不符: {counts}")
        summary["quality_unexpected_counts"] = counts
        summary["quality_engine"] = result.version
    return summary


async def actors(db, tenant_id, credentials):
    tenant = await db.get(TenantModel, tenant_id)
    tenant.name = "模拟院方验收医院"
    navigation = await menu_role(db, tenant)
    owner = await db.scalar(select(DeptModel.id).where(DeptModel.tenant_id == tenant_id, DeptModel.code == "HOSP_MEDICAL"))
    roles = {role.code: role.id for role in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant_id))}
    users = []
    for username, name, role_codes in (
        (EDITOR, "模拟数据经办", ("integration_inventory_editor", "integration_read_auth_requester",
         "integration_collector_operator", "integration_quality_operator", "integration_quality_rule_manager",
         "integration_submission_operator", "archive_contributor")),
        (REVIEWER, "模拟独立复核", ("integration_inventory_reviewer", "integration_read_auth_reviewer",
         "integration_release_reviewer", "integration_submission_reviewer", "archive_reviewer", "archive_custodian")),
        (RECEIVER, "模拟运维接收", ("security_auditor",)),
    ):
        password = "Lab7" + secrets.token_urlsafe(24)
        user = await ensure(db, UserModel, {"tenant_id": tenant_id, "username": username},
                            name=name, password=PwdUtil.hash_password(password), dept_id=owner, is_superuser=False)
        credentials[username] = password
        await ensure(db, TenantUserModel, {"tenant_id": tenant_id, "user_id": user.id}, is_default=1)
        await ensure(db, UserRolesModel, {"user_id": user.id, "role_id": navigation.id})
        for role in role_codes:
            await initial_grant(db, tenant_id, user.id, roles[role])
        users.append(user.id)
    return owner, *users


async def simulated_standards(db, tenant, operator, editor, reviewer):
    datasets = StandardDatasets(db, tenant, operator)
    dataset = await datasets.create(DatasetInput(code="SIM-PROVINCE-VISITS", title="模拟院省就诊事件"))
    artifacts, versions = {}, []
    previous_id = None
    for version, starts, ends in (("V1", "2026-11-01", "2026-11-30"), ("V2", "2026-12-01", None)):
        fields = [
            {"key": key, "name": key, "title": label, "meaning": label, "required": True, "data_type": kind}
            for (key, (_, label)), kind in zip(FIELDS.items(), ("integer", "datetime", "string", "decimal", "string"), strict=True)
        ]
        if version == "V2":
            fields.append({"key": "facility", "name": "facility_code", "title": "模拟机构编码", "meaning": "用于演练新增字段",
                           "required": False, "data_type": "string", "length": 24})
        table = {"key": "visits", "name": "visit_events", "title": "模拟就诊事件", "grain": "每条就诊变更事件",
                 "primary_key": ["event_id"], "fields": fields}
        filename = f"sim-provincial-{version.lower()}.json"
        artifact = json.dumps({"simulated": True, "version": version, "data_from": starts, "tables": [table]}, ensure_ascii=False, indent=2) + "\n"
        source = await editor.save(InventoryInput.model_validate({"entry": {
            "kind": "standard", "code": f"SIM-PROVINCE-{version}", "title": f"模拟报送规范 {version}",
            "details": {"purpose": "provincial_dataset", "publisher": "模拟院省联调组", "version": version,
                        "source_reference": filename, "sha256": sha256(artifact.encode()).hexdigest(),
                        "published_on": starts, "effective_from": starts, "effective_until": ends, "scope": "仅模拟环境"},
        }}))
        source = await editor.act(source["id"], InventoryAction(action="submit", revision=source["revision"], reason="提交模拟标准"))
        await db.flush()
        source = await reviewer.act(source["id"], InventoryAction(action="approve", revision=source["revision"], reason="复核模拟材料"))
        await db.flush()
        row = await datasets.register(dataset["id"], DatasetVersionInput.model_validate({
            "version": version, "previous_id": previous_id, "source_id": source["id"], "source_revision": source["revision"],
            "data_from": starts, "data_until": ends, "tables": [table], "change_kind": "local_correction",
            "change_note": "模拟初版" if previous_id is None else "模拟新增机构编码，供版本对比",
        }))
        previous_id = row["id"]
        versions.append({"id": row["id"], "version": version, "sha256": row["sha256"]})
        artifacts[filename] = artifact
    return dataset["id"], versions, artifacts


async def seed(args):
    if (settings.DATABASE_HOST != "127.0.0.1" or settings.DATABASE_NAME != DATABASE
            or Path(settings.HOSPITAL_COLLECTOR_CONFIG_FILE) != args.target / "collector.json"
            or Path(settings.HOSPITAL_QUALITY_CONFIG_FILE) != args.target / "quality.json"
            or (args.target / "selection.json").exists()):
        raise ValueError("请使用新生成的本机模拟验收环境")
    ImportUtil.find_models(MappedBase)
    await InitializeData().init_db()
    credentials = {}
    reader_password, stage_password = await init_source()
    async with async_db_session.begin() as db:
        tenant = await initialize_hospital(db, TENANT, "sim_acceptance_admin", demo=True, passwords=credentials)
        dept, operator, reviewer, receiver = await actors(db, tenant, credentials)
        editor = IntegrationInventoryService(db, tenant, operator)
        auditor = IntegrationInventoryService(db, tenant, reviewer)
        interface = await editor.save(InventoryInput.model_validate({"entry": {
            "kind": "interface", "code": "SIM-HIS-VISITS", "title": "模拟 HIS 就诊变更",
            "details": {
                "system": "HIS", "product": "模拟 HIS", "vendor": "本地演练", "source_version": "SIM-1",
                "protocol": "database", "topology": "read_replica", "interface_reference": "SIM-HIS-001",
                "grain": "每条就诊变更事件", "encoding": "UTF-8 / SIM-1",
                "fields": [{"name": key, "data_type": info[0], "meaning": info[1]} for key, info in FIELDS.items()],
                "primary_key": ["event_id"], "change_mode": "watermark", "watermark_field": "changed_at",
                "deletion": "tombstone", "frequency": "联调手动触发", "service_window": "全天",
                "owner_id": operator, "department_id": dept, "failure_policy": "原编号对账，清楚后重跑",
                "protection": "masked_record", "sample_reference": "SIM-SOURCE-001",
            },
        }}))
        interface = await editor.act(interface["id"], InventoryAction(action="submit", revision=interface["revision"], reason="提交模拟接口"))
        await db.flush()
        interface = await auditor.act(interface["id"], InventoryAction(action="approve", revision=interface["revision"], reason="独立复核模拟接口"))
        await db.flush()
        now = datetime.now(UTC)
        binding = {
            "tenant_id": tenant, "interface_id": interface["id"], "source_revision": interface["revision"],
            "template": "SIM-VISITS", "version": "v1", "target_ref": "SIM-VISITS", "credential_ref": "cred:sim-reader",
            "network_ref": "SIM-LOOPBACK", "source_schema": "source_data", "source_table": "visit_events",
            "staging_schema": "staging", "columns": list(FIELDS), "order_by": ["event_id"], "watermark": ["changed_at", "event_id"],
            "service_window": "全天", "timezone": "Asia/Shanghai", "window_start": "00:00", "window_end": "00:00",
        }
        for key, database, user, password in (
            ("source", SOURCE, "sim_reader", reader_password), ("staging", STAGING, "sim_writer", stage_password),
        ):
            binding[key] = {"host": "127.0.0.1", "port": settings.DATABASE_PORT, "database": database, "user": user, "password": password}
        config = {"endpoint": f"http://127.0.0.1:{args.zeta_port}", "engine_ref": "SIM-ZETA-2.3.12", "bindings": [binding]}
        parsed = CollectorConfig.model_validate(config)
        auth = await ReadAuthorizationService(db, tenant, operator).submit(ReadAuthorizationInput(
            interface_id=interface["id"], source_revision=interface["revision"], target_ref=binding["target_ref"],
            fields=list(FIELDS), credential_ref=binding["credential_ref"], network_ref=binding["network_ref"],
            starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(days=30),
            timeout_seconds=30, max_rows_per_request=1000, min_interval_seconds=1, reason="模拟源字段级只读",
        ))
        auth = await ReadAuthorizationService(db, tenant, reviewer).act(auth["id"], ReadAuthorizationAction(
            action="approve", revision=auth["revision"], evidence_ref="SIM-SOURCE-CHECK-001", reason="独立核验模拟授权",
        ))
        await db.flush()
        await require_read_scope(db, tenant, interface["id"], target_ref=binding["target_ref"], fields=list(FIELDS))
        stream = await WatermarkLedger(db, tenant, operator).create(
            CollectionStreamInput(interface_id=interface["id"], template=binding["template"], fields=list(FIELDS),
                                  baseline=BASELINE, baseline_evidence="SIM-BASE-001"),
            parsed.bindings[0], CollectionExecution.binding_hash(parsed.bindings[0]),
        )
        rules = RuleSetInput.model_validate({"version": "SIM-QC-V1", "rules": [
            {"id": "event-required", "field": "event_id", "kind": "not_null"},
            {"id": "event-unique", "field": "event_id", "kind": "unique"},
            {"id": "allowed-operation", "field": "operation", "kind": "in_set", "values": ["insert", "update", "delete"]},
            {"id": "nonnegative-amount", "field": "amount", "kind": "between", "minimum": 0},
        ]})
        registry = QualityRuleRegistry(db, tenant, operator)
        draft = await registry.create(stream["id"], rules)
        active = await registry.publish(stream["id"], draft["id"], PublishInput(profile_hash=draft["profile_hash"]))
        profiles = {"profiles": [active["profile"]]}
        QualityProfiles.model_validate(profiles)
        dataset_id, versions, artifacts = await simulated_standards(db, tenant, operator, editor, auditor)
        source_check = await verify_source(reader_password, rules.rules)
    save_json(args.target / "collector.json", config)
    save_json(args.target / "quality.json", profiles)
    load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE)
    load_profiles(settings.HOSPITAL_QUALITY_CONFIG_FILE)
    save_json(args.target / "accounts.json", credentials)
    for filename, artifact in artifacts.items():
        write(args.target / filename, artifact)
    assessment = REPO / "outputs/山东省三级医院等级评审指标2025版.xlsx"
    save_json(args.target / "selection.json", {
        "environment": "synthetic_local_only", "tenant": TENANT, "tenant_id": tenant,
        "interface_id": interface["id"], "interface_revision": interface["revision"], "authorization_id": auth["id"],
        "authorization_expires_at": auth["ends_at"], "stream_id": stream["id"], "operator": EDITOR,
        "reviewer": REVIEWER, "receiver": RECEIVER, "receiver_id": receiver, "quality_profile_id": active["id"],
        "dataset_id": dataset_id, "dataset_versions": versions, "simulated_channel": "SIM-MANUAL",
        "source_check": source_check, "initial_watermark": BASELINE, "first_upper": UPPER, "invalid_upper": INVALID_UPPER,
        "first_batch": {"request_key": "SIM-BATCH-01", "upper": UPPER, "upper_evidence": "SIM-UPPER-001"},
        "invalid_batch": {"request_key": "SIM-BATCH-02", "upper": INVALID_UPPER, "upper_evidence": "SIM-UPPER-002"},
        "quality_request": {"request_key": "SIM-QC-01", "rules_version": active["version"]},
        "assessment_reference": {"file": assessment.name, "sha256": sha256(assessment.read_bytes()).hexdigest()} if assessment.is_file() else None,
        "official_acceptance": "pending",
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "seed"))
    parser.add_argument("target", type=Path)
    parser.add_argument("--pg-port", default=15561, type=int)
    parser.add_argument("--redis-port", default=16561, type=int)
    parser.add_argument("--s3-port", default=18561, type=int)
    parser.add_argument("--api-port", default=18161, type=int)
    parser.add_argument("--zeta-port", default=18880, type=int)
    parser.add_argument("--quality-python")
    args = parser.parse_args()
    args.target = args.target.resolve()
    if args.action == "prepare":
        prepare(args)
    else:
        async def run():
            try:
                await seed(args)
            finally:
                await async_engine.dispose()

        asyncio.run(run())


if __name__ == "__main__":
    main()
