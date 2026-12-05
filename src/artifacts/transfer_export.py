from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import json
import logging
import os
import posixpath
import re
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import sqlalchemy as sa

from src.artifacts import asset_refs, page_tree, transfer
from src.artifacts.comment_images import plain as plain_comment
from src.artifacts.errors import InvalidContent, NotFound, TooLarge
from src.artifacts.pages import home_page_id
from src.artifacts.properties import as_map
from src.artifacts.transfer import (
    HISTORY_ROOT,
    HOME_PAGE_ID,
    COMMENTS_NAME,
    DECISIONS_NAME,
    README_NAME,
    SCOPES,
    TRASH_ROOT,
    ArchiveWriter,
    ArtifactEntry,
    AssetEntry,
    SpaceSettings,
    CommentEntry,
    CommentTarget,
    DecisionEntry,
    ExportIncomplete,
    ExportTooLarge,
    FileRef,
    ImportedFrom,
    Manifest,
    PageEntry,
    ProjectionEntry,
    Provenance,
    RelatedLink,
    ReplyEntry,
    RevisionEntry,
    RevisionFiles,
    RevisionTarget,
    SourceInfo,
    MAX_HTML_BYTES_CEILING,
    TransferLimits,
)
from src.artifacts.transfer_projection import (
    COMMENTS_STEM,
    DECISIONS_STEM,
    HOME_STEM,
    README_STEM,
    NameAllocator,
    ReadmeLine,
    render_comments,
    render_decisions,
    render_readme,
)

log = logging.getLogger(__name__)

STREAM_CHUNK = 1 << 20
STALE_EXPORT_SECONDS = 3600
ASSET_LEASE_SECONDS = 3600
TEMP_PREFIX = "agnes-export-"
FETCH_BATCH = 500
MAX_RELATED = 200
_EMAIL = re.compile(r"[^\s<>()\[\],;:\"']+@[^\s<>()\[\],;:\"']+")
_EMPTY_BRACKETS = re.compile(r"<\s*>|\(\s*\)|\[\s*\]")
_EXT = re.compile(r"^[a-z0-9]{1,5}$")

_VERSION_COLUMNS = (
    "number, title, note, base_version, source_type, summary, keywords, summary_source, properties, cover_key, cover_sha256, "
    "design_system_ref, design_system_ref_state, content_system_ref, content_system_digest, writing_style_ref, "
    "writing_style_digest, author_user_id, author_agent_id, reserved_at, finalized_at, html_key, html_sha256, "
    "source_key, queries_key, imported_author_name, imported_created_at, imported_original_id, "
    "imported_queries_key"
)
_PAGE_VERSION_COLUMNS = (
    "pv.page_id, pv.number, pv.title, pv.note, pv.base_version, pv.source_type, pv.summary, pv.keywords, "
    "pv.summary_source, pv.properties, pv.author_user_id, "
    "pv.author_agent_id, pv.reserved_at, pv.finalized_at, pv.html_key, pv.html_sha256, pv.source_key, "
    "pv.imported_author_name, pv.imported_created_at, pv.imported_original_id"
)
_THREAD_COLUMNS = (
    "id, page_id, version_number, selector, title, body, origin, status, addressed_in_version, status_note, status_by, "
    "status_at, author_user_id, author_guest_id, created_at, imported_author_name, imported_created_at, "
    "imported_original_id, imported_status_by_name"
)
_DECISION_COLUMNS = (
    "id, title, statement, rationale, outcome, decided_by_name, decided_by_user_id, decided_at, page_id, version_number, "
    "source_thread_ids, supersedes_id, recorded_by, created_at, imported_author_name, imported_created_at, "
    "imported_original_id, imported_recorder_name"
)
_ARTIFACT_SQL = (
    "SELECT id, title, status, presentation, open_as, comments_open, comments_visible, reader_menu, reader_menu_hidden, "
    "form_responses, live_cursors, head_mode, head_version, design_system_ref, content_system_ref, writing_style_ref, "
    "cover_key, cover_sha256, created_at, imported_from, origin, original_created_at, original_updated_at, "
    "last_edited_at, next_version FROM artifacts WHERE id = :id"
)


@dataclass(frozen=True)
class ExportResult:
    path: str
    filename: str
    size: int
    manifest: Manifest
    lock: Any = None


def clean_name(name: Any) -> str | None:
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


def _guest_names(conn: Any, ids: set[str]) -> dict[str, str | None]:
    if not ids:
        return {}
    rows = conn.execute(
        sa.text("SELECT id, display_name FROM artifact_guests WHERE id = ANY(:ids)"), {"ids": sorted(ids)}
    ).all()
    out: dict[str, str | None] = {}
    for guest_id, display_name in rows:
        name = clean_name(display_name)
        out[guest_id] = f"{name} (guest)" if name else None
    return out


