"""Register source-admin attestations and check the effective read scope."""

from collections.abc import Sequence

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.api.v1.module_platform.tenant.model import TenantModel

from ..access import READ_AUTH_REQUEST, READ_AUTH_REVIEW, active_hospital, utcnow
from ..service import FoundationService, public
from .model import IntegrationInventory as Source
from .model import IntegrationReadAuthorization as Authorization
from .service import IntegrationInventoryService

PAGE_SIZE = 50
DETAILS = (
    "id",
    "interface_id",
    "source_revision",
    "revision",
    "status",
    "starts_at",
    "ends_at",
    "submitted_by",
    "reviewed_by",
    "evidence_ref",
    "note",
    "created_at",
    "updated_at",
)
TARGET_STATES = {"approve": "approved", "reject": "rejected", "withdraw": "withdrawn", "revoke": "revoked"}


def authorization_rows(tenant_id):
    return (
        select(Authorization, Source)
        .join(
            Source,
            (Source.tenant_id == Authorization.tenant_id) & (Source.id == Authorization.interface_id),
        )
        .where(Authorization.tenant_id == tenant_id, Source.kind == "interface")
    )


async def require_read_scope(db, tenant_id, interface_id, *, target_ref: str, fields: Sequence[str]):
    """Resolve terms for a trusted collector caller immediately before using a source."""
    now = utcnow()
    row = (
        await db.execute(
            authorization_rows(tenant_id)
            .join(TenantModel, TenantModel.id == Authorization.tenant_id)
            .where(
                active_hospital(now),
                Source.id == interface_id,
                Source.status == "confirmed",
                Source.revision == Authorization.source_revision,
                Authorization.status == "approved",
                Authorization.starts_at <= now,
                Authorization.ends_at > now,
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(403, "该接口当前没有有效只读授权")
    grant, _ = row
    if target_ref != grant.terms["target_ref"] or not fields or set(fields) - set(grant.terms["fields"]):
        raise HTTPException(403, "请求的数据对象或字段超出只读授权范围")
    return dict(
        grant.terms,
        fields=list(fields),
        authorization_id=grant.id,
        source_revision=grant.source_revision,
        ends_at=grant.ends_at,
    )


class ReadAuthorizationService(FoundationService):
    async def options(self):
        request = await self.can_manage(READ_AUTH_REQUEST)
        review = await self.can_manage(READ_AUTH_REVIEW)
        if not (request or review):
            raise HTTPException(403, "缺少数据采集只读授权管理权限")
        return {"request": request, "review": review, "user_id": self.user_id}

    @staticmethod
    def describe(grant, source, now):
        status = grant.status
        if status in ("pending", "approved"):
            if grant.ends_at <= now:
                status = "expired"
            elif source.status != "confirmed" or source.revision != grant.source_revision:
                status = "stale"
            elif status == "approved":
                status = "scheduled" if now < grant.starts_at else "active"
        return dict(public(grant, *DETAILS), effective_status=status, terms=grant.terms, interface_code=source.code, interface_title=source.title)

    async def list(self, offset):
        await self.options()
        rows = (
            await self.db.execute(
                authorization_rows(self.tenant_id).order_by(Authorization.id.desc()).offset(offset).limit(PAGE_SIZE + 1),
            )
        ).all()
        now = utcnow()
        return {"items": [self.describe(grant, source, now) for grant, source in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    async def sources(self, keyword, offset):
        await self.require(READ_AUTH_REQUEST)
        query = select(Source).where(Source.tenant_id == self.tenant_id, Source.kind == "interface", Source.status == "confirmed")
        if keyword:
            query = query.where(or_(Source.code.icontains(keyword, autoescape=True), Source.title.icontains(keyword, autoescape=True)))
        rows = list(await self.db.scalars(query.order_by(Source.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return {
            "items": [
                dict(
                    public(row, "id", "code", "title", "revision"),
                    fields=[field["name"] for field in row.payload["fields"]],
                    required=self.key_fields(row),
                    topology=row.payload["topology"],
                    service_window=row.payload["service_window"],
                )
                for row in rows[:PAGE_SIZE]
            ],
            "has_more": len(rows) > PAGE_SIZE,
        }

    @staticmethod
    def key_fields(source):
        keys = source.payload["primary_key"]
        watermark = source.payload["watermark_field"]
        return [*keys, watermark] if watermark and watermark not in keys else keys

    @staticmethod
    def check_source(source, revision, ends_at, now):
        if source.status != "confirmed" or source.revision != revision:
            raise HTTPException(409, "接口确认版本已变化，请刷新后重新申请")
        if ends_at <= now:
            raise HTTPException(422, "授权截止时间须晚于当前时间")

    async def lock_source(self, interface_id):
        inventory = IntegrationInventoryService(self.db, self.tenant_id, self.user_id)
        source = await inventory.record(interface_id, lock=True)
        if source.kind != "interface":
            raise HTTPException(404, "本院没有该数据接口")
        return source

    async def submit(self, data):
        await self.require(READ_AUTH_REQUEST)
        source = await self.lock_source(data.interface_id)
        now = utcnow()
        starts_at, ends_at = data.starts_at.replace(tzinfo=None), data.ends_at.replace(tzinfo=None)
        self.check_source(source, data.source_revision, ends_at, now)
        allowed = {field["name"] for field in source.payload["fields"]}
        if set(data.fields) - allowed or set(self.key_fields(source)) - set(data.fields):
            raise HTTPException(422, "授权字段须来自确认接口，并包含其主键和水位字段")
        offline = source.payload["topology"] == "offline_extract"
        if offline and (data.credential_ref or data.network_ref):
            raise HTTPException(422, "离线导出授权无需在线凭据或网络凭据编号")
        if not offline and not (data.credential_ref and data.network_ref):
            raise HTTPException(422, "在线只读授权须登记凭据别名和网络隔离凭据编号")
        existing = await self.db.scalar(
            select(Authorization.id)
            .where(
                Authorization.tenant_id == self.tenant_id,
                Authorization.interface_id == source.id,
                Authorization.source_revision == source.revision,
                Authorization.status.in_(("pending", "approved")),
                Authorization.ends_at > now,
            )
            .limit(1)
        )
        if existing is not None:
            raise HTTPException(409, "该接口已有待审批、待生效或有效授权")
        terms = data.model_dump(exclude={"interface_id", "source_revision", "starts_at", "ends_at"})
        terms.update(topology=source.payload["topology"], protocol=source.payload["protocol"], service_window=source.payload["service_window"])
        grant = Authorization(
            tenant_id=self.tenant_id,
            interface_id=source.id,
            source_revision=source.revision,
            revision=0,
            status="pending",
            terms=terms,
            starts_at=starts_at,
            ends_at=ends_at,
            submitted_by=self.user_id,
            created_at=now,
            updated_at=now,
        )
        self.db.add(grant)
        await self.flush()
        self.audit("integration.read_auth.submit", grant.id, interface_id=source.id, source_revision=source.revision)
        return self.describe(grant, source, now)

    async def act(self, grant_id, data):
        await self.require(READ_AUTH_REQUEST if data.action == "withdraw" else READ_AUTH_REVIEW)
        original = await self.scoped(Authorization, grant_id)
        source = await self.lock_source(original.interface_id)
        grant = await self.db.scalar(
            select(Authorization)
            .where(
                Authorization.id == grant_id,
                Authorization.tenant_id == self.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        expected_status = "approved" if data.action == "revoke" else "pending"
        if data.revision != grant.revision or grant.status != expected_status:
            raise HTTPException(409, "授权记录已变化，请刷新后操作")
        if data.action == "withdraw" and self.user_id != grant.submitted_by:
            raise HTTPException(403, "只有申请人可以撤回")
        if data.action in ("approve", "reject") and self.user_id == grant.submitted_by:
            raise HTTPException(403, "申请人须回避审批")
        now = utcnow()
        if data.action == "approve":
            self.check_source(source, grant.source_revision, grant.ends_at, now)
            grant.evidence_ref = data.evidence_ref
        if data.action in ("approve", "reject"):
            grant.reviewed_by = self.user_id
        grant.status = TARGET_STATES[data.action]
        grant.revision += 1
        grant.note = data.reason
        grant.updated_at = now
        self.audit(
            f"integration.read_auth.{data.action}",
            grant.id,
            interface_id=source.id,
            source_revision=grant.source_revision,
            revision=grant.revision,
            reason=data.reason,
            evidence_ref=grant.evidence_ref,
        )
        return self.describe(grant, source, now)
