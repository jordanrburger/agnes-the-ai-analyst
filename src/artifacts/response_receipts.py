from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts import reader_drafts
from src.artifacts.errors import ArtifactError, NotFound

HEX32 = re.compile(r"[0-9a-f]{32}")
FIELDS = reader_drafts.FIELDS
RATE_LIMIT = "120/minute"
MAX_RETENTION_DAYS = 3650


@dataclass(frozen=True)
class Submission:
    ref: str
    version: int
    page: str
    fields: dict[str, str]
    fingerprint: str


class RefTaken(Exception):
    pass


def _refuse(code: str, message: str, status: int = 422) -> ArtifactError:
    return ArtifactError(code, status, message)


def storable(text: str, name: str) -> str:
    if "\x00" in text:
        raise _refuse("invalid_response", f"the {name} cannot hold a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _refuse("invalid_response", f"the {name} must be valid Unicode text") from exc
    return text


def parse_ref(raw: Any) -> str:
    if not isinstance(raw, str) or not HEX32.fullmatch(raw):
        raise _refuse("invalid_ref", "ref must be 32 lowercase hexadecimal characters")
    return raw


def _version(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > 1_000_000_000:
        raise _refuse("invalid_version", "an answer with a ref names the version it answers")
    return raw


def _fields(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise _refuse("invalid_fields", "fields must be an object")
    if len(raw) > FIELDS:
        raise _refuse("invalid_fields", f"at most {FIELDS} fields per answer")
    out: dict[str, str] = {}
    for key, digest in raw.items():
        if not isinstance(key, str) or not key or len(key) > reader_drafts.KEY_CHARS:
            raise _refuse("invalid_fields", f"a field key must be 1 to {reader_drafts.KEY_CHARS} characters")
        storable(key, "field key")
        if not isinstance(digest, str) or not HEX32.fullmatch(digest):
            raise _refuse("invalid_fields", "a field hash must be 32 lowercase hexadecimal characters")
        out[key] = digest
    return out


def submission(body: dict[str, Any], text: str, title: str | None) -> Submission | None:
    if "ref" not in body:
        return None
    ref = parse_ref(body["ref"])
    version = _version(body.get("version"))
    page = reader_drafts.page_key(body.get("page"))
    named = "fields" in body
    fields = _fields(body["fields"]) if named else {}
    canonical = {
        "body": text,
        "title": title,
        "version": version,
        "page": page,
        "fields": fields if named else None,
    }
    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Submission(ref, version, page, fields, hashlib.sha256(encoded).hexdigest())


def _repo() -> Any:
    from src.repositories import artifact_response_receipts_repo

    return artifact_response_receipts_repo()


def _existing(artifact_id: str, reader: reader_drafts.Reader, sub: Submission) -> dict[str, Any] | None:
    row = _repo().get(artifact_id, reader.kind, reader.id, sub.ref)
    if row is None:
        return None
    if row["fingerprint"] != sub.fingerprint:
        raise ArtifactError("ref_conflict", 409, "an answer with this ref was already saved with other content")
    return row


def _recorder(
    artifact_id: str, reader: reader_drafts.Reader, guest: Any, sub: Submission
) -> Callable[[Connection, str], None]:
    repo = _repo()

    def record(conn: Connection, thread_id: str) -> None:
        reader_drafts._require_live(conn, artifact_id, reader, guest)
        reader_drafts._require_version(conn, artifact_id, sub.version, sub.page)
        written = repo.insert_in(
            conn,
            artifact_id=artifact_id,
            kind=reader.kind,
            reader_id=reader.id,
            ref=sub.ref,
            version=sub.version,
            page=sub.page,
            thread_id=thread_id,
            fields=sub.fields,
            fingerprint=sub.fingerprint,
        )
        if not written:
            raise RefTaken(sub.ref)

    return record


def save(
    artifact_id: str,
    reader: reader_drafts.Reader,
    sub: Submission,
    create: Callable[[Callable[[Connection, str], None]], dict[str, Any]],
    *,
    guest: Any = None,
) -> tuple[dict[str, Any], bool]:
    existing = _existing(artifact_id, reader, sub)
    if existing is not None:
        return existing, False
    reader_drafts._version_live(artifact_id, sub.version, sub.page)
    try:
        thread = create(_recorder(artifact_id, reader, guest, sub))
    except RefTaken:
        existing = _existing(artifact_id, reader, sub)
        if existing is None:
            raise ArtifactError("response_busy", 409, "the answer was not saved; try again") from None
        return existing, False
    except NotFound:
        reader_drafts._version_live(artifact_id, sub.version, sub.page)
        raise
    return {"thread_id": thread["id"], "version_number": thread["version_number"]}, True


def receipt(artifact_id: str, reader: reader_drafts.Reader, ref: str) -> dict[str, Any] | None:
    row = _repo().get(artifact_id, reader.kind, reader.id, parse_ref(ref))
    if row is None:
        return None
    created: datetime | None = row.get("created_at")
    return {
        "ref": row["ref"],
        "version": int(row["version_number"]),
        "page": str(row["page_key"]),
        "created_at": created.isoformat() if created is not None else None,
    }


def sent(artifact_id: str, version: int, page: str, reader: reader_drafts.Reader) -> tuple[dict[str, str], int]:
    repo = _repo()
    rev = int(repo.sent_rev(artifact_id, version, page, reader.kind, reader.id))
    return dict(repo.sent(artifact_id, version, page, reader.kind, reader.id)), rev


def retention_days() -> int:
    from app.instance_config import artifacts_limits

    return min(MAX_RETENTION_DAYS, max(1, int(artifacts_limits()["response_receipt_retention_days"])))


def prune(days: int | None = None) -> dict[str, int]:
    kept = days if days is not None else retention_days()
    return {"response_receipts_pruned": int(_repo().prune_older_than(int(kept)))}
