"""Content-addressed corpus file storage.

Mirrors the pattern in ``app/api/uploads.py`` (sha256-named files, atomic
write via a ``.part`` tmp sibling, idempotent on re-upload of the same
content).

Files land at::

    ${DATA_DIR}/file_corpora/<corpus_id>/<sha256>.<ext>

The sha256 hex-digest is the canonical identity of each blob.  If the same
bytes are uploaded twice the second call is a no-op (the target already
exists) and returns the same ``StoredFile``.

Path traversal is neutralised: only the file extension is taken from the
supplied filename; the name portion is replaced by the sha256 digest.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from src.corpus_allowlist import MAX_UPLOAD_BYTES
from src.db import _get_data_dir
from src.filenames import bounded_suffix

logger = logging.getLogger(__name__)

_CHUNK = 64 * 1024  # 64 KiB read chunks
_STALE_PART_SECONDS = 24 * 60 * 60
_SWEEP_INTERVAL_SECONDS = 60 * 60
_last_sweep: dict[Path, float] = {}
_sweep_lock = threading.Lock()


@dataclass(frozen=True)
class StoredFile:
    """Immutable result of a successful ``store_corpus_file`` call."""

    sha256: str
    storage_path: str  # absolute path on disk
    size_bytes: int
    ext: str  # includes the leading dot, e.g. ".pdf"


def _corpus_dir(corpus_id: str) -> Path:
    """Resolve (and lazily create) the per-corpus storage directory."""
    p = _get_data_dir() / "file_corpora" / corpus_id
    p.mkdir(parents=True, exist_ok=True)
    _sweep_stale_parts(p)
    return p


def _new_tmp_path(directory: Path) -> Path:
    return directory / f"{uuid.uuid4().hex}.part"


def _sweep_stale_parts(directory: Path) -> None:
    now = time.monotonic()
    with _sweep_lock:
        last = _last_sweep.get(directory)
    if last is not None and now - last < _SWEEP_INTERVAL_SECONDS:
        return
    cutoff = time.time() - _STALE_PART_SECONDS
    try:
        parts = list(directory.glob("*.part"))
    except OSError as exc:
        logger.warning("could not scan for stale part files: %s", type(exc).__name__)
        return
    for part in parts:
        try:
            if part.stat().st_mtime < cutoff:
                part.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("could not sweep stale part file: %s", type(exc).__name__)
    with _sweep_lock:
        for seen in [d for d, t in _last_sweep.items() if now - t >= _SWEEP_INTERVAL_SECONDS]:
            _last_sweep.pop(seen, None)
        _last_sweep[directory] = now


def _write_chunk(fh, sha, chunk: bytes) -> None:
    sha.update(chunk)
    fh.write(chunk)


def _publish(tmp: Path, target: Path) -> None:
    if target.exists():
        tmp.unlink(missing_ok=True)
    else:
        tmp.replace(target)


def _discard_tmp(tmp: Path) -> None:
    try:
        tmp.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("could not remove %s: %s", tmp, exc)


def _safe_ext(filename: str) -> str:
    """Extract the file extension, stripping any directory components.

    Returns the suffix with a leading dot (e.g. ``".pdf"``), or an empty
    string when the filename has no extension.  The stem (name before the
    dot) is discarded — the stored filename is always ``<sha256><ext>``.
    """
    if not filename:
        return ""
    # Use only the basename to neutralise path-traversal sequences.
    name = Path(filename).name
    return bounded_suffix(name).lower()


async def store_corpus_file(
    corpus_id: str,
    filename: str,
    upload: UploadFile,
) -> StoredFile:
    """Stream ``upload`` to disk content-addressed under ``corpus_id``.

    Args:
        corpus_id: The ``file_corpora.id`` this file belongs to.
        filename:  Original filename from the upload form (used only for
                   the extension; the stem is replaced by the sha256 digest).
        upload:    FastAPI ``UploadFile`` to read from.

    Returns:
        A :class:`StoredFile` describing the stored blob.

    Raises:
        ``HTTPException(413)`` when the upload exceeds ``MAX_UPLOAD_BYTES``.
        ``HTTPException(400)`` for zero-byte uploads.
    """
    ext = _safe_ext(filename)
    sha = hashlib.sha256()
    total = 0
    corpus_dir = await run_in_threadpool(_corpus_dir, corpus_id)
    tmp = _new_tmp_path(corpus_dir)

    try:
        fh = await run_in_threadpool(tmp.open, "wb")
        try:
            while True:
                chunk = await upload.read(_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"file_too_large:max_{MAX_UPLOAD_BYTES}_bytes",
                    )
                await run_in_threadpool(_write_chunk, fh, sha, chunk)
        finally:
            fh.close()

        if total == 0:
            raise HTTPException(status_code=400, detail="empty_upload")

        digest = sha.hexdigest()
        target = corpus_dir / f"{digest}{ext}"
        await run_in_threadpool(_publish, tmp, target)
    except BaseException:
        _discard_tmp(tmp)
        raise

    logger.info(
        "corpus_file stored corpus_id=%s sha=%s size=%d ext=%s",
        corpus_id,
        digest[:12],
        total,
        ext,
    )
    return StoredFile(
        sha256=digest,
        storage_path=str(target),
        size_bytes=total,
        ext=ext,
    )


def store_corpus_bytes(corpus_id: str, filename: str, data: bytes) -> StoredFile:
    """Store an in-memory blob content-addressed under ``corpus_id``.

    Sync sibling of :func:`store_corpus_file` for bundle members already in
    memory after archive extraction. Same layout (``<sha256><ext>``), size
    cap, path-traversal neutralisation, and atomic ``.part`` write.

    Raises:
        ``HTTPException(413)`` when ``data`` exceeds ``MAX_UPLOAD_BYTES``.
        ``HTTPException(400)`` for empty blobs.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"file_too_large:max_{MAX_UPLOAD_BYTES}_bytes",
        )
    if not data:
        raise HTTPException(status_code=400, detail="empty_upload")

    ext = _safe_ext(filename)
    digest = hashlib.sha256(data).hexdigest()
    target = _corpus_dir(corpus_id) / f"{digest}{ext}"
    if not target.exists():
        tmp = _new_tmp_path(target.parent)
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except BaseException:
            _discard_tmp(tmp)
            raise
    return StoredFile(sha256=digest, storage_path=str(target), size_bytes=len(data), ext=ext)


def delete_corpus_file(storage_path: str) -> None:
    """Remove the blob at ``storage_path`` if it exists.

    Silently ignores missing files so callers can call this idempotently
    during cleanup or rollback without extra existence checks.
    """
    try:
        Path(storage_path).unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("delete_corpus_file: could not remove %s: %s", storage_path, exc)
