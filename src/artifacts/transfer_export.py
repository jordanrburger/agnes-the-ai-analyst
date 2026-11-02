"""Build the whole-artifact export ZIP (format: :mod:`src.artifacts.transfer`).

The relational rows are read in one ``REPEATABLE READ`` transaction, the
blob inventory comes from those rows, and the blobs are then streamed into a
temp file under ``artifacts.limits.max_transfer_bytes``. The finished file is
validated by the same reader an importer uses before it is handed back, so a
missing blob or a mismatch fails the export and never yields a partial ZIP.
People appear only as display names.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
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
    FileRef,
    Manifest,
    PageEntry,
    PageVersionEntry,
    PageVersionFiles,
    RelatedLink,
    ReplyEntry,
    SourceInfo,
    TransferLimits,
    VersionEntry,
    VersionFiles,
)

log = logging.getLogger(__name__)

STREAM_CHUNK = 1 << 20
_EMAIL = re.compile(r"\S+@\S+")
_EXT = re.compile(r"^[a-z0-9]{1,5}$")

_ARTIFACT_SQL = (
    "SELECT id, title, status, presentation, comments_open, comments_visible, reader_menu, reader_menu_hidden, "
    "form_responses, head_mode, head_version, design_system_ref, content_system_ref, writing_style_ref, "
    "cover_key FROM artifacts WHERE id = :id"
)


@dataclass(frozen=True)
class ExportResult:
    path: str
    filename: str
    size: int
    manifest: Manifest


class _Names:
    def __init__(self) -> None:
        self._users: dict[str, str | None] = {}
        self._agents: dict[str, str | None] = {}

    @staticmethod
    def _clean(name: Any) -> str | None:
        text = str(name or "").strip()
        if not text:
            return None
        if _EMAIL.fullmatch(text):
            text = text.split("@", 1)[0]
        return text[:200] or None

    def user(self, user_id: str | None) -> str | None:
        if not user_id:
            return None
        if user_id not in self._users:
            try:
                from src.repositories import users_repo

                row = users_repo().get_by_id(user_id) or {}
            except Exception:  # noqa: BLE001
                row = {}
            self._users[user_id] = self._clean(row.get("name"))
        return self._users[user_id]

    def agent(self, agent_id: str | None) -> str | None:
        if not agent_id:
            return None
        if agent_id not in self._agents:
            try:
                from src.repositories import agents_repo

                row = agents_repo().get_by_id(agent_id) or {}
            except Exception:  # noqa: BLE001
                row = {}
            self._agents[agent_id] = self._clean(row.get("name"))
        return self._agents[agent_id]

    def author(self, user_id: str | None, agent_id: str | None) -> str | None:
        return self.user(user_id) or self.agent(agent_id)


def _rows(conn: Any, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]


def snapshot(engine: Any, artifact_id: str) -> dict[str, Any]:
    """Every relational fact of one artifact, read in a single snapshot."""
    with engine.connect() as raw:
        conn = raw.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            artifact = _rows(conn, _ARTIFACT_SQL, id=artifact_id)
            if not artifact:
                raise NotFound("no such artifact")
            return {
                "artifact": artifact[0],
                "versions": _rows(
                    conn,
                    "SELECT * FROM artifact_versions WHERE artifact_id = :id AND state = 'live' ORDER BY number",
                    id=artifact_id,
                ),
                "pages": _rows(
                    conn,
                    "SELECT * FROM artifact_pages WHERE artifact_id = :id ORDER BY position, created_at, id",
                    id=artifact_id,
                ),
                "page_versions": _rows(
                    conn,
                    "SELECT pv.* FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                    "WHERE p.artifact_id = :id AND pv.state = 'live' ORDER BY pv.page_id, pv.number",
                    id=artifact_id,
                ),
                "threads": _rows(
                    conn,
                    "SELECT * FROM artifact_comment_threads WHERE artifact_id = :id ORDER BY created_at, id",
                    id=artifact_id,
                ),
                "replies": _rows(
                    conn,
                    "SELECT r.* FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id "
                    "WHERE t.artifact_id = :id ORDER BY r.created_at, r.id",
                    id=artifact_id,
                ),
                "decisions": _rows(
                    conn,
                    "SELECT * FROM artifact_decisions WHERE artifact_id = :id ORDER BY decided_at, id",
                    id=artifact_id,
                ),
                "collection": _rows(
                    conn,
                    "SELECT home_mode, index_layout, navigation_enabled, map_initially_open "
                    "FROM artifact_collections WHERE artifact_id = :id",
                    id=artifact_id,
                ),
            }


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


def _build_manifest(
    snap: dict[str, Any],
    builder: _Builder,
    names: _Names,
    *,
    export_id: str,
    exported_at: datetime,
    source: SourceInfo,
    related: list[RelatedLink],
) -> Manifest:
    art = snap["artifact"]
    head_summary: dict[str, Any] = {}
    by_number = {v["number"]: v for v in snap["versions"]}
    if art.get("head_version") in by_number:
        head_summary = by_number[art["head_version"]]

    versions: list[VersionEntry] = []
    for row in snap["versions"]:
        base = f"versions/v{row['number']}"
        html = builder.put(f"{base}/index.html", row["html_key"], expect_sha=row.get("html_sha256"))
        source_ref = builder.put(f"{base}/source.md", row["source_key"]) if row.get("source_key") else None
        queries_ref = builder.put(f"{base}/queries.json", row["queries_key"]) if row.get("queries_key") else None
        cover_ref = (
            builder.put(f"{base}/cover.{_extension(row['cover_key'])}", row["cover_key"], compress=False)
            if row.get("cover_key")
            else None
        )
        versions.append(
            VersionEntry(
                number=row["number"],
                title=row["title"],
                note=row.get("note"),
                base_version=row.get("base_version"),
                source_type=row["source_type"],
                summary=row.get("summary"),
                keywords=row.get("keywords"),
                summary_source=row.get("summary_source"),
                design_system_ref=row.get("design_system_ref"),
                design_system_ref_state=row.get("design_system_ref_state"),
                content_system_ref=row.get("content_system_ref"),
                content_system_digest=row.get("content_system_digest"),
                writing_style_ref=row.get("writing_style_ref"),
                writing_style_digest=row.get("writing_style_digest"),
                author_name=names.author(row.get("author_user_id"), row.get("author_agent_id")),
                reserved_at=_iso(row.get("reserved_at")),
                finalized_at=_iso(row.get("finalized_at")),
                files=VersionFiles(html=html, source=source_ref, queries=queries_ref, cover=cover_ref),
            )
        )

    page_versions: dict[str, list[dict[str, Any]]] = {}
    for pv in snap["page_versions"]:
        page_versions.setdefault(pv["page_id"], []).append(pv)
    pages: list[PageEntry] = []
    for page in snap["pages"]:
        entries: list[PageVersionEntry] = []
        for pv in page_versions.get(page["id"], []):
            base = f"pages/{page['id']}/v{pv['number']}"
            entries.append(
                PageVersionEntry(
                    number=pv["number"],
                    title=pv["title"],
                    note=pv.get("note"),
                    base_version=pv.get("base_version"),
                    source_type=pv["source_type"],
                    author_name=names.author(pv.get("author_user_id"), pv.get("author_agent_id")),
                    reserved_at=_iso(pv.get("reserved_at")),
                    finalized_at=_iso(pv.get("finalized_at")),
                    files=PageVersionFiles(
                        html=builder.put(f"{base}/index.html", pv["html_key"], expect_sha=pv.get("html_sha256")),
                        source=builder.put(f"{base}/source.md", pv["source_key"]),
                    ),
                )
            )
        if not entries:
            continue
        pages.append(
            PageEntry(
                id=page["id"],
                title=page["title"],
                position=page["position"],
                trashed=page.get("trashed_at") is not None,
                head_version=page.get("head_version"),
                versions=entries,
            )
        )

    replies: dict[str, list[ReplyEntry]] = {}
    for reply in snap["replies"]:
        replies.setdefault(reply["thread_id"], []).append(
            ReplyEntry(
                id=reply["id"],
                body=reply["body"],
                author_name=names.user(reply.get("author_user_id")),
                created_at=_iso(reply.get("created_at")),
            )
        )
    comments = [
        CommentEntry(
            id=t["id"],
            version_number=t["version_number"],
            selector=t.get("selector"),
            title=t.get("title"),
            body=t["body"],
            origin=t.get("origin") or "comment",
            status=t["status"],
            addressed_in_version=t.get("addressed_in_version"),
            status_note=t.get("status_note"),
            status_by_name=names.user(t.get("status_by")),
            status_at=_iso(t.get("status_at")),
            author_name=names.user(t.get("author_user_id")),
            created_at=_iso(t.get("created_at")),
            replies=replies.get(t["id"], []),
        )
        for t in snap["threads"]
    ]
    decisions = [
        DecisionEntry(
            id=d["id"],
            title=d["title"],
            statement=d.get("statement") or "",
            rationale=d.get("rationale") or "",
            outcome=d["outcome"],
            decided_by_name=(d.get("decided_by_name") or names.user(d.get("decided_by_user_id"))),
            decided_at=_iso(d["decided_at"]) or exported_at,
            version_number=d.get("version_number"),
            source_thread_ids=[str(x) for x in (d.get("source_thread_ids") or [])],
            supersedes=d.get("supersedes_id"),
            recorded_by_name=names.user(d.get("recorded_by")),
            created_at=_iso(d.get("created_at")),
        )
        for d in snap["decisions"]
    ]

    cover = (
        builder.put(f"cover.{_extension(art['cover_key'])}", art["cover_key"], compress=False)
        if art.get("cover_key")
        else None
    )
    collection = CollectionSettings(**snap["collection"][0]) if snap["collection"] else None
    return Manifest(
        export_id=export_id,
        exported_at=exported_at,
        source=source,
        artifact=ArtifactEntry(
            title=art["title"],
            status=art["status"],
            summary=head_summary.get("summary"),
            keywords=head_summary.get("keywords"),
            presentation=art["presentation"],
            comments_open=art["comments_open"],
            comments_visible=art["comments_visible"],
            reader_menu=art["reader_menu"],
            reader_menu_hidden=list(art.get("reader_menu_hidden") or []),
            form_responses=art["form_responses"],
            head_mode=art["head_mode"],
            head_version=art.get("head_version"),
            design_system_ref=art.get("design_system_ref"),
            content_system_ref=art.get("content_system_ref"),
            writing_style_ref=art.get("writing_style_ref"),
            collection=collection,
            cover=cover,
        ),
        versions=versions,
        pages=pages,
        comments=comments,
        decisions=decisions,
        related_links=related,
    )


def _filename(artifact_id: str) -> str:
    return f"{artifact_id}.zip"


def build_export(
    *,
    repo: Any,
    store: Any,
    artifact_id: str,
    base_url: str,
    agnes_version: str,
    related: list[dict[str, Any]],
    limits: TransferLimits | None = None,
    clock: Callable[[], datetime] | None = None,
) -> ExportResult:
    """Build, verify and return the export of one artifact as a temp file.

    The caller owns the returned file and removes it after sending.
    """
    limits = limits or TransferLimits.from_config()
    snap = snapshot(repo.engine, artifact_id)
    export_id = str(uuid.uuid4())
    exported_at = (clock or (lambda: datetime.now(UTC)))()
    related_links = [
        RelatedLink(
            target_id=str(item["id"]),
            title=str(item.get("title") or ""),
            url=f"{base_url.rstrip('/')}/artifacts/{item['id']}",
        )
        for item in related
    ]
    fd, path = tempfile.mkstemp(prefix="agnes-export-", suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as handle:
            writer = ArchiveWriter(handle, max_bytes=limits.max_transfer_bytes, max_file_bytes=limits.max_file_bytes)
            builder = _Builder(store, writer)
            manifest = _build_manifest(
                snap,
                builder,
                _Names(),
                export_id=export_id,
                exported_at=exported_at,
                source=SourceInfo(base_url=base_url.rstrip("/"), artifact_id=artifact_id, agnes_version=agnes_version),
                related=related_links,
            )
            writer.add_manifest(manifest)
            writer.close()
        verified = transfer.validate_archive(path, limits)
        if verified.export_id != export_id or verified.counts() != manifest.counts():
            raise ExportIncomplete("the finished archive does not match what was read", reason="verify_failed")
    except BaseException:
        _remove(path)
        raise
    return ExportResult(path=path, filename=_filename(artifact_id), size=os.path.getsize(path), manifest=manifest)


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        log.warning("artifacts: could not remove the temp export %s", path)


def remove_export(path: str) -> None:
    _remove(path)
