from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from src.artifacts.errors import ArtifactError, InvalidContent, InvalidState, NotFound, StorageFailed, TooLarge

SWITCH = "artifact_knowledge_spaces"
MARKER_PREFIX = "agnes-asset:"
PENDING_TTL_S = 21600
LEASE_TTL_S = 86400
MAX_FILENAME_CHARS = 255
HEAD_BYTES = 64
TEMP_PREFIX = "agnes-asset-"
STALE_TEMP_SECONDS = 7200
OCTET_STREAM = "application/octet-stream"

_MP4_BRANDS = frozenset({b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash", b"M4V "})

_active = 0
_active_lock = threading.Lock()


def classify(head: bytes) -> tuple[str, str]:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", "image"
    if head[4:8] == b"ftyp" and head[8:12] in _MP4_BRANDS:
        return "video/mp4", "video"
    if head.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in head[:HEAD_BYTES]:
        return "video/webm", "video"
    if head.startswith(b"OggS"):
        return "audio/ogg", "audio"
    if head.startswith(b"ID3") or (
        len(head) >= 2
        and head[0] == 0xFF
        and head[1] & 0xE0 == 0xE0
        and head[1] & 0x06 == 0x02
        and head[1] & 0x18 != 0x08
    ):
        return "audio/mpeg", "audio"
    return OCTET_STREAM, "file"


_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def clean_filename(raw: str | None) -> str | None:
    if raw is None:
        return None
    try:
        decoded = unquote(raw, errors="strict")
    except UnicodeDecodeError as exc:
        raise InvalidContent("the filename is not valid UTF-8") from exc
    return stored_filename(decoded)


def stored_filename(decoded: str | None) -> str | None:
    if decoded is None:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded):
        raise InvalidContent("the filename holds control characters")
    try:
        decoded.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InvalidContent("the filename is not valid Unicode") from exc
    decoded = "".join(ch for ch in decoded if ch not in _BIDI_CONTROLS)
    name = decoded.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or name in (".", ".."):
        raise InvalidContent("the filename is empty")
    if len(name) > MAX_FILENAME_CHARS:
        raise InvalidContent(f"the filename is over {MAX_FILENAME_CHARS} characters")
    return name


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled() -> None:
    if not switch_on():
        raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")


def limits() -> dict[str, int]:
    from app.instance_config import artifacts_limits

    values = artifacts_limits()
    return {
        key: int(values[key])
        for key in (
            "max_asset_bytes",
            "max_asset_bytes_per_artifact",
            "max_assets_per_artifact",
            "max_concurrent_asset_uploads",
            "asset_delete_grace_days",
        )
    }


@contextlib.contextmanager
def upload_slot() -> Iterator[None]:
    global _active
    cap = limits()["max_concurrent_asset_uploads"]
    with _active_lock:
        if _active >= cap:
            raise ArtifactError(
                "too_many_uploads",
                429,
                "too many asset uploads are running; retry in a moment",
                hint="artifacts.limits.max_concurrent_asset_uploads",
            )
        _active += 1
    try:
        yield
    finally:
        with _active_lock:
            _active -= 1


def sweep_stale_temp(older_than_s: int = STALE_TEMP_SECONDS) -> int:
    removed = 0
    cutoff = time.time() - older_than_s
    for path in Path(tempfile.gettempdir()).glob(f"{TEMP_PREFIX}*"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


class AssetSpool:
    def __init__(self, limit: int) -> None:
        sweep_stale_temp()
        fd, self.path = tempfile.mkstemp(prefix=TEMP_PREFIX)
        self._handle = os.fdopen(fd, "wb")
        self._sha = hashlib.sha256()
        self._md5 = hashlib.md5(usedforsecurity=False)
        self.size = 0
        self.limit = limit
        self.head = b""

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.limit:
            raise TooLarge(
                f"the asset is over the {self.limit} byte limit",
                hint="raise artifacts.limits.max_asset_bytes in /admin/server-config",
            )
        if len(self.head) < HEAD_BYTES:
            self.head = (self.head + chunk)[:HEAD_BYTES]
        self._sha.update(chunk)
        self._md5.update(chunk)
        self._handle.write(chunk)

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.flush()

    def discard(self) -> None:
        if not self._handle.closed:
            self._handle.close()
        with contextlib.suppress(OSError):
            os.unlink(self.path)

    @property
    def sha256(self) -> str:
        return self._sha.hexdigest()

    @property
    def md5(self) -> str:
        return self._md5.hexdigest()


def public(row: dict[str, Any], *, grace_days: int, references: int | None = None) -> dict[str, Any]:
    unused = row.get("unused_since")
    out: dict[str, Any] = {
        "artifact_id": row["artifact_id"],
        "sha256": row["sha256"],
        "marker": MARKER_PREFIX + row["sha256"],
        "size": int(row["size"]),
        "media_type": row["media_type"],
        "media_class": row["media_class"],
        "filename": row.get("filename"),
        "state": row["state"],
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "uploaded_at": row.get("uploaded_at"),
        "unused_since": unused,
        "delete_after": unused + timedelta(days=grace_days) if unused is not None and not references else None,
    }
    if references is not None:
        out["references"] = references
    return out


def _release(assets: Any, store: Any, artifact_id: str, sha256: str, generation: int) -> None:
    from src.repositories.artifact_assets_pg import object_key

    outcome = None
    with contextlib.suppress(Exception):
        outcome = assets.abort(artifact_id, sha256, generation)
    if outcome == "released":
        with contextlib.suppress(Exception):
            store.delete_object(object_key(artifact_id, sha256, generation))


def upload(
    *,
    artifact_id: str,
    actor_id: str,
    spool: AssetSpool,
    filename: str | None,
    authorize: Callable[..., None],
    store: Any = None,
    assets: Any = None,
    now: datetime | None = None,
    holder: str | None = None,
) -> tuple[dict[str, Any], bool]:
    spool.close()
    if spool.size == 0:
        raise InvalidContent("the asset is empty")
    media_type, media_class = classify(spool.head)
    configured = limits()
    require_enabled()
    authorize()
    if assets is None:
        from src.repositories import artifact_assets_repo

        assets = artifact_assets_repo()
    sha256 = spool.sha256
    holder = holder or f"upload:{actor_id}"
    outcome, row = assets.reserve(
        artifact_id,
        sha256,
        size=spool.size,
        media_type=media_type,
        media_class=media_class,
        filename=filename,
        actor=actor_id,
        holder=holder,
        max_bytes=configured["max_asset_bytes_per_artifact"],
        max_count=configured["max_assets_per_artifact"],
        pending_ttl_s=PENDING_TTL_S,
        lease_ttl_s=LEASE_TTL_S,
        now=now,
        guard=authorize,
    )
    if outcome == "ready":
        assert row is not None
        return row, False
    if outcome == "missing_artifact":
        raise NotFound("no such artifact")
    if outcome == "trashed":
        raise InvalidState("the artifact is in the bin", hint="restore it before uploading assets")
    if outcome == "in_progress":
        raise ArtifactError(
            "upload_in_progress", 409, "this asset is already being uploaded", hint="retry the same upload shortly"
        )
    if outcome == "deleting":
        raise ArtifactError("asset_deleting", 409, "this asset is being deleted", hint="retry the same upload shortly")
    if outcome == "over_count":
        raise ArtifactError(
            "asset_count_exceeded",
            413,
            f"the artifact already holds {configured['max_assets_per_artifact']} assets",
            hint="delete unused assets or raise artifacts.limits.max_assets_per_artifact in /admin/server-config",
        )
    if outcome == "over_bytes":
        raise ArtifactError(
            "asset_quota_exceeded",
            413,
            "the artifact's assets would pass the size limit",
            hint="delete unused assets or raise artifacts.limits.max_asset_bytes_per_artifact in /admin/server-config",
        )
    assert row is not None
    generation = int(row["generation"])
    key = row["object_key"]
    if store is None:
        from src.artifacts.store import artifacts_object_store

        store = artifacts_object_store()
    try:
        store.put_file(spool.path, key, spool.md5)
        authorize()
        final = assets.finalize(
            artifact_id, sha256, generation, holder=holder, lease_ttl_s=LEASE_TTL_S, now=now, guard=authorize
        )
    except BaseException as exc:
        _release(assets, store, artifact_id, sha256, generation)
        if isinstance(exc, Exception) and not isinstance(exc, ArtifactError):
            raise StorageFailed("the asset could not be stored", hint="retry the same upload") from exc
        raise
    if final is None:
        _release(assets, store, artifact_id, sha256, generation)
        raise ArtifactError(
            "upload_superseded", 409, "another upload of this asset took over", hint="retry the same upload"
        )
    return final, True


def utcnow() -> datetime:
    return datetime.now(UTC)
