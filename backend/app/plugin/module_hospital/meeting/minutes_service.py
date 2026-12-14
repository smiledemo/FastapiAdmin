"""Meeting minutes with human confirmation and a controlled archive handoff."""

from hashlib import sha256
from textwrap import wrap
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from ..access import MEETING_MANAGE, MEETING_TRANSCRIBE, utcnow
from ..archive.custody import hospital_date
from ..archive.extraction import ArchiveExtractionService
from ..archive.extraction_schema import ExtractionInput
from ..archive.model import ArchiveUpload
from ..archive.schema import ArchiveVersionInput, UploadInput
from ..archive.service import digest
from ..operations.telemetry import observe
from ..service import public
from .minutes_ai import configured_model, suggest_from_transcript
from .minutes_model import MinutesSuggestion, MinutesVersion
from .minutes_schema import MAX_SOURCE_CHARS, MINUTES_PROMPT_VERSION, MinutesBody
from .service import PAGE_SIZE
from .speech_model import TranscriptVersion
from .speech_service import MeetingSpeechService


class MeetingMinutesService(MeetingSpeechService):
    def minutes(self, meeting_id):
        return select(MinutesVersion).where(MinutesVersion.tenant_id == self.tenant_id, MinutesVersion.meeting_id == meeting_id)

    def suggestions(self, meeting_id):
        return select(MinutesSuggestion).where(MinutesSuggestion.tenant_id == self.tenant_id, MinutesSuggestion.meeting_id == meeting_id)

    @staticmethod
    def require_open(meeting):
        if meeting.status not in {"in_progress", "completed"}:
            raise HTTPException(409, "会议开始后可编写纪要")

    async def select_source(self, meeting_id, selection):
        recording = await self.recording(meeting_id, selection.recording_id)
        self.ready(recording)
        transcript = await self.scoped(TranscriptVersion, selection.transcript_id, TranscriptVersion.recording_id == recording.id)
        selected = transcript.segments[selection.start : selection.start + selection.count]
        if not selected or sum(len(segment["text"]) for segment in selected) > MAX_SOURCE_CHARS:
            raise HTTPException(422, "请选择有正文的转写范围，正文最多 16000 字")
        return selected

    async def transcript_origin(self, meeting_id, transcript_id, *, lock=False):
        if transcript_id is None:
            return None
        transcript = await self.scoped(TranscriptVersion, transcript_id)
        recording = await self.recording(meeting_id, transcript.recording_id, lock=lock)
        self.ready(recording)
        return recording.id

    @staticmethod
    def citations(selected):
        return [{key: segment[key] for key in ("index", "start_ms", "end_ms")} for segment in selected]

    @staticmethod
    def text_bytes(minute):
        body = minute.body
        confirmed = public(minute, "confirmed_at")["confirmed_at"]
        lines = [" ".join(body["title"].split()), f"会议 #{minute.meeting_id} · 纪要第 {minute.number} 版", f"确认人 #{minute.confirmed_by} · {confirmed}", "", "会议摘要"]
        lines.extend(wrap(" ".join(body["summary"].split()), width=500))
        if body["decisions"]:
            lines.extend(["", "会议决定", *(f"{index}. {' '.join(item.split())}" for index, item in enumerate(body["decisions"], 1))])
        return ("\n".join(lines) + "\n").encode()

    async def archive_view(self, minute):
        if not minute.archive_version_id:
            return None
        try:
            version = await self.version(minute.archive_version_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            return None
        original = version["original"]
        if original and original["sha256"] != minute.archive_sha256:
            state = "conflict"
        elif not original:
            state = "preparing"
        else:
            state = version["workflow_state"]
        return {"id": version["id"], "status": state, "title": version["title"]}

    async def minutes_view(self, row, *, include_body=False):
        result = dict(public(row, "id", "number", "parent_id", "created_at", "confirmed_at", "confirmed_by"), archive=await self.archive_view(row))
        if include_body:
            recording_id = None
            try:
                recording_id = await self.transcript_origin(row.meeting_id, row.transcript_id)
            except HTTPException as exc:
                if exc.status_code not in {404, 409}:
                    raise
            if row.confirmed_at or not row.transcript_id or recording_id:
                result["body"] = row.body
            result["source"] = {"recording_id": recording_id, "transcript_id": row.transcript_id, "segments": row.source} if recording_id else None
            if recording_id and row.suggestion_id:
                suggestion = await self.db.scalar(self.suggestions(row.meeting_id).where(MinutesSuggestion.id == row.suggestion_id))
                result["suggestion"] = public(suggestion, "id", "model", "prompt_version", "created_at") if suggestion else None
            result["confirmation_note"] = row.confirmation_note
            result["can_prepare_archive"] = bool(row.confirmed_at and not row.archive_version_id)
            result["can_complete_archive"] = row.archive_created_by == self.user_id and result["archive"] is not None and result["archive"]["status"] == "preparing"
        return result

    async def list_minutes(self, meeting_id, offset):
        meeting, resource = await self.meeting(meeting_id)
        manages = await self.authorize(MEETING_MANAGE, resource.id)
        query = self.minutes(meeting.id)
        if not manages:
            query = query.where(MinutesVersion.confirmed_at.is_not(None), MinutesVersion.archive_version_id.is_not(None))
        rows = list(await self.db.scalars(query.order_by(MinutesVersion.number.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        items = [await self.minutes_view(row) for row in rows[:PAGE_SIZE]]
        if not manages:
            items = [row for row in items if row["archive"] and row["archive"]["status"] in {"published", "archived"}]
        return {
            "items": items,
            "has_more": len(rows) > PAGE_SIZE,
            "can_edit": manages and meeting.status in {"in_progress", "completed"},
            "can_confirm": manages and meeting.status == "completed",
            "can_select_source": manages and await self.authorize(MEETING_TRANSCRIBE, resource.id),
            "can_suggest": manages and resource.classification == 0 and configured_model() is not None and await self.authorize(MEETING_TRANSCRIBE, resource.id),
        }

    async def get_minutes(self, meeting_id, minute_id):
        await self.meeting(meeting_id, MEETING_MANAGE)
        return await self.minutes_view(await self.scoped(MinutesVersion, minute_id, MinutesVersion.meeting_id == meeting_id), include_body=True)

    async def suggestion_view(self, meeting_id, row):
        recording_id = await self.transcript_origin(meeting_id, row.transcript_id)
        return dict(
            public(row, "id", "model", "prompt_version", "created_at"),
            body=public(row, "title", "summary", "decisions"),
            source={"recording_id": recording_id, "transcript_id": row.transcript_id, "segments": row.source},
        )

    async def suggest(self, meeting_id, data, key):
        meeting, resource = await self.meeting(meeting_id, MEETING_MANAGE)
        self.require_open(meeting)
        model_spec = configured_model()
        if resource.classification != 0 or model_spec is None:
            raise HTTPException(409, "当前会议可使用人工纪要，请核对摘要模型配置和会议密级")
        fingerprint = digest(data.model_dump(mode="json"))
        prior_query = self.suggestions(meeting_id).where(MinutesSuggestion.created_by == self.user_id, MinutesSuggestion.request_key == key)
        prior = await self.db.scalar(prior_query)
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他摘要范围")
            return await self.suggestion_view(meeting_id, prior)
        selected = await self.select_source(meeting_id, data)
        try:
            with observe("minutes_model"):
                proposed = await suggest_from_transcript(model_spec, selected)
        except Exception as exc:
            raise HTTPException(503, "摘要服务暂不可用，可继续编写人工纪要") from exc
        meeting, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        self.require_open(meeting)
        await self.transcript_origin(meeting_id, data.transcript_id, lock=True)
        if resource.classification != 0:
            raise HTTPException(409, "会议密级已变化")
        prior = await self.db.scalar(prior_query)
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他摘要范围")
            return await self.suggestion_view(meeting_id, prior)
        row = MinutesSuggestion(
            tenant_id=self.tenant_id,
            meeting_id=meeting_id,
            transcript_id=data.transcript_id,
            source=self.citations(selected),
            title=proposed.title,
            summary=proposed.summary,
            decisions=proposed.decisions,
            model=model_spec,
            prompt_version=MINUTES_PROMPT_VERSION,
            created_at=utcnow(),
            created_by=self.user_id,
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("meeting.minutes.suggest", meeting_id, suggestion_id=row.id, transcript_id=row.transcript_id, model=model_spec)
        return await self.suggestion_view(meeting_id, row)

    async def save_minutes(self, meeting_id, data, key):
        meeting, _ = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        self.require_open(meeting)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            self.minutes(meeting_id).where(
                MinutesVersion.created_by == self.user_id,
                MinutesVersion.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一份纪要")
            return await self.minutes_view(prior, include_body=True)
        base = await self.db.scalar(self.minutes(meeting_id).order_by(MinutesVersion.number.desc()).limit(1))
        if data.base_id != (base.id if base else None):
            raise HTTPException(409, "请以最新纪要版本为基础保存")
        transcript_id, source = None, []
        if data.source:
            transcript_id, source = data.source.transcript_id, self.citations(await self.select_source(meeting_id, data.source))
        if data.suggestion_id:
            suggestion = await self.scoped(MinutesSuggestion, data.suggestion_id, MinutesSuggestion.meeting_id == meeting_id)
            await self.transcript_origin(meeting_id, suggestion.transcript_id)
            transcript_id, source = suggestion.transcript_id, suggestion.source
        row = MinutesVersion(
            tenant_id=self.tenant_id,
            meeting_id=meeting_id,
            parent_id=base.id if base else None,
            number=base.number + 1 if base else 1,
            transcript_id=transcript_id,
            suggestion_id=data.suggestion_id,
            source=source,
            body=MinutesBody.model_validate(data.model_dump(include={"title", "summary", "decisions"})).model_dump(),
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("meeting.minutes.save", meeting_id, minutes_id=row.id, number=row.number, suggestion_id=row.suggestion_id)
        return await self.minutes_view(row, include_body=True)

    async def confirm_minutes(self, meeting_id, minute_id, data):
        meeting, _ = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        if meeting.status != "completed":
            raise HTTPException(409, "会议结束后可确认纪要")
        row = await self.scoped(MinutesVersion, minute_id, MinutesVersion.meeting_id == meeting_id)
        if row.confirmed_at:
            return await self.minutes_view(row, include_body=True)
        latest = await self.db.scalar(self.minutes(meeting_id).with_only_columns(MinutesVersion.id).order_by(MinutesVersion.number.desc()).limit(1))
        if latest != row.id:
            raise HTTPException(409, "仅最新纪要草稿可确认")
        await self.transcript_origin(meeting_id, row.transcript_id, lock=True)
        row.confirmed_at, row.confirmed_by, row.confirmation_note = utcnow(), self.user_id, data.reason
        self.audit("meeting.minutes.confirm", meeting_id, minutes_id=row.id, number=row.number, reason=data.reason)
        return await self.minutes_view(row, include_body=True)

    async def prepare_minutes_archive(self, meeting_id, minute_id, data):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        row = await self.scoped(MinutesVersion, minute_id, MinutesVersion.meeting_id == meeting_id)
        if row.confirmed_at is None:
            raise HTTPException(409, "请先人工确认纪要")
        if row.archive_version_id:
            return await self.minutes_view(row, include_body=True)
        suffix = f"（纪要第{row.number}版）"
        version = await self.create_version(
            ArchiveVersionInput(
                title=row.body["title"][: 150 - len(suffix)] + suffix,
                directory_id=data.directory_id,
                category_id=data.category_id,
                owner_dept_id=resource.owner_dept_id,
                campus_ids=[resource.campus_id] if resource.campus_id else [],
                classification=resource.classification,
                formed_on=hospital_date(row.confirmed_at),
                responsible_user_id=self.user_id,
            ),
            "minutes-version:" + uuid4().hex,
        )
        if not await self.authorize("archive:view", version.resource_id):
            raise HTTPException(403, "缺少目标档案查看权限")
        text = self.text_bytes(row)
        row.archive_sha256 = sha256(text).hexdigest()
        upload = await self.begin_upload(version.resource_id, UploadInput(sha256=row.archive_sha256, byte_size=len(text), media_type="text/plain"), "minutes-upload:" + uuid4().hex)
        row.archive_version_id, row.archive_upload_token, row.archive_created_by = version.id, upload.token, self.user_id
        self.audit("meeting.minutes.archive.prepare", meeting_id, minutes_id=row.id, archive_version_id=version.id)
        return await self.minutes_view(row, include_body=True)

    async def complete_minutes_archive(self, meeting_id, minute_id):
        await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        row = await self.scoped(MinutesVersion, minute_id, MinutesVersion.meeting_id == meeting_id)
        if row.archive_version_id is None or row.archive_created_by != self.user_id:
            raise HTTPException(404, "未找到本人建立的纪要档案")
        version = await self.version(row.archive_version_id)
        original = version["original"]
        if original is not None and original["sha256"] != row.archive_sha256:
            raise HTTPException(409, "档案原件与已确认纪要不符")
        if original is None:
            text = self.text_bytes(row)
            if sha256(text).hexdigest() != row.archive_sha256:
                raise HTTPException(409, "档案原件生成内容已变化")
            staged = await self.db.scalar(
                select(ArchiveUpload).where(
                    ArchiveUpload.tenant_id == self.tenant_id,
                    ArchiveUpload.resource_id == version["resource_id"],
                    ArchiveUpload.user_id == self.user_id,
                    ArchiveUpload.token == row.archive_upload_token,
                )
            )
            if staged is None or staged.expires_at <= utcnow():
                upload = await self.begin_upload(
                    version["resource_id"],
                    UploadInput(sha256=row.archive_sha256, byte_size=len(text), media_type="text/plain"),
                    "minutes-upload:" + uuid4().hex,
                )
                row.archive_upload_token = upload.token
                return await self.minutes_view(row, include_body=True)

            # The prepared upload persists independently so retries use one object key.
            async def content():
                yield text

            await self.put_upload(version["resource_id"], row.archive_upload_token, content())
            await self.confirm_upload(version["resource_id"], row.archive_upload_token)
            await ArchiveExtractionService(self.db, self.tenant_id, self.user_id, self.storage).start(version["resource_id"], ExtractionInput())
            self.audit("meeting.minutes.archive.attach", meeting_id, minutes_id=row.id, archive_version_id=row.archive_version_id)
        return await self.minutes_view(row, include_body=True)