def snapshot(
    repo: Any,
    artifact_id: str,
    *,
    manifest_budget: int,
    readable: Callable[[dict[str, Any]], bool],
    scope: str = "history",
) -> dict[str, Any]:
    current = scope == "current"
    head_only = " AND number = (SELECT head_version FROM artifacts WHERE id = :id)" if current else ""
    live_pages = " AND trashed_at IS NULL" if current else ""
    page_head_only = " AND pv.number = p.head_version AND p.trashed_at IS NULL" if current else ""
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
                    "SELECT "
                    + _VERSION_COLUMNS
                    + " FROM artifact_versions WHERE artifact_id = :id AND state = 'live'"
                    + head_only
                    + " ORDER BY number",
                    id=artifact_id,
                ),
                "home_latest": conn.execute(
                    sa.text("SELECT max(number) FROM artifact_versions WHERE artifact_id = :id AND state = 'live'"),
                    {"id": artifact_id},
                ).scalar(),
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
                    "SELECT id, title, position, parent_page_id, trashed_at, latest_version, head_version, "
                    "original_created_at, original_updated_at, last_edited_at FROM artifact_pages "
                    "WHERE artifact_id = :id AND kind = 'page'"
                    + live_pages
                    + " ORDER BY tree_position NULLS LAST, position, created_at, id",
                    id=artifact_id,
                ),
                "aliases": _rows(
                    conn,
                    budget,
                    "SELECT alias, page_id FROM artifact_page_aliases WHERE artifact_id = :id ORDER BY page_id, created_at, alias",
                    id=artifact_id,
                ),
                "page_versions": _rows(
                    conn,
                    budget,
                    "SELECT "
                    + _PAGE_VERSION_COLUMNS
                    + " FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                    "WHERE p.artifact_id = :id AND p.kind = 'page' AND pv.state = 'live'"
                    + page_head_only
                    + " ORDER BY pv.page_id, pv.number",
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
                    "SELECT "
                    + _THREAD_COLUMNS
                    + " FROM artifact_comment_threads WHERE artifact_id = :id ORDER BY created_at, id",
                    id=artifact_id,
                ),
                "replies": _rows(
                    conn,
                    budget,
                    "SELECT r.id, r.thread_id, r.body, r.author_user_id, r.author_guest_id, r.created_at, "
                    "r.imported_author_name, "
                    "r.imported_created_at, r.imported_original_id FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id "
                    "WHERE t.artifact_id = :id ORDER BY r.created_at, r.id",
                    id=artifact_id,
                ),
                "decisions": _rows(
                    conn,
                    budget,
                    "SELECT "
                    + _DECISION_COLUMNS
                    + " FROM artifact_decisions WHERE artifact_id = :id ORDER BY decided_at, id",
                    id=artifact_id,
                ),
                "space": _rows(
                    conn,
                    budget,
                    "SELECT home_mode, index_layout, navigation_enabled, map_initially_open "
                    "FROM artifact_spaces WHERE artifact_id = :id",
                    id=artifact_id,
                ),
            }
            snap["assets"] = _assets(conn, budget, artifact_id, snap)
            snap["related"], snap["related_truncated"] = _related(conn, repo, artifact_id, readable)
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
            snap["guest_names"] = _guest_names(
                conn, {row.get("author_guest_id") for row in (*snap["threads"], *snap["replies"])} - {None}
            )
            for name in (
                *snap["user_names"].values(),
                *snap["agent_names"].values(),
                *snap["guest_names"].values(),
            ):
                budget.add({"name": name})
            for link in snap["related"]:
                budget.add(link)
            return snap


