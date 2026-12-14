"""Tenant-pinned OIDC authorization code login with a same-browser handoff."""

import json
import secrets
from base64 import urlsafe_b64encode
from datetime import UTC, datetime
from hashlib import sha256
from time import time
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from jwt.algorithms import RSAAlgorithm
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.common.response import SuccessResponse
from app.config.setting import settings
from app.core.dependencies import db_getter, redis_getter
from app.plugin.module_hospital.identity_model import HospitalIdentity
from app.plugin.module_hospital.identity_session import expert_grants, identity_is_live, valid_subject
from app.plugin.module_hospital.service import FoundationService

from .service import LoginService

HospitalSSORouter = APIRouter(prefix="/hospital-sso")
Database = Annotated[AsyncSession, Depends(db_getter)]
Store = Annotated[Redis, Depends(redis_getter)]
COOKIE = "__Secure-hospital-sso"
STATE = "hospital_sso:state:"
HANDOFF = "hospital_sso:handoff:"
STATE_LIFETIME = 600
HANDOFF_LIFETIME = 60
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def configured():
    if not settings.HOSPITAL_SSO_ENABLED or not all((
        settings.HOSPITAL_SSO_TENANT_CODE, settings.HOSPITAL_SSO_CLIENT_ID, settings.HOSPITAL_SSO_CLIENT_SECRET,
    )) or not 60 <= settings.HOSPITAL_SSO_SESSION_SECONDS <= 86400:
        return False
    for value in (
        settings.HOSPITAL_SSO_ISSUER, settings.HOSPITAL_SSO_AUTHORIZE_URL, settings.HOSPITAL_SSO_TOKEN_URL,
        settings.HOSPITAL_SSO_JWKS_URL, settings.HOSPITAL_SSO_CALLBACK_URL,
    ):
        try:
            url = urlsplit(value)
        except ValueError:
            return False
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            return False
    try:
        frontend = urlsplit(settings.HOSPITAL_SSO_FRONTEND_URL)
    except ValueError:
        return False
    return (
        frontend.scheme == "https" and bool(frontend.hostname)
        and not (frontend.username or frontend.password or frontend.query)
        and frontend.fragment == "/login"
        and len(settings.HOSPITAL_SSO_ISSUER) <= 255
        and urlsplit(settings.HOSPITAL_SSO_CALLBACK_URL).path.endswith("/hospital-sso/callback")
    )


def cookie_path():
    return urlsplit(settings.HOSPITAL_SSO_CALLBACK_URL).path.rsplit("/", 1)[0]


def private_redirect(url, cookie=None, *, ttl=0):
    response = RedirectResponse(url, status_code=303, headers=PRIVATE)
    if cookie:
        response.set_cookie(COOKIE, cookie, max_age=ttl, secure=True, httponly=True, samesite="lax", path=cookie_path())
    else:
        response.delete_cookie(COOKIE, path=cookie_path(), secure=True, httponly=True, samesite="lax")
    return response


async def binding_for_subject(db, subject):
    return (await db.execute(
        select(HospitalIdentity, UserModel)
        .join(UserModel, (UserModel.id == HospitalIdentity.user_id) & (UserModel.tenant_id == HospitalIdentity.tenant_id))
        .join(TenantModel, TenantModel.id == HospitalIdentity.tenant_id)
        .where(
            TenantModel.code == settings.HOSPITAL_SSO_TENANT_CODE,
            HospitalIdentity.issuer == settings.HOSPITAL_SSO_ISSUER, HospitalIdentity.subject == subject,
        )
    )).one_or_none()


async def exchange_subject(code, state):
    async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        response = await client.post(
            settings.HOSPITAL_SSO_TOKEN_URL,
            auth=(settings.HOSPITAL_SSO_CLIENT_ID, settings.HOSPITAL_SSO_CLIENT_SECRET),
            data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": settings.HOSPITAL_SSO_CALLBACK_URL,
                "code_verifier": state["verifier"],
            },
        )
        response.raise_for_status()
        token = response.json()["id_token"]
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise ValueError("Unexpected OIDC signing key")
        keys_response = await client.get(settings.HOSPITAL_SSO_JWKS_URL)
        keys_response.raise_for_status()
        keys = [
            key for key in keys_response.json()["keys"]
            if key.get("kid") == header["kid"] and key.get("kty") == "RSA"
            and key.get("use", "sig") == "sig" and key.get("alg", "RS256") == "RS256"
        ]
    if len(keys) != 1:
        raise ValueError("Unknown OIDC signing key")
    claims = jwt.decode(
        token, RSAAlgorithm.from_jwk(keys[0]), algorithms=["RS256"], issuer=settings.HOSPITAL_SSO_ISSUER,
        audience=settings.HOSPITAL_SSO_CLIENT_ID, leeway=15,
        options={"require": ["exp", "iat", "sub", "iss", "aud", "nonce"]},
    )
    authorized_party = claims.get("azp")
    if authorized_party is not None or (isinstance(claims["aud"], list) and len(claims["aud"]) > 1):
        if authorized_party != settings.HOSPITAL_SSO_CLIENT_ID:
            raise ValueError("Unexpected OIDC authorized party")
    if claims["nonce"] != state["nonce"] or not valid_subject(claims["sub"]):
        raise ValueError("Unexpected OIDC identity claims")
    return claims["sub"]


