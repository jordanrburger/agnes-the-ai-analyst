from __future__ import annotations

import base64
import hashlib
import logging
import time
from collections.abc import Iterable, Mapping
from io import BytesIO
from typing import Any

from PIL import Image, ImageFilter

from src.artifacts import covers

log = logging.getLogger(__name__)

DEFAULT_SIZES = (480, 240)
MIN_WIDTH = 64
MAX_WIDTH = 1200
MAX_SIZES = 4
WEBP_QUALITY = 70
WEBP_METHOD = 6
PLACEHOLDER_WIDTH = 16
PLACEHOLDER_QUALITY = 40
STORED_SOURCES = frozenset({"author", "extracted", "rendered"})
FILL_PER_RUN = 20
FAILED_RETRY_SECONDS = 24 * 3600
MAX_BUNDLE_IDS = 50
_UNKNOWN: Any = object()
_failed: dict[str, float] = {}


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_static_previews"))


def sizes() -> tuple[int, ...]:
    from app.instance_config import get_value

    raw = get_value("render", "previews", "sizes", default=None)
    if not isinstance(raw, (list, tuple)):
        return DEFAULT_SIZES
    out: list[int] = []
    for value in raw:
        if isinstance(value, bool):
            continue
        try:
            width = int(value)
        except (TypeError, ValueError):
            continue
        if MIN_WIDTH <= width <= MAX_WIDTH and width not in out:
            out.append(width)
    return tuple(out[:MAX_SIZES]) or DEFAULT_SIZES


def viewer_may_see(user: Any, artifact: Mapping[str, Any], source: str, *, level: Any = _UNKNOWN) -> bool:
    from app.artifacts.access import effective_level

    if level is _UNKNOWN:
        level = effective_level(user, dict(artifact))
    if level is None:
        return False
    if source != "rendered":
        return True
    from src.artifacts import previews

    row = dict(artifact) if "preview_cover_key" in artifact else previews.load_into(dict(artifact))
    return previews.rendered_visible(row, audience=previews.MEMBER, captured=previews.captured_of(row))


def _repo() -> Any:
    from src.repositories import artifact_thumbs_repo

    return artifact_thumbs_repo()


def _service() -> Any:
    from src.artifacts.service import service

    return service()


def _webp(image: Image.Image, width: int, quality: int) -> bytes:
    width = max(1, min(width, image.width))
    height = max(1, round(image.height * width / image.width))
    small = image.resize((width, height), Image.Resampling.LANCZOS)
    out = BytesIO()
    small.save(out, format="WEBP", quality=quality, method=WEBP_METHOD)
    return out.getvalue()


def encode(data: bytes, widths: Iterable[int]) -> tuple[dict[int, bytes], str]:
    with Image.open(BytesIO(data)) as opened:
        if opened.width > covers.MAX_SIDE_PX or opened.height > covers.MAX_SIDE_PX:
            raise ValueError("cover image too large to encode")
        opened.load()
        has_alpha = opened.mode in ("RGBA", "LA") or (opened.mode == "P" and "transparency" in opened.info)
        image = opened.convert("RGBA" if has_alpha else "RGB")
    copies = {width: _webp(image, width, WEBP_QUALITY) for width in widths}
    tiny = image.resize(
        (PLACEHOLDER_WIDTH, max(1, round(image.height * PLACEHOLDER_WIDTH / image.width))),
        Image.Resampling.BOX,
    ).filter(ImageFilter.GaussianBlur(1))
    out = BytesIO()
    tiny.save(out, format="WEBP", quality=PLACEHOLDER_QUALITY, method=WEBP_METHOD)
    placeholder = "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    return copies, placeholder


_DIGEST_FIELDS = {"author": "cover_sha256", "extracted": "head_cover_sha256", "rendered": "rendered_cover_sha256"}


def _system_view(row: Mapping[str, Any]) -> dict[str, Any]:
    from src.artifacts import previews

    if "preview_cover_key" not in row:
        return dict(row)
    return previews.apply_rendered(dict(row), audience=previews.SYSTEM)


def source_digest(row: Mapping[str, Any]) -> str | None:
    field = _DIGEST_FIELDS.get(covers.cover_source_of(row))
    value = row.get(field) if field else None
    return str(value) if value else None


def index_cover_row(artifact: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **artifact,
        "head_cover_key": artifact.get("index_head_cover_key"),
        "head_cover_sha256": artifact.get("index_head_cover_sha256"),
    }


def _identity(svc: Any, artifact_id: str) -> tuple[str, str, Any] | None:
    artifact = svc.repo.get(artifact_id)
    if artifact is None or artifact.get("import_state"):
        return None
    row = svc.cover_row(artifact)
    return covers.cover_source_of(row), covers.cover_hash(row), row.get("head_version")


def refresh(artifact_id: str) -> None:
    if not enabled():
        return
    try:
        _refresh(artifact_id)
    except Exception:
        log.exception("artifacts: could not refresh the thumbnails of %s", artifact_id)
        _failed[artifact_id] = time.monotonic()
    else:
        _failed.pop(artifact_id, None)


