"""Manage versioned quality rule sets scoped to a collection stream."""

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select

from ..access import QUALITY_RULES, QUALITY_RUN, utcnow
from ..service import FoundationService, public
from .collection_watermark import WatermarkLedger
from .model import IntegrationCollectionBatch as Batch
from .model import IntegrationQualityRules as RuleSet
from .model import IntegrationQualityRun as QualityRun
from .quality_adapter import QualityProfile, Rule
from .schema import AccessReference, Input


class RuleSetInput(Input):
    version: AccessReference
    allow_empty: bool = False
    rules: list[Rule] = Field(min_length=1, max_length=32)


class PublishInput(Input):
    profile_hash: AccessReference


def describe(row):
    return public(row, "id", "stream_id", "version", "profile", "profile_hash", "status", "created_by", "created_at", "published_by", "published_at")


class QualityRuleRegistry(FoundationService):
    def rows(self, stream_id):
        return select(RuleSet).where(RuleSet.tenant_id == self.tenant_id, RuleSet.stream_id == stream_id)

    async def active(self, stream_id):
        return await self.db.scalar(self.rows(stream_id).where(RuleSet.status == "active"))

    async def stream(self, stream_id, *, lock=False):
        return await WatermarkLedger(self.db, self.tenant_id, self.user_id).stream(stream_id, lock=lock)

    async def list(self, stream_id, offset):
        manager = await self.can_manage(QUALITY_RULES)
        if not manager:
            await self.require(QUALITY_RUN)
        await self.stream(stream_id)
        query = self.rows(stream_id)
        if not manager:
            query = query.where(RuleSet.status != "draft")
        rows = list(await self.db.scalars(query.order_by(RuleSet.id.desc()).offset(offset).limit(51)))
        return {"items": [describe(row) for row in rows[:50]], "has_more": len(rows) > 50}

    async def check_version(self, stream_id, version, digest):
        other = await self.db.scalar(
            select(QualityRun.id)
            .join(
                Batch,
                (Batch.id == QualityRun.batch_id) & (Batch.tenant_id == QualityRun.tenant_id),
            )
            .where(
                Batch.stream_id == stream_id,
                QualityRun.tenant_id == self.tenant_id,
                QualityRun.rules_version == version,
                QualityRun.rules_hash != digest,
            )
            .limit(1)
        )
        if other is not None:
            raise HTTPException(409, "已有运行使用该规则版本的其他内容，请使用新的版本号")

    async def create(self, stream_id, data):
        await self.require(QUALITY_RULES)
        stream = await self.stream(stream_id, lock=True)
        if len({rule.id for rule in data.rules}) != len(data.rules):
            raise HTTPException(422, "规则编号不得重复")
        if {rule.field for rule in data.rules} - set(stream.fields):
            raise HTTPException(422, "规则引用了未登记的采集字段")
        profile = QualityProfile(
            tenant_id=self.tenant_id,
            interface_id=stream.interface_id,
            template=stream.template,
            template_version=stream.template_version,
            source_revision=stream.source_revision,
            rules_version=data.version,
            allow_empty=data.allow_empty,
            rules=data.rules,
        )
        existing = await self.db.scalar(self.rows(stream_id).where(RuleSet.version == data.version))
        if existing is not None:
            if existing.profile_hash != profile.digest:
                raise HTTPException(409, "该版本内容已登记，请使用新的版本号")
            return describe(existing)
        await self.check_version(stream_id, data.version, profile.digest)
        row = RuleSet(
            tenant_id=self.tenant_id,
            stream_id=stream_id,
            version=data.version,
            profile=profile.model_dump(mode="json"),
            profile_hash=profile.digest,
            status="draft",
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.quality.rules_draft", row.id, stream_id=stream_id, version=row.version)
        return describe(row)

    async def publish(self, stream_id, rule_set_id, data):
        await self.require(QUALITY_RULES)
        await self.stream(stream_id, lock=True)
        row = await self.db.scalar(self.rows(stream_id).where(RuleSet.id == rule_set_id))
        if row is None:
            raise HTTPException(404, "本水位流没有该规则版本")
        if row.profile_hash != data.profile_hash or row.status == "retired":
            raise HTTPException(409, "规则状态或内容已变化")
        if row.status == "active":
            return describe(row)
        await self.check_version(stream_id, row.version, row.profile_hash)
        previous = await self.active(stream_id)
        if previous is not None:
            previous.status = "retired"
            await self.flush()
        row.status, row.published_by, row.published_at = "active", self.user_id, utcnow()
        self.audit("integration.quality.rules_publish", row.id, stream_id=stream_id, version=row.version, previous_id=previous.id if previous else None, profile_hash=row.profile_hash)
        return describe(row)
