import asyncio
import io
import os
import wave
from datetime import timedelta
from hashlib import sha256

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import archive_storage
from app.plugin.module_hospital.meeting.controller import MeetingRouter
from app.plugin.module_hospital.meeting.speech_adapter import HttpSpeechAdapter, SpeechError, SpeechProfile, normalize_segments
from app.plugin.module_hospital.meeting.speech_model import MeetingRecording, SpeechJob, TranscriptVersion
from app.plugin.module_hospital.meeting.speech_worker import claim_job, finish, process_job, purge_one
from app.plugin.module_hospital.model import Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def sample_wave():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(32000))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_speech_adapter_multipart_and_timestamps():
    async def remote(request):
        raw = await request.aread()
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        assert b'name="hotwords"' in raw and "医务处".encode() in raw and b'filename="recording.wav"' in raw
        return httpx.Response(
            200,
            json={
                "request_id": "speech-example",
                "segments": [
                    {"start_ms": 500, "end_ms": 900, "text": "记录完成", "speaker": 1},
                    {"start_ms": 50, "end_ms": 420, "text": "请核对材料"},
                ],
            },
        )

    adapter = HttpSpeechAdapter(SpeechProfile("funasr", "paraformer-zh", "fixture"), "https://sample.invalid/transcribe", "synthetic-key", httpx.MockTransport(remote))
    result = await adapter.transcribe(sample_wave(), "audio/wav", "zh", ["医务处"])
    assert result.external_id == "speech-example"
    assert result.segments == [
        {"index": 0, "start_ms": 50, "end_ms": 420, "text": "请核对材料", "speaker": None},
        {"index": 1, "start_ms": 500, "end_ms": 900, "text": "记录完成", "speaker": "1"},
    ]
    with pytest.raises(SpeechError, match="invalid_timestamps"):
        normalize_segments([{"start": 2, "end": 1, "text": "坏时间"}], milliseconds=False)
    with pytest.raises(SpeechError, match="no_speech"):
        normalize_segments([], milliseconds=False)


