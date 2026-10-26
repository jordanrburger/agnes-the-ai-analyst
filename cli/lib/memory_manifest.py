from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

MANIFEST_REL = Path(".claude/agnes/memory-manifest.json")
MANIFEST_VERSION = 1
MAX_BUNDLES = 50
MAX_ITEMS = 1000
_TIMESTAMP_PEEK_LINES = 200


def manifest_path(workspace: Path) -> Path:
    return workspace / MANIFEST_REL


def bundle_refs(approved: Sequence[Mapping]) -> list[dict]:
    refs = []
    for item in approved:
        item_id, revision = item.get("id"), item.get("revision")
        if isinstance(item_id, str) and isinstance(revision, int) and not isinstance(revision, bool):
            refs.append({"id": item_id, "revision": revision})
    return refs[:MAX_ITEMS]


def _read_bundles(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
        return []
    bundles = data.get("bundles")
    return [b for b in bundles if isinstance(b, dict)] if isinstance(bundles, list) else []


def record_bundle(workspace: Path, approved: Sequence[Mapping], *, now: datetime | None = None) -> None:
    path = manifest_path(workspace)
    items = bundle_refs(approved)
    if not items and not path.exists():
        return
    bundles = _read_bundles(path)
    if bundles and bundles[-1].get("items") == items:
        return
    written_at = (now or datetime.now(UTC)).isoformat()
    bundles = [*bundles, {"written_at": written_at, "items": items}][-MAX_BUNDLES:]
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"version": MANIFEST_VERSION, "bundles": bundles}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def session_started_at(transcript: Path) -> datetime | None:
    try:
        with transcript.open(encoding="utf-8", errors="replace") as handle:
            for _, line in zip(range(_TIMESTAMP_PEEK_LINES), handle):
                try:
                    turn = json.loads(line)
                except ValueError:
                    continue
                started = _parse_time(turn.get("timestamp")) if isinstance(turn, dict) else None
                if started is not None:
                    return started
    except OSError:
        return None
    return None


def manifest_for_session(workspace: Path, transcript: Path) -> list[dict] | None:
    started = session_started_at(transcript)
    if started is None:
        return None
    current = None
    for bundle in _read_bundles(manifest_path(workspace)):
        written = _parse_time(bundle.get("written_at"))
        if written is not None and written <= started:
            current = bundle
    items = current.get("items") if current else None
    return items if isinstance(items, list) and items else None
