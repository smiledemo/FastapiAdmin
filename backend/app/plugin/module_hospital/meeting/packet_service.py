"""Issue watermarked packages from fixed assessment dossier versions."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, timedelta
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from sqlalchemy import and_, select

from ..access import ASSESS_MANAGE, MEETING_MANAGE, HospitalAccessService, utcnow
from ..archive.evidence_model import EvidenceReference
from ..archive.files import DOWNLOAD, MEDIA_EXTENSIONS
from ..archive.model import ArchiveVersion
from ..archive.service import digest
from ..archive.watermark import ArchiveWatermarkService
from ..assessment.dossier import AssessmentDossierService
from ..assessment.model import AssessmentRound
from ..assessment.review_model import AssessmentEvent
from ..model import Resource
from ..service import public
from .field_model import OfflinePacket
from .field_service import FIELD_STATES, FieldService
from .model import MeetingParticipant
from .service import ATTEND, PAGE_SIZE, VIEW

PACKET_MAGIC = b"HMP1"
MAX_PACKET_BYTES = 20 * 1024 * 1024
ASSESS_VIEW = "assessment:view"


def encrypt_packet(entries, manifest, key):
    archive = BytesIO()
    with ZipFile(archive, mode="w") as zipped:
        zipped.writestr("材料清单.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zipped.writestr("使用说明.txt", "仅限获准领取的账号本人在规定期限和应评范围内使用。请勿转发。使用结束后删除材料、解压副本及口令，并回到现场协同确认清理。")
        for name, content in entries:
            zipped.writestr(name, content)
    nonce = os.urandom(12)
    return PACKET_MAGIC + nonce + AESGCM(bytes.fromhex(key)).encrypt(nonce, archive.getvalue(), PACKET_MAGIC)


class PacketService(FieldService):
    def packet_rows(self):
        return select(OfflinePacket).where(OfflinePacket.tenant_id == self.tenant_id)

    def dossier_service(self):
        return AssessmentDossierService(self.db, self.tenant_id, self.user_id, self.storage)

    def watermark_service(self):
        return ArchiveWatermarkService(self.db, self.tenant_id, self.user_id, self.storage)

    async def packet_project(self, meeting, *, manage=False):
        linked = await self.linked_project(meeting.project_id)
        if not linked:
            raise HTTPException(404, "会议须关联巡查或评审项目")
        summary, resource = linked
        if manage and not await self.authorize(ASSESS_MANAGE, resource.id):
            raise HTTPException(404, "未找到可签发材料的项目")
        return summary, resource

    async def dossier_context(self, meeting, round_id, dossier_id, *, manage=False):
        summary, resource = await self.packet_project(meeting, manage=manage)
        dossier = self.dossier_service()
        project, _, _ = await dossier.project(summary["business_type"], summary["id"])
        _, approval, _ = await dossier.finalized(project, round_id)
        version = await self.db.scalar(dossier.events("dossier", round_id).where(AssessmentEvent.id == dossier_id, AssessmentEvent.action.in_(("freeze", "correct"))))
        if version is None or version.snapshot.get("round_approval_id") != approval.id:
            raise HTTPException(404, "未找到该轮次的冻结材料版本")
        return resource, version

    async def packet_versions(self, meeting_id, after):
        meeting, _ = await self.meeting(meeting_id, MEETING_MANAGE)
        project, _ = await self.packet_project(meeting, manage=True)
        events = (
            await self.db.execute(
                select(AssessmentEvent, AssessmentRound.number)
                .join(AssessmentRound, and_(AssessmentRound.tenant_id == AssessmentEvent.tenant_id, AssessmentRound.id == AssessmentEvent.target_id))
                .where(
                    AssessmentEvent.tenant_id == self.tenant_id,
                    AssessmentRound.project_id == project["id"],
                    AssessmentRound.status == "reviewed",
                    AssessmentEvent.target_kind == "dossier",
                    AssessmentEvent.action.in_(("freeze", "correct")),
                    AssessmentEvent.id > after,
                )
                .order_by(AssessmentEvent.id)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
        options = await self.schedule_options(meeting_id)
        return {
            "versions": [dict(public(row, "id", "revision", "created_at"), round_id=row.target_id, round_number=number) for row, number in events[:PAGE_SIZE]],
            "has_more": len(events) > PAGE_SIZE,
            "members": options["members"],
            "can_issue": meeting.status in FIELD_STATES,
        }

    async def source_rows(self, ids):
        return (
            await self.db.execute(
                select(ArchiveVersion, Resource)
                .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
                .where(
                    ArchiveVersion.tenant_id == self.tenant_id,
                    ArchiveVersion.id.in_(ids),
                    Resource.classification == 0,
                    Resource.state.in_(("published", "frozen")),
                    await self.scope_query(DOWNLOAD),
                    await self.scope_query("archive:view"),
                )
                .order_by(ArchiveVersion.id)
            )
        ).all()

    async def frozen_sources(self, version):
        dossier = self.dossier_service()
        items = await dossier.load_frozen_items(version.snapshot["submission_ids"])
        reference_ids = {value for item in items for value in item.snapshot.get("evidence_ids", [])}
        sources = set(await self.db.scalars(select(EvidenceReference.source_version_id).where(EvidenceReference.tenant_id == self.tenant_id, EvidenceReference.id.in_(reference_ids))))
        supplements = await self.db.scalars(dossier.events("dossier", version.target_id).where(AssessmentEvent.id.in_(version.snapshot["supplement_ids"]), AssessmentEvent.action == "supplement"))
        sources.update(row.snapshot["source_version_id"] for row in supplements)
        return sources

    async def packet_sources(self, meeting_id, round_id, dossier_id, after):
        meeting, _ = await self.meeting(meeting_id, MEETING_MANAGE)
        _, version = await self.dossier_context(meeting, round_id, dossier_id, manage=True)
        rows = await self.source_rows({key for key in await self.frozen_sources(version) if key > after})
        return {
            "items": [dict(public(item, "id", "version_no"), title=resource.name) for item, resource in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def packet_audience(self, meeting, meeting_resource, project, recipient_id):
        if meeting.status not in FIELD_STATES:
            raise HTTPException(409, "仅可在会议排定或进行中领取或签发")
        member = await self.db.scalar(self.roster_query(meeting.id).where(MeetingParticipant.user_id == recipient_id))
        if not member or not await self.person_has_access(recipient_id, meeting_resource.id, ATTEND, VIEW) or not await self.person_has_access(recipient_id, project.id, ASSESS_VIEW, ASSESS_VIEW):
            raise HTTPException(404, "领取人须有现行参会和项目调阅权限")

    async def packet_deadline(self, expires_at, recipient_id, meeting_resource, project, sources):
        # Expert and individual download grants are scoped to a fixed resource.
        access = HospitalAccessService(self.db, self.tenant_id, recipient_id)
        documents = {resource.id for _, resource in sources}
        for action, resource_ids in (
            (VIEW, {meeting_resource.id}),
            (ATTEND, {meeting_resource.id}),
            (ASSESS_VIEW, {project.id}),
            ("archive:view", documents),
            (DOWNLOAD, documents),
        ):
            for grant in await access.grants(action):
                if grant.effect == "allow" and grant.scope == "resource" and grant.scope_id in resource_ids and grant.ends_at:
                    expires_at = min(expires_at, grant.ends_at)
        return expires_at

    async def issue_packet(self, meeting_id, data, key):
        meeting, meeting_resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        project, version = await self.dossier_context(meeting, data.round_id, data.dossier_id, manage=True)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(self.packet_rows().where(OfflinePacket.meeting_id == meeting.id, OfflinePacket.created_by == self.user_id, OfflinePacket.request_key == key))
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他材料包")
            return self.packet_data(prior)
        await self.packet_audience(meeting, meeting_resource, project, data.recipient_id)
        if len(set(data.source_ids)) != len(data.source_ids) or not set(data.source_ids) <= await self.frozen_sources(version):
            raise HTTPException(422, "请选择冻结材料版本中互不重复的档案")
        sources = await self.source_rows(data.source_ids)
        if len(sources) != len(data.source_ids):
            raise HTTPException(404, "档案不可导出或不符合离线材料密级")
        for _, resource in sources:
            if not await self.user_can_access(data.recipient_id, resource.id, DOWNLOAD):
                raise HTTPException(404, "领取人缺少所选档案的下载权限")
        now = utcnow()
        expires_at = await self.packet_deadline(now + timedelta(hours=data.hours), data.recipient_id, meeting_resource, project, sources)
        row = OfflinePacket(
            tenant_id=self.tenant_id,
            meeting_id=meeting.id,
            round_id=data.round_id,
            dossier_id=data.dossier_id,
            recipient_id=data.recipient_id,
            source_ids=sorted(data.source_ids),
            expires_at=expires_at,
            created_by=self.user_id,
            created_at=now,
            reason=data.reason,
            request_key=key,
            request_digest=fingerprint,
            claim_count=0,
        )
        self.db.add(row)
        await self.flush()
        self.audit("meeting.packet.issue", meeting_id, packet_id=row.id, dossier_id=row.dossier_id, recipient_id=row.recipient_id, source_ids=row.source_ids)
        return self.packet_data(row)

    @staticmethod
    def packet_data(row):
        return public(
            row,
            "id",
            "round_id",
            "dossier_id",
            "recipient_id",
            "source_ids",
            "expires_at",
            "created_by",
            "created_at",
            "reason",
            "claim_count",
            "last_claimed_at",
            "revoked_at",
            "revoked_reason",
            "cleaned_at",
        )

    async def meeting_packets(self, meeting_id, offset):
        await self.meeting(meeting_id, MEETING_MANAGE)
        rows = list(await self.db.scalars(self.packet_rows().where(OfflinePacket.meeting_id == meeting_id).order_by(OfflinePacket.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return {"items": [self.packet_data(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    async def my_packets(self, offset):
        rows = list(await self.db.scalars(self.packet_rows().where(OfflinePacket.recipient_id == self.user_id).order_by(OfflinePacket.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        items = []
        for row in rows[:PAGE_SIZE]:
            item = public(row, "id", "expires_at", "created_at", "claim_count", "last_claimed_at", "revoked_at", "cleaned_at")
            item.update(title=None, can_claim=False)
            try:
                meeting, resource = await self.meeting(row.meeting_id, ATTEND)
                _, project = await self.packet_project(meeting)
                # An ended meeting's title remains visible if membership and project rights still apply.
                if await self.is_member(meeting.id) and await self.authorize(ASSESS_VIEW, project.id):
                    item["title"] = resource.name
                    if meeting.status in FIELD_STATES and not row.revoked_at and not row.cleaned_at and row.expires_at > utcnow():
                        item["can_claim"] = len(await self.source_rows(row.source_ids)) == len(row.source_ids)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
            items.append(item)
        return {"items": items, "has_more": len(rows) > PAGE_SIZE}

    async def revoke_packet(self, meeting_id, packet_id, data):
        await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        row = await self.db.scalar(self.packet_rows().where(OfflinePacket.id == packet_id, OfflinePacket.meeting_id == meeting_id).with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "未找到该材料包")
        if not row.revoked_at:
            row.revoked_at, row.revoked_reason = utcnow(), data.reason
            self.audit("meeting.packet.revoke", meeting_id, packet_id=row.id, reason=data.reason)
        return self.packet_data(row)

    def recipient_packet(self, packet_id):
        return self.packet_rows().where(OfflinePacket.id == packet_id, OfflinePacket.recipient_id == self.user_id)

    async def clean_packet(self, packet_id):
        row = await self.db.scalar(self.recipient_packet(packet_id).with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "未找到您的材料包")
        if not row.claim_count:
            raise HTTPException(409, "尚未领取材料")
        if not row.cleaned_at:
            row.cleaned_at = utcnow()
            self.audit("meeting.packet.cleanup", row.meeting_id, packet_id=row.id, claim_count=row.claim_count)
        return public(row, "id", "cleaned_at")

    @staticmethod
    def check_packet_active(row):
        if row.expires_at <= utcnow() or row.revoked_at or row.cleaned_at:
            raise HTTPException(409, "材料包已过期、撤回或确认清理")

    async def claim_packet(self, packet_id, key):
        query = self.recipient_packet(packet_id)
        prior = await self.db.scalar(query)
        if prior is None:
            raise HTTPException(404, "未找到您的材料包")
        meeting, meeting_resource = await self.meeting(prior.meeting_id, ATTEND, lock=True)
        packet = await self.db.scalar(query.with_for_update().execution_options(populate_existing=True))
        self.check_packet_active(packet)
        project, dossier = await self.dossier_context(meeting, packet.round_id, packet.dossier_id)
        await self.packet_audience(meeting, meeting_resource, project, self.user_id)
        rows = await self.source_rows(packet.source_ids)
        if len(rows) != len(packet.source_ids):
            raise HTTPException(404, "材料权限或可用性已变更，请联系统筹员")

        watermark = self.watermark_service()
        mark = await watermark.watermark_identity(DOWNLOAD)
        mark = replace(mark, operation="离线包", issued_at=f"{mark.issued_at} / 包 {packet.id} / 第 {packet.claim_count + 1} 次")
        entries, materials = [], []
        total_original = total_output = 0
        for index, (item, resource) in enumerate(rows, 1):
            original = await watermark.delivery_source(resource.id, DOWNLOAD)
            total_original += original.byte_size
            if total_original > MAX_PACKET_BYTES:
                raise HTTPException(413, "源文件总量超过 20 MiB，请联系统筹员缩小范围")
            stored = await watermark.verified_file(original)
            content, media_type = await watermark.render_marked_copy(stored.content, original.media_type, mark)
            total_output += len(content)
            if total_output > MAX_PACKET_BYTES:
                raise HTTPException(413, "带水印副本总量超过 20 MiB，请联系统筹员缩小范围")
            name = f"材料-{index:02d}.{MEDIA_EXTENSIONS[media_type]}"
            entries.append((name, content))
            materials.append({"文件": name, "标题": resource.name, "档案版本": item.version_no, "档案版本编号": item.id, "sha256": sha256(content).hexdigest()})
        await self.packet_audience(meeting, meeting_resource, project, self.user_id)
        if len(await self.source_rows(packet.source_ids)) != len(rows):
            raise HTTPException(404, "材料权限或可用性已变更，请联系统筹员")
        for _, resource in rows:
            await watermark.delivery_source(resource.id, DOWNLOAD, locked=True)
            self.audit(DOWNLOAD, resource.id, mode="offline_packet", packet_id=packet.id, trace=mark.trace)
        deadline = await self.packet_deadline(packet.expires_at, self.user_id, meeting_resource, project, rows)
        if deadline <= utcnow():
            raise HTTPException(409, "材料包领取授权已过期")
        manifest = {
            "材料包编号": packet.id,
            "领取次数": packet.claim_count + 1,
            "会议": meeting_resource.name,
            "冻结版本编号": dossier.id,
            "冻结版本修订": dossier.revision,
            "领取人": mark.recipient,
            "用途": packet.reason,
            "有效期至": deadline.replace(tzinfo=UTC).isoformat(),
            "水印追踪码": mark.trace,
            "材料": materials,
        }
        encrypted = await asyncio.to_thread(encrypt_packet, entries, manifest, key)
        self.check_packet_active(packet)
        await self.packet_audience(meeting, meeting_resource, project, self.user_id)
        if len(await self.source_rows(packet.source_ids)) != len(rows):
            raise HTTPException(404, "材料权限或可用性已变更，请联系统筹员")
        if await self.packet_deadline(packet.expires_at, self.user_id, meeting_resource, project, rows) < deadline or deadline <= utcnow():
            raise HTTPException(409, "领取授权期限已变更，请重新领取")
        packet.expires_at = deadline
        packet.claim_count += 1
        packet.last_claimed_at = utcnow()
        self.audit("meeting.packet.claim", meeting.id, packet_id=packet.id, claim=packet.claim_count, trace=mark.trace, sha256=sha256(encrypted).hexdigest())
        return encrypted
