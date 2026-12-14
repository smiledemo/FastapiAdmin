"""Initialize the hospital foundation with python -m app.plugin.module_hospital.seed."""

import argparse
import asyncio
import os
import secrets
from importlib import import_module
from pathlib import Path

from sqlalchemy import func, select

from app.api.v1.module_platform.menu.model import MenuModel
from app.api.v1.module_platform.package.model import PackageMenuModel, PackageModel
from app.api.v1.module_platform.tenant.model import TenantModel, TenantUserModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.role.model import RoleMenusModel, RoleModel
from app.api.v1.module_system.user.model import UserModel, UserRolesModel
from app.core.base_model import MappedBase
from app.core.database import async_db_session, async_engine
from app.utils.hash_bcrpy_util import PwdUtil
from app.utils.import_util import ImportUtil

from .access import (
    ASSESS_MANAGE,
    ASSESS_REVIEW_ROUND,
    ASSESS_STANDARD,
    AUDIT,
    COLLECTOR_RUN,
    CUSTODY,
    INVENTORY_EDIT,
    INVENTORY_REVIEW,
    MANAGE,
    MEETING_MANAGE,
    METRIC_BATCH_REVIEW,
    METRIC_COLLECT,
    METRIC_DEFINE,
    METRIC_DETAIL,
    METRIC_EXPORT,
    METRIC_PUBLISH,
    METRIC_REPORT,
    METRIC_REVIEW,
    METRIC_RUN,
    NAVIGATION_ROLE,
    QUALITY_FINDINGS,
    QUALITY_RULES,
    QUALITY_RUN,
    READ_AUTH_REQUEST,
    READ_AUTH_REVIEW,
    RELEASE_REVIEW,
    SUBMISSION_OPERATE,
    SUBMISSION_REVIEW,
    utcnow,
)
from .model import Appointment, Audit, BusinessUnit, Campus, Grant, HospitalRole, Organisation, Resource, UnitDepartment

MENU_PERMISSION = "module_hospital:foundation:open"
DEMO_CODE = "HOSPITALDEMO"
ROLE_TEMPLATES = {
    "access_admin": ("医院权限管理员", [MANAGE]),
    "security_auditor": ("安全审计员", [AUDIT]),
    "integration_inventory_editor": ("数据接入摸底登记员", [INVENTORY_EDIT]),
    "integration_inventory_reviewer": ("数据接入摸底复核员", [INVENTORY_REVIEW]),
    "integration_read_auth_requester": ("数据采集只读授权申请人", [READ_AUTH_REQUEST]),
    "integration_read_auth_reviewer": ("数据采集只读授权审批人", [READ_AUTH_REVIEW]),
    "integration_collector_operator": ("数据采集操作员", [COLLECTOR_RUN]),
    "integration_quality_operator": ("数据质控操作员", [QUALITY_RUN]),
    "integration_quality_rule_manager": ("数据质控规则管理员", [QUALITY_RULES]),
    "integration_quality_reviewer": ("数据质控异常复核人", [QUALITY_RUN, QUALITY_FINDINGS]),
    "integration_release_reviewer": ("省标发布组合复核员", [RELEASE_REVIEW]),
    "integration_submission_operator": ("省标报送经办员", [SUBMISSION_OPERATE]),
    "integration_submission_reviewer": ("省标报送复核员", [SUBMISSION_REVIEW]),
    "archive_contributor": ("科室材料员", ["archive:view", "archive:search", "archive:preview", "archive:edit"]),
    "archive_reviewer": ("档案审核员", ["archive:view", "archive:search", "archive:preview", "archive:approve", "archive:download", "archive:print"]),
    "archive_custodian": ("档案发布归档员", ["archive:view", "archive:search", "archive:preview", "archive:publish", "archive:archive", "archive:void", CUSTODY]),
    "archive_manifest_exporter": ("档案处置清单导出员", ["archive:view", "archive:export"]),
    "archive_watermark_approver": ("无水印审批员", ["archive:view", "archive:watermark_approve"]),
    "assessment_contributor": ("巡查评审办理人", ["assessment:view", "assessment:edit"]),
    "assessment_round_reviewer": ("巡查评审院级复核人", ["assessment:view", ASSESS_REVIEW_ROUND]),
    "assessment_standard_manager": ("巡查评审标准管理员", [ASSESS_STANDARD]),
    "review_coordinator": ("巡查评审统筹员", ["archive:view", "archive:search", "archive:preview", "assessment:view", "assessment:edit", ASSESS_MANAGE]),
    "external_expert": ("评审专家", ["archive:view", "archive:search", "archive:preview", "assessment:view"]),
    "meeting_organizer": ("会议统筹员", ["meeting:view", "meeting:attend", MEETING_MANAGE, "meeting:transcribe"]),
    "meeting_attendee": ("会议参会人", ["meeting:view", "meeting:attend"]),
    "meeting_recorder": ("会议记录员", ["meeting:view", "meeting:attend", "meeting:record"]),
    "meeting_transcriber": ("会议录音转写员", ["meeting:view", "meeting:attend", "meeting:transcribe"]),
    "metric_viewer": ("指标汇总查看员", ["metric:summary"]),
    "metric_analyst": ("指标明细分析员", ["metric:summary", "metric:detail", "metric:export"]),
    "metric_detail_reader": ("指标钻取查看员", ["metric:summary", METRIC_DETAIL]),
    "metric_result_exporter": ("指标明细导出员", ["metric:summary", METRIC_EXPORT]),
    "metric_editor": ("指标口径编制员", ["metric:summary", METRIC_DEFINE]),
    "metric_reviewer": ("指标口径复核员", ["metric:summary", METRIC_REVIEW]),
    "metric_publisher": ("指标口径发布员", ["metric:summary", METRIC_PUBLISH]),
    "metric_collector": ("指标填报统筹员", ["metric:summary", METRIC_COLLECT]),
    "metric_reporter": ("指标填报员", ["metric:summary", METRIC_REPORT]),
    "metric_batch_reviewer": ("指标批次审核员", ["metric:summary", METRIC_BATCH_REVIEW]),
    "metric_runner": ("指标计算员", ["metric:summary", METRIC_RUN]),
}