def _assets(conn: Any, budget: _Budget, artifact_id: str, snap: dict[str, Any]) -> list[dict[str, Any]]:
    selected = {(home_page_id(artifact_id), int(v["number"])) for v in snap["versions"]}
    selected |= {(str(v["page_id"]), int(v["number"])) for v in snap["page_versions"]}
    result = conn.execute(
        sa.text(
            "SELECT r.sha256, r.holder_id, r.revision, a.size, a.media_type, a.object_key, a.state, a.filename "
            "FROM artifact_asset_refs r JOIN artifact_assets a ON a.artifact_id = r.artifact_id AND a.sha256 = r.sha256 "
            "WHERE r.artifact_id = :id AND r.holder_kind = 'revision' ORDER BY r.sha256, r.holder_id, r.revision"
        ),
        {"id": artifact_id},
        execution_options={"stream_results": True, "yield_per": FETCH_BATCH},
    )
    found: dict[str, dict[str, Any]] = {}
    try:
        for mapping in result.mappings():
            if (str(mapping["holder_id"]), int(mapping["revision"])) not in selected:
                continue
            sha = str(mapping["sha256"])
            entry = found.get(sha)
            if entry is None:
                entry = {
                    "sha256": sha,
                    "size": int(mapping["size"]),
                    "media_type": str(mapping["media_type"]),
                    "object_key": str(mapping["object_key"]),
                    "state": str(mapping["state"]),
                    "filename": mapping["filename"],
                    "targets": [],
                }
                found[sha] = entry
                budget.add({k: v for k, v in entry.items() if k != "targets"})
            entry["targets"].append((str(mapping["holder_id"]), int(mapping["revision"])))
            budget.add({"t": entry["targets"][-1]})
    finally:
        result.close()
    return list(found.values())


def _related(
    conn: Any, repo: Any, artifact_id: str, readable: Callable[[dict[str, Any]], bool]
) -> tuple[list[dict[str, Any]], bool]:
    rows = conn.execute(
        sa.text(
            "SELECT other_id, kind FROM ("
            "SELECT CASE WHEN source_artifact_id = :id THEN target_artifact_id ELSE source_artifact_id END AS other_id, "
            "'related' AS kind, created_at FROM artifact_links "
            "WHERE kind = 'related' AND (source_artifact_id = :id OR target_artifact_id = :id) "
            "UNION ALL SELECT space_artifact_id, 'space_member_of', created_at "
            "FROM artifact_space_members WHERE member_artifact_id = :id "
            "UNION ALL SELECT member_artifact_id, 'space_member', created_at "
            "FROM artifact_space_members WHERE space_artifact_id = :id"
            ") links ORDER BY created_at DESC, other_id, kind LIMIT :limit"
        ),
        {"id": artifact_id, "limit": MAX_RELATED + 1},
    ).all()
    out: list[dict[str, Any]] = []
    truncated = len(rows) > MAX_RELATED
    for other_id, kind in rows[:MAX_RELATED]:
        other = repo.get_in(conn, other_id)
        if other is not None and readable(other):
            out.append({"id": other["id"], "title": other["title"], "kind": kind})
    return out, truncated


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

    def put(
        self,
        path: str,
        key: str,
        *,
        compress: bool = True,
        expect_sha: str | None = None,
        file_cap: int | None = None,
    ) -> FileRef:
        ref = self.writer.add_stream(path, _chunks(self.store, key, path), compress=compress, file_cap=file_cap)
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
        self.guests: dict[str, str | None] = snap.get("guest_names") or {}
        self.omissions: list[str] = []

    def user(self, user_id: str | None) -> str | None:
        return self.users.get(user_id) if user_id else None

    def commenter(self, row: dict[str, Any]) -> str | None:
        if row.get("author_user_id"):
            return self.user(row.get("author_user_id"))
        guest_id = row.get("author_guest_id")
        return self.guests.get(guest_id) if guest_id else None

    def author(self, user_id: str | None, agent_id: str | None) -> str | None:
        if agent_id:
            return self.agents.get(agent_id)
        return self.user(user_id)

    def keep(self, kind: str, owner: str, value: int | None, valid: set[int]) -> int | None:
        if value is not None and value not in valid:
            self.omissions.append(f"unavailable_reference:{kind}:{owner}:{value}")
        return value

    def known(self, kind: str, owner: str, value: int | None, valid: set[int], *, quiet: bool = False) -> int | None:
        if value is None or value in valid:
            return value
        if not quiet:
            self.omissions.append(f"unavailable_reference:{kind}:{owner}:{value}")
        return None


