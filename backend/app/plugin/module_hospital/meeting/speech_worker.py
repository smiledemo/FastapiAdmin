"""Claim durable speech jobs and expire recording contents in the worker."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import ProgrammingError

from app.core.database import async_db_session
from app.core.logger import logger

from ..access import utcnow
from ..archive.storage import S3Storage
from .minutes_model import MinutesSuggestion, MinutesVersion
from .speech_adapter import SpeechError, SpeechProfile, configured_adapter
from .speech_model import MeetingRecording, SpeechJob, TranscriptVersion
from .speech_service import MeetingSpeechService

LEASE = timedelta(minutes=8)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Claim:
    job_id: int
    tenant_id: int
    user_id: int
    meeting_id: int
    recording_id: int
    token: str
    profile: SpeechProfile
    language: str
    hotwords: list[str]


async def claim_job(sessions):
    async with sessions.begin() as db:
        now = utcnow()
        pair = (
            await db.execute(
                select(SpeechJob, MeetingRecording.meeting_id)
                .join(
                    MeetingRecording,
                    and_(
                        SpeechJob.tenant_id == MeetingRecording.tenant_id,
                        SpeechJob.recording_id == MeetingRecording.id,
                    ),
                )
                .where(
                    MeetingRecording.status == "ready",
                    MeetingRecording.expires_at > now,
                    or_(SpeechJob.status == "queued", and_(SpeechJob.status == "running", SpeechJob.lease_until <= now)),
                )
                .order_by(SpeechJob.updated_at, SpeechJob.id)
                .limit(1)
                .with_for_update(of=SpeechJob, skip_locked=True)
            )
        ).one_or_none()
        if pair is None:
            return None
        job, meeting_id = pair
        job.updated_at = now
        if job.attempts >= MAX_ATTEMPTS:
            job.status, job.error_code = "failed", "worker_interrupted"
            job.lease_token = job.lease_until = None
            return None
        job.status = "running"
        job.attempts += 1
        job.lease_token = uuid4().hex
        job.lease_until = now + LEASE
        return Claim(
            job.id,
            job.tenant_id,
            job.requested_by,
            meeting_id,
            job.recording_id,
            job.lease_token,
            SpeechProfile(job.provider, job.model, job.model_version),
            job.language,
            job.hotwords,
        )


def claimed_job(claim):
    return select(SpeechJob).where(
        SpeechJob.id == claim.job_id,
        SpeechJob.tenant_id == claim.tenant_id,
        SpeechJob.status == "running",
        SpeechJob.lease_token == claim.token,
        SpeechJob.lease_until > utcnow(),
    )


async def finish(sessions, storage, claim, result, error):
    async with sessions.begin() as db:
        service = MeetingSpeechService(db, claim.tenant_id, claim.user_id, storage)
        recording = None
        if result is not None:
            try:
                recording = await service.recording(claim.meeting_id, claim.recording_id, lock=True)
                service.ready(recording)
            except HTTPException:
                result, error = None, "access_changed"
        job = await db.scalar(claimed_job(claim).with_for_update().execution_options(populate_existing=True))
        if job is None:
            return
        job.status = "ready" if result is not None else "failed"
        job.error_code = error
        job.updated_at = utcnow()
        job.lease_token = job.lease_until = None
        if result is not None:
            latest = await service.latest_version(recording.id)
            db.add(
                TranscriptVersion(
                    tenant_id=claim.tenant_id,
                    recording_id=recording.id,
                    job_id=job.id,
                    number=latest.number + 1 if latest else 1,
                    segments=result.segments,
                    segment_count=len(result.segments),
                    created_by=claim.user_id,
                    created_at=utcnow(),
                )
            )
            job.external_id = result.external_id
        service.audit("meeting.speech.finish", claim.meeting_id, recording_id=claim.recording_id, job_id=job.id, status=job.status, error_code=error)


async def process_job(sessions, storage, claim, *, adapter=None):
    adapter = adapter or configured_adapter()
    if adapter is None or adapter.profile != claim.profile:
        await finish(sessions, storage, claim, None, "configuration_changed")
        return
    issue = result = None
    try:
        async with sessions.begin() as db:
            service = MeetingSpeechService(db, claim.tenant_id, claim.user_id, storage)
            row = await service.recording(claim.meeting_id, claim.recording_id)
            service.ready(row)
            stored = await service.stored_audio(row)
            await service.speech_meeting(claim.meeting_id)
            service.ready(row)
            if not await db.scalar(claimed_job(claim).with_only_columns(SpeechJob.id)):
                return
            media_type = row.media_type
    except HTTPException as exc:
        issue = "access_changed" if exc.status_code == 404 else "recording_unavailable"
    else:
        try:
            result = await adapter.transcribe(stored.content, media_type, claim.language, claim.hotwords)
        except SpeechError as exc:
            issue = str(exc)
        except Exception as exc:
            logger.warning("会议转写任务 {} 失败 ({})", claim.job_id, type(exc).__name__)
            issue = "recognition_failed"
    await finish(sessions, storage, claim, result, issue)


async def purge_one(sessions, storage):
    async with sessions.begin() as db:
        row = await db.scalar(
            select(MeetingRecording)
            .where(MeetingRecording.status != "expired", MeetingRecording.expires_at <= utcnow())
            .order_by(MeetingRecording.expires_at, MeetingRecording.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return False
        service = MeetingSpeechService(db, row.tenant_id, row.created_by, storage)
        service.require_bucket(row)
        await storage.remove(row.object_key, version_id=row.storage_version)
        row.status = "expired"
        row.revision += 1
        transcripts = select(TranscriptVersion.id).where(
            TranscriptVersion.tenant_id == row.tenant_id,
            TranscriptVersion.recording_id == row.id,
        )
        await db.execute(
            update(MinutesSuggestion)
            .where(
                MinutesSuggestion.tenant_id == row.tenant_id,
                MinutesSuggestion.transcript_id.in_(transcripts),
            )
            .values(title="", summary="", decisions=[])
        )
        await db.execute(
            update(MinutesVersion)
            .where(
                MinutesVersion.tenant_id == row.tenant_id,
                MinutesVersion.transcript_id.in_(transcripts),
                MinutesVersion.confirmed_at.is_(None),
            )
            .values(body={})
        )
        await db.execute(
            update(TranscriptVersion)
            .where(
                TranscriptVersion.tenant_id == row.tenant_id,
                TranscriptVersion.recording_id == row.id,
            )
            .values(segments=[], reason=None)
        )
        await db.execute(
            update(SpeechJob)
            .where(
                SpeechJob.tenant_id == row.tenant_id,
                SpeechJob.recording_id == row.id,
            )
            .values(status="expired", hotwords=[], external_id=None, lease_token=None, lease_until=None, updated_at=utcnow())
        )
        service.audit("meeting.recording.expire", row.meeting_id, recording_id=row.id)
        return True


async def meeting_speech_loop():
    storage = S3Storage()
    while True:
        try:
            await purge_one(async_db_session, storage)
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("会议录音清理暂不可用 ({})", type(exc.orig).__name__)
        except Exception as exc:
            logger.warning("会议录音清理暂不可用 ({})", type(exc).__name__)
        try:
            claim = await claim_job(async_db_session)
            if claim is not None:
                await process_job(async_db_session, storage, claim)
                continue
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("会议转写队列暂不可用 ({})", type(exc.orig).__name__)
        except Exception as exc:
            logger.warning("会议转写队列暂不可用 ({})", type(exc).__name__)
        await asyncio.sleep(5)