DEPARTMENTS = {
    "HOSP_ROOT": ("医院", "hospital"),
    "HOSP_OFFICE": ("院办公室", "administration"),
    "HOSP_MEDICAL": ("医务处", "administration"),
    "HOSP_NURSING": ("护理部", "nursing"),
    "HOSP_ARCHIVE": ("档案室", "administration"),
    "HOSP_IT": ("信息中心", "administration"),
    "HOSP_CARDIO": ("心内科", "clinical"),
    "HOSP_EMERGENCY": ("急诊科", "clinical"),
    "HOSP_LAB": ("检验科", "technical"),
}


async def ensure(db, model, lookup, **defaults):
    row = await db.scalar(select(model).filter_by(**lookup))
    if row is None:
        row = model(**lookup, **defaults)
        db.add(row)
        await db.flush()
    return row


async def menu_role(db, tenant):
    if not tenant.package_id:
        raise ValueError("目标租户须先配置可用套餐，医院工作台通过套餐菜单显示")
    package = await db.get(PackageModel, tenant.package_id)
    if package is None or package.status != 0 or package.is_deleted:
        raise ValueError("目标租户的套餐不可用")
    root = await ensure(
        db,
        MenuModel,
        {"route_name": "HospitalWorkspace"},
        name="医院平台",
        title="医院平台",
        type=1,
        route_path="/hospital",
        icon="ri:hospital-line",
        redirect="/hospital/foundation",
    )
    page = await ensure(
        db,
        MenuModel,
        {"route_name": "HospitalFoundation"},
        name="组织与权限",
        title="组织与权限",
        type=2,
        route_path="foundation",
        component_path="module_hospital/foundation/index",
        parent_id=root.id,
        permission=MENU_PERMISSION,
    )
    role = await ensure(
        db,
        RoleModel,
        {"tenant_id": tenant.id, "code": NAVIGATION_ROLE},
        name="医院工作台入口",
        data_scope=1,
    )
    for menu in (root, page):
        await ensure(db, PackageMenuModel, {"package_id": package.id, "menu_id": menu.id})
        await ensure(db, RoleMenusModel, {"role_id": role.id, "menu_id": menu.id})
    return role


async def initial_grant(db, tenant_id, user_id, role_id, scope="hospital", scope_id=None, appointment_id=None):
    existing = await db.scalar(
        select(Grant.id)
        .where(
            Grant.tenant_id == tenant_id,
            Grant.user_id == user_id,
            Grant.role_id == role_id,
            Grant.scope == scope,
            Grant.scope_id == scope_id,
        )
        .limit(1)
    )
    if existing is not None:
        return
    now = utcnow()
    row = Grant(
        tenant_id=tenant_id,
        user_id=user_id,
        role_id=role_id,
        scope=scope,
        scope_id=scope_id,
        appointment_id=appointment_id,
        effect="allow",
        max_classification=1,
        reason="医院基础体系初始化",
        starts_at=now,
    )
    db.add(row)
    await db.flush()
    db.add(Audit(tenant_id=tenant_id, actor_id=None, action="grant.bootstrap", target_id=row.id, details={"user_id": user_id, "role_id": role_id}, occurred_at=now))


