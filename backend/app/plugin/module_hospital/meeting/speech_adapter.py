"""Translate the configured hospital ASR service into timed, anonymous segments."""

import asyncio
import json
import math
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.config.setting import settings

from .speech_schema import AUDIO_EXTENSIONS, MAX_SEGMENTS, MAX_TRANSCRIPT_CHARS

SPEECH_TIMEOUT = 240
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_DURATION_MS = 12 * 60 * 60 * 1000


@dataclass(frozen=True)
class SpeechProfile:
    provider: str
    model: str
    version: str


@dataclass(frozen=True)
class Recognition:
    segments: list[dict]
    external_id: str | None = None


class SpeechError(Exception):
    """A bounded error code suitable for returning to authorized operators."""


class SpeechAdapter(Protocol):
    @property
    def profile(self) -> SpeechProfile: ...

    async def transcribe(self, content: bytes, media_type: str, language: str, hotwords: list[str]) -> Recognition: ...


def normalize_segments(rows, *, milliseconds):
    if not isinstance(rows, list) or len(rows) > MAX_SEGMENTS:
        raise SpeechError("invalid_response")
    segments = []
    total = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise SpeechError("invalid_response")
        text = row["text"].strip()
        if not text:
            continue
        total += len(text)
        if len(text) > 4000 or total > MAX_TRANSCRIPT_CHARS:
            raise SpeechError("result_too_large")
        start, end = (row.get(key) for key in (("start_ms", "end_ms") if milliseconds else ("start", "end")))
        scale = 1 if milliseconds else 1000
        if not all(type(value) in (int, float) and 0 <= value <= MAX_DURATION_MS / scale and math.isfinite(value) for value in (start, end)):
            raise SpeechError("invalid_timestamps")
        start, end = round(start * scale), round(end * scale)
        if end <= start:
            raise SpeechError("invalid_timestamps")
        speaker = row.get("speaker")
        if speaker is not None:
            speaker = str(speaker).strip()[:64] if isinstance(speaker, (str, int)) else None
        segments.append({"start_ms": start, "end_ms": end, "text": text, "speaker": speaker or None})
    if not segments:
        raise SpeechError("no_speech")
    segments.sort(key=lambda row: (row["start_ms"], row["end_ms"]))
    return [dict(row, index=index) for index, row in enumerate(segments)]


@dataclass(frozen=True)
class HttpSpeechAdapter:
    profile: SpeechProfile
    endpoint: str
    token: str
    transport: httpx.AsyncBaseTransport | None = None

    async def transcribe(self, content, media_type, language, hotwords):
        funasr = self.profile.provider == "funasr"
        fields = {"model": self.profile.model}
        if language != "auto":
            fields["language"] = language
        if funasr:
            fields["hotwords"] = json.dumps(hotwords, ensure_ascii=False)
        else:
            fields["response_format"] = "verbose_json"
            fields["timestamp_granularities[]"] = "segment"
            if hotwords:
                fields["prompt"] = "、".join(hotwords)
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        try:
            async with asyncio.timeout(SPEECH_TIMEOUT):
                async with httpx.AsyncClient(timeout=httpx.Timeout(SPEECH_TIMEOUT, connect=5), trust_env=False, transport=self.transport) as client:
                    async with client.stream(
                        "POST",
                        self.endpoint,
                        headers=headers,
                        data=fields,
                        files={"file": ("recording." + AUDIO_EXTENSIONS[media_type], content, media_type)},
                    ) as response:
                        response.raise_for_status()
                        buffer = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(buffer) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise SpeechError("result_too_large")
                            buffer.extend(chunk)
                        external = response.headers.get("x-request-id")
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise SpeechError("provider_timeout") from exc
        except httpx.HTTPError as exc:
            raise SpeechError("provider_unavailable") from exc
        try:
            body = json.loads(buffer)
        except (ValueError, RecursionError) as exc:
            raise SpeechError("invalid_response") from exc
        if not isinstance(body, dict):
            raise SpeechError("invalid_response")
        external = body.get("request_id") or external
        external_id = external[:160] if isinstance(external, str) else None
        return Recognition(normalize_segments(body.get("segments"), milliseconds=funasr), external_id)


def configured_adapter() -> SpeechAdapter | None:
    endpoint = settings.HOSPITAL_SPEECH_URL.strip()
    model = settings.HOSPITAL_SPEECH_MODEL.strip()
    version = settings.HOSPITAL_SPEECH_MODEL_VERSION.strip()
    if not endpoint or not model or not version or len(model) > 120 or len(version) > 150:
        return None
    try:
        url = urlsplit(endpoint)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.fragment:
            return None
    except ValueError:
        return None
    return HttpSpeechAdapter(SpeechProfile(settings.HOSPITAL_SPEECH_PROVIDER, model, version), endpoint, settings.HOSPITAL_SPEECH_TOKEN)
