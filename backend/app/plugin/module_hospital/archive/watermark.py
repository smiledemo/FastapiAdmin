import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.api.v1.module_system.dept.model import DeptModel
from app.core.logger import logger

from ..access import utcnow
from ..model import Appointment
from .files import MEDIA_SIGNATURES, PREVIEW, ArchiveFileService
from .watermark_render import Watermark, render_watermarked

RENDER_SLOTS = asyncio.Semaphore(2)


class ArchiveWatermarkService(ArchiveFileService):
    async def watermark_identity(self, action):
        now = utcnow()
        user = await self.user(self.user_id)
        department = await self.db.scalar(
            select(DeptModel.name)
            .join(Appointment, and_(Appointment.dept_id == DeptModel.id, Appointment.tenant_id == DeptModel.tenant_id))
            .where(
                Appointment.tenant_id == self.tenant_id,
                Appointment.user_id == self.user_id,
                Appointment.revoked_at.is_(None),
                Appointment.starts_at <= now,
                or_(Appointment.ends_at.is_(None), Appointment.ends_at > now),
                DeptModel.status == 0,
                DeptModel.is_deleted.is_(False),
            )
            .order_by(Appointment.is_primary.desc(), Appointment.starts_at.desc(), Appointment.id.desc())
            .limit(1)
        )
        if not department and user.dept_id:
            department = await self.db.scalar(
                select(DeptModel.name).where(
                    DeptModel.id == user.dept_id,
                    DeptModel.tenant_id == self.tenant_id,
                    DeptModel.status == 0,
                    DeptModel.is_deleted.is_(False),
                )
            )
        issued = now.replace(tzinfo=UTC).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S %z")
        return Watermark(
            f"{user.name or user.username} ({user.username})",
            department or "未设置科室",
            issued,
            uuid4().hex,
            "预览" if action == PREVIEW else "下载",
        )

    async def deliver_watermarked(self, resource_id, action, *, purpose=None):
        original = await self.delivery_source(resource_id, action)
        stored = await self.verified_file(original)
        await self.delivery_source(resource_id, action)
        mark = await self.watermark_identity(action)
        content, media_type = await self.render_marked_copy(stored.content, original.media_type, mark)

        # Each request gets a new trace. Previously rendered copies are never reused as a fallback.
        rendition = await self.register_rendition(
            resource_id,
            action,
            content,
            media_type,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        await self.delivery_source(resource_id, action, locked=True)
        self.audit(
            action,
            resource_id,
            mode="watermarked",
            trace=mark.trace,
            original_id=original.id,
            rendition_id=rendition,
            purpose=purpose,
            department=mark.department,
        )
        return content, media_type, mark.trace

    @staticmethod
    async def render_marked_copy(original_bytes, original_type, mark):
        try:
            async with asyncio.timeout(5):
                await RENDER_SLOTS.acquire()
        except TimeoutError as exc:
            raise HTTPException(503, "水印生成繁忙，请稍后重试") from exc
        try:
            task = asyncio.create_task(asyncio.to_thread(render_watermarked, original_bytes, original_type, mark))
            try:
                content, media_type = await asyncio.shield(task)
            except asyncio.CancelledError:
                await asyncio.gather(task, return_exceptions=True)
                raise
            except Exception as exc:
                logger.warning("档案水印生成失败 {} ({})", mark.trace, type(exc).__name__)
                raise HTTPException(409, "带水印副本生成失败，请重试或申请获取原格式") from exc
        finally:
            RENDER_SLOTS.release()

        signature = MEDIA_SIGNATURES.get(media_type)
        if signature is None or not content.startswith(signature):
            raise HTTPException(409, "带水印副本内容无效")
        return content, media_type
