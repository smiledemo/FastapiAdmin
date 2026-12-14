import json
import os
from base64 import urlsafe_b64encode
from datetime import timedelta
from hashlib import sha256
from time import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.auth import hospital_sso
from app.api.v1.module_system.auth.controller import AuthRouter
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.core.middlewares import TenantMiddleware
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.controller import FoundationRouter
from app.plugin.module_hospital.identity_admin import change_identity
from app.plugin.module_hospital.identity_model import HospitalIdentity
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


class IdentityStore(SessionStore):
    async def set(self, name, value, ex=None):
        self.data[name] = value
        return True

    async def getdel(self, name):
        return self.data.pop(name, None)

    async def expire(self, key, seconds):
        return key in self.data


@pytest.mark.asyncio
async def test_hospital_oidc_binding_and_expert_session_lifecycle(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_IDENTITY_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'hospital-identity.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    origin = "https://hospital.test"
    issuer = "https://identity.example.test"
    frontend = origin + "/web/#/login"
    config = {
        "ENABLED": True, "TENANT_CODE": DEMO_CODE, "ISSUER": issuer, "AUTHORIZE_URL": issuer + "/authorize",
        "TOKEN_URL": issuer + "/token", "JWKS_URL": issuer + "/keys", "CLIENT_ID": "hospital-client",
        "CLIENT_SECRET": "test-only", "CALLBACK_URL": origin + "/api/v1/system/auth/hospital-sso/callback",
        "FRONTEND_URL": frontend,
    }
    for key, value in config.items():
        monkeypatch.setattr(settings, "HOSPITAL_SSO_" + key, value)
    monkeypatch.setattr(settings, "IP_LOCATION_ENABLE", False)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="fixture", use="sig", alg="RS256")
    provider = {}

    async def oidc(request):
        if request.url.path == "/keys":
            return httpx.Response(200, json={"keys": [jwk]})
        assert request.url == issuer + "/token" and request.method == "POST"
        form = parse_qs(request.content.decode())
        assert form["redirect_uri"] == [config["CALLBACK_URL"]]
        digest = sha256(form["code_verifier"][0].encode()).digest()
        assert urlsafe_b64encode(digest).decode().rstrip("=") == provider["challenge"]
        token = jwt.encode({
            "sub": provider["subject"], "iss": provider.get("issuer", issuer), "aud": "hospital-client",
            "iat": int(time()), "exp": int(time()) + 120, "nonce": provider["nonce"],
        }, key, algorithm="RS256", headers={"kid": "fixture"})
        return httpx.Response(200, json={"id_token": token})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(hospital_sso.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(oidc), **kwargs))
    app = FastAPI()
    handle_exception(app)
    app.add_middleware(TenantMiddleware)
    app.include_router(AuthRouter, prefix="/api/v1/system")
    app.include_router(FoundationRouter, prefix="/hospital")
    app.state.redis = store = IdentityStore()
    base = "/api/v1/system/auth/hospital-sso"

    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "identity_admin", demo=True, passwords={})
            manager = await db.scalar(select(UserModel).where(UserModel.username == "identity_admin", UserModel.tenant_id == tenant))
            staff = UserModel(tenant_id=tenant, username="identity_staff", name="已绑定员工", password="unused")
            expert = UserModel(tenant_id=tenant, username="identity_expert", name="限时专家", password="unused")
            other_tenant = TenantModel(code="HOSPITALIDOTHER", name="身份联调外院")
            db.add_all([staff, expert, other_tenant])
            await db.flush()
            outsider = UserModel(tenant_id=other_tenant.id, username="identity_outsider", name="外院人员", password="unused")
            db.add(outsider)
            await db.flush()
            db.add(HospitalIdentity(
                tenant_id=other_tenant.id, user_id=outsider.id, issuer=issuer, subject="other-only",
                kind="staff", revision=1, created_at=utcnow(),
            ))
            await db.flush()
            for user, kind, subject in ((staff, "staff", "staff-stable-1"), (expert, "expert", "expert-stable-1")):
                await change_identity(db, operator_id=manager.id, user_id=user.id, action="bind", kind=kind, subject=subject, reason="联调身份名册")
            source = await db.scalar(select(Resource).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            role_ids = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            grant = Grant(
                tenant_id=tenant, role_id=role_ids["external_expert"], user_id=expert.id, scope="resource", scope_id=source.id,
                effect="allow", max_classification=1, starts_at=utcnow(), ends_at=utcnow() + timedelta(hours=1), reason="现场调阅",
            )
            db.add(grant)
            db.add(Grant(
                tenant_id=tenant, role_id=role_ids["archive_custodian"], user_id=expert.id, scope="hospital",
                effect="allow", max_classification=1, starts_at=utcnow(), reason="验证身份约束",
            ))
            await db.flush()
            grant_id = grant.id

        async with real_client(transport=httpx.ASGITransport(app=app), base_url=origin) as client:
            async def start(subject, *, wrong_issuer=False):
                response = await client.get(base + "/login")
                assert response.status_code == 303 and "HttpOnly" in response.headers["set-cookie"]
                params = {key: values[0] for key, values in parse_qs(urlsplit(response.headers["location"]).query).items()}
                assert params["code_challenge_method"] == "S256"
                provider.update(subject=subject, nonce=params["nonce"], challenge=params["code_challenge"], issuer="https://other.test" if wrong_issuer else issuer)
                return {"state": params["state"], "code": "fixture-code"}

            async def finish(params, result="ready"):
                reply = await client.get(base + "/callback", params=params)
                assert reply.headers["location"] == frontend + "?hospital_sso=" + result
                assert reply.headers["cache-control"] == "no-store"

            async def tokens():
                reply = await client.post(base + "/exchange", headers={"Origin": origin})
                assert reply.status_code == 200, reply.text
                return reply.json()["data"]

            def bearer(token):
                return {"Authorization": "Bearer " + token["access_token"]}

            assert (await client.get(base + "/options")).json()["data"]["enabled"]
            assert (await client.get("/hospital/foundation/resources", headers=store.headers(staff, tenant))).status_code == 401
            await finish(await start("identity_staff"), "failed")
            await finish(await start("other-only"), "failed")
            await finish(await start("staff-stable-1", wrong_issuer=True), "failed")
            params = await start("staff-stable-1")
            async with real_client(transport=httpx.ASGITransport(app=app), base_url=origin) as other_browser:
                denied = await other_browser.get(base + "/callback", params=params)
                assert denied.headers["location"].endswith("hospital_sso=failed")
            await finish(params)
            ticket = client.cookies.get(hospital_sso.COOKIE)
            assert (await client.post(base + "/exchange", headers={"Origin": "https://other.test"})).status_code == 403
            staff_tokens = await tokens()
            client.cookies.set(hospital_sso.COOKIE, ticket, path=base)
            assert (await client.post(base + "/exchange", headers={"Origin": origin})).status_code == 401
            client.cookies.clear()
            assert (await client.get("/hospital/foundation/resources", headers=bearer(staff_tokens))).status_code == 200
            assert (await client.get("/hospital/foundation/resources", headers={
                "Authorization": "Bearer " + staff_tokens["refresh_token"],
            })).status_code == 401
            refresh_path = "/api/v1/system/auth/token/refresh"
            assert (await client.post(refresh_path, json={"refresh_token": staff_tokens["refresh_token"]})).status_code == 200
            async with sessions.begin() as db:
                await change_identity(db, operator_id=manager.id, user_id=staff.id, action="revoke", kind=None, subject=None, reason="停用绑定")
                await change_identity(db, operator_id=manager.id, user_id=staff.id, action="bind", kind="staff", subject="staff-stable-1", reason="重新核对绑定")
            assert (await client.get("/hospital/foundation/resources", headers=bearer(staff_tokens))).status_code == 401
            assert (await client.get("/hospital/foundation/resources", headers=store.headers(manager, tenant))).status_code == 200

            await finish(await start("expert-stable-1"))
            expert_tokens = await tokens()
            auth = bearer(expert_tokens)
            rows = (await client.get("/hospital/foundation/resources", headers=auth)).json()["data"]
            assert [row["id"] for row in rows] == [source.id]
            assert not (await client.get("/hospital/foundation/resources?action=archive:publish", headers=auth)).json()["data"]
            async with sessions.begin() as db:
                row = await db.get(Grant, grant_id)
                row.ends_at = utcnow() - timedelta(seconds=1)
            assert (await client.get("/hospital/foundation/resources", headers=auth)).status_code == 401
            assert (await client.post(refresh_path, json={"refresh_token": expert_tokens["refresh_token"]})).status_code == 401
            await finish(await start("expert-stable-1"))
            assert (await client.post(base + "/exchange", headers={"Origin": origin})).status_code == 401
            async with sessions.begin() as db:
                db.add(Grant(
                    tenant_id=tenant, role_id=role_ids["external_expert"], user_id=expert.id, scope="resource", scope_id=source.id,
                    effect="allow", max_classification=1, starts_at=utcnow(), ends_at=utcnow() + timedelta(hours=1), reason="新的调阅批次",
                ))
            assert (await client.get("/hospital/foundation/resources", headers=auth)).status_code == 401
            await finish(await start("expert-stable-1"))
            assert (await client.get("/hospital/foundation/resources", headers=bearer(await tokens()))).status_code == 200

        async with sessions() as db:
            assert len((await db.scalars(select(HospitalIdentity).where(HospitalIdentity.tenant_id == tenant))).all()) == 2
            audits = (await db.scalars(select(Audit.action).where(Audit.tenant_id == tenant, Audit.action.startswith("identity.")))).all()
            assert audits.count("identity.login") == 3 and "identity.revoke" in audits
    finally:
        await engine.dispose()