async def initialize_hospital(db, tenant_code, admin_name, auditor_name=None, demo=False, passwords=None):
    tenant = await db.scalar(select(TenantModel).where(TenantModel.code == tenant_code).with_for_update())
    if tenant is None and demo:
        # Keep the platform's reserved tenant ID separate even in a newly created local database.
        if await db.get(TenantModel, 1) is None:
            if await db.scalar(select(func.count()).select_from(TenantModel)):
                raise ValueError("缺少平台系统租户，请先初始化平台")
            await ensure(db, TenantModel, {"id": 1}, code="SYSTEM", name="系统租户")
            # Generate a regular tenant ID above the reserved one on databases with sequences.
            if db.bind.dialect.name == "postgresql":
                from sqlalchemy import text

                await db.execute(text("SELECT setval(pg_get_serial_sequence('platform_tenant', 'id'), 1)"))
        package = await ensure(db, PackageModel, {"code": "HOSPITALDEMO"}, name="医院联调套餐", max_users=30, max_roles=20, max_depts=30)
        tenant = await ensure(db, TenantModel, {"code": tenant_code}, name="示例医院", package_id=package.id)
    if tenant is None or tenant.id <= 1 or tenant.is_deleted or tenant.status != 0:
        raise ValueError("请选择已启用的医院租户，平台系统租户不能初始化为医院")
    if auditor_name == admin_name:
        raise ValueError("权限管理员与审计员必须使用不同账号")
    if demo and "hospital_demo_staff" in {admin_name, auditor_name}:
        raise ValueError("材料员账号不能兼任演示权限管理员或审计员")

    tenant_id = tenant.id
    if not demo:
        for username in (admin_name, auditor_name):
            if username and not await db.scalar(
                select(UserModel.id).where(
                    UserModel.tenant_id == tenant_id,
                    UserModel.username == username,
                    UserModel.status == 0,
                    UserModel.is_deleted.is_(False),
                    UserModel.is_superuser.is_(False),
                )
            ):
                raise ValueError(f"医院租户内缺少启用的普通账号 {username}")

    campuses = {code: await ensure(db, Campus, {"tenant_id": tenant_id, "code": code}, name=name) for code, name in (("MAIN", "总院区"), ("EAST", "东院区"))}
    departments = {}
    for code, (name, kind) in DEPARTMENTS.items():
        parent = departments.get("HOSP_ROOT")
        if not demo and parent is None:
            parent_id = await db.scalar(
                select(Organisation.dept_id)
                .where(
                    Organisation.tenant_id == tenant_id,
                    Organisation.kind == "hospital",
                )
                .limit(1)
            )
            if parent_id is not None:
                row = await db.get(DeptModel, parent_id)
                if row is None or row.tenant_id != tenant_id or row.is_deleted or row.status != 0:
                    raise ValueError("已登记的医院根组织不可用")
                departments[code] = row
                continue
        dept = await ensure(db, DeptModel, {"tenant_id": tenant_id, "code": code}, name=tenant.name if parent is None else name, parent_id=parent.id if parent else None)
        if dept.is_deleted or dept.status != 0:
            raise ValueError(f"科室编码 {code} 已停用")
        await ensure(db, Organisation, {"tenant_id": tenant_id, "dept_id": dept.id}, kind=kind)
        departments[code] = dept

    units = [
        ("CARDIO_MAIN", "总院心内科一病区", "ward", "MAIN", ["HOSP_CARDIO"]),
        ("CARDIO_EAST", "东院心内科门诊", "outpatient", "EAST", ["HOSP_CARDIO"]),
        ("CHEST_PAIN", "胸痛中心", "center", None, ["HOSP_CARDIO", "HOSP_EMERGENCY", "HOSP_LAB"]),
        ("QUALITY_COMMITTEE", "质量管理委员会", "committee", None, ["HOSP_MEDICAL", "HOSP_NURSING", "HOSP_ARCHIVE"]),
    ]
    for code, name, kind, campus, dept_codes in units:
        unit = await ensure(db, BusinessUnit, {"tenant_id": tenant_id, "code": code}, name=name, kind=kind, campus_id=campuses[campus].id if campus else None)
        for dept_code in dept_codes:
            await ensure(db, UnitDepartment, {"tenant_id": tenant_id, "unit_id": unit.id, "dept_id": departments[dept_code].id})

    roles = {code: await ensure(db, HospitalRole, {"tenant_id": tenant_id, "code": code}, name=name, actions=actions) for code, (name, actions) in ROLE_TEMPLATES.items()}
    navigation = await menu_role(db, tenant)
    people = [(admin_name, "权限管理员", "HOSP_IT"), (auditor_name, "安全审计员", "HOSP_OFFICE")]
    if demo:
        people.append(("hospital_demo_staff", "心内科材料员", "HOSP_CARDIO"))
    users = {}
    for username, display_name, dept_code in people:
        if not username:
            continue
        user = await db.scalar(select(UserModel).where(UserModel.tenant_id == tenant_id, UserModel.username == username))
        if user is None:
            if passwords is None:
                raise ValueError("新建联调账号须指定凭据文件")
            if await db.scalar(select(UserModel.id).where(UserModel.username == username).limit(1)):
                raise ValueError(f"登录名 {username} 已用于其他租户")
            password = f"H7a{secrets.token_urlsafe(24)}"
            passwords[username] = password
            user = await ensure(
                db, UserModel, {"tenant_id": tenant_id, "username": username}, password=PwdUtil.hash_password(password), name=display_name, dept_id=departments[dept_code].id, is_superuser=False
            )
        if user.is_deleted or user.status != 0 or user.is_superuser:
            raise ValueError(f"账号 {username} 必须是启用的医院普通账号")
        users[username] = user
        if demo:
            await ensure(db, TenantUserModel, {"user_id": user.id, "tenant_id": tenant_id}, is_default=1)
        await ensure(db, UserRolesModel, {"user_id": user.id, "role_id": navigation.id})

    await initial_grant(db, tenant_id, users[admin_name].id, roles["access_admin"].id)
    if auditor_name:
        await initial_grant(db, tenant_id, users[auditor_name].id, roles["security_auditor"].id)
    if demo:
        staff = users["hospital_demo_staff"]
        for dept_code, campus, post, primary in [
            ("HOSP_CARDIO", "MAIN", "科室材料员", True),
            ("HOSP_EMERGENCY", "EAST", "胸痛中心协作联络", False),
        ]:
            appointment = await ensure(
                db,
                Appointment,
                {"tenant_id": tenant_id, "user_id": staff.id, "dept_id": departments[dept_code].id, "campus_id": campuses[campus].id},
                post=post,
                is_primary=primary,
                starts_at=utcnow(),
            )
            if primary:
                await initial_grant(db, tenant_id, staff.id, roles["archive_contributor"].id, scope="department", scope_id=appointment.dept_id, appointment_id=appointment.id)
        for key, name, dept_code, classification in [
            ("demo-cardio-v1", "心内科制度联调样例", "HOSP_CARDIO", 1),
            ("demo-emergency-v1", "急诊科制度联调样例", "HOSP_EMERGENCY", 1),
            ("demo-cardio-sensitive-v1", "心内科高敏感联调样例", "HOSP_CARDIO", 2),
        ]:
            await ensure(
                db,
                Resource,
                {"tenant_id": tenant_id, "kind": "archive", "key": key},
                name=name,
                classification=classification,
                owner_dept_id=departments[dept_code].id,
                campus_id=campuses["MAIN"].id,
                state="published",
                created_by=users[admin_name].id,
            )
    return tenant_id


