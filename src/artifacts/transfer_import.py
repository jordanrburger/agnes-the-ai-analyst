from __future__ import annotations

import fcntl
import contextlib
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from src.artifacts import transfer
from src.artifacts.builder import BuiltDocument
from src.artifacts.decisions import (
    MAX_DECIDED_BY_CHARS,
    MAX_DECISION_TEXT_CHARS,
    MAX_DECISION_TITLE_CHARS,
    MAX_DECISIONS_PER_ARTIFACT,
    MAX_SOURCE_THREADS,
)
from src.artifacts.errors import ArtifactError, InvalidContent, StorageFailed, TooLarge
from src.artifacts.import_context import (
    ImportAborted,
    ImportContext,
    ImportedPageVersion,
    ImportedVersion,
    ImportMismatch,
)
from src.artifacts.pages import home_page_id
from src.artifacts.reader_menu import normalize_reader_menu_hidden
from src.artifacts.properties import validate_properties
from src.artifacts.summaries import normalize_keywords, normalize_summary
from src.artifacts.transfer import HOME_PAGE_ID, ArchiveInvalid, FileRef, Manifest, TransferLimits
from src.job_priority import PERSON_STARTED, PERSON_WAITING
from src.repositories import artifact_pages_repo
from src.repositories.artifact_pages_pg import AliasCollision

log = logging.getLogger(__name__)

SWITCH = "artifact_knowledge_spaces"
JOB_KIND = "artifacts-import"
FINALIZER_KIND = "artifacts-import-finalize"
TEMP_PREFIX = "agnes-import-"
STALE_TEMP_SECONDS = 3600
MAX_TEXT = 300
BUSY_RETRY_SECONDS = 60
RENEW_EVERY = 8
RENEW_BYTES = 32 << 20
HEARTBEAT_S = 60
SCAN_CEILING = 20000
ACCEPT_LEASE_S = 3600
RUN_LEASE_S = 300
FAILED_GRACE_S = 3600
MAX_REPORT_ITEMS = 100
MAX_QUERY_REPORT_ITEMS = 2000
REPORT_MAX_BYTES = 256 * 1024
HISTORY_CEILING = 9999
MAX_VERSION_NUMBER = 999999
MAX_UNSUPPORTED_SHOWN = 50
UPLOAD_CHUNK = 1 << 20
STATUSES = ("draft", "final", "trashed")
PRESENTATIONS = ("off", "available", "start")
OPEN_AS_MODES = ("viewer", "full_page")
HEAD_MODES = ("latest", "pinned")
SOURCE_TYPES = ("html", "markdown")
SUMMARY_SOURCES = ("author", "llm")
IMPORT_KEY = "artifacts/{artifact_id}/import/upload.zip"
PROVENANCE_NOTE = (
    "Original author names, dates and ids come from the archive and are claims: they are shown next to the "
    "importer's own name and are never matched to accounts on this instance."
)


class ImportConflict(ArtifactError):
    def __init__(self, existing_id: str) -> None:
        super().__init__(
            "import_conflict",
            409,
            "an archive with the same export id but different content was already imported",
            hint="import the same file again to get that artifact, or pass --as-copy with an idempotency key",
            extra={"artifact_id": existing_id},
        )


class UnsupportedContent(ArtifactError):
    def __init__(self, items: list[str]) -> None:
        super().__init__(
            "unsupported_content",
            422,
            "the archive holds content this instance cannot import yet: " + ", ".join(items[:5]),
            hint="re-export the artifact from an instance that writes only content this version can import",
            extra={"items": items[:MAX_UNSUPPORTED_SHOWN], "count": len(items)},
        )


class IdempotencyKeyReused(ArtifactError):
    def __init__(self) -> None:
        super().__init__(
            "idempotency_key_reused",
            409,
            "this Idempotency-Key was already used for a different file",
            hint="send a new Idempotency-Key for a different archive",
        )


class ImportBusy(ArtifactError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, 429, message, hint="wait for the running import to finish, then try again")


class ImportDisabled(ArtifactError):
    def __init__(self) -> None:
        super().__init__("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")


_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_STATIC_REF = re.compile(r"/_static/([A-Za-z0-9._-]+)")


def scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _CONTROLS.sub("", value)[:MAX_TEXT]
    if isinstance(value, dict):
        return {scrub(str(k)): scrub(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    return value


REPORT_LISTS: dict[str, int] = {
    "unresolved_queries": MAX_QUERY_REPORT_ITEMS,
    "detached_systems": MAX_REPORT_ITEMS,
    "dropped_references": MAX_REPORT_ITEMS,
    "unavailable_targets": MAX_REPORT_ITEMS,
    "space_references": MAX_REPORT_ITEMS,
    "omissions": MAX_REPORT_ITEMS,
    "source_instance_links": MAX_REPORT_ITEMS,
    "missing_static_assets": MAX_REPORT_ITEMS,
    "parts_not_kept": MAX_REPORT_ITEMS,
}


def _size(report: dict[str, Any]) -> int:
    return len(json.dumps(report, ensure_ascii=False).encode("utf-8"))


def fit_report(report: dict[str, Any]) -> dict[str, Any]:
    for key, limit in REPORT_LISTS.items():
        items = report[key]
        report[f"{key}_total"] = len(items)
        report[key] = items[:limit]
        report[f"{key}_more"] = len(items) - len(report[key])
    while _size(report) > REPORT_MAX_BYTES:
        key = max(REPORT_LISTS, key=lambda name: len(report[name]))
        kept = len(report[key]) // 2
        if kept == len(report[key]):
            break
        report[key] = report[key][:kept]
        report[f"{key}_more"] = report[f"{key}_total"] - kept
    return report


def foreign_references(text: str, *, limit: int = MAX_REPORT_ITEMS, seen: set[str] | None = None) -> list[str]:
    from src.artifacts.links import is_local_origin, iter_candidates

    seen = seen if seen is not None else set()
    out: list[str] = []
    if limit <= 0:
        return out
    for raw in iter_candidates(text, ceiling=SCAN_CEILING):
        if raw in seen:
            continue
        seen.add(raw)
        if raw.startswith("/") or not is_local_origin(raw):
            out.append(raw)
            if len(out) >= limit:
                break
    return out


def missing_static_assets(text: str) -> list[str]:
    from app.api.artifacts_reader import _STATIC_FILES, _STATIC_ROOT

    out: list[str] = []
    for name in dict.fromkeys(_STATIC_REF.findall(text)):
        entry = _STATIC_FILES.get(name)
        if entry is None or not (_STATIC_ROOT / entry[0]).is_file():
            out.append(name)
    return out


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def upload_key(artifact_id: str) -> str:
    return IMPORT_KEY.format(artifact_id=artifact_id)


class LockedTemp:
    def __init__(self, kind: str) -> None:
        fd, self.path = tempfile.mkstemp(prefix=f"{TEMP_PREFIX}{kind}-", suffix=".zip")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            _remove(self.path)
            raise

    def release(self) -> None:
        if not self.handle.closed:
            self.handle.close()
        _remove(self.path)


def sweep_stale_temp(older_than_s: int = STALE_TEMP_SECONDS) -> int:
    removed = 0
    cutoff = time.time() - older_than_s
    for path in Path(tempfile.gettempdir()).glob(f"{TEMP_PREFIX}*.zip"):
        try:
            if path.stat().st_mtime >= cutoff:
                continue
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue
        finally:
            os.close(fd)
    return removed


class UploadSpool:
    def __init__(self, limit: int) -> None:
        sweep_stale_temp()
        self._temp = LockedTemp("upload")
        self.path = self._temp.path
        self._handle = self._temp.handle
        self._sha = hashlib.sha256()
        self._md5 = hashlib.md5(usedforsecurity=False)
        self.size = 0
        self.limit = limit

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.limit:
            raise TooLarge(
                f"the upload is over the {self.limit} byte limit",
                hint="raise artifacts.limits.max_transfer_bytes in /admin/server-config",
            )
        self._sha.update(chunk)
        self._md5.update(chunk)
        self._handle.write(chunk)

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.flush()

    def discard(self) -> None:
        self._temp.release()

    @property
    def sha256(self) -> str:
        return self._sha.hexdigest()

    @property
    def md5(self) -> str:
        return self._md5.hexdigest()


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _unstorable(manifest: Manifest) -> None:
    for text in _strings(manifest.model_dump(mode="json")):
        if "\x00" in text:
            raise ArchiveInvalid("the manifest holds a NUL character", reason="unstorable", member="manifest.json")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ArchiveInvalid(
                "the manifest holds text that is not valid Unicode", reason="unstorable", member="manifest.json"
            ) from exc


def _guard(member: str, call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return call(*args, **kwargs)
    except ArchiveInvalid:
        raise
    except ArtifactError as exc:
        raise ArchiveInvalid(f"{member}: {exc.message}", reason="unstorable", member=member) from exc
    except ValueError as exc:
        raise ArchiveInvalid(f"{member}: {exc}", reason="unstorable", member=member) from exc


def _within(name: str, value: str | None, limit: int, *, required: bool = False) -> None:
    if required and not (value or "").strip():
        raise InvalidContent(f"{name} is required")
    if value is not None and len(value) > limit:
        raise InvalidContent(f"{name} is over {limit} characters")


def _unsupported_content(manifest: Manifest) -> list[str]:
    items: list[str] = []
    for revision in manifest.page_revisions():
        files = revision.files
        reasons = [
            name
            for name, present in (
                ("queries", files.queries is not None),
                ("cover", files.cover is not None),
                ("html_only", files.source is None),
                (
                    "system_refs",
                    any(
                        (
                            revision.design_system_ref,
                            revision.content_system_ref,
                            revision.writing_style_ref,
                        )
                    ),
                ),
            )
            if present
        ]
        if reasons:
            items.append(f"revision:{revision.page_id}:v{revision.number}({','.join(reasons)})")
    if "page_tree" in manifest.required_capabilities:
        from src.artifacts import page_tree

        if not page_tree.enabled():
            items.append("capability:page_tree")
    if "original_dates" in manifest.required_capabilities:
        from src.artifacts import original_dates

        if not original_dates.enabled():
            items.append("capability:original_dates")
    if "origin" in manifest.required_capabilities:
        from src.artifacts import page_tree

        if not page_tree.enabled():
            items.append("capability:origin")
    return items


def _check_assets(manifest: Manifest) -> None:
    if not manifest.assets:
        return
    from src.artifacts import assets as asset_service

    configured = asset_service.limits()
    for asset in manifest.assets:
        if asset.size == 0:
            raise ArchiveInvalid(f"asset {asset.id[:12]} is empty", reason="unstorable", member=asset.path)
        if asset.filename is not None:
            _guard(asset.path, asset_service.stored_filename, asset.filename)
    if len(manifest.assets) > configured["max_assets_per_artifact"]:
        raise ArtifactError(
            "asset_count_exceeded",
            413,
            f"the archive holds {len(manifest.assets)} uploaded files; one artifact keeps at most "
            f"{configured['max_assets_per_artifact']}",
            hint="raise artifacts.limits.max_assets_per_artifact in /admin/server-config",
        )
    total = sum(asset.size for asset in manifest.assets)
    if total > configured["max_asset_bytes_per_artifact"]:
        raise ArtifactError(
            "asset_quota_exceeded",
            413,
            f"the archive's uploaded files are {total} bytes; one artifact keeps at most "
            f"{configured['max_asset_bytes_per_artifact']}",
            hint="raise artifacts.limits.max_asset_bytes_per_artifact in /admin/server-config",
        )


def validate_importable(svc: Any, manifest: Manifest) -> None:
    from src.artifacts.service import ArtifactsService as Svc

    _unstorable(manifest)
    art = manifest.artifact
    cap = HISTORY_CEILING
    pages = {p.id: p for p in manifest.pages}
    home = pages[HOME_PAGE_ID]
    _guard("artifact.title", Svc._check_title, art.title)
    if art.status not in STATUSES:
        raise ArchiveInvalid(f"unknown artifact status {art.status!r}", reason="unstorable", member="artifact.status")
    if art.presentation not in PRESENTATIONS:
        raise ArchiveInvalid("unknown presentation mode", reason="unstorable", member="artifact.presentation")
    if art.open_as not in OPEN_AS_MODES:
        raise ArchiveInvalid("unknown open_as mode", reason="unstorable", member="artifact.open_as")
    if home.head_mode is not None and home.head_mode not in HEAD_MODES:
        raise ArchiveInvalid("unknown head mode", reason="unstorable", member="pages[home].head_mode")
    _guard("artifact.reader_menu_hidden", normalize_reader_menu_hidden, list(art.reader_menu_hidden))
    if len(manifest.revisions) > cap:
        raise ArchiveInvalid(
            f"the archive holds {len(manifest.revisions)} revisions; one import takes at most {cap}",
            reason="too_many_versions",
            member="revisions",
        )
    home_revisions = manifest.home_revisions()
    if not home_revisions:
        raise ArchiveInvalid("the archive holds no version", reason="unstorable", member="revisions")
    if len(home_revisions) > cap:
        raise ArchiveInvalid(
            f"the archive holds {len(home_revisions)} versions; this instance keeps {cap} per artifact",
            reason="too_many_versions",
            member="revisions",
        )
    for revision in home_revisions:
        where = f"revisions[home:v{revision.number}]"
        if revision.number > MAX_VERSION_NUMBER:
            raise ArchiveInvalid(
                f"a version number above {MAX_VERSION_NUMBER} cannot be kept", reason="unstorable", member=where
            )
        _guard(where, Svc._check_title, revision.title)
        _guard(where, Svc._check_note, revision.note)
        _guard(where, normalize_summary, revision.summary)
        _guard(where, normalize_keywords, revision.keywords, allow_generic=True)
        _guard(where, validate_properties, revision.properties)
        if revision.source_type == "sheet":
            raise ArchiveInvalid("a Sheet cannot be imported from an archive", reason="unsupported", member=where)
        if revision.source_type not in SOURCE_TYPES:
            raise ArchiveInvalid("unknown source type", reason="unstorable", member=where)
    highest = max(revision.number for revision in home_revisions)
    if art.next_version is not None and not highest < art.next_version <= MAX_VERSION_NUMBER + 1:
        raise ArchiveInvalid(
            f"the next version number must be above {highest} and at most {MAX_VERSION_NUMBER + 1}",
            reason="inconsistent_manifest",
            member="artifact.next_version",
        )
    per_page: dict[str, int] = {}
    for revision in manifest.page_revisions():
        where = f"revisions[{revision.page_id}:v{revision.number}]"
        per_page[revision.page_id] = per_page.get(revision.page_id, 0) + 1
        if per_page[revision.page_id] > cap:
            raise ArchiveInvalid(
                "a page holds more versions than the instance keeps", reason="too_many_versions", member=where
            )
        _guard(where, Svc._check_title, revision.title)
        _guard(where, Svc._check_note, revision.note)
        _guard(where, normalize_summary, revision.summary)
        _guard(where, normalize_keywords, revision.keywords, allow_generic=True)
        _guard(where, validate_properties, revision.properties)
        if revision.source_type == "sheet":
            raise ArchiveInvalid("a Sheet cannot be imported from an archive", reason="unsupported", member=where)
        if revision.source_type not in SOURCE_TYPES:
            raise ArchiveInvalid("unknown source type", reason="unstorable", member=where)
        if revision.source_type == "html":
            from src.artifacts.spaces import reader_enabled

            if not reader_enabled():
                raise ArchiveInvalid(
                    "the archive holds HTML pages, which need the Space reader switched on",
                    reason="unsupported",
                    member=where,
                )
    for page in manifest.pages:
        gains = 1 if page.id == HOME_PAGE_ID or transfer.ALIAS_FORMAT.fullmatch(page.id) else 0
        if len(page.aliases) + gains > transfer.MAX_PAGE_ALIASES:
            raise ArchiveInvalid(
                "a page carries more aliases than a later export can hold",
                reason="inconsistent_manifest",
                member=f"pages[{page.id}].aliases",
            )
    for page in manifest.pages:
        if page.id == HOME_PAGE_ID:
            continue
        where = f"pages[{page.id}]"
        if not page.title.strip() or len(page.title) > 500:
            raise ArchiveInvalid("a page title must hold 1 to 500 characters", reason="unstorable", member=where)
    unsupported = _unsupported_content(manifest)
    if unsupported:
        raise UnsupportedContent(unsupported)
    _check_assets(manifest)
    for comment in manifest.comments:
        where = f"comments[{comment.id}]"
        _guard(
            where,
            Svc.validate_comment_input,
            body=comment.body,
            selector=comment.target.selector,
            version_number=comment.target.revision if comment.target.revision is not None else 0,
            title=comment.title,
        )
        for reply in comment.replies:
            _guard(where, Svc.validate_reply_input, body=reply.body)
    if len(manifest.decisions) > MAX_DECISIONS_PER_ARTIFACT:
        raise ArchiveInvalid("the archive holds too many decisions", reason="unstorable", member="decisions")
    superseded: set[str] = set()
    for decision in manifest.decisions:
        where = f"decisions[{decision.id}]"
        _guard(where, _within, "title", decision.title, MAX_DECISION_TITLE_CHARS, required=True)
        _guard(where, _within, "statement", decision.statement, MAX_DECISION_TEXT_CHARS)
        _guard(where, _within, "rationale", decision.rationale, MAX_DECISION_TEXT_CHARS)
        _guard(where, _within, "decided_by_name", decision.decided_by_name, MAX_DECIDED_BY_CHARS)
        if len(decision.source_thread_ids) > MAX_SOURCE_THREADS:
            raise ArchiveInvalid("a decision cites too many comments", reason="unstorable", member=where)
        if decision.supersedes is not None:
            if decision.supersedes in superseded:
                raise ArchiveInvalid("two decisions supersede the same decision", reason="unstorable", member=where)
            superseded.add(decision.supersedes)


def _initial_progress(manifest: Manifest, *, sha256: str, size: int, key: str | None, as_copy: bool) -> dict[str, Any]:
    counts = manifest.counts()
    return {
        "phase": "queued",
        "sha256": sha256,
        "size": size,
        "export_id": manifest.export_id,
        "idempotency_key": key,
        "as_copy": as_copy,
        "totals": counts,
        "versions": {},
        "pages": {},
        "page_versions": {},
        "threads": {},
        "decisions": {},
    }


def _original_claim(manifest: Manifest) -> dict[str, Any]:
    origin = manifest.artifact.imported_from
    if origin is not None:
        return origin.model_dump(mode="json")
    return {
        "export_id": manifest.export_id,
        "base_url": manifest.source.base_url,
        "artifact_id": manifest.source.artifact_id,
        "exported_at": manifest.exported_at.isoformat(),
    }


def _stale(row: dict[str, Any]) -> bool:
    lease = row.get("import_lease_until")
    return row.get("import_state") == "importing" and (lease is None or lease < datetime.now(UTC))


@dataclass(frozen=True)
class Accepted:
    row: dict[str, Any]
    created: bool


def _existing(repo: Any, conn: Any, owner: str, spool: UploadSpool, as_copy: bool, key: str | None) -> dict | None:
    if as_copy:
        return repo.find_import(conn, owner_user_id=owner, key=key)
    return repo.find_import(conn, owner_user_id=owner, digest=spool.sha256)


def _same_file(existing: dict[str, Any], spool: UploadSpool) -> None:
    recorded = (existing.get("import_progress") or {}).get("sha256")
    if recorded and recorded != spool.sha256:
        raise IdempotencyKeyReused()


def accept(
    *,
    svc: Any,
    owner_user_id: str,
    spool: UploadSpool,
    as_copy: bool,
    idempotency_key: str | None,
    visibility: str | None = None,
    origin: dict[str, Any] | None = None,
    owner_limit: int = 1,
) -> Accepted:
    from app.instance_config import artifacts_config, artifacts_limits
    from src.models.artifacts import ARTIFACT_VISIBILITIES

    if not switch_on():
        raise ImportDisabled()
    if visibility is not None and visibility not in ARTIFACT_VISIBILITIES:
        raise InvalidContent("unknown visibility")
    if as_copy and not idempotency_key:
        raise InvalidContent("--as-copy needs an Idempotency-Key header so a retried request does not copy twice")
    repo = svc.repo
    spool.close()
    limits = TransferLimits.from_config()
    manifest = transfer.validate_archive(spool.path, limits)
    validate_importable(svc, manifest)
    for _ in range(3):
        with repo.engine.connect() as conn:
            existing = _existing(repo, conn, owner_user_id, spool, as_copy, idempotency_key)
        if existing is None:
            break
        _same_file(existing, spool)
        if not _stale(existing):
            return Accepted(existing, False)
        purge_import(svc, existing["id"], now=datetime.now(UTC), failed_before=datetime.now(UTC))
    artifact_id = new_artifact_id()
    cfg = artifacts_config()
    title = manifest.artifact.title.strip()
    progress = _initial_progress(
        manifest, sha256=spool.sha256, size=spool.size, key=idempotency_key if as_copy else None, as_copy=as_copy
    )
    if origin is not None:
        progress["origin"] = origin
    instance_cap = int(artifacts_limits()["max_concurrent_imports"])
    with repo.engine.begin() as conn:
        repo.import_accept_lock(conn)
        existing = _existing(repo, conn, owner_user_id, spool, as_copy, idempotency_key)
        if existing is not None:
            _same_file(existing, spool)
            if not _stale(existing):
                return Accepted(existing, False)
            raise ImportBusy("import_in_progress", "an earlier import of this file is still being cleaned up")
        if not as_copy:
            clash = repo.find_import(conn, owner_user_id=owner_user_id, export_id=manifest.export_id)
            if clash is not None:
                raise ImportConflict(clash["id"])
        if repo.count_importing(conn, owner_user_id=owner_user_id) >= max(owner_limit, 1):
            raise ImportBusy("import_in_progress", "you already have an import running")
        if repo.count_importing(conn) >= instance_cap:
            raise ImportBusy("import_capacity", "this instance is running as many imports as it allows")
        repo.create_import_operation(
            conn,
            artifact_id=artifact_id,
            owner_user_id=owner_user_id,
            title=title,
            visibility=visibility or cfg["default_visibility"],
            instance_audience="shared",
            reader_menu=bool(cfg["reader_menu_default"]),
            digest=None if as_copy else spool.sha256,
            lease_seconds=ACCEPT_LEASE_S,
            progress=progress,
            imported_from=_original_claim(manifest),
            origin=manifest.artifact.origin,
        )
    row = repo.get_import_row(artifact_id)
    return Accepted(row or {"id": artifact_id, "import_state": "importing"}, True)


def new_artifact_id() -> str:
    from src.artifacts import ids

    return ids.new_id()


def enqueue_job(artifact_id: str) -> None:
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        JOB_KIND,
        {"artifact_id": artifact_id},
        priority=PERSON_STARTED,
        idempotency_key=f"{JOB_KIND}:{artifact_id}",
        max_attempts=3,
    )


@contextmanager
def _unleased_claim(svc: Any, artifact_id: str) -> Iterator[Any]:
    with svc.repo.engine.begin() as conn:
        row = conn.execute(
            sa.text(
                "SELECT import_state, import_progress ->> 'lease' AS lease FROM artifacts WHERE id = :id FOR UPDATE"
            ),
            {"id": artifact_id},
        ).first()
        yield conn if row is not None and row[0] == "importing" and not row[1] else None


def _job_pending(conn: Any, artifact_id: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT 1 FROM jobs WHERE idempotency_key = :k AND status IN ('queued', 'running')"),
            {"k": f"{JOB_KIND}:{artifact_id}"},
        ).first()
        is not None
    )


def _fail_unrepaired(svc: Any, artifact_id: str, error: str, *, upload_missing: bool) -> None:
    with _unleased_claim(svc, artifact_id) as conn:
        if conn is None or _job_pending(conn, artifact_id):
            return
        if upload_missing and svc.store.last_modified(upload_key(artifact_id)) is not None:
            return
        svc.repo.fail_unleased_in(conn, artifact_id, error)


def finish_accept(svc: Any, accepted: Accepted, spool: UploadSpool) -> None:
    row = accepted.row
    artifact_id = row["id"]
    if not accepted.created:
        progress = row.get("import_progress") or {}
        if (
            row.get("import_state") == "importing"
            and not progress.get("lease")
            and progress.get("sha256") == spool.sha256
        ):
            try:
                with _unleased_claim(svc, artifact_id) as conn:
                    if conn is not None:
                        if svc.store.last_modified(upload_key(artifact_id)) is None:
                            svc.store.put_file(spool.path, upload_key(artifact_id), spool.md5)
                        enqueue_job(artifact_id)
            except Exception:
                log.warning("artifacts: could not re-queue the import of %s", artifact_id, exc_info=True)
        return
    try:
        svc.store.put_file(spool.path, upload_key(artifact_id), spool.md5)
    except Exception as exc:
        _fail_unrepaired(svc, artifact_id, "the upload could not be stored", upload_missing=True)
        raise StorageFailed(
            "could not store the uploaded archive; nothing was imported",
            hint="the object store rejected the upload — retry, and check artifacts.object_store",
        ) from exc
    try:
        enqueue_job(artifact_id)
    except Exception as exc:
        _fail_unrepaired(svc, artifact_id, "the import could not be queued", upload_missing=False)
        raise StorageFailed("could not queue the import; nothing was imported", hint="retry the import") from exc


def public_state(row: dict[str, Any]) -> str:
    return row.get("import_state") or "complete"


def public_progress(row: dict[str, Any]) -> dict[str, int]:
    progress = row.get("import_progress") or {}
    totals = progress.get("totals") or {}
    done = {
        "versions": len(progress.get("versions") or {}),
        "page_versions": len(progress.get("page_versions") or {}),
        "comments": len(progress.get("threads") or {}),
        "decisions": len(progress.get("decisions") or {}),
    }
    out: dict[str, int] = {}
    for name, count in done.items():
        out[f"{name}_done"] = count
        out[f"{name}_total"] = int(totals.get(name, 0))
    return out


def public_status(row: dict[str, Any]) -> dict[str, Any]:
    progress = row.get("import_progress") or {}
    return {
        "artifact_id": row["id"],
        "import_state": public_state(row),
        "phase": progress.get("phase"),
        "progress": public_progress(row),
        "error": row.get("import_error"),
        "report": progress.get("report"),
    }


class ArchiveReader:
    def __init__(self, path: str, limits: TransferLimits) -> None:
        self.limits = limits
        self.size = os.path.getsize(path)
        self._handle = open(path, "rb")  # noqa: SIM115
        self._zip = zipfile.ZipFile(path)
        self._names = transfer.archive_index(self._zip.infolist())

    def read(self, ref: FileRef, *, text: bool) -> bytes:
        info = self._names[unicodedata.normalize("NFC", ref.path)]
        digest, size, data = transfer._stream_member(
            self._handle,
            info,
            self.size,
            file_cap=self.limits.max_file_bytes,
            budget=[self.limits.max_file_bytes],
            text=text,
            keep=True,
            size_hint=transfer.PAGE_SIZE_HINT,
        )
        if digest != ref.sha256 or size != ref.size:
            raise ArchiveInvalid(
                f"{ref.path} no longer matches its checksum", reason="checksum_mismatch", member=ref.path
            )
        return data or b""

    def stream_asset(self, ref: FileRef, spool: Any) -> None:
        info = self._names[unicodedata.normalize("NFC", ref.path)]
        for chunk in transfer._entry_chunks(self._handle, info, self.size):
            spool.write(chunk)
        spool.close()
        if spool.size != ref.size or spool.sha256 != ref.sha256:
            raise ArchiveInvalid(
                f"{ref.path} no longer matches its checksum", reason="checksum_mismatch", member=ref.path
            )

    def close(self) -> None:
        self._zip.close()
        self._handle.close()


def _download_upload(
    store: Any, artifact_id: str, expected_sha: str, limit: int, renew: Callable[[], None]
) -> LockedTemp:
    temp = LockedTemp("run")
    digest = hashlib.sha256()
    size = 0
    since_renewal = 0
    try:
        for chunk in store.iter_bytes(upload_key(artifact_id), UPLOAD_CHUNK):
            size += len(chunk)
            since_renewal += len(chunk)
            if since_renewal >= RENEW_BYTES:
                renew()
                since_renewal = 0
            if size > limit:
                raise TooLarge("the stored upload is over the transfer limit")
            digest.update(chunk)
            temp.handle.write(chunk)
        temp.handle.flush()
    except KeyError as exc:
        temp.release()
        raise ImportMismatch("the uploaded archive is missing from the object store") from exc
    except BaseException:
        temp.release()
        raise
    if digest.hexdigest() != expected_sha:
        temp.release()
        raise ImportMismatch("the stored archive changed after it was uploaded")
    return temp


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _claim_name(entry_name: str | None, provenance: transfer.Provenance | None) -> str | None:
    if provenance is not None and provenance.author_name:
        return provenance.author_name
    return entry_name


def _claim_time(entry_time: datetime | None, provenance: transfer.Provenance | None) -> datetime | None:
    if provenance is not None and provenance.created_at is not None:
        return provenance.created_at
    return entry_time


def _claim_id(own: str, provenance: transfer.Provenance | None) -> str:
    if provenance is not None and provenance.original_id:
        return provenance.original_id
    return own


class _Replay:
    def __init__(
        self,
        *,
        svc: Any,
        ctx: ImportContext,
        manifest: Manifest,
        reader: ArchiveReader,
        progress: dict[str, Any],
    ) -> None:
        self.svc = svc
        self.repo = svc.repo
        self.ctx = ctx
        self.manifest = manifest
        self.reader = reader
        self.progress = progress
        self.artifact_id = ctx.artifact_id
        self.actor = {"id": ctx.owner_user_id}
        self.vmap = {int(k): int(v) for k, v in (progress.get("versions") or {}).items()}
        self.pmap: dict[str, str] = dict(progress.get("pages") or {})
        self.pvmap = {k: int(v) for k, v in (progress.get("page_versions") or {}).items()}
        self.tmap: dict[str, str] = dict(progress.get("threads") or {})
        self.dmap: dict[str, str] = dict(progress.get("decisions") or {})
        self._systems: dict[tuple[str, str | None, str | None], tuple[str | None, str | None]] = {}
        self.unavailable: list[dict[str, Any]] = []

    def renew(self) -> None:
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)

    def set_phase(self, phase: str) -> None:
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)
            self.ctx.record(conn, ["phase"], phase)

    def reset_unfinished(self) -> None:
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)
            keys = self.repo.reset_import_allocator(conn, self.artifact_id)
            self.repo.enqueue_blob_deletions(conn, self.artifact_id, keys)

    def run(self) -> None:
        self.reset_unfinished()
        self.assets()
        self.set_phase("versions")
        self.versions()
        self.set_phase("pages")
        self.home_aliases()
        self.pages()
        self.set_phase("cover")
        self.cover()
        self.set_phase("comments")
        self.comments()
        self.set_phase("decisions")
        self.decisions()

    @contextlib.contextmanager
    def heartbeat(self) -> Iterator[None]:
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(HEARTBEAT_S):
                try:
                    self.renew()
                except (ArtifactError, sa.exc.SQLAlchemyError):
                    return

        worker = threading.Thread(target=beat, daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join(timeout=5)

    def authorize(self, conn: Any = None) -> None:
        if conn is not None:
            self.ctx.fence(conn)
            return
        with self.repo.engine.begin() as own:
            self.ctx.fence(own)

    def assets(self) -> None:
        entries = sorted(self.manifest.assets, key=lambda a: a.id)
        if not entries:
            return
        from src.artifacts import asset_refs

        repo = asset_refs.assets_repo()
        if repo is None:
            raise ArtifactError("asset_unavailable", 409, "uploaded files cannot be stored on this backend")
        self.set_phase("assets")
        for entry in entries:
            self.import_asset(repo, entry)

    def import_asset(self, repo: Any, entry: transfer.AssetEntry) -> None:
        from src.artifacts import assets as asset_service

        holder = f"import:{self.artifact_id}"
        configured = asset_service.limits()
        existing = repo.get(self.artifact_id, entry.id)
        if existing is not None and existing["state"] == "ready":
            repo.reserve(
                self.artifact_id,
                entry.id,
                size=int(existing["size"]),
                media_type=existing["media_type"],
                media_class=existing["media_class"],
                filename=existing.get("filename"),
                actor=self.ctx.owner_user_id,
                holder=holder,
                max_bytes=configured["max_asset_bytes_per_artifact"],
                max_count=configured["max_assets_per_artifact"],
                pending_ttl_s=asset_service.PENDING_TTL_S,
                lease_ttl_s=asset_service.LEASE_TTL_S,
                guard=self.authorize,
            )
            return
        if existing is not None and existing["state"] == "pending":
            repo.abandon_pending(self.artifact_id, entry.id, int(existing["generation"]), self.authorize)
        spool = asset_service.AssetSpool(configured["max_asset_bytes"])
        try:
            self.reader.stream_asset(FileRef(path=entry.path, sha256=entry.id, size=entry.size), spool)
            with self.heartbeat():
                asset_service.upload(
                    artifact_id=self.artifact_id,
                    actor_id=self.ctx.owner_user_id,
                    spool=spool,
                    filename=asset_service.stored_filename(entry.filename),
                    authorize=self.authorize,
                    store=self.svc.store,
                    assets=repo,
                    holder=holder,
                )
        finally:
            spool.discard()
        self.renew()

    def resolve_systems(self, version: transfer.RevisionEntry) -> dict[str, Any]:
        from src.artifacts.service import RefChange

        viewer = self.ctx.owner_user_id
        design: tuple[str | None, str | None] = (None, None)
        if version.design_system_ref:
            design_key = ("design", version.design_system_ref, None)
            if design_key not in self._systems:
                try:
                    canonical = self.svc._check_design_system_ref(version.design_system_ref, self.svc.design_systems)
                    self._systems[design_key] = (canonical, "resolved")
                except ArtifactError:
                    self._systems[design_key] = (None, None)
            design = self._systems[design_key]
        out: dict[str, Any] = {"design": design}
        for name, ref, digest, resolver in (
            ("content", version.content_system_ref, version.content_system_digest, self.svc.resolve_content_system_ref),
            ("style", version.writing_style_ref, version.writing_style_digest, self.svc.resolve_writing_style_ref),
        ):
            found: tuple[str | None, str | None] = (None, None)
            if ref:
                system_key = (name, ref, digest)
                if system_key not in self._systems:
                    try:
                        resolved = resolver(RefChange.of(ref), None, viewer)
                        self._systems[system_key] = resolved if not digest or resolved[1] == digest else (None, None)
                    except ArtifactError:
                        self._systems[system_key] = (None, None)
                found = self._systems[system_key]
            out[name] = found
        return out

    def archived_cover(self, version: transfer.RevisionEntry) -> Any:
        ref = version.files.cover
        if ref is None:
            return None
        import base64

        from src.artifacts import covers

        mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(
            ref.path.rsplit(".", 1)[-1].lower()
        )
        if mime is None:
            return None
        data = self.reader.read(ref, text=False)
        try:
            return covers.normalize_image(f"data:{mime};base64,{base64.b64encode(data).decode()}")
        except ArtifactError:
            return None

    def queries_evidence(self, version: transfer.RevisionEntry) -> bytes | None:
        if version.files.queries is None:
            return None
        return self.reader.read(version.files.queries, text=True)

    def versions(self) -> None:
        keep_numbers = all(source == written for source, written in self.vmap.items())
        for version in sorted(self.manifest.home_revisions(), key=lambda v: v.number):
            if version.number in self.vmap:
                continue
            html = self.reader.read(version.files.html, text=True).decode("utf-8")
            source = self.reader.read(version.files.source, text=True) if version.files.source else None
            evidence = self.queries_evidence(version)
            systems = self.resolve_systems(version)
            base = self.vmap.get(version.base_revision) if version.base_revision is not None else None
            summary = normalize_summary(version.summary)
            imported = ImportedVersion(
                cover=self.archived_cover(version),
                original_number=version.number,
                original_id=_claim_id(str(version.number), version.provenance),
                html_sha256=version.files.html.sha256,
                author_name=_claim_name(version.author_name, version.provenance),
                created_at=_claim_time(version.finalized_at or version.reserved_at, version.provenance),
                summary_source=version.summary_source if version.summary_source in SUMMARY_SOURCES else None,
                queries_evidence=evidence,
                keep_number=keep_numbers,
            )
            written = self.svc._write_version(
                artifact_id=self.artifact_id,
                actor=self.actor,
                built=(
                    BuiltDocument(html=html, title=version.title, source_type=version.source_type),
                    source,
                    "source.md" if source is not None else None,
                ),
                note=version.note,
                base_version=base,
                design_system_ref=systems["design"][0],
                design_system_ref_state=systems["design"][1],
                content_system=systems["content"],
                writing_style=systems["style"],
                queries=None,
                summary=summary,
                keywords=normalize_keywords(version.keywords, allow_generic=True),
                properties=dict(version.properties),
                state="live",
                import_ctx=self.ctx,
                imported=imported,
            )
            if version.files.parts:
                from src.artifacts.composed_publish import ComposedArtifacts

                ComposedArtifacts(self.svc).attach_imported(
                    self.artifact_id,
                    int(written["number"]),
                    {label: self.reader.read(ref, text=False) for label, ref in version.files.parts.items()},
                    version.files.html.sha256,
                    version.title,
                )
            self.vmap[version.number] = int(written["number"])
        source_next = self.manifest.artifact.next_version
        if keep_numbers and source_next is not None:
            with self.repo.engine.begin() as conn:
                self.ctx.fence(conn)
                self.repo.claim_version_number(conn, self.artifact_id, source_next - 1)

    def import_pages(self) -> list[transfer.PageEntry]:
        return sorted((p for p in self.manifest.pages if p.id != HOME_PAGE_ID), key=lambda p: (p.position, p.id))

    def home_aliases(self) -> None:
        if self.progress.get("home_aliases"):
            return
        from src.artifacts.pages import home_page_id

        own = home_page_id(self.artifact_id)
        aliases = [a for a in self.home_page().aliases if a != own]
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)
            if aliases:
                try:
                    artifact_pages_repo().add_aliases(conn, self.artifact_id, own, aliases)
                except AliasCollision as exc:
                    raise transfer.ArchiveInvalid(
                        "a page alias collides with a page id or another alias",
                        reason="inconsistent_manifest",
                        member="pages[home].aliases",
                    ) from exc
            self.ctx.record(conn, ["home_aliases"], True)
        self.progress["home_aliases"] = True

    def pages(self) -> None:
        by_page: dict[str, list[transfer.RevisionEntry]] = {}
        for revision in self.manifest.page_revisions():
            by_page.setdefault(revision.page_id, []).append(revision)
        for page in self.import_pages():
            for pv in sorted(by_page.get(page.id, []), key=lambda v: v.number):
                token = f"{page.id}:{pv.number}"
                if token in self.pvmap:
                    continue
                create = page.id not in self.pmap
                page_id = self.pmap.get(page.id) or "ap_" + uuid.uuid4().hex
                html = self.reader.read(pv.files.html, text=True).decode("utf-8")
                source = self.reader.read(pv.files.source, text=True) if pv.files.source else b""
                base = self.pvmap.get(f"{page.id}:{pv.base_revision}") if pv.base_revision is not None else None
                written = self.svc._write_version(
                    artifact_id=self.artifact_id,
                    actor=self.actor,
                    built=(
                        BuiltDocument(html=html, title=pv.title, source_type=pv.source_type),
                        source,
                        "source.md",
                    ),
                    note=pv.note,
                    base_version=base,
                    design_system_ref=None,
                    state="live",
                    page_id=page_id,
                    create_page=create,
                    summary=normalize_summary(pv.summary),
                    keywords=normalize_keywords(pv.keywords, allow_generic=True),
                    properties=dict(pv.properties),
                    import_ctx=self.ctx,
                    imported=ImportedPageVersion(
                        original_page_id=page.id,
                        original_number=pv.number,
                        original_id=_claim_id(f"{page.id}:v{pv.number}", pv.provenance),
                        aliases=tuple(
                            dict.fromkeys(
                                [*page.aliases, *([page.id] if transfer.ALIAS_FORMAT.fullmatch(page.id) else [])]
                            )
                        ),
                        html_sha256=pv.files.html.sha256,
                        author_name=_claim_name(pv.author_name, pv.provenance),
                        created_at=_claim_time(pv.finalized_at or pv.reserved_at, pv.provenance),
                        summary_source=pv.summary_source if pv.summary_source in SUMMARY_SOURCES else None,
                    ),
                )
                self.pmap[page.id] = page_id
                self.pvmap[token] = int(written["number"])

    def cover(self) -> None:
        cover = self.manifest.artifact.cover
        if cover is None or self.progress.get("cover_key"):
            return
        import base64

        from src.artifacts import covers

        ext = cover.path.rsplit(".", 1)[-1].lower()
        mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(ext)
        if mime is None:
            return
        data = self.reader.read(cover, text=False)
        try:
            normalized = covers.normalize_image(f"data:{mime};base64,{base64.b64encode(data).decode()}")
        except ArtifactError:
            return
        key = self.svc._upload_cover(self.artifact_id, normalized)
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)
            self.ctx.record(conn, ["cover_key"], key)
            self.ctx.record(conn, ["cover_sha256"], normalized.sha256)
        self.progress["cover_key"], self.progress["cover_sha256"] = key, normalized.sha256

    def note_unavailable(self, kind: str, owner: str, revision: int | None, page_id: str = HOME_PAGE_ID) -> None:
        if revision is not None and not self.known_revision(page_id, revision):
            self.unavailable.append({"kind": kind, "id": owner, "revision": revision})

    def map_version(self, number: int | None, page_id: str = HOME_PAGE_ID) -> int:
        if number is None:
            return 0
        if page_id == HOME_PAGE_ID:
            return self.vmap.get(number, 0)
        return self.pvmap.get(f"{page_id}:{number}", 0)

    def stored_page(self, page_id: str) -> str | None:
        if page_id == HOME_PAGE_ID:
            return home_page_id(self.artifact_id)
        return self.pmap.get(page_id)

    def known_revision(self, page_id: str, number: int | None) -> bool:
        if number is None:
            return True
        if page_id == HOME_PAGE_ID:
            return number in self.vmap
        return f"{page_id}:{number}" in self.pvmap

    def comments(self) -> None:
        for comment in self.manifest.comments:
            page_id = comment.target.page_id
            stored_page = self.stored_page(page_id)
            if stored_page is None:
                self.unavailable.append({"kind": "comment_page", "id": comment.id, "revision": None})
                continue
            self.note_unavailable("comment", comment.id, comment.target.revision, page_id)
            if comment.status == "addressed":
                self.note_unavailable("comment_addressed_in", comment.id, comment.addressed_in_revision, page_id)
            if comment.id in self.tmap:
                continue
            addressed = (
                self.map_version(comment.addressed_in_revision, page_id) if comment.status == "addressed" else None
            )
            replies = [
                {
                    "body": reply.body,
                    "author_name": _claim_name(reply.author_name, reply.provenance),
                    "created_at": _claim_time(reply.created_at, reply.provenance),
                    "original_id": _claim_id(reply.id, reply.provenance),
                }
                for reply in comment.replies
            ]
            with self.repo.engine.begin() as conn:
                new_id = self.svc.comments.import_thread(
                    conn,
                    self.ctx,
                    artifact_id=self.artifact_id,
                    page_id=stored_page,
                    version_number=self.map_version(comment.target.revision, page_id),
                    selector=comment.target.selector,
                    title=comment.title,
                    body=comment.body,
                    origin=comment.origin,
                    status=comment.status,
                    addressed_in_version=addressed,
                    status_note=comment.status_note,
                    status_at=comment.status_at,
                    imported_author_name=_claim_name(comment.author_name, comment.provenance),
                    imported_created_at=_claim_time(comment.created_at, comment.provenance),
                    imported_original_id=_claim_id(comment.id, comment.provenance),
                    imported_status_by_name=comment.status_by_name,
                    replies=replies,
                )
                self.ctx.record(conn, ["threads", comment.id], new_id)
            self.tmap[comment.id] = new_id

    def decision_order(self) -> list[transfer.DecisionEntry]:
        by_id = {d.id: d for d in self.manifest.decisions}
        ordered: list[transfer.DecisionEntry] = []
        seen: set[str] = set()

        def visit(decision: transfer.DecisionEntry) -> None:
            if decision.id in seen:
                return
            seen.add(decision.id)
            if decision.supersedes is not None:
                visit(by_id[decision.supersedes])
            ordered.append(decision)

        for decision in self.manifest.decisions:
            visit(decision)
        return ordered

    def decisions(self) -> None:
        for decision in self.decision_order():
            stored_page = None
            if decision.target is not None:
                stored_page = self.stored_page(decision.target.page_id)
                if stored_page is None:
                    self.unavailable.append({"kind": "decision_page", "id": decision.id, "revision": None})
                self.note_unavailable("decision", decision.id, decision.target.revision, decision.target.page_id)
            if decision.id in self.dmap:
                continue
            number = None
            if decision.target is not None and decision.target.revision is not None and stored_page is not None:
                mapped = self.map_version(decision.target.revision, decision.target.page_id)
                number = mapped or None
            with self.repo.engine.begin() as conn:
                new_id = self.svc.decisions.repo.import_decision(
                    conn,
                    self.ctx,
                    self.artifact_id,
                    title=decision.title,
                    statement=decision.statement,
                    rationale=decision.rationale,
                    outcome=decision.outcome,
                    decided_by_name=decision.decided_by_name or None,
                    decided_at=decision.decided_at,
                    page_id=stored_page,
                    version_number=number,
                    source_thread_ids=[self.tmap[t] for t in decision.source_thread_ids if t in self.tmap],
                    supersedes_id=self.dmap.get(decision.supersedes) if decision.supersedes is not None else None,
                    imported_created_at=_claim_time(decision.created_at, decision.provenance),
                    imported_original_id=_claim_id(decision.id, decision.provenance),
                    imported_recorder_name=decision.recorded_by_name,
                )
                self.ctx.record(conn, ["decisions", decision.id], new_id)
            self.dmap[decision.id] = new_id

    def report(self) -> dict[str, Any]:
        manifest = self.manifest
        detached: dict[tuple[str, str], list[int]] = {}
        unresolved: list[dict[str, Any]] = []
        for index, version in enumerate(sorted(manifest.home_revisions(), key=lambda v: v.number)):
            if index % RENEW_EVERY == 0:
                self.renew()
            new = self.vmap[version.number]
            row = self.repo.get_version(self.artifact_id, new) or {}
            for kind, system_ref, key in (
                ("design_system", version.design_system_ref, "design_system_ref"),
                ("content_system", version.content_system_ref, "content_system_ref"),
                ("writing_style", version.writing_style_ref, "writing_style_ref"),
            ):
                if system_ref and not row.get(key):
                    detached.setdefault((kind, system_ref), []).append(new)
            if version.files.queries is not None and not row.get("queries_key"):
                unresolved.append({"version": new, "original": version.number, "queries": self.query_names(version)})
        with_parts = {
            self.vmap[version.number]: version.number for version in manifest.home_revisions() if version.files.parts
        }
        kept = self.composed_numbers(list(with_parts))
        parts_not_kept = [
            {"version": new, "original": original} for new, original in sorted(with_parts.items()) if new not in kept
        ]
        links: list[str] = []
        missing_static: list[str] = []
        refs = [r for v in manifest.revisions for r in (v.files.html, v.files.source)]
        seen_links: set[str] = set()
        seen_static: set[str] = set()
        for index, ref in enumerate(refs):
            if ref is None:
                continue
            if len(links) >= MAX_REPORT_ITEMS and len(missing_static) >= MAX_REPORT_ITEMS:
                break
            if index % RENEW_EVERY == 0:
                self.renew()
            text = self.reader.read(ref, text=True).decode("utf-8")
            for found in foreign_references(text, limit=MAX_REPORT_ITEMS - len(links), seen=seen_links):
                links.append(found)
            for name in missing_static_assets(text):
                if name not in seen_static and len(missing_static) < MAX_REPORT_ITEMS:
                    seen_static.add(name)
                    missing_static.append(name)
        omissions = list(manifest.omissions)
        dropped = [o for o in omissions if o.startswith("unavailable_reference:")]
        external = [
            {"kind": link.kind, "id": link.target_id, "title": link.title, "url": link.url}
            for link in manifest.links
            if link.kind != "related"
        ]
        report = {
            "counts": dict(manifest.counts()),
            "scope": manifest.scope,
            "unresolved_queries": unresolved,
            "detached_systems": [
                {"kind": kind, "ref": ref, "versions": numbers[:MAX_REPORT_ITEMS]}
                for (kind, ref), numbers in detached.items()
            ],
            "dropped_references": dropped,
            "unavailable_targets": self.unavailable,
            "space_references": external,
            "omissions": omissions,
            "source_instance_links": links,
            "missing_static_assets": missing_static,
            "parts_not_kept": parts_not_kept,
            "source": {"base_url": manifest.source.base_url, "artifact_id": manifest.source.artifact_id},
            "notes": self.notes(),
            "provenance": PROVENANCE_NOTE,
        }
        return fit_report(scrub(report))

    def composed_numbers(self, numbers: list[int]) -> set[int]:
        from src.artifacts.composed_publish import optional_repo

        repo = optional_repo()
        return repo.composed_versions(self.artifact_id, numbers) if repo is not None and numbers else set()

    def query_names(self, version: transfer.RevisionEntry) -> list[str]:
        try:
            document = json.loads(self.reader.read(version.files.queries, text=True)) if version.files.queries else None
        except ValueError:
            return []
        items = document.get("queries") if isinstance(document, dict) else document
        if not isinstance(items, list):
            return []
        return [str(i["name"])[:100] for i in items if isinstance(i, dict) and isinstance(i.get("name"), str)][
            :MAX_REPORT_ITEMS
        ]

    def notes(self) -> list[str]:
        notes: list[str] = []
        art = self.manifest.artifact
        home = self.home_page()
        if art.status == "trashed":
            notes.append("the source artifact was in the bin; it is imported as a draft")
        if home.head_mode == "pinned" and home.displayed_revision is None:
            notes.append("the source head pin pointed at a version that is not in the archive; the newest is used")
        if art.space is not None and not self.spaces_on():
            notes.append("space settings were not applied because Spaces are off here")
        with_revisions = {r.page_id for r in self.manifest.page_revisions()}
        empty = sum(1 for page in self.import_pages() if page.id not in with_revisions)
        if empty:
            notes.append(f"{empty} page(s) without a published version were not imported")
        notes.append(
            "live-data queries were kept as inactive evidence; publish a new version with them to run them here"
        )
        notes.append("data mode is off; the source data settings, sharing, links and webhooks were not imported")
        return notes

    def home_page(self) -> transfer.PageEntry:
        return next(p for p in self.manifest.pages if p.id == HOME_PAGE_ID)

    @staticmethod
    def spaces_on() -> bool:
        from src.artifacts.spaces import reader_enabled

        return reader_enabled()

    def complete(self) -> dict[str, Any]:
        manifest = self.manifest
        art = manifest.artifact
        report = self.report()
        status = "draft" if art.status == "trashed" else art.status
        home = self.home_page()
        head_version = self.vmap.get(home.displayed_revision) if home.displayed_revision is not None else None
        head_mode = "pinned" if home.head_mode == "pinned" and head_version is not None else "latest"
        final = {
            "phase": "complete",
            "sha256": self.progress.get("sha256"),
            "size": self.progress.get("size"),
            "export_id": self.progress.get("export_id"),
            "idempotency_key": self.progress.get("idempotency_key"),
            "as_copy": self.progress.get("as_copy"),
            "totals": self.progress.get("totals"),
            "versions": {str(k): v for k, v in self.vmap.items()},
            "pages": self.pmap,
            "page_versions": self.pvmap,
            "threads": self.tmap,
            "decisions": self.dmap,
            "report": report,
        }
        pages = []
        tree_order: dict[str | None, int] = {}
        tree_slot: dict[str, tuple[str | None, int]] = {}
        for page in self.manifest.pages:
            if page.id == HOME_PAGE_ID or page.id not in self.pmap:
                continue
            parent = self.pmap.get(page.parent_id) if page.parent_id is not None else None
            tree_slot[page.id] = (parent, tree_order.get(parent, 0))
            tree_order[parent] = tree_order.get(parent, 0) + 1
        for page in self.import_pages():
            if page.id not in self.pmap:
                continue
            new_id = self.pmap[page.id]
            pages.append(
                {
                    "id": new_id,
                    "title": page.title,
                    "position": page.position,
                    "original_created_at": page.original_created_at,
                    "original_updated_at": page.original_updated_at,
                    "last_edited_at": page.last_edited_at,
                    "parent_page_id": tree_slot[page.id][0],
                    "tree_position": tree_slot[page.id][1],
                    "head_version": self.pvmap.get(f"{page.id}:{page.displayed_revision}")
                    if page.displayed_revision is not None
                    else max(v for k, v in self.pvmap.items() if k.startswith(f"{page.id}:")),
                    "trashed_at": (page.trashed_at or datetime.now(UTC)) if page.trashed else None,
                }
            )
        with self.repo.engine.begin() as conn:
            self.ctx.fence(conn)
            self.repo.update_settings_in(
                conn,
                self.artifact_id,
                title=art.title.strip(),
                status=status,
                comments_open=art.comments_open,
                comments_visible=art.comments_visible,
                reader_menu=art.reader_menu,
                reader_menu_hidden=normalize_reader_menu_hidden(list(art.reader_menu_hidden)),
                form_responses=art.form_responses,
                live_cursors=art.live_cursors,
                presentation=art.presentation,
                open_as=art.open_as,
                head_mode=head_mode,
                head_version=head_version,
            )
            self.repo.finish_import_pages(conn, self.artifact_id, pages)
            newest = [d for d in (art.original_updated_at, *(pg.original_updated_at for pg in manifest.pages)) if d]
            self.repo.set_import_dates(
                conn,
                self.artifact_id,
                original_created_at=art.original_created_at,
                original_updated_at=max(newest) if newest else None,
                last_edited_at=art.last_edited_at,
            )
            if self.progress.get("cover_key"):
                self.repo.set_import_cover(
                    conn, self.artifact_id, self.progress["cover_key"], self.progress["cover_sha256"]
                )
            if art.space is not None and self.spaces_on():
                self.apply_space(conn, art.space)
            counts = report["counts"]
            audit = {
                "user_id": self.ctx.owner_user_id,
                "action": "artifact.imported",
                "params": {"export_id": final["export_id"], "bytes": final["size"], **counts},
                "client_kind": "worker",
            }
            if not self.repo.finish_import(
                conn,
                self.artifact_id,
                final,
                audit=audit,
                finalizer_kind=FINALIZER_KIND,
                finalizer_priority=PERSON_WAITING,
            ):
                raise ImportAborted("lease_lost", "the import no longer owns its lease")
            self.repo.recompute_head(conn, self.artifact_id)
        return final

    def apply_space(self, conn: Any, settings: transfer.SpaceSettings) -> None:
        import sqlalchemy as sa

        from src.repositories import artifact_spaces_repo

        artifact_spaces_repo().enable(self.artifact_id, self.ctx.owner_user_id, conn=conn)
        conn.execute(
            sa.text(
                "UPDATE artifact_spaces SET home_mode = :home, index_layout = :layout, "
                "navigation_enabled = :nav, map_initially_open = :map WHERE artifact_id = :id"
            ),
            {
                "id": self.artifact_id,
                "home": settings.home_mode,
                "layout": settings.index_layout,
                "nav": settings.navigation_enabled,
                "map": settings.map_initially_open,
            },
        )


