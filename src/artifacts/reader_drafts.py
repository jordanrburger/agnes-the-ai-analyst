from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError, InsufficientLevel

FIELDS = 200
TOMBSTONES = 200
KEY_CHARS = 256
VALUE_BYTES = 32768
TOTAL_BYTES = 262144
MAX_REV = 2**53 - 1
MAX_AT = 1e15
BODY_BYTES = 2 * 1024 * 1024
RATE_LIMIT = "60/minute"
ACCESS_ENDED = "access_ended"
LIST_LIMIT = 100
_PAGE = re.compile(r"[A-Za-z0-9_-]{1,128}")


@dataclass(frozen=True)
class Reader:
    kind: str
    id: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"


@dataclass(frozen=True)
class Entry:
    v: str
    rev: int
    at: float
    deleted: bool

    def as_dict(self) -> dict[str, Any]:
        at: int | float = int(self.at) if float(self.at).is_integer() else self.at
        return {"v": self.v, "rev": self.rev, "at": at, "deleted": self.deleted}


def _refuse(code: str, message: str, status: int = 422) -> ArtifactError:
    return ArtifactError(code, status, message)


def _utf8(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def _storable(text: str) -> str:
    if "\x00" in text:
        raise _refuse("invalid_draft", "a field cannot hold a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _refuse("invalid_draft", "a field must be valid Unicode text") from exc
    return text


def _units(text: str) -> bytes:
    return text.encode("utf-16-be", "surrogatepass")


def newer(a: Entry, b: Entry) -> bool:
    if a.rev != b.rev:
        return a.rev > b.rev
    if a.at != b.at:
        return a.at > b.at
    if a.deleted != b.deleted:
        return a.deleted
    return _units(a.v) > _units(b.v)


def page_key(raw: Any) -> str:
    if raw in (None, ""):
        return ""
    if not isinstance(raw, str) or not _PAGE.fullmatch(raw):
        raise _refuse("invalid_page", "page must be a page id", 400)
    return raw


def _number(raw: Any, name: str, *, low: float, high: float, whole: bool) -> Any:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise _refuse("invalid_draft", f"{name} must be a number")
    if whole and (not float(raw).is_integer()):
        raise _refuse("invalid_draft", f"{name} must be a whole number")
    if raw < low or raw > high:
        raise _refuse("invalid_draft", f"{name} is out of range")
    return int(raw) if whole else float(raw)


def _key(raw: Any) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > KEY_CHARS:
        raise _refuse("invalid_draft", f"a field key must be 1 to {KEY_CHARS} characters")
    return _storable(raw)


def _entry(raw: Any) -> Entry:
    if not isinstance(raw, dict):
        raise _refuse("invalid_draft", "each field must be an object")
    deleted = raw.get("deleted", False)
    if not isinstance(deleted, bool):
        raise _refuse("invalid_draft", "deleted must be true or false")
    value = raw.get("v")
    if not isinstance(value, str):
        raise _refuse("invalid_draft", "v must be a string")
    if deleted:
        value = ""
    _storable(value)
    if _utf8(value) > VALUE_BYTES:
        raise _refuse("draft_too_large", f"a field value is over {VALUE_BYTES} bytes", 413)
    return Entry(
        v=value,
        rev=_number(raw.get("rev"), "rev", low=1, high=MAX_REV, whole=True),
        at=_number(raw.get("at", 0), "at", low=0, high=MAX_AT, whole=False),
        deleted=deleted,
    )


def _stored(raw: Any) -> Entry | None:
    try:
        return _entry(raw)
    except ArtifactError:
        return None


def parse_changes(body: dict[str, Any]) -> dict[str, tuple[Entry, int]]:
    raw = body.get("fields")
    if not isinstance(raw, dict):
        raise _refuse("invalid_body", "fields must be an object", 400)
    if len(raw) > FIELDS + TOMBSTONES:
        raise _refuse("draft_too_large", f"at most {FIELDS + TOMBSTONES} fields per request", 413)
    out: dict[str, tuple[Entry, int]] = {}
    for key, item in raw.items():
        entry = _entry(item)
        base = _number(item.get("base", 0), "base", low=0, high=MAX_REV, whole=True)
        out[_key(key)] = (entry, base)
    return out


def _live_size(fields: dict[str, Entry]) -> tuple[int, int]:
    count = 0
    total = 0
    for key, entry in fields.items():
        if not entry.deleted:
            count += 1
            total += _utf8(key) + _utf8(entry.v)
    return count, total


def _prune(fields: dict[str, Entry]) -> None:
    tombs = sorted((entry.at, key) for key, entry in fields.items() if entry.deleted)
    for _at, key in tombs[: max(len(tombs) - TOMBSTONES, 0)]:
        del fields[key]


def merge(
    stored: dict[str, Entry], changes: dict[str, tuple[Entry, int]]
) -> tuple[dict[str, Entry], dict[str, int], dict[str, Entry | None]]:
    fields = dict(stored)
    acked: dict[str, int] = {}
    conflicts: dict[str, Entry | None] = {}
    for key, (entry, base) in changes.items():
        current = fields.get(key)
        if current == entry:
            acked[key] = entry.rev
        elif current is None and base > 0:
            conflicts[key] = None
        elif current is None or (current.rev <= base and newer(entry, current)):
            fields[key] = entry
            acked[key] = entry.rev
        else:
            conflicts[key] = current
    _prune(fields)
    count, total = _live_size(fields)
    if count > FIELDS:
        raise _refuse("draft_too_large", f"a draft keeps at most {FIELDS} fields", 413)
    if total > TOTAL_BYTES:
        raise _refuse("draft_too_large", f"a draft keeps at most {TOTAL_BYTES} bytes", 413)
    return fields, acked, conflicts


def _decode(raw: dict[str, Any]) -> dict[str, Entry]:
    out: dict[str, Entry] = {}
    for key, item in raw.items():
        entry = _stored(item)
        if entry is not None and isinstance(key, str):
            out[key] = entry
    return out


def _encode(fields: dict[str, Entry]) -> dict[str, Any]:
    return {key: entry.as_dict() for key, entry in fields.items()}


def _repo() -> Any:
    from src.repositories import artifact_reader_drafts_repo

    return artifact_reader_drafts_repo()


def retention_days() -> int:
    from app.instance_config import artifacts_limits

    return max(1, int(artifacts_limits()["draft_retention_days"]))


def _ended(message: str) -> ArtifactError:
    return ArtifactError(ACCESS_ENDED, 403, message)


def _require_live(conn: Connection, artifact_id: str, reader: Reader, guest: Any) -> None:
    row = (
        conn.execute(
            sa.text("SELECT status, form_responses FROM artifacts WHERE id = :a FOR SHARE"),
            {"a": artifact_id},
        )
        .mappings()
        .first()
    )
    if row is None or row["status"] == "trashed":
        raise InsufficientLevel("this artifact no longer accepts answers")
    if not row["form_responses"]:
        raise ArtifactError("form_responses_disabled", 409, "this artifact does not accept form responses")
    if reader.kind == "g":
        from src.artifacts.guests import external_access_denied, guests_enabled
        from src.repositories import artifact_guests_repo

        if guest is None or str(guest.guest_id) != reader.id or not guests_enabled() or external_access_denied():
            raise _ended("guest access to this artifact has ended")
        level = artifact_guests_repo().lock_live(
            conn,
            guest_id=guest.guest_id,
            artifact_id=guest.artifact_id,
            generation=guest.generation,
            epoch=guest.epoch,
        )
        if level is None:
            raise _ended("guest access to this artifact has ended")
        if level != "contribute":
            raise InsufficientLevel("a guest Reader can read this artifact but not answer its form")
        return
    active = conn.execute(
        sa.text("SELECT active FROM users WHERE id = :u FOR SHARE"),
        {"u": reader.id},
    ).scalar()
    if not active:
        raise _ended("this account can no longer send answers")


def _require_version(conn: Connection, artifact_id: str, version: int, page: str) -> None:
    if page:
        live = conn.execute(
            sa.text(
                "SELECT 1 FROM artifact_page_versions pv JOIN artifact_pages pg ON pg.id = pv.page_id "
                "WHERE pg.artifact_id = :a AND pg.trashed_at IS NULL AND pv.page_id = :p AND pv.number = :v "
                "AND pv.state = 'live' FOR SHARE OF pv"
            ),
            {"a": artifact_id, "p": page, "v": int(version)},
        ).first()
    else:
        live = conn.execute(
            sa.text(
                "SELECT 1 FROM artifact_versions WHERE artifact_id = :a AND number = :v AND state = 'live' FOR SHARE"
            ),
            {"a": artifact_id, "v": int(version)},
        ).first()
    if live is None:
        raise ArtifactError("version_unavailable", 409, "that version is not available to answer")


def _version_live(artifact_id: str, version: int, page: str) -> None:
    repo = _repo()
    with repo.engine.connect() as conn:
        _require_version(conn, artifact_id, version, page)


def load(artifact_id: str, version: int, page: str, reader: Reader) -> dict[str, Any]:
    _version_live(artifact_id, version, page)
    row = _repo().get(artifact_id, version, page, reader.kind, reader.id)
    if row is None:
        return {"version": int(version), "page": page, "fields": {}, "updated_at": None}
    updated: datetime | None = row.get("updated_at")
    return {
        "version": int(version),
        "page": page,
        "fields": _encode(_decode(row["fields"])),
        "updated_at": updated.isoformat() if updated is not None else None,
    }


def save(
    artifact_id: str,
    version: int,
    page: str,
    reader: Reader,
    changes: dict[str, tuple[Entry, int]],
    *,
    guest: Any = None,
) -> dict[str, Any]:
    repo = _repo()
    with repo.engine.begin() as conn:
        _require_live(conn, artifact_id, reader, guest)
        _require_version(conn, artifact_id, version, page)
        stored = _decode(repo.lock_in(conn, artifact_id, version, page, reader.kind, reader.id))
        fields, acked, conflicts = merge(stored, changes)
        if fields != stored or not fields:
            repo.write_in(conn, artifact_id, version, page, reader.kind, reader.id, _encode(fields))
    return {
        "acked": acked,
        "conflicts": {key: (entry.as_dict() if entry is not None else None) for key, entry in conflicts.items()},
    }


def tombstones(fields: dict[str, Entry], at: float) -> dict[str, Entry]:
    out = {key: Entry(v="", rev=entry.rev + 1, at=max(at, entry.at), deleted=True) for key, entry in fields.items()}
    _prune(out)
    return out


def discard(artifact_id: str, version: int, page: str, reader: Reader, *, guest: Any = None) -> bool:
    import time

    repo = _repo()
    with repo.engine.begin() as conn:
        _require_live(conn, artifact_id, reader, guest)
        _require_version(conn, artifact_id, version, page)
        stored = repo.get_for_update_in(conn, artifact_id, version, page, reader.kind, reader.id)
        if stored is None:
            return False
        live = {key: entry for key, entry in _decode(stored).items() if not entry.deleted}
        if not live:
            return False
        fields = {**_decode(stored), **tombstones(live, time.time() * 1000)}
        _prune(fields)
        repo.write_in(conn, artifact_id, version, page, reader.kind, reader.id, _encode(fields))
        return True


def parse_cursor(raw: str | None) -> tuple[int, str] | None:
    if not raw:
        return None
    number, _sep, page = raw.partition(":")
    if not number.isdigit() or len(number) > 9 or (page and not _PAGE.fullmatch(page)):
        raise _refuse("invalid_cursor", "cursor is not one this list returned", 400)
    return int(number), page


def unsent(artifact_id: str, reader: Reader, *, cursor: str | None, limit: int) -> dict[str, Any]:
    size = max(1, min(int(limit), LIST_LIMIT))
    rows = _repo().unsent(artifact_id, reader.kind, reader.id, after=parse_cursor(cursor), limit=size + 1)
    more = len(rows) > size
    rows = rows[:size]
    data = [
        {
            "version": int(row["version_number"]),
            "page": str(row["page_key"]),
            "fields": int(row["unsent"]),
            "updated_at": row["updated_at"].isoformat() if row.get("updated_at") is not None else None,
        }
        for row in rows
    ]
    last = data[-1] if data else None
    return {
        "data": data,
        "has_more": more,
        "next_cursor": f"{last['version']}:{last['page']}" if more and last else None,
    }


def resume_version(artifact_id: str, reader: Reader, head: int) -> int | None:
    rows = _repo().unsent(artifact_id, reader.kind, reader.id, after=None, limit=LIST_LIMIT)
    versions = {int(row["version_number"]) for row in rows if not row["page_key"]}
    if len(versions) != 1:
        return None
    (only,) = versions
    return only if only < int(head) else None


def drop_reader(kind: str, reader_id: str) -> int:
    return int(_repo().delete_reader(kind, reader_id))


def prune(days: int | None = None) -> dict[str, int]:
    return {"reader_drafts_pruned": int(_repo().prune_older_than(days if days is not None else retention_days()))}