@pytest.mark.asyncio
async def test_recording_upload_worker_lease_correction_permissions_and_retention(tmp_path, monkeypatch):
    postgres = os.getenv("HOSPITAL_SPEECH_TEST_DATABASE_URL")
    engine = create_async_engine(postgres or f"sqlite+aiosqlite:///{tmp_path / 'speech.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    monkeypatch.setattr(settings, "HOSPITAL_SPEECH_URL", "")
    app = FastAPI()
    handle_exception(app)
    app.include_router(MeetingRouter, prefix="/hospital")
    storage = MemoryStorage()
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    try:
        async with engine.begin() as connection:
            prefixes = ("platform_", "sys_") if postgres else ("platform_", "sys_", "hospital_")
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(prefixes)]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "speech_admin", demo=True, passwords={})
            owner_dept = await db.scalar(select(Resource.owner_dept_id).where(Resource.tenant_id == tenant, Resource.key == "demo-cardio-v1"))
            outside = TenantModel(code="SPEECHOTHER", name="外院")
            db.add(outside)
            await db.flush()
            organizer, transcriber, attendee, outsider = [
                UserModel(tenant_id=tid, username=name, name=name, password="fixture")
                for tid, name in ((tenant, "speech_organizer"), (tenant, "speech_transcriber"), (tenant, "speech_attendee"), (outside.id, "speech_outsider"))
            ]
            db.add_all([organizer, transcriber, attendee, outsider])
            await db.flush()
            roles = {row.code: row.id for row in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            for user, role in ((organizer, "meeting_organizer"), (transcriber, "meeting_transcriber"), (attendee, "meeting_attendee")):
                grant = Grant(
                    tenant_id=tenant,
                    user_id=user.id,
                    role_id=roles[role],
                    scope="department",
                    scope_id=owner_dept,
                    starts_at=utcnow(),
                    effect="allow",
                    max_classification=1,
                    reason="语音测试",
                )
                db.add(grant)
                await db.flush()
                if user is transcriber:
                    transcriber_grant = grant.id
        organizer_auth, transcriber_auth, attendee_auth, outsider_auth = (store.headers(user, user.tenant_id) for user in (organizer, transcriber, attendee, outsider))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:

            async def call(method, path, auth=organizer_auth, *, key=None, status=200, **kwargs):
                headers = auth | ({"Idempotency-Key": key} if key else {})
                response = await client.request(method, "/hospital" + path, headers=headers, **kwargs)
                assert response.status_code == status, response.text
                if status == 200:
                    if response.headers["content-type"] == "audio/wav":
                        return response
                    assert response.headers["cache-control"] == "private, no-store"
                    return response.json()["data"]
                return None

            plan = {
                "title": "医疗质量现场会",
                "owner_dept_id": owner_dept,
                "location": "会议室",
                "starts_at": "2026-12-01T09:00:00+08:00",
                "ends_at": "2026-12-01T10:00:00+08:00",
                "agenda": [{"title": "核查", "minutes": 10}],
            }
            meeting = await call("POST", "/meetings", key="speech-meeting", json=plan)
            meeting_path = f"/meetings/{meeting['id']}"
            recordings = meeting_path + "/recordings"
            wav = sample_wave()
            metadata = {"title": "流程录音", "media_type": "audio/wav", "byte_size": len(wav), "sha256": sha256(wav).hexdigest(), "retention_days": 1}
            await call("POST", recordings, key="audio", json=metadata, status=409)
            await call(
                "PUT",
                meeting_path + "/roster",
                json={
                    "revision": 0,
                    "participants": [
                        {"user_id": transcriber.id},
                        {"user_id": attendee.id},
                    ],
                },
            )
            for revision, action in ((1, "schedule"), (2, "start")):
                await call("POST", meeting_path + "/actions", json={"revision": revision, "action": action, "reason": "会议开始"})
            record = await call("POST", meeting_path + "/records", key="field", json={"kind": "observation", "location": "会议室", "content": "记录检查"})
            assert (await call("GET", meeting_path, transcriber_auth))["can_access_recordings"]
            assert not (await call("GET", meeting_path, attendee_auth))["can_access_recordings"]
            async with sessions.begin() as db:
                deny = Grant(
                    tenant_id=tenant,
                    user_id=organizer.id,
                    role_id=roles["meeting_organizer"],
                    action="meeting:transcribe",
                    scope="resource",
                    scope_id=meeting["resource_id"],
                    starts_at=utcnow(),
                    effect="deny",
                    max_classification=1,
                    reason="暂时取消会议录音权限",
                )
                db.add(deny)
                await db.flush()
                deny_id = deny.id
            assert not (await call("GET", meeting_path))["can_access_recordings"]
            await call("GET", recordings, status=404)
            async with sessions.begin() as db:
                deny = await db.get(Grant, deny_id)
                deny.revoked_at = utcnow()
            await call("GET", recordings, outsider_auth, status=404)
            await call("GET", recordings, attendee_auth, status=404)
            await call("POST", recordings, key="audio", json=dict(metadata, record_id=999999), status=404)
            metadata["record_id"] = record["id"]
            initial = await call("POST", recordings, key="audio", json=metadata)
            assert initial == await call("POST", recordings, key="audio", json=metadata)
            assert initial["record_id"] == record["id"]
            assert (await call("GET", recordings))["items"][0]["can_upload"]
            path = recordings + f"/{initial['id']}"
            await call("POST", path + "/confirm", status=409)
            await call("PUT", path + "/content", transcriber_auth, status=404, content=wav)
            await call("PUT", path + "/content", content=wav[:500], status=422)
            await call("PUT", path + "/content", content=wav)
            await call("PUT", path + "/content", content=wav)
            ready = await call("POST", path + "/confirm")
            assert ready == await call("POST", path + "/confirm")
            audio = await call("GET", path + "/audio", transcriber_auth)
            assert audio.content == wav and audio.headers["cache-control"] == "private, no-store"
            await call("GET", path + "/audio", attendee_auth, status=404)
            params = {"language": "zh", "hotwords": ["医务处", "医务处", "护理部"]}
            await call("POST", path + "/jobs", key="asr", json=params, status=503)
            monkeypatch.setattr(settings, "HOSPITAL_SPEECH_PROVIDER", "openai_compatible")
            monkeypatch.setattr(settings, "HOSPITAL_SPEECH_URL", "https://sample.invalid/transcribe")
            monkeypatch.setattr(settings, "HOSPITAL_SPEECH_MODEL", "whisper-fixture")
            monkeypatch.setattr(settings, "HOSPITAL_SPEECH_MODEL_VERSION", "version-a")

            async def remote(request):
                raw = await request.aread()
                assert b"response_format" in raw and b"verbose_json" in raw and wav in raw
                assert "医务处、护理部".encode() in raw
                return httpx.Response(
                    200,
                    headers={"x-request-id": "req-test"},
                    json={
                        "segments": [{"start": 0, "end": 0.95, "text": "医务出核对", "speaker": "S1"}],
                    },
                )

            adapter = HttpSpeechAdapter(SpeechProfile("openai_compatible", "whisper-fixture", "version-a"), "https://sample.invalid/transcribe", "", httpx.MockTransport(remote))
            queued = await call("POST", path + "/jobs", key="asr", json=params)
            assert queued == await call("POST", path + "/jobs", key="asr", json=params)
            await call("POST", path + "/jobs", key="overlap", json=params, status=409)
            if postgres:
                claims = await asyncio.gather(claim_job(sessions), claim_job(sessions))
                assert sum(claim is not None for claim in claims) == 1
                prior = next(claim for claim in claims if claim is not None)
            else:
                prior = await claim_job(sessions)
                assert await claim_job(sessions) is None
            async with sessions.begin() as db:
                orphan = await db.get(SpeechJob, prior.job_id)
                orphan.lease_until = utcnow() - timedelta(seconds=1)
            after = await claim_job(sessions)
            assert prior.job_id == after.job_id and prior.token != after.token
            await finish(sessions, storage, prior, None, "worker_interrupted")
            await process_job(sessions, storage, after, adapter=adapter)
            history = await call("GET", path + "/history")
            assert history["jobs"][0]["status"] == "ready" and history["jobs"][0]["attempts"] == 2
            assert history["jobs"][0]["external_id"] == "req-test"
            version = history["versions"][0]
            before = await call("GET", path + f"/versions/{version['id']}")
            assert before["segments"][0]["end_ms"] == 950 and before["hotwords"] == ["医务处", "护理部"]
            corrections = {"base_id": version["id"], "reason": "核对科室名称", "edits": [{"index": 0, "text": "医务处核对", "speaker": "发言人 1"}]}
            amended = await call("POST", path + "/versions", key="edit", json=corrections)
            assert amended == await call("POST", path + "/versions", key="edit", json=corrections)
            await call("POST", path + "/versions", key="stale", json=corrections, status=409)
            assert await call("GET", path + f"/versions/{version['id']}") == before
            edited = await call("GET", path + f"/versions/{amended['id']}")
            assert edited["segments"][0]["text"] == "医务处核对" and edited["segments"][0]["end_ms"] == 950
            assert edited["parent_id"] == version["id"] and edited["job"]["model_version"] == "version-a"

            await call("POST", path + "/jobs", transcriber_auth, key="revoked", json=params)
            second = await claim_job(sessions)
            async with sessions.begin() as db:
                grant = await db.get(Grant, transcriber_grant)
                grant.revoked_at = utcnow()
            await process_job(sessions, storage, second, adapter=adapter)
            latest = await call("GET", path + "/history")
            assert latest["jobs"][0]["error_code"] == "access_changed" and len(latest["versions"]) == 2
            await call("GET", path + "/audio", transcriber_auth, status=404)

            async with sessions.begin() as db:
                recording = await db.get(MeetingRecording, initial["id"])
                recording.expires_at = utcnow() - timedelta(seconds=1)
                object_key = recording.object_key
            await call("GET", path + "/audio", status=409)
            await call("GET", path + f"/versions/{amended['id']}", status=409)
            assert await purge_one(sessions, storage)
            assert await storage.read(object_key, limit=len(wav)) is None
            assert not await purge_one(sessions, storage)
            async with sessions.begin() as db:
                row = await db.get(TranscriptVersion, amended["id"])
                assert row.segments == [] and row.reason is None and row.parent_id == version["id"]
            assert (await call("GET", recordings))["items"][0]["status"] == "expired"
    finally:
        await engine.dispose()
