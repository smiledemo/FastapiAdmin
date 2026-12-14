"""Recheck mapped identity and scoped expert access at session use."""

from time import time

from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.role.model import RoleModel
from app.api.v1.module_system.user.model import UserRolesModel
from app.config.setting import settings
from app.core.exceptions import CustomException

from .access import NAVIGATION_ROLE, HospitalAccessService, active_hospital, utcnow
from .identity_model import HospitalIdentity

SESSION_FIELD = "hospital_identity"
EXPERT_ACTIONS = ("assessment:view", "archive:view")


def valid_subject(value):
    return isinstance(value, str) and 0 < len(value) <= 255 and all(33 <= ord(char) <= 126 for char in value)


async def identity_for_user(db, user_id):
    return await db.scalar(select(HospitalIdentity).where(HospitalIdentity.user_id == user_id))


async def require_local_login(db, user):
    if (user.tenant_id or 0) > 1 and await identity_for_user(db, user.id):
        raise CustomException(msg="此账号须使用医院统一身份登录", code=10401, status_code=401)


async def expert_grants(db, identity):
    other_platform_role = await db.scalar(
        select(RoleModel.id).join(UserRolesModel, UserRolesModel.role_id == RoleModel.id)
        .where(
            UserRolesModel.user_id == identity.user_id, RoleModel.status == 0, RoleModel.is_deleted.is_(False),
            (RoleModel.tenant_id.is_distinct_from(identity.tenant_id)) | (RoleModel.code.is_distinct_from(NAVIGATION_ROLE)),
        ).limit(1)
    )
    if other_platform_role is not None:
        return set()
    access = HospitalAccessService(db, identity.tenant_id, identity.user_id)
    result = set()
    for action in EXPERT_ACTIONS:
        grants = [
            grant for grant in await access.grants(action)
            if grant.effect == "allow" and grant.scope == "resource" and grant.ends_at and grant.scope_id
        ]
        visible = await access.batch_authorize(action, [grant.scope_id for grant in grants])
        result.update(grant.id for grant in grants if grant.scope_id in visible)
    return result


async def identity_is_live(db, identity, user, revision):
    if (
        identity is None or identity.revoked_at is not None or identity.revision != revision
        or identity.issuer != settings.HOSPITAL_SSO_ISSUER or identity.tenant_id != user.tenant_id
        or user.status != 0 or user.is_deleted or user.is_superuser
    ):
        return False
    return await db.scalar(select(TenantModel.id).where(
        TenantModel.id == identity.tenant_id, TenantModel.code == settings.HOSPITAL_SSO_TENANT_CODE,
        active_hospital(utcnow()),
    )) is not None


async def validate_hospital_session(db, user, session):
    stamp = session.get(SESSION_FIELD)
    if stamp is None:
        await require_local_login(db, user)
        return
    identity = await identity_for_user(db, user.id)
    valid = (
        settings.HOSPITAL_SSO_ENABLED
        and session.get("tenant_id") == user.tenant_id
        and stamp["expires_at"] > time()
        and identity is not None and identity.id == stamp["id"]
        and await identity_is_live(db, identity, user, stamp["revision"])
    )
    if valid and identity.kind == "expert":
        valid = bool(set(stamp["grants"]) & await expert_grants(db, identity))
    if not valid:
        raise CustomException(msg="医院身份或专家授权已失效，请重新登录", code=10401, status_code=401)