def _revision(
    row: dict[str, Any],
    *,
    page_id: str,
    builder: _Builder,
    res: _Resolver,
    valid: set[int],
    scope: str,
    artifact_id: str | None = None,
) -> RevisionEntry:
    number = row["number"]
    base = f"{HISTORY_ROOT}/{page_id}/v{number:06d}"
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
    return RevisionEntry(
        page_id=page_id,
        number=number,
        base_revision=res.known(
            "base_version" if page_id == HOME_PAGE_ID else "page_base_version",
            f"{page_id}:v{number}",
            row.get("base_version"),
            valid,
            quiet=scope == "current",
        ),
        source_type=row["source_type"],
        title=row["title"],
        note=row.get("note"),
        summary=row.get("summary"),
        keywords=row.get("keywords"),
        summary_source=row.get("summary_source"),
        properties=as_map(row.get("properties")),
        cover_sha256=row.get("cover_sha256") if cover_ref else None,
        design_system_ref=row.get("design_system_ref"),
        design_system_ref_state=row.get("design_system_ref_state"),
        content_system_ref=row.get("content_system_ref"),
        content_system_digest=row.get("content_system_digest"),
        writing_style_ref=row.get("writing_style_ref"),
        writing_style_digest=row.get("writing_style_digest"),
        author_name=_attributed(
            row, "imported_author_name", res.author(row.get("author_user_id"), row.get("author_agent_id"))
        ),
        reserved_at=_claimed_time(row, "reserved_at"),
        finalized_at=_claimed_time(row, "finalized_at"),
        provenance=_provenance(row),
        files=RevisionFiles(
            html=html,
            source=source_ref,
            queries=queries_ref,
            cover=cover_ref,
            parts=_composed_parts(builder, artifact_id, number, base) if artifact_id else None,
        ),
    )


def _composed_parts(builder: _Builder, artifact_id: str, number: int, base: str) -> dict[str, FileRef] | None:
    from src.artifacts.composed_publish import optional_repo, part_key

    repo = optional_repo()
    if repo is None:
        return None
    rows = repo.version_parts(artifact_id, number)
    if not any(row["role"] == "manifest" for row in rows):
        return None
    out: dict[str, FileRef] = {}
    for row in rows:
        label = f"data-{row['name']}" if row["role"] == "data" else row["role"]
        out[label] = builder.put(
            f"{base}/parts/{label}", part_key(artifact_id, row["sha256"]), expect_sha=row["sha256"]
        )
    return out


@dataclass
class _Planned:
    page_id: str
    title: str
    row: dict[str, Any]
    trashed: bool
    path: str
    extension: str
    key: str
    targets: list[str]


