"""Optional, private FunASR endpoint for the hospital speech adapter."""

import json
import os
import subprocess
import tempfile
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

MAX_BYTES = 32 * 1024 * 1024
MAX_SECONDS = 2 * 60 * 60
DECODERS = {"audio/wav": "wav", "audio/mp4": "mov", "audio/mpeg": "mp3", "audio/ogg": "ogg", "audio/webm": "matroska"}
guard = Lock()


@asynccontextmanager
async def lifespan(app):
    from funasr import AutoModel

    app.state.token = os.environ["FUNASR_SERVICE_TOKEN"]
    if not app.state.token.strip():
        raise ValueError("FUNASR_SERVICE_TOKEN is required")
    app.state.model_name = os.getenv("FUNASR_MODEL", "paraformer-zh")
    model_arguments = {
        "model": app.state.model_name,
        "model_revision": os.environ["FUNASR_MODEL_REVISION"],
        "vad_model": "fsmn-vad",
        "vad_model_revision": os.environ["FUNASR_VAD_REVISION"],
        "punc_model": "ct-punc",
        "punc_model_revision": os.environ["FUNASR_PUNC_REVISION"],
        "device": os.getenv("FUNASR_DEVICE", "cpu"),
        "disable_update": True,
    }
    speaker_revision = os.getenv("FUNASR_SPEAKER_REVISION")
    if speaker_revision:
        model_arguments.update(spk_model="cam++", spk_model_revision=speaker_revision)
    app.state.engine = await run_in_threadpool(AutoModel, **model_arguments)
    yield


app = FastAPI(lifespan=lifespan)


def timed_sentences(result):
    segments = []
    for output in result:
        for sentence in output.get("sentence_info") or []:
            text = (sentence.get("text") or "").strip()
            if text:
                segments.append(
                    {
                        "start_ms": sentence.get("start"),
                        "end_ms": sentence.get("end"),
                        "text": text,
                        "speaker": sentence.get("spk"),
                    }
                )
        if not output.get("sentence_info") and output.get("timestamp") and output.get("text"):
            stamps = output["timestamp"]
            segments.append(
                {
                    "start_ms": stamps[0][0],
                    "end_ms": stamps[-1][1],
                    "text": output["text"],
                    "speaker": None,
                }
            )
    return segments


def recognize(raw, media_type, hotwords):
    with tempfile.TemporaryDirectory(prefix="funasr-meeting-") as directory:
        target = Path(directory) / "audio.wav"
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "pipe",
                    "-f",
                    DECODERS[media_type],
                    "-i",
                    "pipe:0",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    "-t",
                    str(MAX_SECONDS + 1),
                    str(target),
                ],
                input=raw,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=75,
                check=True,
            )
            with wave.open(str(target), "rb") as stream:
                if not 0 < stream.getnframes() <= MAX_SECONDS * 16000:
                    raise HTTPException(422, "音频为空或超过两小时")
        except (subprocess.SubprocessError, OSError, wave.Error) as exc:
            raise HTTPException(422, "无法解析音频") from exc
        # A single model instance processes one meeting at a time.
        with guard:
            result = app.state.engine.generate(
                input=str(target),
                hotword=" ".join(hotwords),
                sentence_timestamp=True,
                batch_size_s=120,
                disable_pbar=True,
            )
    return timed_sentences(result)


@app.post("/transcribe")
async def transcribe(
    file: Annotated[UploadFile, File()],
    model: Annotated[str, Form()],
    language: Annotated[str, Form()] = "zh",
    hotwords: Annotated[str, Form()] = "[]",
    authorization: Annotated[str, Header()] = "",
):
    if not compare_digest(authorization.encode(), ("Bearer " + app.state.token).encode()):
        raise HTTPException(403, "无权调用语音服务")
    if model != app.state.model_name or language not in {"zh", "auto"} or file.content_type not in DECODERS:
        raise HTTPException(422, "语种、音频格式或模型不匹配")
    try:
        terms = json.loads(hotwords)
    except ValueError as exc:
        raise HTTPException(422, "术语格式无效") from exc
    if not isinstance(terms, list) or len(terms) > 40 or any(not isinstance(term, str) or not 1 <= len(term) <= 40 for term in terms):
        raise HTTPException(422, "术语格式无效")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "音频过大")
    segments = await run_in_threadpool(recognize, raw, file.content_type, terms)
    return {"request_id": uuid4().hex, "segments": segments}