def _renew(svc: Any, ctx: ImportContext) -> None:
    with svc.repo.engine.begin() as conn:
        ctx.fence(conn)


def origin_revoked(conn: Any, origin: dict[str, Any]) -> bool:
    from src.artifacts import page_tree

    if not page_tree.enabled():
        return True
    found = conn.execute(
        sa.text(
            "SELECT (r.cancel_requested_at IS NOT NULL) AS cancel, k.generation AS generation, "
            "k.state AS state, (k.access_token_enc IS NOT NULL) AS tokens "
            "FROM knowledge_import_artifacts a JOIN knowledge_import_runs r ON r.id = a.run_id "
            "JOIN knowledge_imports k ON k.id = a.import_id "
            "WHERE CAST(a.import_id AS TEXT) = :i AND a.export_id = :e"
        ),
        {"i": str(origin.get("import")), "e": str(origin.get("export_id"))},
    ).first()
    return (
        found is None
        or bool(found[0])
        or found[1] != origin.get("generation")
        or found[2] == "closed"
        or not found[3]
    )


def _make_context(svc: Any, row: dict[str, Any], token: str, limit: int) -> ImportContext:
    repo = svc.repo
    artifact_id, owner = row["id"], row["owner_user_id"]
    origin = (row.get("import_progress") or {}).get("origin")

    def fence(conn: Any) -> None:
        reason = repo.fence_import(conn, artifact_id, owner, token, RUN_LEASE_S)
        if reason is not None:
            raise ImportAborted(reason, f"the import cannot continue: {reason.replace('_', ' ')}")
        if isinstance(origin, dict) and origin_revoked(conn, origin):
            raise ImportAborted("origin_revoked", "the import cannot continue: the Confluence import was stopped")

    def record(conn: Any, path: list[str], value: Any) -> None:
        repo.record_import_progress(conn, artifact_id, path, value)

    return ImportContext(artifact_id=artifact_id, owner_user_id=owner, fence=fence, record=record, versions_left=limit)