class _Projector:
    def __init__(self, builder: _Builder, *, rewrite: bool, assets: dict[str, str] | None = None) -> None:
        self.builder = builder
        self.rewrite = rewrite
        self.assets = assets or {}
        self.root_names = NameAllocator((HOME_STEM, README_STEM, COMMENTS_STEM, DECISIONS_STEM))
        self.trash_names = NameAllocator()
        self.entries: list[ProjectionEntry] = []
        self.lines: list[ReadmeLine] = []
        self.trash_lines: list[ReadmeLine] = []
        self.planned: list[_Planned] = []
        self.unresolved: list[tuple[str, str, str]] = []
        self.live: dict[str, str] = {}
        self.titles: dict[str, str] = {}
        self.extras: list[tuple[str, str]] = []
        self.unpublished: set[str] = set()

    def plan(self, page_id: str, title: str, row: dict[str, Any] | None, *, trashed: bool, targets: list[str]) -> None:
        if row is None:
            self.unpublished.update(targets)
            return
        if row.get("source_key"):
            extension, key = ".md", row["source_key"]
        else:
            extension, key = ".html", row["html_key"]
        if trashed:
            path = f"{TRASH_ROOT}/{self.trash_names.allocate(title, extension)}"
        elif page_id == HOME_PAGE_ID:
            path = f"{HOME_STEM}{extension}"
        else:
            path = self.root_names.allocate(title, extension)
        self.planned.append(_Planned(page_id, title, row, trashed, path, extension, key, targets))

    def write(self) -> dict[str, FileRef]:
        live: dict[str, str] = {}
        known = set(self.unpublished)
        for item in self.planned:
            known.update(item.targets)
            if not item.trashed:
                for target in item.targets:
                    live[target] = item.path
        self.live = live
        self.titles = {item.path: item.title for item in self.planned}
        refs: dict[str, FileRef] = {}
        for item in self.planned:
            ref = self._put(item, live, known)
            refs[item.page_id] = ref
            kind: Literal["page", "trash"] = "trash" if item.trashed else "page"
            self.entries.append(
                ProjectionEntry(path=ref.path, sha256=ref.sha256, size=ref.size, kind=kind, page_id=item.page_id)
            )
            line = ReadmeLine(
                path=item.path, title=item.title, revision=item.row["number"], html_only=item.extension == ".html"
            )
            (self.trash_lines if item.trashed else self.lines).append(line)
        return refs

    def _asset_resolver(self, path: str) -> Callable[[str], str | None]:
        here = posixpath.dirname(path) or "."

        def resolve(sha256: str) -> str | None:
            target = self.assets.get(sha256)
            if target is None:
                return None
            return quote(posixpath.relpath(target, here), safe="/")

        return resolve

    def _put(self, item: _Planned, live: dict[str, str], known: set[str]) -> FileRef:
        if self.rewrite and self.assets and item.extension == ".html":
            return self.builder.writer.add_stream(
                item.path,
                asset_refs.rewrite_stream(
                    _chunks(self.builder.store, item.key, item.path), self._asset_resolver(item.path)
                ),
            )
        if not (self.rewrite and item.extension == ".md"):
            return self.builder.put(item.path, item.key)
        data = b"".join(_chunks(self.builder.store, item.key, item.path))
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return self.builder.writer.add_bytes(item.path, data)
        if self.assets:
            text = asset_refs.rewrite_markdown(text, self._asset_resolver(item.path))
            data = text.encode("utf-8")
        from src.artifacts import page_links

        if page_links.too_large(text):
            self.unresolved.append((item.path, "*", "too large"))
            return self.builder.writer.add_bytes(item.path, data)

        here = posixpath.dirname(item.path) or "."

        def destination(target: str) -> str | None:
            path = live.get(target)
            if path is None:
                return None
            return quote(posixpath.relpath(path, here), safe="/")

        result = page_links.rewrite_markdown(text, destination)
        for target in result.left:
            reason = (
                "unsupported syntax" if target in live else "trashed or unpublished" if target in known else "unknown"
            )
            self.unresolved.append((item.path, target, reason))
        return self.builder.writer.add_bytes(item.path, result.text.encode("utf-8"))

    def reports(self, pages: list[PageEntry], comments: list[CommentEntry], decisions: list[DecisionEntry]) -> None:
        def link(target: str) -> tuple[str, str] | None:
            path = self.live.get(target)
            return (self.titles[path], path) if path and self.rewrite else None

        resolver = link if self.rewrite else None
        data = render_comments(pages=[(p.id, p.title, p.trashed) for p in pages], comments=comments, link=resolver)
        self._report(
            COMMENTS_NAME, "comments", data, "lists the comments and replies by page and revision (generated)."
        )
        data = render_decisions(
            pages={p.id: p.title for p in pages}, decisions=decisions, comments=comments, link=resolver
        )
        self._report(DECISIONS_NAME, "decisions", data, "is the register of decisions (generated).")

    def _report(self, name: str, kind: Literal["comments", "decisions"], data: bytes | None, line: str) -> None:
        if data is None:
            return
        if len(data) > self.builder.writer.max_file_bytes:
            self.extras.append((name, "was left out because it is too large; the records stay in `.agnes/`."))
            return
        ref = self.builder.writer.add_bytes(name, data)
        self.entries.append(ProjectionEntry(path=ref.path, sha256=ref.sha256, size=ref.size, kind=kind))
        self.extras.append((name, line))

    def readme(
        self, *, title: str, scope: str, exported_at: datetime, source: SourceInfo, link_rewrite: str, assets: int = 0
    ) -> None:
        data = render_readme(
            title=title,
            scope=scope,
            exported_at=exported_at,
            base_url=source.base_url,
            artifact_id=source.artifact_id,
            pages=self.lines,
            trashed=self.trash_lines,
            link_rewrite=link_rewrite,
            unresolved=self.unresolved,
            extras=self.extras,
            assets=assets,
        )
        ref = self.builder.writer.add_bytes(README_NAME, data)
        self.entries.append(ProjectionEntry(path=ref.path, sha256=ref.sha256, size=ref.size, kind="readme"))