def _refresh(artifact_id: str) -> None:
    svc = _service()
    artifact = svc.repo.get(artifact_id)
    if artifact is None or artifact.get("import_state"):
        return
    row = svc.cover_row(artifact)
    source = covers.cover_source_of(row)
    identity = (source, covers.cover_hash(row), row.get("head_version"))
    repo = _repo()

    def still_current() -> bool:
        return _identity(svc, artifact_id) == identity

    if source not in STORED_SOURCES:
        repo.replace(artifact_id, [], still_current)
        return
    digest = source_digest(row)
    if digest is None:
        raise ValueError(f"the {source} cover of {artifact_id} has no digest")
    from src.artifacts import previews

    data, _content_type = svc.cover_bytes(row, audience=previews.SYSTEM)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"the stored {source} cover of {artifact_id} could not be read")
    copies, placeholder = encode(data, sizes())
    rows = [
        {
            "width": width,
            "sha256": hashlib.sha256(webp).hexdigest(),
            "version_number": row.get("head_version"),
            "source": source,
            "cover_sha256": digest,
            "placeholder": placeholder,
            "webp": webp,
        }
        for width, webp in copies.items()
    ]
    if not repo.replace(artifact_id, rows, still_current):
        log.info("artifacts: the cover of %s changed while its thumbnails were made; kept the newer ones", artifact_id)


def delete(artifact_id: str) -> None:
    try:
        _repo().delete(artifact_id)
    except Exception:
        log.exception("artifacts: could not delete the thumbnails of %s", artifact_id)


def stored_source(row: Mapping[str, Any]) -> str:
    return covers.cover_source_of(_system_view(row))


def _current(summary: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    row = _system_view(row)
    digest = source_digest(row)
    return (
        digest is not None
        and summary.get("source") == covers.cover_source_of(row)
        and summary.get("cover_sha256") == digest
        and summary.get("version_number") == row.get("head_version")
    )


def thumb_fields(user: Any, rows: list[dict], levels: Mapping[str, Any] | None = None) -> None:
    if not rows:
        return
    if not enabled():
        return
    configured = set(sizes())
    try:
        summaries = _repo().summaries(row["id"] for row in rows)
    except Exception:
        log.exception("artifacts: could not read thumbnail hashes for a list")
        summaries = {}
    for row in rows:
        stored = [item for item in summaries.get(row["id"], []) if item["width"] in configured and _current(item, row)]
        level = levels.get(row["id"]) if levels is not None else _UNKNOWN
        if not stored or not viewer_may_see(user, row, stored[0]["source"], level=level):
            row["thumb"] = None
            continue
        row["thumb"] = {
            "widths": [item["width"] for item in stored],
            "sha": {str(item["width"]): item["sha256"] for item in stored},
            "placeholder": stored[0]["placeholder"],
        }


def ids_with_copies(ids: Iterable[str]) -> set[str]:
    try:
        return set(_repo().summaries(ids))
    except Exception:
        log.exception("artifacts: could not read which artifacts have thumbnails")
        return set()


def bundle_ids(raw: str) -> list[str]:
    ids = sorted({part.strip() for part in raw.split(",") if part.strip()})
    return ids


def bundle_hashes(user: Any, ids: list[str], width: int) -> dict[str, str]:
    from app.artifacts.access import effective_levels

    svc = _service()
    artifacts = svc.repo.get_many_with_heads(ids) if ids else {}
    live = {key: value for key, value in artifacts.items() if not value.get("import_state")}
    levels = effective_levels(user, live, repo=svc.repo)
    stored = _repo().hashes(live, width)
    out: dict[str, str] = {}
    for artifact_id in ids:
        artifact = live.get(artifact_id)
        item = stored.get(artifact_id)
        if artifact is None or item is None or not _current(item, index_cover_row(artifact)):
            continue
        if not viewer_may_see(user, artifact, item["source"], level=levels.get(artifact_id)):
            continue
        out[artifact_id] = item["sha256"]
    return out


def bundle_images(hashes: dict[str, str], width: int) -> dict[str, bytes]:
    return _repo().images(hashes, width)


def stored_copy(user: Any, artifact: Mapping[str, Any], width: int, *, level: Any = _UNKNOWN) -> bytes | None:
    if not enabled() or width not in sizes():
        return None
    try:
        item = _repo().get(str(artifact["id"]), width)
        if item is None:
            return None
        row = _service().cover_row(dict(artifact))
    except Exception:
        log.exception("artifacts: could not read the stored thumbnail of %s", artifact.get("id"))
        return None
    if not _current(item, row) or not viewer_may_see(user, artifact, item["source"], level=level):
        return None
    return bytes(item["webp"])


def run_fill_job(payload: dict) -> dict:
    if not enabled():
        return {"refreshed": 0}
    from app.artifacts.access import artifacts_enabled

    if not artifacts_enabled():
        return {"refreshed": 0}
    now = time.monotonic()
    for key, failed_at in list(_failed.items()):
        if now - failed_at > FAILED_RETRY_SECONDS:
            _failed.pop(key, None)
    limit = int(payload.get("limit") or FILL_PER_RUN)
    ids = _repo().needing_refresh(max(1, min(limit, 200)), sizes(), exclude=list(_failed))
    for artifact_id in ids:
        refresh(artifact_id)
    return {"refreshed": len(ids), "failed": sum(1 for artifact_id in ids if artifact_id in _failed)}