@HospitalSSORouter.get("/options")
async def hospital_login_options():
    response = SuccessResponse(data={"enabled": configured()})
    response.headers.update(PRIVATE)
    return response


@HospitalSSORouter.get("/login", include_in_schema=False)
async def hospital_login(redis: Store):
    if not configured():
        raise HTTPException(404, "医院统一身份登录未启用")
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    if not await redis.set(STATE + state, json.dumps({"nonce": nonce, "verifier": verifier}), ex=STATE_LIFETIME):
        raise HTTPException(503, "医院统一身份登录暂不可用")
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": settings.HOSPITAL_SSO_CLIENT_ID, "redirect_uri": settings.HOSPITAL_SSO_CALLBACK_URL,
        "response_type": "code", "scope": "openid", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    }
    return private_redirect(settings.HOSPITAL_SSO_AUTHORIZE_URL + "?" + urlencode(params), state, ttl=STATE_LIFETIME)


@HospitalSSORouter.get("/callback", include_in_schema=False)
async def hospital_callback(
    request: Request, redis: Store, db: Database,
    state: Annotated[str | None, Query(max_length=128)] = None,
    code: Annotated[str | None, Query(max_length=4096)] = None,
):
    if not configured():
        raise HTTPException(404, "医院统一身份登录未启用")
    frontend = settings.HOSPITAL_SSO_FRONTEND_URL
    cookie = request.cookies.get(COOKIE, "")
    if not state or not secrets.compare_digest(state.encode(), cookie.encode()):
        # A callback from another browser must leave the original login attempt intact.
        return RedirectResponse(frontend + "?hospital_sso=failed", status_code=303, headers=PRIVATE)
    raw = await redis.getdel(STATE + state)
    if raw and code:
        try:
            subject = await exchange_subject(code, json.loads(raw))
        except (ValueError, TypeError, AttributeError, KeyError, jwt.PyJWTError, httpx.HTTPError):
            subject = None
        if subject:
            row = await binding_for_subject(db, subject)
            if row:
                identity, user = row
                if await identity_is_live(db, identity, user, identity.revision):
                    ticket = secrets.token_urlsafe(32)
                    payload = json.dumps({"id": identity.id, "revision": identity.revision, "subject": subject})
                    if await redis.set(HANDOFF + ticket, payload, ex=HANDOFF_LIFETIME):
                        return private_redirect(frontend + "?hospital_sso=ready", ticket, ttl=HANDOFF_LIFETIME)
    return private_redirect(frontend + "?hospital_sso=failed")


@HospitalSSORouter.post("/exchange")
async def hospital_exchange(request: Request, redis: Store, db: Database):
    if not configured():
        raise HTTPException(404, "医院统一身份登录未启用")
    origin = urlsplit(settings.HOSPITAL_SSO_FRONTEND_URL)
    if request.headers.get("origin") != f"{origin.scheme}://{origin.netloc}":
        raise HTTPException(403, "登录请求来源无效")
    cookie = request.cookies.get(COOKIE)
    raw = await redis.getdel(HANDOFF + cookie) if cookie and len(cookie) == 43 else None
    row = None
    if raw:
        handoff = json.loads(raw)
        row = await binding_for_subject(db, handoff["subject"])
    if not row or row[0].id != handoff["id"] or not await identity_is_live(db, row[0], row[1], handoff["revision"]):
        raise HTTPException(401, "医院登录凭据已失效，请重新登录")
    identity, user = row
    grants = await expert_grants(db, identity) if identity.kind == "expert" else set()
    if identity.kind == "expert" and not grants:
        raise HTTPException(401, "当前无有效的专家授权")
    user.last_login = datetime.now(UTC)
    stamp = {
        "id": identity.id, "revision": identity.revision, "grants": sorted(grants),
        "expires_at": int(time()) + settings.HOSPITAL_SSO_SESSION_SECONDS,
    }
    token = await LoginService.create_token(request, redis, user, "hospital_sso", hospital_identity=stamp)
    FoundationService(db, identity.tenant_id, user.id).audit("identity.login", identity.id, kind=identity.kind)
    response = SuccessResponse(data=token)
    response.headers.update(PRIVATE)
    response.delete_cookie(COOKIE, path=cookie_path(), secure=True, httponly=True, samesite="lax")
    return response