SILENT_REASONS = frozenset({"lease_lost", "gone", "not_importing"})


def _failure_text(exc: BaseException) -> str:
    if isinstance(exc, ArtifactError):
        return scrub(f"{exc.code}: {exc.message}")
    return "internal_error: the import failed unexpectedly; see the server log"


def run_import(artifact_id: str) -> dict[str, Any]:
    from src.artifacts.service import service

    svc = service()
    repo = svc.repo
    row = repo.get_import_row(artifact_id)
    if row is None or row["import_state"] != "importing":
        return {"status": "skipped"}
    token = uuid.uuid4().hex
    if not switch_on():
        repo.fail_unleased_import(artifact_id, "artifact_knowledge_spaces_disabled: the feature was switched off")
        return {"status": "failed", "reason": "switch_off"}
    leased = repo.take_import_lease(artifact_id, token, RUN_LEASE_S)
    if leased is None:
        return {"status": "busy"}
    limits = TransferLimits.from_config()
    temp: LockedTemp | None = None
    reader: ArchiveReader | None = None
    try:
        progress = leased.get("import_progress") or {}
        ctx = _make_context(svc, leased, token, HISTORY_CEILING)
        temp = _download_upload(
            svc.store, artifact_id, progress.get("sha256", ""), limits.max_transfer_bytes, lambda: _renew(svc, ctx)
        )
        manifest = transfer.validate_archive(temp.path, limits)
        validate_importable(svc, manifest)
        reader = ArchiveReader(temp.path, limits)
        replay = _Replay(svc=svc, ctx=ctx, manifest=manifest, reader=reader, progress=progress)
        replay.run()
        replay.complete()
    except ImportAborted as exc:
        if exc.reason in SILENT_REASONS:
            return {"status": "abandoned", "reason": exc.reason}
        repo.fail_import(artifact_id, token, _failure_text(exc))
        return {"status": "failed", "reason": exc.reason}
    except Exception as exc:
        if not isinstance(exc, ArtifactError):
            log.exception("artifacts: import of %s failed", artifact_id)
        repo.fail_import(artifact_id, token, _failure_text(exc))
        return {"status": "failed", "reason": getattr(exc, "code", "internal_error")}
    finally:
        if reader is not None:
            reader.close()
        if temp is not None:
            temp.release()
    return {"status": "complete", "artifact_id": artifact_id}