async def run(args):
    import_module("app.plugin.module_agents.conversation.project")
    ImportUtil.find_models(MappedBase)
    credentials = {} if args.credentials else None
    if args.create_schema:
        tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
        async with async_engine.begin() as connection:
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
    created_credentials = False
    try:
        async with async_db_session.begin() as db:
            tenant_id = await initialize_hospital(
                db,
                DEMO_CODE if args.demo else args.tenant_code,
                args.admin or "hospital_demo_admin",
                args.auditor or ("hospital_demo_auditor" if args.demo else None),
                demo=args.demo,
                passwords=credentials,
            )
            if credentials:
                with os.fdopen(os.open(args.credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
                    created_credentials = True
                    for username, password in credentials.items():
                        output.write(f"{username}\t{password}\n")
        print(f"医院基础体系初始化完成，租户ID {tenant_id}")
    except Exception:
        if created_credentials:
            args.credentials.unlink(missing_ok=True)
        raise
    finally:
        await async_engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true")
    source.add_argument("--tenant-code")
    parser.add_argument("--admin")
    parser.add_argument("--auditor")
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--create-schema", action="store_true", help="仅在本地SQLite库创建医院和平台依赖表")
    args = parser.parse_args()
    if not args.demo and (not args.admin or args.credentials or args.create_schema):
        parser.error("既有租户初始化须指定 --admin，且仅使用既有账号和已迁移的数据库")
    if args.create_schema and async_engine.dialect.name != "sqlite":
        parser.error("--create-schema 仅用于本地SQLite演示")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
