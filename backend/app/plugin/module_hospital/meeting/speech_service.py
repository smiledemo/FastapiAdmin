"""Authorized audio storage and append-only transcription revisions."""

from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.config.setting import settings

from ..access import MEETING_TRANSCRIBE, utcnow
from ..archive.files import read_upload, verify
from ..archive.service import digest
from ..service import public
from .model import MeetingRecord
from .service import PAGE_SIZE, MeetingService
from .speech_adapter import configured_adapter
from .speech_model import MeetingRecording, SpeechJob, TranscriptVersion
from .speech_schema import MAX_AUDIO_BYTES, MAX_TRANSCRIPT_CHARS

UPLOAD_LIFETIME = timedelta(days=1)


def audio_header(content, media_type):
    if media_type == "audio/wav":
        return content[:4] == b"RIFF" and content[8:12] == b"WAVE"
    if media_type == "audio/mp4":
        return len(content) >= 12 and content[4:8] == b"ftyp"
    if media_type == "audio/mpeg":
        return content.startswith(b"ID3") or len(content) >= 4 and content[0] == 255 and content[1] & 224 == 224
    return content.startswith({"audio/webm": bytes.fromhex("1a45dfa3"), "audio/ogg": b"OggS"}[media_type])


class MeetingSpeechService(MeetingService):
    async def speech_meeting(self, meeting_id, *, lock=False):
        row, _ = await self.meeting(meeting_id, MEETING_TRANSCRIBE, lock=lock)
        return row

    async def recording(self, meeting_id, recording_id, *, lock=False):
        await self.speech_meeting(meeting_id)
        query = select(MeetingRecording).where(
            MeetingRecording.tenant_id == self.tenant_id,
            MeetingRecording.meeting_id == meeting_id,
            MeetingRecording.id == recording_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "未找到可访问的会议录音")
        if lock:
            await self.speech_meeting(meeting_id)
        return row

    @staticmethod
    def author_upload(row, user_id):
        if row.created_by != user_id:
            raise HTTPException(404, "未找到可上传的录音")
        if row.status == "expired" or row.expires_at <= utcnow():
            raise HTTPException(409, "录音上传已过期")

    @staticmethod
    def ready(row):
        if row.status != "ready" or row.expires_at <= utcnow():
            raise HTTPException(409, "录音尚未上传完成或已到留存期限")

    @staticmethod
    def recording_view(row):
        result = public(row, "id", "record_id", "title", "media_type", "byte_size", "status", "revision", "retention_days", "expires_at", "created_at", "received_at")
        if row.expires_at <= utcnow():
            result["status"] = "expired"
        return result

    async def list_recordings(self, meeting_id, offset):
        meeting = await self.speech_meeting(meeting_id)
        rows = list(
            await self.db.scalars(
                select(MeetingRecording)
                .where(
                    MeetingRecording.tenant_id == self.tenant_id,
                    MeetingRecording.meeting_id == meeting_id,
                )
                .order_by(MeetingRecording.id.desc())
                .offset(offset)
                .limit(PAGE_SIZE + 1)
            )
        )
        return {
            "items": [dict(self.recording_view(row), can_upload=row.created_by == self.user_id and row.status == "uploading" and row.expires_at > utcnow()) for row in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
            "max_audio_bytes": MAX_AUDIO_BYTES,
            "retention_days": settings.HOSPITAL_SPEECH_RETENTION_DAYS,
            "can_add": meeting.status in {"in_progress", "completed"},
            "speech_available": configured_adapter() is not None,
        }

    async def begin_recording(self, meeting_id, data, key):
        meeting = await self.speech_meeting(meeting_id, lock=True)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(MeetingRecording).where(
                MeetingRecording.tenant_id == self.tenant_id,
                MeetingRecording.meeting_id == meeting.id,
                MeetingRecording.created_by == self.user_id,
                MeetingRecording.request_key == key,
            )
        )
        if prior is not None:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一份录音")
            return self.recording_view(prior)
        if meeting.status not in {"in_progress", "completed"}:
            raise HTTPException(409, "会议开始后可登记录音")
        if data.record_id:
            await self.scoped(MeetingRecord, data.record_id, MeetingRecord.meeting_id == meeting.id)
        retention = data.retention_days or settings.HOSPITAL_SPEECH_RETENTION_DAYS
        if retention > settings.HOSPITAL_SPEECH_RETENTION_DAYS:
            raise HTTPException(422, "录音留存天数超过当前配置")
        now = utcnow()
        row = MeetingRecording(
            tenant_id=self.tenant_id,
            meeting_id=meeting.id,
            title=data.title,
            record_id=data.record_id,
            media_type=data.media_type,
            byte_size=data.byte_size,
            sha256=data.sha256,
            bucket=self.storage.bucket,
            object_key=f"tenants/{self.tenant_id}/meeting-recordings/{uuid4().hex}",
            status="uploading",
            revision=0,
            retention_days=retention,
            expires_at=now + UPLOAD_LIFETIME,
            created_by=self.user_id,
            created_at=now,
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("meeting.recording.begin", meeting.id, recording_id=row.id)
        return self.recording_view(row)

    def require_bucket(self, row):
        if row.bucket != self.storage.bucket:
            raise HTTPException(503, "录音存储配置已变化")

    async def put_audio(self, meeting_id, recording_id, chunks):
        row = await self.recording(meeting_id, recording_id)
        self.author_upload(row, self.user_id)
        if row.status == "ready":
            return
        if row.byte_size > MAX_AUDIO_BYTES:
            raise HTTPException(413, "录音超过允许大小")
        content = await read_upload(chunks, row)
        if not audio_header(content, row.media_type):
            raise HTTPException(422, "文件头与声明的音频格式不一致")
        row = await self.recording(meeting_id, recording_id, lock=True)
        self.author_upload(row, self.user_id)
        if row.status == "ready":
            return
        self.require_bucket(row)
        stored = await self.storage.read(row.object_key, limit=row.byte_size, version_id=row.storage_version)
        if stored is not None:
            verify(stored.content, row, status=409)
            row.storage_version = stored.version_id
        else:
            row.storage_version = await self.storage.write(row.object_key, content, row.media_type)

    async def stored_audio(self, row):
        self.require_bucket(row)
        if row.byte_size > MAX_AUDIO_BYTES:
            raise HTTPException(413, "录音超过允许大小")
        stored = await self.storage.read(row.object_key, limit=row.byte_size, version_id=row.storage_version)
        if stored is None or (row.storage_version is not None and row.storage_version != stored.version_id):
            raise HTTPException(409, "录音未上传或暂不可读取")
        verify(stored.content, row, status=409)
        return stored

    async def confirm_audio(self, meeting_id, recording_id):
        row = await self.recording(meeting_id, recording_id, lock=True)
        self.author_upload(row, self.user_id)
        if row.status == "ready":
            return self.recording_view(row)
        stored = await self.stored_audio(row)
        if not audio_header(stored.content, row.media_type):
            raise HTTPException(422, "录音格式不符")
        self.author_upload(row, self.user_id)
        await self.speech_meeting(meeting_id)
        row.storage_version, row.status = stored.version_id, "ready"
        row.received_at = utcnow()
        row.expires_at = row.received_at + timedelta(days=row.retention_days)
        row.revision += 1
        self.audit("meeting.recording.receive", meeting_id, recording_id=row.id, byte_size=row.byte_size)
        return self.recording_view(row)

    async def play(self, meeting_id, recording_id):
        row = await self.recording(meeting_id, recording_id)
        self.ready(row)
        stored = await self.stored_audio(row)
        row = await self.recording(meeting_id, recording_id, lock=True)
        self.ready(row)
        self.audit("meeting.recording.play", meeting_id, recording_id=row.id)
        return stored.content, row.media_type

    def jobs(self, recording_id):
        return select(SpeechJob).where(SpeechJob.tenant_id == self.tenant_id, SpeechJob.recording_id == recording_id)

    def transcripts(self, recording_id):
        return select(TranscriptVersion).where(
            TranscriptVersion.tenant_id == self.tenant_id,
            TranscriptVersion.recording_id == recording_id,
        )

    @staticmethod
    def job_view(row):
        return public(row, "id", "status", "attempts", "language", "provider", "model", "model_version", "external_id", "error_code", "requested_at", "updated_at")

    @staticmethod
    def version_view(row):
        return public(row, "id", "number", "job_id", "parent_id", "reason", "segment_count", "created_at", "created_by")

    async def queue_job(self, meeting_id, recording_id, data, key):
        row = await self.recording(meeting_id, recording_id, lock=True)
        self.ready(row)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(self.jobs(row.id).where(SpeechJob.requested_by == self.user_id, SpeechJob.request_key == key))
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一组转写参数")
            return self.job_view(prior)
        if await self.db.scalar(self.jobs(row.id).with_only_columns(SpeechJob.id).where(SpeechJob.status.in_(("queued", "running"))).limit(1)):
            raise HTTPException(409, "本录音已有进行中的转写任务")
        adapter = configured_adapter()
        if adapter is None:
            raise HTTPException(503, "会议转写服务尚未配置，可继续调阅录音")
        profile = adapter.profile
        now = utcnow()
        job = SpeechJob(
            tenant_id=self.tenant_id,
            recording_id=row.id,
            requested_by=self.user_id,
            requested_at=now,
            updated_at=now,
            provider=profile.provider,
            model=profile.model,
            model_version=profile.version,
            language=data.language,
            hotwords=data.hotwords,
            status="queued",
            attempts=0,
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(job)
        await self.flush()
        self.audit("meeting.speech.queue", meeting_id, recording_id=row.id, job_id=job.id)
        return self.job_view(job)

    async def history(self, meeting_id, recording_id, offset):
        row = await self.recording(meeting_id, recording_id)
        self.ready(row)
        jobs = list(await self.db.scalars(self.jobs(row.id).order_by(SpeechJob.id.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        versions = list(await self.db.scalars(self.transcripts(row.id).order_by(TranscriptVersion.number.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return {
            "jobs": [self.job_view(job) for job in jobs[:PAGE_SIZE]],
            "versions": [self.version_view(version) for version in versions[:PAGE_SIZE]],
            "has_more": len(jobs) > PAGE_SIZE or len(versions) > PAGE_SIZE,
        }

    async def read_version(self, meeting_id, recording_id, version_id, offset):
        row = await self.recording(meeting_id, recording_id)
        self.ready(row)
        version = await self.scoped(TranscriptVersion, version_id, TranscriptVersion.recording_id == row.id)
        job = await self.scoped(SpeechJob, version.job_id, SpeechJob.recording_id == row.id)
        return {
            **self.version_view(version),
            "job": self.job_view(job),
            "hotwords": job.hotwords,
            "segments": version.segments[offset : offset + PAGE_SIZE],
            "has_more": len(version.segments) > offset + PAGE_SIZE,
        }

    async def latest_version(self, recording_id):
        return await self.db.scalar(self.transcripts(recording_id).order_by(TranscriptVersion.number.desc()).limit(1))

    async def revise_transcript(self, meeting_id, recording_id, data, key):
        row = await self.recording(meeting_id, recording_id, lock=True)
        self.ready(row)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            self.transcripts(row.id).where(
                TranscriptVersion.created_by == self.user_id,
                TranscriptVersion.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一份校对")
            return self.version_view(prior)
        base = await self.latest_version(row.id)
        if base is None or base.id != data.base_id:
            raise HTTPException(409, "校对所用版本已变化，请加载最新版本")
        segments = [dict(segment) for segment in base.segments]
        for edit in data.edits:
            if edit.index >= len(segments):
                raise HTTPException(422, "校对包含不存在的段落")
            segments[edit.index].update(text=edit.text, speaker=edit.speaker)
        if sum(len(segment["text"]) for segment in segments) > MAX_TRANSCRIPT_CHARS:
            raise HTTPException(422, "转写正文超过允许大小")
        version = TranscriptVersion(
            tenant_id=self.tenant_id,
            recording_id=row.id,
            job_id=base.job_id,
            parent_id=base.id,
            number=base.number + 1,
            segments=segments,
            segment_count=len(segments),
            reason=data.reason,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(version)
        await self.flush()
        self.audit("meeting.speech.revise", meeting_id, recording_id=row.id, version_id=version.id, segments=len(data.edits))
        return self.version_view(version)