def run_finalize(artifact_id: str) -> dict[str, Any]:
    from src.artifacts.links import enqueue_index
    from src.artifacts.service import service

    svc = service()
    row = svc.repo.get(artifact_id)
    if row is None:
        return {"status": "skipped"}
    svc.store.delete_object(upload_key(artifact_id))
    from src.artifacts import thumbs

    thumbs.refresh(artifact_id)
    enqueue_index(artifact_id, strict=True)
    svc._request_code_review(artifact_id, strict=True)
    return {"status": "finalized"}


def purge_import(svc: Any, artifact_id: str, *, now: datetime, failed_before: datetime) -> bool:
    repo = svc.repo
    try:
        keys = list(svc.store.list_keys(f"artifacts/{artifact_id}/"))
    except Exception:
        log.warning("artifacts: could not list the blobs of the import %s", artifact_id, exc_info=True)
        keys = []
    with repo.engine.begin() as conn:
        if not repo.lock_purgeable_import(conn, artifact_id, now, failed_before):
            return False
        owned = repo.delete_in(conn, artifact_id)
        repo.enqueue_blob_deletions(conn, artifact_id, list(dict.fromkeys([*keys, *owned, upload_key(artifact_id)])))
    return True


def sweep_imports(svc: Any, *, failed_grace_seconds: int = FAILED_GRACE_S, limit: int = 100) -> dict[str, int]:
    sweep_stale_temp()
    now = datetime.now(UTC)
    failed_before = now - timedelta(seconds=failed_grace_seconds)
    purged = 0
    for artifact_id in svc.repo.list_import_recovery(now, failed_before, limit=limit):
        if purge_import(svc, artifact_id, now=now, failed_before=failed_before):
            purged += 1
    return {"imports_purged": purged}
