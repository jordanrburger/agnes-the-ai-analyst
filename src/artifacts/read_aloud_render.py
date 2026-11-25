from __future__ import annotations

import fcntl
import io
import logging
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from src.artifacts import read_aloud
from src.artifacts.read_aloud_engine import MODEL_REVISION, EngineUnavailable, running_engine

logger = logging.getLogger(__name__)

JOB_KIND = "artifact-read-aloud-render"
JOB_BUDGET_S = 1500
ENQUEUE_WINDOW_S = 600
BUSY_RETRY_S = 60
SNAP_S = 1.8
PAUSE_S = 0.15
FRAME_S = 0.05


def _switched_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_read_aloud"))


def enqueue_render(
    artifact_id: str, number: int, voice_id: str | None = None, *, continuation: int = 0, delay_s: int = 0
) -> None:
    from src.repositories import jobs_repo

    run_after = datetime.now(timezone.utc) + timedelta(seconds=delay_s) if delay_s else None
    if run_after is not None:
        slot = int(run_after.timestamp() // max(1, delay_s))
        key = f"read-aloud:{artifact_id}:{number}:{voice_id or 'default'}:deferred:{slot}"
    else:
        bucket = int(time.time() // ENQUEUE_WINDOW_S)
        key = f"read-aloud:{artifact_id}:{number}:{voice_id or 'default'}:{bucket}:{continuation}"
    try:
        jobs_repo().enqueue(
            JOB_KIND,
            {"artifact_id": artifact_id, "number": int(number), "voice": voice_id, "continuation": continuation},
            max_attempts=3,
            idempotency_key=key,
            run_after=run_after,
        )
    except Exception:
        logger.warning("read-aloud: could not enqueue %s/v%s", artifact_id, number, exc_info=True)


@contextmanager
def _engine_slot() -> Iterator[bool]:
    path = read_aloud.audio_root().parent / "engine.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _live(artifact_id: str, number: int) -> bool:
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(artifact_id, number)
    return bool(version) and version.get("state") == "live"


def _samples(wav: bytes) -> tuple[Any, int]:
    import soundfile

    samples, rate = soundfile.read(io.BytesIO(wav), dtype="float32")
    return samples, int(rate)


def _mp3(wav: bytes) -> bytes:
    import soundfile

    samples, rate = soundfile.read(io.BytesIO(wav), dtype="float32")
    out = io.BytesIO()
    soundfile.write(out, samples, rate, format="MP3")
    return out.getvalue()


def _pauses(samples: Any, rate: int) -> list[float]:
    import numpy

    mono = samples if samples.ndim == 1 else samples.mean(axis=1)
    step = max(1, int(FRAME_S * rate))
    frames = len(mono) // step
    if not frames:
        return []
    energy = numpy.sqrt((mono[: frames * step].reshape(frames, step) ** 2).mean(axis=1))
    quiet = energy < 0.1 * float(numpy.median(energy))
    pauses: list[float] = []
    start = None
    for i, still in enumerate([*quiet.tolist(), False]):
        if still and start is None:
            start = i
        elif not still and start is not None:
            if (i - start) * FRAME_S >= PAUSE_S:
                pauses.append((start + i) / 2 * FRAME_S)
            start = None
    return pauses


def _snap(manifest: dict, index: int, samples: Any, rate: int) -> None:
    duration = len(samples) / float(rate or 1)
    pauses = _pauses(samples, rate)
    if not duration or not pauses:
        return
    last = 0.0
    for mark in manifest.get("marks") or []:
        if mark.get("part") != index or not mark.get("at"):
            continue
        guess = float(mark["at"]) * duration
        free = [p for p in pauses if p > last + PAUSE_S and abs(p - guess) <= SNAP_S]
        start = min(free, key=lambda p: abs(p - guess)) if free else max(guess, last)
        mark["at"] = round(start / duration, 4)
        last = start


def _snap_made(artifact_id: str, number: int, voice_id: str, manifest: dict) -> None:
    import soundfile

    for index, done in enumerate(manifest.get("ready") or []):
        if not done:
            continue
        try:
            samples, rate = soundfile.read(read_aloud.part_path(artifact_id, number, voice_id, index), dtype="float32")
        except Exception:
            continue
        _snap(manifest, index, samples, rate)


def _seconds(wav: bytes) -> float:
    import soundfile

    info = soundfile.info(io.BytesIO(wav))
    return float(info.frames) / float(info.samplerate or 1)


def _write_part(path: Any, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".mp3")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def _texts(
    artifact_id: str, number: int, language: str | None
) -> tuple[list[str], list[dict[str, Any]], str, bool, str]:
    from src.artifacts.read_aloud_visible import visible_text
    from src.artifacts.service import service

    html = service().read_html_text(artifact_id, number)
    blocks, truncated, source = visible_text(artifact_id, number, html)
    available = sorted({v.language for v in read_aloud.voices()})
    language = language or read_aloud.detect_language(" ".join(blocks), available)
    texts, marks = read_aloud.reading(blocks, language)
    return texts, marks, language, truncated, source


def run_render_job(payload: dict) -> dict:
    artifact_id = str(payload["artifact_id"])
    number = int(payload["number"])
    continuation = int(payload.get("continuation") or 0)
    if not _switched_on():
        return {"skipped": "read aloud is turned off"}
    if not _live(artifact_id, number):
        return {"skipped": "version is not live"}
    explicit = read_aloud.voice(payload.get("voice"))
    chosen = explicit
    if chosen is None:
        pointer = read_aloud.read_default(artifact_id, number) or {}
        chosen = read_aloud.voice(pointer.get("voice"))
    manifest = read_aloud.read_manifest(artifact_id, number, chosen.id) if chosen else None
    if (
        not manifest
        or manifest.get("revision") != MODEL_REVISION
        or "marks" not in manifest
        or not read_aloud.text_current(manifest)
    ):
        texts, marks, language, truncated, source = _texts(artifact_id, number, explicit.language if explicit else None)
        if explicit is None and (chosen is None or chosen.language != language):
            chosen = read_aloud.default_voice(language) or read_aloud.default_voice("en")
            if chosen is None:
                return {"skipped": "no voice"}
            read_aloud.write_default(artifact_id, number, language, chosen.id)
            manifest = read_aloud.read_manifest(artifact_id, number, chosen.id)
        if chosen is None:
            return {"skipped": "no voice"}
        if manifest and manifest.get("revision") == MODEL_REVISION and manifest.get("texts") == texts:
            manifest["marks"] = marks
            manifest["text_revision"] = read_aloud.TEXT_REVISION
            manifest["truncated"] = truncated
            manifest["source"] = source
            _snap_made(artifact_id, number, chosen.id, manifest)
            read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
        else:
            manifest = {
                "voice": chosen.id,
                "language": chosen.language,
                "texts": texts,
                "marks": marks,
                "ready": [False] * len(texts),
                "truncated": truncated,
                "source": source,
                "revision": MODEL_REVISION,
                "text_revision": read_aloud.TEXT_REVISION,
                "status": "preparing",
                "updated_at": time.time(),
            }
            read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
    if chosen is None or manifest is None:
        return {"skipped": "no voice"}
    pending = [i for i, done in enumerate(manifest["ready"]) if not done]
    if not pending:
        manifest["status"] = "ready"
        read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
        return {"parts": len(manifest["texts"]), "made": 0}
    with _engine_slot() as free:
        if not free:
            read_aloud.mark_waiting(artifact_id, number, chosen.id)
            enqueue_render(artifact_id, number, chosen.id, continuation=continuation, delay_s=BUSY_RETRY_S)
            return {"deferred": "another read-aloud render is running"}
        return _synthesize(artifact_id, number, chosen, manifest, pending, continuation)


def _synthesize(
    artifact_id: str, number: int, chosen: Any, manifest: dict, pending: list[int], continuation: int
) -> dict:
    if manifest.get("status") != "preparing":
        manifest["status"] = "preparing"
        manifest.pop("error", None)
        manifest["updated_at"] = time.time()
        read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
    started = time.monotonic()
    made = 0
    timings: list[float] = []
    audio = 0.0
    try:
        codes = read_aloud.voice_codes(chosen)
        with running_engine() as engine:
            ready_at = time.monotonic()
            for index in pending:
                if time.monotonic() - started > JOB_BUDGET_S:
                    enqueue_render(artifact_id, number, chosen.id, continuation=continuation + 1)
                    return {"parts": len(manifest["texts"]), "made": made, "continued": True}
                if not _live(artifact_id, number):
                    read_aloud.forget_version(artifact_id, number)
                    return {"skipped": "version removed while reading", "made": made}
                if not _switched_on():
                    return {"skipped": "read aloud was turned off", "made": made}
                part_start = time.monotonic()
                wav = engine.synthesize(manifest["texts"][index], chosen.language, codes)
                timings.append(round(time.monotonic() - part_start, 1))
                audio += _seconds(wav)
                _write_part(read_aloud.part_path(artifact_id, number, chosen.id, index), _mp3(wav))
                _snap(manifest, index, *_samples(wav))
                manifest["ready"][index] = True
                manifest["updated_at"] = time.time()
                read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
                made += 1
    except EngineUnavailable as exc:
        manifest["status"] = "failed"
        manifest["error"] = {"code": exc.code, "message": exc.message}
        read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
        raise
    if not _live(artifact_id, number):
        read_aloud.forget_version(artifact_id, number)
        return {"skipped": "version removed while reading", "made": made}
    manifest["status"] = "ready"
    manifest.pop("error", None)
    read_aloud.write_manifest(artifact_id, number, chosen.id, manifest)
    read_aloud.evict(keep=read_aloud.version_dir(artifact_id, number))
    spent = sum(timings)
    logger.info(
        "read-aloud: %s/v%s %s made %d parts, %.0f s of audio in %.0f s (engine start %.0f s)",
        artifact_id,
        number,
        chosen.id,
        made,
        audio,
        spent,
        ready_at - started,
    )
    return {
        "parts": len(manifest["texts"]),
        "made": made,
        "audio_s": round(audio, 1),
        "synth_s": round(spent, 1),
        "engine_start_s": round(ready_at - started, 1),
        "part_s": timings,
    }
