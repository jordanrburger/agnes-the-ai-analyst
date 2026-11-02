"""Build the whole-artifact export ZIP (format: :mod:`src.artifacts.transfer`).

Every relational fact (rows, related links, display names) is read in one
``REPEATABLE READ`` transaction, the blob inventory comes from those rows,
and the blobs are then streamed into a temp file under
``artifacts.limits.max_transfer_bytes``. The finished file is validated by
the same reader an importer uses before it is handed back, so a missing
blob or a mismatch fails the export and never yields a partial ZIP. People
appear only as display names with every email address removed.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from src.artifacts import transfer
from src.artifacts.errors import NotFound
from src.artifacts.transfer import (
    ArchiveWriter,
    ArtifactEntry,
    CollectionSettings,
    CommentEntry,
    DecisionEntry,
    ExportIncomplete,
    ExportTooLarge,
    FileRef,
    ImportedFrom,
    Manifest,
    PageEntry,
    PageVersionEntry,
    PageVersionFiles,
    Provenance,
    RelatedLink,
    ReplyEntry,
    SourceInfo,
    TransferLimits,
    VersionEntry,
    VersionFiles,
)

log = logging.getLogger(__name__)

STREAM_CHUNK = 1 << 20
STALE_EXPORT_SECONDS = 3600
TEMP_PREFIX = "agnes-export-"
FETCH_BATCH = 500
MAX_RELATED = 200
_EMAIL = re.compile(r"[^\s<>()\[\],;:\"']+@[^\s<>()\[\],;:\"']+")
_EMPTY_BRACKETS = re.compile(r"<\s*>|\(\s*\)|\[\s*\]")
_EXT = re.compile(r"^[a-z0-9]{1,5}$")

_ARTIFACT_SQL = (
    "SELECT id, title, status, presentation, comments_open, comments_visible, reader_menu, reader_menu_hidden, "
    "form_responses, head_mode, head_version, design_system_ref, content_system_ref, writing_style_ref, "
    "cover_key, cover_sha256, created_at, imported_from FROM artifacts WHERE id = :id"
)


@dataclass(frozen=True)
class ExportResult:
    path: str
    filename: str
    size: int
    manifest: Manifest
    lock: Any = None


def clean_name(name: Any) -> str | None:
    """A display name with every email address removed, or ``None`` when nothing is left."""
    text = _EMAIL.sub("", str(name or ""))
    text = _EMPTY_BRACKETS.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" \t,;:-")
    return text[:200] or None


def _claimed(row: dict[str, Any], column: str) -> str | None:
    return clean_name(row.get(column))


def _provenance(row: dict[str, Any]) -> Provenance | None:
    if row.get("imported_original_id") is None and row.get("imported_author_name") is None:
        return None
    return Provenance(
        author_name=_claimed(row, "imported_author_name"),
        created_at=_iso(row.get("imported_created_at")),
        original_id=row.get("imported_original_id"),
    )


def _attributed(row: dict[str, Any], column: str, local: str | None) -> str | None:
    if row.get("imported_original_id") is not None:
        return _claimed(row, column)
    return local


def _claimed_time(row: dict[str, Any], column: str) -> datetime | None:
    if row.get("imported_original_id") is not None:
        return _iso(row.get("imported_created_at"))
    return _iso(row.get(column))


class _Budget:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    def add(self, row: dict[str, Any]) -> None:
        self.used += len(json.dumps(row, default=str, ensure_ascii=False).encode("utf-8"))
        if self.used > self.limit:
            raise ExportTooLarge(f"the artifact's metadata is over the {self.limit} byte export limit")


def _rows(conn: Any, budget: _Budget, sql: str, **params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    result = conn.execute(sa.text(sql), params, execution_options={"stream_results": True, "yield_per": FETCH_BATCH})
    try:
        for mapping in result.mappings():
            row = dict(mapping)
            budget.add(row)
            out.append(row)
    finally:
        result.close()
    return out


def _names(conn: Any, table: str, ids: set[str]) -> dict[str, str | None]:
    if not ids:
        return {}
    rows = conn.execute(sa.text(f"SELECT id, name FROM {table} WHERE id = ANY(:ids)"), {"ids": sorted(ids)}).all()
    return {r[0]: clean_name(r[1]) for r in rows}


def snapshot(
    repo: Any,
    artifact_id: str,
    *,
    manifest_budget: int,
    readable: Callable[[dict[str, Any]], bool],
) -> dict[str, Any]:
    """Every relational fact of one artifact, display names and related links included, in a single snapshot."""
    budget = _Budget(manifest_budget)
    with repo.engine.connect() as raw:
        conn = raw.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            artifact = _rows(conn, budget, _ARTIFACT_SQL, id=artifact_id)
            if not artifact:
                raise NotFound("no such artifact")
            snap: dict[str, Any] = {
                "artifact": artifact[0],
                "versions": _rows(
                    conn,
                    budget,
                    "SELECT * FROM artifact_versions WHERE artifact_id = :id AND state = 'live' ORDER BY number",
                    id=artifact_id,
                ),
                "unfinished_versions": [
                    r["number"]
                    for r in _rows(
                        conn,
                        budget,
                        "SELECT number FROM artifact_versions WHERE artifact_id = :id AND state <> 'live' "
                        "ORDER BY number",
                        id=artifact_id,
                    )
                ],
                "pages": _rows(
                    conn,
                    budget,
                    "SELECT * FROM artifact_pages WHERE artifact_id = :id ORDER BY position, created_at, id",
                    id=artifact_id,
                ),
                "page_versions": _rows(
                    conn,
                    budget,
                    "SELECT pv.* FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                    "WHERE p.artifact_id = :id AND pv.state = 'live' ORDER BY pv.page_id, pv.number",
                    id=artifact_id,
                ),
                "unfinished_page_versions": [
                    f"{r['page_id']}:v{r['number']}"
                    for r in _rows(
                        conn,
                        budget,
                        "SELECT pv.page_id, pv.number FROM artifact_page_versions pv "
                        "JOIN artifact_pages p ON p.id = pv.page_id "
                        "WHERE p.artifact_id = :id AND pv.state <> 'live' ORDER BY pv.page_id, pv.number",
                        id=artifact_id,
                    )
                ],
                "threads": _rows(
                    conn,
                    budget,
                    "SELECT * FROM artifact_comment_threads WHERE artifact_id = :id ORDER BY created_at, id",
                    id=artifact_id,
                ),
                "replies": _rows(
                    conn,
                    budget,
                    "SELECT r.* FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id "
                    "WHERE t.artifact_id = :id ORDER BY r.created_at, r.id",
                    id=artifact_id,
                ),
                "decisions": _rows(
                    conn,
                    budget,
                    "SELECT * FROM artifact_decisions WHERE artifact_id = :id ORDER BY decided_at, id",
                    id=artifact_id,
                ),
                "collection": _rows(
                    conn,
                    budget,
                    "SELECT home_mode, index_layout, navigation_enabled, map_initially_open "
                    "FROM artifact_collections WHERE artifact_id = :id",
                    id=artifact_id,
                ),
            }
            snap["related"] = _related(conn, repo, artifact_id, readable)
            user_ids: set[str] = set()
            agent_ids: set[str] = set()
            for key in ("versions", "page_versions"):
                for row in snap[key]:
                    user_ids.add(row.get("author_user_id"))
                    agent_ids.add(row.get("author_agent_id"))
            for row in snap["threads"]:
                user_ids.update((row.get("author_user_id"), row.get("status_by")))
            for row in snap["replies"]:
                user_ids.add(row.get("author_user_id"))
            for row in snap["decisions"]:
                user_ids.update((row.get("decided_by_user_id"), row.get("recorded_by")))
            snap["user_names"] = _names(conn, "users", {i for i in user_ids if i})
            snap["agent_names"] = _names(conn, "agents", {i for i in agent_ids if i})
            for name in (*snap["user_names"].values(), *snap["agent_names"].values()):
                budget.add({"name": name})
            for link in snap["related"]:
                budget.add(link)
            return snap


def _related(
    conn: Any, repo: Any, artifact_id: str, readable: Callable[[dict[str, Any]], bool]
) -> list[dict[str, Any]]:
    rows = conn.execute(
        sa.text(
            "SELECT CASE WHEN source_artifact_id = :id THEN target_artifact_id ELSE source_artifact_id END AS other_id "
            "FROM artifact_links WHERE kind = 'related' AND (source_artifact_id = :id OR target_artifact_id = :id) "
            "ORDER BY created_at DESC, id LIMIT :limit"
        ),
        {"id": artifact_id, "limit": MAX_RELATED},
    ).all()
    out: list[dict[str, Any]] = []
    for (other_id,) in rows:
        other = repo.get_in(conn, other_id)
        if other is not None and readable(other):
            out.append({"id": other["id"], "title": other["title"]})
    return out


def _extension(key: str) -> str:
    ext = key.rsplit(".", 1)[-1].lower() if "." in key.rsplit("/", 1)[-1] else ""
    return ext if _EXT.match(ext) else "bin"


def _chunks(store: Any, key: str, what: str) -> Iterator[bytes]:
    try:
        yield from store.iter_bytes(key, STREAM_CHUNK)
    except KeyError as exc:
        raise ExportIncomplete(
            f"{what} is missing from the object store",
            reason="blob_missing",
            hint="ask an administrator to check the artifact store; no partial export is produced",
        ) from exc


class _Builder:
    def __init__(self, store: Any, writer: ArchiveWriter) -> None:
        self.store = store
        self.writer = writer

    def put(self, path: str, key: str, *, compress: bool = True, expect_sha: str | None = None) -> FileRef:
        ref = self.writer.add_stream(path, _chunks(self.store, key, path), compress=compress)
        if expect_sha and ref.sha256 != expect_sha:
            raise ExportIncomplete(
                f"{path} changed in the object store since it was published",
                reason="blob_mismatch",
                hint="no partial export is produced",
            )
        return ref


def _iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


class _Resolver:
    def __init__(self, snap: dict[str, Any]) -> None:
        self.users: dict[str, str | None] = snap["user_names"]
        self.agents: dict[str, str | None] = snap["agent_names"]
        self.omissions: list[str] = []

    def user(self, user_id: str | None) -> str | None:
        return self.users.get(user_id) if user_id else None

    def author(self, user_id: str | None, agent_id: str | None) -> str | None:
        if agent_id:
            return self.agents.get(agent_id)
        return self.user(user_id)

    def known(self, kind: str, owner: str, value: int | None, valid: set[int]) -> int | None:
        if value is None or value in valid:
            return value
        self.omissions.append(f"unavailable_reference:{kind}:{owner}:{value}")
        return None


def _build_manifest(
    snap: dict[str, Any],
    builder: _Builder,
    *,
    export_id: str,
    exported_at: datetime,
    source: SourceInfo,
) -> Manifest:
    art = snap["artifact"]
    res = _Resolver(snap)
    by_number = {v["number"]: v for v in snap["versions"]}
    live = set(by_number)
    head_row = by_number.get(art.get("head_version"), {})
    for number in snap["unfinished_versions"]:
        res.omissions.append(f"version_not_finished:v{number}")
    for token in snap["unfinished_page_versions"]:
        res.omissions.append(f"page_version_not_finished:{token}")

    versions: list[VersionEntry] = []
    for row in snap["versions"]:
        base = f"versions/v{row['number']}"
        html = builder.put(f"{base}/index.html", row["html_key"], expect_sha=row.get("html_sha256"))
        source_ref = builder.put(f"{base}/source.md", row["source_key"]) if row.get("source_key") else None
        queries_source = row.get("queries_key") or row.get("imported_queries_key")
        queries_ref = builder.put(f"{base}/queries.json", queries_source) if queries_source else None
        cover_ref = (
            builder.put(
                f"{base}/cover.{_extension(row['cover_key'])}",
                row["cover_key"],
                compress=False,
                expect_sha=row.get("cover_sha256"),
            )
            if row.get("cover_key")
            else None
        )
        versions.append(
            VersionEntry(
                number=row["number"],
                title=row["title"],
                note=row.get("note"),
                base_version=res.known("base_version", f"v{row['number']}", row.get("base_version"), live),
                source_type=row["source_type"],
                summary=row.get("summary"),
                keywords=row.get("keywords"),
                summary_source=row.get("summary_source"),
                cover_sha256=row.get("cover_sha256") if cover_ref else None,
                design_system_ref=row.get("design_system_ref"),
                design_system_ref_state=row.get("design_system_ref_state"),
                content_system_ref=row.get("content_system_ref"),
                content_system_digest=row.get("content_system_digest"),
                writing_style_ref=row.get("writing_style_ref"),
                writing_style_digest=row.get("writing_style_digest"),
                author_name=_attributed(row, "imported_author_name", res.author(row.get("author_user_id"), row.get("author_agent_id"))),
                reserved_at=_claimed_time(row, "reserved_at"),
                finalized_at=_claimed_time(row, "finalized_at"),
                provenance=_provenance(row),
                files=VersionFiles(html=html, source=source_ref, queries=queries_ref, cover=cover_ref),
            )
        )

    page_versions: dict[str, list[dict[str, Any]]] = {}
    for pv in snap["page_versions"]:
        page_versions.setdefault(pv["page_id"], []).append(pv)
    pages: list[PageEntry] = []
    for page in snap["pages"]:
        rows = page_versions.get(page["id"], [])
        page_live = {pv["number"] for pv in rows}
        entries: list[PageVersionEntry] = []
        for pv in rows:
            base = f"pages/{page['id']}/v{pv['number']}"
            entries.append(
                PageVersionEntry(
                    number=pv["number"],
                    title=pv["title"],
                    note=pv.get("note"),
                    base_version=res.known(
                        "page_base_version", f"{page['id']}:v{pv['number']}", pv.get("base_version"), page_live
                    ),
                    source_type=pv["source_type"],
                    author_name=_attributed(pv, "imported_author_name", res.author(pv.get("author_user_id"), pv.get("author_agent_id"))),
                    reserved_at=_claimed_time(pv, "reserved_at"),
                    finalized_at=_claimed_time(pv, "finalized_at"),
                    provenance=_provenance(pv),
                    files=PageVersionFiles(
                        html=builder.put(f"{base}/index.html", pv["html_key"], expect_sha=pv.get("html_sha256")),
                        source=builder.put(f"{base}/source.md", pv["source_key"]),
                    ),
                )
            )
        pages.append(
            PageEntry(
                id=page["id"],
                title=page["title"],
                position=page["position"],
                trashed=page.get("trashed_at") is not None,
                trashed_at=_iso(page.get("trashed_at")),
                latest_version=page.get("latest_version"),
                head_version=res.known("page_head_version", page["id"], page.get("head_version"), page_live),
                versions=entries,
            )
        )

    thread_ids = {t["id"] for t in snap["threads"]}
    replies: dict[str, list[ReplyEntry]] = {}
    for reply in snap["replies"]:
        replies.setdefault(reply["thread_id"], []).append(
            ReplyEntry(
                id=reply["id"],
                body=reply["body"],
                author_name=_attributed(reply, "imported_author_name", res.user(reply.get("author_user_id"))),
                created_at=_claimed_time(reply, "created_at"),
                provenance=_provenance(reply),
            )
        )
    comments = [
        CommentEntry(
            id=t["id"],
            version_number=res.known("comment_version", t["id"], t["version_number"], live),
            selector=t.get("selector"),
            title=t.get("title"),
            body=t["body"],
            origin=t.get("origin") or "comment",
            status=t["status"],
            addressed_in_version=res.known("comment_addressed_in", t["id"], t.get("addressed_in_version"), live),
            status_note=t.get("status_note"),
            status_by_name=_attributed(t, "imported_status_by_name", res.user(t.get("status_by"))),
            status_at=_iso(t.get("status_at")),
            author_name=_attributed(t, "imported_author_name", res.user(t.get("author_user_id"))),
            created_at=_claimed_time(t, "created_at"),
            provenance=_provenance(t),
            replies=replies.get(t["id"], []),
        )
        for t in snap["threads"]
    ]
    decision_ids = {d["id"] for d in snap["decisions"]}
    decisions: list[DecisionEntry] = []
    for d in snap["decisions"]:
        sources = [str(x) for x in (d.get("source_thread_ids") or [])]
        for missing in (x for x in sources if x not in thread_ids):
            res.omissions.append(f"unavailable_reference:decision_source:{d['id']}:{missing}")
        supersedes = d.get("supersedes_id")
        if supersedes is not None and supersedes not in decision_ids:
            res.omissions.append(f"unavailable_reference:decision_supersedes:{d['id']}:{supersedes}")
            supersedes = None
        decisions.append(
            DecisionEntry(
                id=d["id"],
                title=d["title"],
                statement=d.get("statement") or "",
                rationale=d.get("rationale") or "",
                outcome=d["outcome"],
                decided_by_name=clean_name(d.get("decided_by_name")) or res.user(d.get("decided_by_user_id")),
                decided_at=_iso(d["decided_at"]) or exported_at,
                version_number=res.known("decision_version", d["id"], d.get("version_number"), live),
                source_thread_ids=[x for x in sources if x in thread_ids],
                supersedes=supersedes,
                recorded_by_name=_attributed(d, "imported_recorder_name", res.user(d.get("recorded_by"))),
                created_at=_claimed_time(d, "created_at"),
                provenance=_provenance(d),
            )
        )

    cover = (
        builder.put(
            f"cover.{_extension(art['cover_key'])}",
            art["cover_key"],
            compress=False,
            expect_sha=art.get("cover_sha256"),
        )
        if art.get("cover_key")
        else None
    )
    head_version = res.known("artifact_head_version", art["id"], art.get("head_version"), live)
    collection = CollectionSettings(**snap["collection"][0]) if snap["collection"] else None
    related = [
        RelatedLink(
            target_id=str(item["id"]),
            title=str(item.get("title") or ""),
            url=f"{source.base_url}/artifacts/{item['id']}",
        )
        for item in snap["related"]
    ]
    return Manifest(
        export_id=export_id,
        exported_at=exported_at,
        source=source,
        complete=not res.omissions,
        omissions=res.omissions,
        artifact=ArtifactEntry(
            title=art["title"],
            status=art["status"],
            summary=head_row.get("summary"),
            keywords=head_row.get("keywords"),
            presentation=art["presentation"],
            comments_open=art["comments_open"],
            comments_visible=art["comments_visible"],
            reader_menu=art["reader_menu"],
            reader_menu_hidden=list(art.get("reader_menu_hidden") or []),
            form_responses=art["form_responses"],
            head_mode=art["head_mode"],
            head_version=head_version,
            design_system_ref=art.get("design_system_ref"),
            content_system_ref=art.get("content_system_ref"),
            writing_style_ref=art.get("writing_style_ref"),
            collection=collection,
            imported_from=ImportedFrom.model_validate(art["imported_from"]) if art.get("imported_from") else None,
            created_at=_iso(art.get("created_at")),
            cover=cover,
            cover_sha256=art.get("cover_sha256") if cover else None,
        ),
        versions=versions,
        pages=pages,
        comments=comments,
        decisions=decisions,
        related_links=related,
    )


def create_locked_temp() -> tuple[str, Any]:
    """A new temp export file, exclusively locked through the very descriptor that created it.

    The returned handle owns the lock and must stay open until the export is
    removed; any failure here closes the descriptor and unlinks the file.
    """
    fd, path = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=".zip")
    handle = None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        handle = os.fdopen(fd, "wb")
    except BaseException:
        if handle is None:
            os.close(fd)
        remove_export(path)
        raise
    return path, handle


def sweep_stale_exports(older_than_s: int = STALE_EXPORT_SECONDS) -> int:
    """Remove temp exports a killed process left behind; returns how many were removed.

    A file is removed only when it is old and its advisory lock is free, so an
    export that is still being built, verified or sent is never touched.
    """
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


def build_export(
    *,
    repo: Any,
    store: Any,
    artifact_id: str,
    base_url: str,
    agnes_version: str,
    readable: Callable[[dict[str, Any]], bool],
    limits: TransferLimits | None = None,
) -> ExportResult:
    """Build, verify and return the export of one artifact as a temp file.

    The caller owns the returned file and removes it after sending.
    """
    limits = limits or TransferLimits.from_config()
    sweep_stale_exports()
    snap = snapshot(repo, artifact_id, manifest_budget=limits.max_manifest_bytes, readable=readable)
    export_id = str(uuid.uuid4())
    exported_at = datetime.now(UTC)
    path, handle = create_locked_temp()
    try:
        with ArchiveWriter(
            handle,
            max_bytes=limits.max_transfer_bytes,
            max_file_bytes=limits.max_file_bytes,
            max_manifest_bytes=limits.max_manifest_bytes,
        ) as writer:
            manifest = _build_manifest(
                snap,
                _Builder(store, writer),
                export_id=export_id,
                exported_at=exported_at,
                source=SourceInfo(base_url=base_url.rstrip("/"), artifact_id=artifact_id, agnes_version=agnes_version),
            )
            writer.add_manifest(manifest)
        handle.flush()
        verified = transfer.validate_archive(path, limits)
        if verified.export_id != export_id or verified.counts() != manifest.counts():
            raise ExportIncomplete("the finished archive does not match what was read", reason="verify_failed")
        size = os.path.getsize(path)
    except BaseException:
        remove_export(path, handle)
        raise
    return ExportResult(path=path, filename=f"{artifact_id}.zip", size=size, manifest=manifest, lock=handle)


def remove_export(path: str, lock: Any = None) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("artifacts: could not remove the temp export %s", path)
    finally:
        if lock is not None:
            try:
                lock.close()
            except OSError:
                pass
