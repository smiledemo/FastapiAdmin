"""Bind or revoke a pre-provisioned account using deployment-operator access."""

import argparse
import asyncio
from getpass import getpass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core.database import async_db_session, async_engine

from .access import MANAGE, active_hospital, utcnow
from .identity_model import HospitalIdentity
from .identity_session import valid_subject
from .service import FoundationService


async def change_identity(db, *, operator_id, user_id, action, kind, subject, reason):
    tenant = await db.scalar(select(TenantModel.id).where(
        TenantModel.code == settings.HOSPITAL_SSO_TENANT_CODE, active_hospital(utcnow()),
    ))
    if tenant is None:
        raise ValueError("未配置有效医院租户")
    service = FoundationService(db, tenant, operator_id)
    if operator_id == user_id or not await service.can_manage(MANAGE):
        raise ValueError("须由本院权限管理员为其他账户办理")
    user = await db.scalar(select(UserModel).where(
        UserModel.id == user_id, UserModel.tenant_id == tenant, UserModel.is_superuser.is_(False),
    ).with_for_update())
    if not user or (action == "bind" and (user.status != 0 or user.is_deleted)):
        raise ValueError("未找到可办理的本院普通账号")
    identity = await db.scalar(select(HospitalIdentity).where(
        HospitalIdentity.tenant_id == tenant, HospitalIdentity.user_id == user_id,
    ).with_for_update())
    if action == "revoke":
        if identity is None:
            raise ValueError("该账号尚未绑定医院身份")
        if identity.revoked_at is not None:
            return identity.id
        identity.revoked_at = utcnow()
        identity.revision += 1
    else:
        if not valid_subject(subject) or not settings.HOSPITAL_SSO_ISSUER or kind not in {"staff", "expert"}:
            raise ValueError("须提供提供方的稳定 subject、签发方及账号类型")
        if identity is None:
            identity = HospitalIdentity(
                tenant_id=tenant, user_id=user_id, issuer=settings.HOSPITAL_SSO_ISSUER,
                subject=subject, kind=kind, revision=1, created_at=utcnow(),
            )
            db.add(identity)
        else:
            if (identity.issuer, identity.subject, identity.kind) != (settings.HOSPITAL_SSO_ISSUER, subject, kind):
                raise ValueError("账号已有不同身份绑定，请核对院方名册")
            if identity.revoked_at is None:
                return identity.id
            identity.revoked_at = None
            identity.revision += 1
        await service.enable_workspace(user_id)
    await db.flush()
    service.audit(f"identity.{action}", identity.id, user_id=user_id, kind=identity.kind, reason=reason)
    return identity.id


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("bind", "revoke"))
    parser.add_argument("--operator-id", type=int, required=True)
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--kind", choices=("staff", "expert"), default="staff")
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()
    if not 1 <= len(args.reason.strip()) <= 250:
        parser.error("办理原因须为 1 至 250 个字符")
    subject = getpass("OIDC subject: ") if args.action == "bind" else None
    try:
        async with async_db_session() as db, db.begin():
            identity_id = await change_identity(db, **vars(args), subject=subject)
        print(f"医院身份记录 #{identity_id} 已处理")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    except IntegrityError as exc:
        raise SystemExit("该外部身份已绑定本院其他账号") from exc
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