def _build_manifest(
    snap: dict[str, Any],
    builder: _Builder,
    *,
    export_id: str,
    exported_at: datetime,
    source: SourceInfo,
    scope: Literal["history", "current"],
    asset_cap: int = transfer.DEFAULT_MAX_ASSET_BYTES,
) -> Manifest:
    art = snap["artifact"]
    own_home_id = home_page_id(art["id"])
    res = _Resolver(snap)
    by_number = {v["number"]: v for v in snap["versions"]}
    live = set(by_number)
    head_number = res.known("artifact_head_version", art["id"], art.get("head_version"), live)
    head_row = by_number.get(head_number) if head_number is not None else None
    for number in snap["unfinished_versions"]:
        res.omissions.append(f"version_not_finished:v{number}")
    for token in snap["unfinished_page_versions"]:
        res.omissions.append(f"page_version_not_finished:{token}")
    if snap["related_truncated"]:
        res.omissions.append(f"related_links_truncated:{MAX_RELATED}")

    from app.artifacts.knowledge import enabled as knowledge_enabled

    link_rewrite: Literal["none", "projections"] = "projections" if knowledge_enabled() else "none"
    asset_rows = sorted(snap.get("assets") or [], key=lambda a: a["sha256"])
    asset_paths = {a["sha256"]: transfer.asset_path(a["sha256"], a["media_type"]) for a in asset_rows}
    projector = _Projector(builder, rewrite=link_rewrite == "projections", assets=asset_paths)
    revisions: list[RevisionEntry] = []
    for row in snap["versions"]:
        revisions.append(
            _revision(
                row, page_id=HOME_PAGE_ID, builder=builder, res=res, valid=live, scope=scope, artifact_id=art["id"]
            )
        )
    home_title = (head_row or {}).get("title") or art["title"]
    aliases: dict[str, list[str]] = {}
    for row in snap["aliases"]:
        aliases.setdefault(row["page_id"], []).append(row["alias"])
    home_canonical = "ap_" + hashlib.md5(f"home:{art['id']}".encode()).hexdigest()
    pages: list[PageEntry] = [
        PageEntry(
            id=HOME_PAGE_ID,
            aliases=[home_canonical, *aliases.get(home_canonical, [])],
            title=home_title,
            position=0,
            trashed=False,
            displayed_revision=head_number,
            latest_revision=snap.get("home_latest"),
            head_mode=art["head_mode"],
            projection=None,
        )
    ]

    page_versions: dict[str, list[dict[str, Any]]] = {}
    for pv in snap["page_versions"]:
        page_versions.setdefault(pv["page_id"], []).append(pv)
    page_slots: list[tuple[PageEntry, dict[str, Any] | None, bool]] = []
    tree_parents = page_tree.exportable_parents(snap["pages"], set(page_versions))
    for page in snap["pages"]:
        rows = page_versions.get(page["id"], [])
        page_live = {pv["number"] for pv in rows}
        for pv in rows:
            revisions.append(_revision(pv, page_id=page["id"], builder=builder, res=res, valid=page_live, scope=scope))
        displayed = res.known("page_head_version", page["id"], page.get("head_version"), page_live)
        trashed = page.get("trashed_at") is not None
        row = next((pv for pv in rows if pv["number"] == displayed), None) if displayed is not None else None
        page_slots.append(
            (
                PageEntry(
                    id=page["id"],
                    title=page["title"],
                    position=page["position"],
                    trashed=trashed,
                    trashed_at=_iso(page.get("trashed_at")),
                    displayed_revision=displayed,
                    latest_revision=page.get("latest_version"),
                    aliases=aliases.get(page["id"], []),
                    parent_id=tree_parents.get(page["id"]),
                    original_created_at=_iso(page.get("original_created_at")),
                    original_updated_at=_iso(page.get("original_updated_at")),
                    last_edited_at=_iso(page.get("last_edited_at")),
                ),
                row,
                trashed,
            )
        )

    projector.plan(
        HOME_PAGE_ID,
        home_title,
        head_row,
        trashed=False,
        targets=[HOME_PAGE_ID, home_canonical, *aliases.get(home_canonical, [])],
    )
    for entry, row, trashed in page_slots:
        pages.append(entry)
    for entry, row, trashed in sorted(
        page_slots,
        key=lambda s: (
            s[0].position,
            (s[1] or {}).get("html_sha256") or "",
            s[0].aliases[0] if s[0].aliases else s[0].id,
            s[0].id,
        ),
    ):
        projector.plan(entry.id, entry.title, row, trashed=trashed, targets=[entry.id, *entry.aliases])
    written = projector.write()
    for entry in pages:
        entry.projection = written.get(entry.id)

    asset_entries: list[AssetEntry] = []
    total_assets = sum(a["size"] for a in asset_rows)
    if total_assets > builder.writer.max_bytes:
        raise TooLarge(
            f"the artifact's uploaded files are {total_assets} bytes, over the {builder.writer.max_bytes} byte export limit",
            hint="raise artifacts.limits.max_transfer_bytes in /admin/server-config, or export with scope=current",
        )
    for row in asset_rows:
        path = asset_paths[row["sha256"]]
        ref = builder.put(path, row["object_key"], compress=False, expect_sha=row["sha256"], file_cap=asset_cap)
        if ref.size != row["size"]:
            raise ExportIncomplete(
                f"{path} changed in the object store since it was uploaded",
                reason="blob_mismatch",
                hint="no partial export is produced",
            )
        asset_entries.append(
            AssetEntry(
                id=row["sha256"],
                media_type=row["media_type"],
                size=ref.size,
                path=path,
                referenced_by=[
                    RevisionTarget(page_id=HOME_PAGE_ID if holder == own_home_id else holder, revision=number)
                    for holder, number in sorted(set(row["targets"]))
                ],
                filename=row.get("filename"),
            )
        )

    cover = (
        builder.put(
            f".agnes/cover.{_extension(art['cover_key'])}",
            art["cover_key"],
            compress=False,
            expect_sha=art.get("cover_sha256"),
        )
        if art.get("cover_key")
        else None
    )
    thread_ids = {t["id"] for t in snap["threads"]}
    page_numbers: dict[str, set[int]] = {}
    for revision in revisions:
        page_numbers.setdefault(revision.page_id, set()).add(revision.number)
    replies: dict[str, list[ReplyEntry]] = {}
    for reply in snap["replies"]:
        replies.setdefault(reply["thread_id"], []).append(
            ReplyEntry(
                id=reply["id"],
                body=plain_comment(reply["body"]),
                author_name=_attributed(reply, "imported_author_name", res.commenter(reply)),
                created_at=_claimed_time(reply, "created_at"),
                provenance=_provenance(reply),
            )
        )
    own_home = home_page_id(art["id"])
    page_ids = {p["id"] for p in snap["pages"]}

    def archive_page(stored: str | None) -> str | None:
        if stored is None or stored == own_home:
            return HOME_PAGE_ID
        return stored if stored in page_ids else None

    comments: list[CommentEntry] = []
    for t in snap["threads"]:
        target_page = archive_page(t.get("page_id"))
        if target_page is None:
            res.omissions.append(f"unavailable_reference:comment_page:{t['id']}:{t.get('page_id')}")
            thread_ids.discard(t["id"])
            continue
        valid_numbers = page_numbers.get(target_page, set())
        comments.append(
            CommentEntry(
                id=t["id"],
                target=CommentTarget(
                    page_id=target_page,
                    revision=res.keep("comment_version", t["id"], t["version_number"], valid_numbers),
                    selector=t.get("selector"),
                ),
                title=t.get("title"),
                body=plain_comment(t["body"]),
                origin=t.get("origin") or "comment",
                status=t["status"],
                addressed_in_revision=res.keep(
                    "comment_addressed_in", t["id"], t.get("addressed_in_version"), valid_numbers
                ),
                status_note=t.get("status_note"),
                status_by_name=_attributed(t, "imported_status_by_name", res.user(t.get("status_by"))),
                status_at=_iso(t.get("status_at")),
                author_name=_attributed(t, "imported_author_name", res.commenter(t)),
                created_at=_claimed_time(t, "created_at"),
                provenance=_provenance(t),
                replies=replies.get(t["id"], []),
            )
        )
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
        decision_target: RevisionTarget | None = None
        stored_page = d.get("page_id")
        if stored_page is None and d.get("version_number") is not None:
            stored_page = own_home
        if stored_page is not None:
            decision_page = archive_page(stored_page)
            if decision_page is None:
                res.omissions.append(f"unavailable_reference:decision_page:{d['id']}:{stored_page}")
            else:
                decision_target = RevisionTarget(
                    page_id=decision_page,
                    revision=res.keep(
                        "decision_version", d["id"], d.get("version_number"), page_numbers.get(decision_page, set())
                    ),
                )
        decisions.append(
            DecisionEntry(
                id=d["id"],
                title=d["title"],
                statement=d.get("statement") or "",
                rationale=d.get("rationale") or "",
                outcome=d["outcome"],
                decided_by_name=clean_name(d.get("decided_by_name")) or res.user(d.get("decided_by_user_id")),
                decided_at=_iso(d["decided_at"]) or exported_at,
                target=decision_target,
                source_thread_ids=[x for x in sources if x in thread_ids],
                supersedes=supersedes,
                recorded_by_name=_attributed(d, "imported_recorder_name", res.user(d.get("recorded_by"))),
                created_at=_claimed_time(d, "created_at"),
                provenance=_provenance(d),
            )
        )

    projector.reports(pages, comments, decisions)
    projector.readme(
        title=art["title"],
        scope=scope,
        exported_at=exported_at,
        source=source,
        link_rewrite=link_rewrite,
        assets=len(asset_entries),
    )

    space = SpaceSettings(**snap["space"][0]) if snap["space"] else None
    links = [
        RelatedLink(
            target_id=str(item["id"]),
            title=str(item.get("title") or ""),
            url=f"{source.base_url}/artifacts/{item['id']}",
            kind=item.get("kind") or "related",
        )
        for item in snap["related"]
    ]
    highest = max((r.number for r in revisions if r.page_id == HOME_PAGE_ID), default=0)
    next_version = int(art.get("next_version") or 0)
    carried_next = next_version if next_version > highest + 1 else None
    has_dates = any(
        row.get(key) is not None
        for row in (art, *snap["pages"])
        for key in ("original_created_at", "original_updated_at", "last_edited_at")
    )
    return Manifest(
        scope=scope,
        export_id=export_id,
        exported_at=exported_at,
        source=source,
        required_capabilities=[
            *(["properties"] if any(r.properties for r in revisions) else []),
            *(["assets"] if asset_entries else []),
            *(["asset_names"] if any(a.filename is not None for a in asset_entries) else []),
            *(["page_tree"] if tree_parents else []),
            *(["original_dates"] if has_dates else []),
            *(["origin"] if art.get("origin", "person") != "person" else []),
            *(["next_version"] if carried_next is not None else []),
            *(["open_as"] if (art.get("open_as") or "viewer") != "viewer" else []),
        ],
        link_rewrite=link_rewrite,
        complete=scope == "history" and not res.omissions,
        omissions=res.omissions,
        artifact=ArtifactEntry(
            title=art["title"],
            status=art["status"],
            summary=(head_row or {}).get("summary"),
            keywords=(head_row or {}).get("keywords"),
            presentation=art["presentation"],
            open_as=art.get("open_as") or "viewer",
            comments_open=art["comments_open"],
            comments_visible=art["comments_visible"],
            reader_menu=art["reader_menu"],
            reader_menu_hidden=list(art.get("reader_menu_hidden") or []),
            form_responses=art["form_responses"],
            live_cursors=bool(art.get("live_cursors", True)),
            design_system_ref=art.get("design_system_ref"),
            content_system_ref=art.get("content_system_ref"),
            writing_style_ref=art.get("writing_style_ref"),
            space=space,
            imported_from=ImportedFrom.model_validate(art["imported_from"]) if art.get("imported_from") else None,
            created_at=_iso(art.get("created_at")),
            original_created_at=_iso(art.get("original_created_at")),
            original_updated_at=_iso(art.get("original_updated_at")),
            last_edited_at=_iso(art.get("last_edited_at")),
            origin=art.get("origin") or "person",
            cover=cover,
            cover_sha256=art.get("cover_sha256") if cover else None,
            next_version=carried_next,
        ),
        pages=pages,
        revisions=revisions,
        assets=asset_entries,
        comments=comments,
        decisions=decisions,
        links=links,
        projections=projector.entries,
    )


def create_locked_temp() -> tuple[str, Any]:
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
    scope: Literal["history", "current"] = "history",
) -> ExportResult:
    if scope not in SCOPES:
        raise InvalidContent(f"scope must be one of {', '.join(SCOPES)}")
    if limits is None:
        limits = TransferLimits.from_config()
        limits = dataclasses.replace(limits, max_file_bytes=max(limits.max_file_bytes, MAX_HTML_BYTES_CEILING))
    sweep_stale_exports()
    snap = snapshot(repo, artifact_id, manifest_budget=limits.max_manifest_bytes, readable=readable, scope=scope)
    export_id = str(uuid.uuid4())
    exported_at = datetime.now(UTC)
    holder = _lease_assets(artifact_id, snap, export_id)
    try:
        return _write_export(
            snap=snap,
            store=store,
            artifact_id=artifact_id,
            base_url=base_url,
            agnes_version=agnes_version,
            limits=limits,
            scope=scope,
            export_id=export_id,
            exported_at=exported_at,
        )
    finally:
        if holder is not None:
            _release_assets(artifact_id, holder)


def _lease_assets(artifact_id: str, snap: dict[str, Any], export_id: str) -> str | None:
    hashes = [a["sha256"] for a in snap.get("assets") or []]
    if not hashes:
        return None
    repo = asset_refs.assets_repo()
    if repo is None:
        raise ExportIncomplete("uploaded files cannot be read on this backend", reason="asset_unavailable")
    holder = f"export:{export_id}"
    missing = repo.lease_ready(artifact_id, hashes, holder, ASSET_LEASE_SECONDS)
    if missing:
        raise ExportIncomplete(
            f"an uploaded file ({missing[0][:12]}) is no longer stored",
            reason="asset_unavailable",
            hint="retry the export; no partial export is produced",
        )
    return holder


def _release_assets(artifact_id: str, holder: str) -> None:
    repo = asset_refs.assets_repo()
    if repo is None:
        return
    try:
        repo.release_lease(artifact_id, holder)
    except Exception:
        log.warning("artifacts: could not release the export lease %s", holder, exc_info=True)


def _write_export(
    *,
    snap: dict[str, Any],
    store: Any,
    artifact_id: str,
    base_url: str,
    agnes_version: str,
    limits: TransferLimits,
    scope: Literal["history", "current"],
    export_id: str,
    exported_at: datetime,
) -> ExportResult:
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
                scope=scope,
                asset_cap=limits.max_asset_bytes,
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
