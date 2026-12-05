from __future__ import annotations

import hashlib
import html as html_lib
import os
import re
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from src.artifacts import asset_refs, assets, transfer
from src.artifacts.errors import ArtifactError
from src.artifacts.selectors import MAX_BODY_CHARS, MAX_QUOTE_CHARS, anchorable_text_of_html
from src.artifacts.transfer import HOME_PAGE_ID, ArchiveWriter, TransferLimits
from src.knowledge_import import convert, plan, source
from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError
from src.knowledge_import.source import Incomplete, TreeNode, UserNames

SOURCE_KIND = "confluence"
MAX_ASSET_MARKERS = 190
LIST_BUDGET = 150
MAX_NOTE_CHARS = 500
MAX_TITLE_CHARS = 500
MAX_DOCUMENT_COMMENT_CHARS = 40_000
MAX_KEYWORDS = 20
MAX_KEYWORD_CHARS = 40
CLIP_NOTE = "[Cut here: the rest of this comment is in Confluence.]"
RESOLVED_NOTE = "Resolved in Confluence"
_KEYWORD_SPACE = re.compile(r"\s+")
_FILE_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class Counts:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, int] = {}

    def add(self, name: str) -> None:
        with self._lock:
            self._values[name] = self._values.get(name, 0) + 1

    def get(self, name: str, default: int = 0) -> int:
        with self._lock:
            return self._values.get(name, default)


class PageUnreadable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class BuildEnv:
    client: ConfluenceClient
    users: UserNames
    cloud_id: str
    site_url: str
    space_key: str
    space_name: str
    strip_macros: bool
    limits: TransferLimits
    max_assets: int
    max_asset_bytes_total: int
    exported_at: datetime
    tick: Callable[[], None]
    stats: Counts = field(default_factory=Counts)
    document_hubs: frozenset[str] = frozenset()
    titles: source.TitleIndex | None = None
    pages: source.PageIds | None = None
    sheets: Mapping[str, tuple[str, str]] = field(default_factory=dict)


@dataclass
class BuiltBundle:
    path: str
    sha256: str
    size: int
    report: dict[str, Any]


@dataclass
class _Assets:
    entries: dict[str, transfer.AssetEntry] = field(default_factory=dict)
    refs: dict[str, list[transfer.RevisionTarget]] = field(default_factory=dict)
    total_bytes: int = 0


def page_url(env: BuildEnv, node_id: str) -> str:
    return f"{env.site_url.rstrip('/')}/wiki/spaces/{env.space_key}/pages/{node_id}"


def keywords_for(space_key: str, labels: list[str], archived: bool) -> list[str]:
    raw = ["confluence", f"confluence-{space_key}", *labels]
    if archived:
        raw.append("archive")
    out: list[str] = []
    for item in raw:
        keyword = _KEYWORD_SPACE.sub(" ", item).strip().lower()[:MAX_KEYWORD_CHARS].strip()
        if keyword and keyword not in out:
            out.append(keyword)
        if len(out) >= MAX_KEYWORDS:
            break
    return out


def safe_filename(title: str) -> str | None:
    name = _FILE_CHARS.sub("", title).replace("\\", "/").rsplit("/", 1)[-1].strip()[:255]
    return name if name and name not in (".", "..") else None


def page_key(node_id: str, root_id: str) -> str:
    return HOME_PAGE_ID if node_id == root_id else f"c{node_id}"


def _clip_comment(text: str, limit: int, counters: dict[str, int]) -> str:
    clipped, cut = convert.clip(text, limit, CLIP_NOTE)
    if cut:
        counters["comments_clipped"] = counters.get("comments_clipped", 0) + 1
    return clipped or "(empty comment)"


def _slot(times: list[datetime], attachment: source.AttachmentSource, index: int) -> int:
    versions = attachment.versions
    following = versions[index + 1].created_at if index + 1 < len(versions) else None
    eligible = [i for i, moment in enumerate(times) if following is None or moment < following]
    return eligible[-1] if eligible else 0


def _over_budget(times: list[datetime], found: list[source.AttachmentSource]) -> set[tuple[str, int]]:
    used: dict[int, int] = {}
    over: set[tuple[str, int]] = set()
    for attachment in sorted(found, key=lambda a: (a.title.casefold(), a.id)):
        for index, version in enumerate(attachment.versions):
            slot = _slot(times, attachment, index)
            used[slot] = used.get(slot, 0) + 1
            if used[slot] > LIST_BUDGET:
                over.add((attachment.id, version.number))
    return over


def _download_versions(
    env: BuildEnv,
    node: TreeNode,
    pool: _Assets,
    writer: ArchiveWriter,
    tmpdir: str,
    report: dict[str, Any],
    times: list[datetime],
) -> tuple[list[source.AttachmentSource], dict[tuple[str, int], str], dict[tuple[str, int], str]]:
    found = source.read_attachments(env.client, node.id)
    shas: dict[tuple[str, int], str] = {}
    skipped: dict[tuple[str, int], str] = {}
    cap = env.limits.max_asset_bytes
    over = _over_budget(times, found)
    for attachment in sorted(found, key=lambda a: a.id):
        for version in attachment.versions:
            env.tick()
            key = (attachment.id, version.number)
            if key in over:
                skipped[key] = "over the per-page reference limit"
                continue
            if (
                attachment.size is not None
                and attachment.size > cap
                and version.number == attachment.versions[-1].number
            ):
                skipped[key] = "over the file size limit"
                continue
            handle, temp_path = tempfile.mkstemp(dir=tmpdir)
            digest = hashlib.sha256()
            head = bytearray()
            size = 0
            try:
                with os.fdopen(handle, "wb") as out:

                    def write(chunk: bytes, out: Any = out, digest: Any = digest, head: bytearray = head) -> None:
                        digest.update(chunk)
                        if len(head) < assets.HEAD_BYTES:
                            head.extend(chunk[: assets.HEAD_BYTES - len(head)])
                        out.write(chunk)

                    try:
                        size = source.download_attachment(
                            env.client, node.id, attachment, version.number, write, max_bytes=cap
                        )
                    except ConfluenceError as exc:
                        if exc.code == "file_too_large":
                            skipped[key] = "over the file size limit"
                            continue
                        if exc.code in source.SOFT_CODES:
                            skipped[key] = "could not be downloaded"
                            env.stats.add("download_failed")
                            continue
                        raise
                if size == 0:
                    skipped[key] = "empty file"
                    continue
                if (
                    attachment.size is not None
                    and version.number == attachment.versions[-1].number
                    and size != attachment.size
                ):
                    skipped[key] = "size differs from Confluence"
                    env.stats.add("download_failed")
                    continue
                env.stats.add("download_ok")
                sha = digest.hexdigest()
                if sha not in pool.entries:
                    if len(pool.entries) >= env.max_assets or pool.total_bytes + size > env.max_asset_bytes_total:
                        skipped[key] = "over the artifact file limit"
                        continue
                    media_type, _ = assets.classify(bytes(head))
                    path = transfer.asset_path(sha, media_type)

                    def chunks(path: str = temp_path) -> Any:
                        with open(path, "rb") as fh:
                            while block := fh.read(1 << 20):
                                yield block

                    writer.add_stream(path, chunks(), compress=False, file_cap=cap)
                    pool.entries[sha] = transfer.AssetEntry(
                        id=sha,
                        media_type=media_type,
                        size=size,
                        path=path,
                        filename=safe_filename(version.title or attachment.title),
                    )
                    pool.total_bytes += size
                shas[key] = sha
            finally:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
    return found, shas, skipped


def _assign_items(
    revision_times: list[datetime],
    found: list[source.AttachmentSource],
    shas: dict[tuple[str, int], str],
    skipped: dict[tuple[str, int], str],
    inferred: dict[tuple[str, int], bool],
    env: BuildEnv,
    node_id: str,
) -> dict[int, list[convert.AttachmentItem]]:
    by_revision: dict[int, list[convert.AttachmentItem]] = {}
    for attachment in sorted(found, key=lambda a: (a.title.casefold(), a.id)):
        for index, version in enumerate(attachment.versions):
            slot = _slot(revision_times, attachment, index)
            key = (attachment.id, version.number)
            if key not in shas and key not in skipped:
                continue
            note = skipped.get(key)
            if note is None and inferred.get(key):
                note = "matched by date"
            numeric = attachment.id.removeprefix("att")
            by_revision.setdefault(slot, []).append(
                convert.AttachmentItem(
                    filename=version.title or attachment.title,
                    number=version.number,
                    sha256=shas.get(key),
                    source_url=f"{env.site_url.rstrip('/')}/wiki/rest/api/content/{node_id}/child/attachment/"
                    f"{numeric}/download?version={version.number}",
                    note=note,
                )
            )
    return by_revision


def _stub_body(kind: str, url: str, sheet: tuple[str, str] | None = None) -> str:
    if sheet is not None:
        share_id, title = sheet
        return (
            f'<p class="import-note">This {html_lib.escape(kind)} was converted into the Sheet '
            f'<a href="/p/{html_lib.escape(share_id, quote=True)}">{html_lib.escape(title)}</a>.</p>'
        )
    return (
        f'<p class="import-note">This {html_lib.escape(kind)} is not copied. '
        f'<a href="{html_lib.escape(url, quote=True)}">Open it in Confluence</a>.</p>'
    )


@dataclass
class _PageOutput:
    revisions: list[transfer.RevisionEntry] = field(default_factory=list)
    texts: list[tuple[int, str]] = field(default_factory=list)
    times: list[tuple[int, datetime]] = field(default_factory=list)
    updated_at: datetime | None = None
    comments: list[transfer.CommentEntry] = field(default_factory=list)


def _revision_entry(
    env: BuildEnv,
    writer: ArchiveWriter,
    *,
    key: str,
    node: TreeNode,
    number: int,
    base: int | None,
    title: str,
    note: str | None,
    keywords: list[str],
    author: str | None,
    created: datetime,
    document: str,
    markdown: str,
) -> transfer.RevisionEntry:
    base_path = f"{transfer.HISTORY_ROOT}/{key}/v{number:06d}"
    html_ref = writer.add_bytes(f"{base_path}/index.html", convert.clean(document).encode("utf-8"))
    source_ref = writer.add_bytes(f"{base_path}/source.md", convert.clean(markdown).encode("utf-8"))
    return transfer.RevisionEntry(
        page_id=key,
        number=number,
        base_revision=base,
        source_type="html",
        title=title[:MAX_TITLE_CHARS] or "Untitled",
        note=note[:MAX_NOTE_CHARS] if note else None,
        keywords=keywords,
        author_name=author,
        reserved_at=created,
        finalized_at=created,
        provenance=transfer.Provenance(
            author_name=author,
            created_at=created,
            original_id=f"{SOURCE_KIND}:{env.cloud_id}:{node.id}:v{number}",
        ),
        files=transfer.RevisionFiles(html=html_ref, source=source_ref),
    )


def _stub_page(env: BuildEnv, writer: ArchiveWriter, node: TreeNode, key: str, keywords: list[str]) -> _PageOutput:
    created = node.created_at or env.exported_at
    url = page_url(env, node.id)
    body = _stub_body(node.kind, url, env.sheets.get(node.id) if node.kind == "database" else None)
    document = convert.render_document(
        title=node.title, body=body, attachments="", source_url=url, footer=f"Imported from Confluence ({node.kind})."
    )
    out = _PageOutput()
    out.revisions.append(
        _revision_entry(
            env,
            writer,
            key=key,
            node=node,
            number=1,
            base=None,
            title=node.title,
            note=None,
            keywords=keywords,
            author=env.users.name(node.author_id),
            created=created,
            document=document,
            markdown=convert.to_markdown(body) or node.title,
        )
    )
    out.updated_at = created
    return out


def _synthetic_page(
    env: BuildEnv,
    writer: ArchiveWriter,
    artifact: plan.PlannedArtifact,
    node: TreeNode,
    keywords: list[str],
    *,
    label: str,
) -> _PageOutput:
    created = node.created_at or env.exported_at
    url = (
        f"{env.site_url.rstrip('/')}/wiki/spaces/{env.space_key}/overview"
        if label == "Space"
        else page_url(env, artifact.root_id)
    )
    body = (
        f'<p class="import-note">This page only groups what was imported from the Confluence {label} '
        f'<a href="{html_lib.escape(url, quote=True)}">{html_lib.escape(artifact.title)}</a>.</p>'
    )
    document = convert.render_document(
        title=artifact.title, body=body, attachments="", source_url=url, footer=f"Imported from Confluence ({label})."
    )
    out = _PageOutput()
    out.revisions.append(
        _revision_entry(
            env,
            writer,
            key=HOME_PAGE_ID,
            node=node,
            number=1,
            base=None,
            title=artifact.title,
            note=None,
            keywords=keywords,
            author=env.users.name(node.author_id),
            created=created,
            document=document,
            markdown=convert.to_markdown(body) or artifact.title,
        )
    )
    out.updated_at = created
    return out


def macros_unmatched(expected: Counter, stripped: Counter) -> bool:
    if expected["jira"] and stripped["jira"] != expected["jira"]:
        return True
    return any(stripped[name] < count for name, count in expected.items() if name != "children")


def _build_page(
    env: BuildEnv,
    writer: ArchiveWriter,
    pool: _Assets,
    tmpdir: str,
    node: TreeNode,
    key: str,
    report: dict[str, Any],
    children: Sequence[tuple[str, str]] = (),
) -> _PageOutput:
    versions = source.read_versions(env.client, node.id)
    if not versions:
        raise PageUnreadable("no versions")
    labels = source.read_labels(env.client, node.id)
    keywords = keywords_for(env.space_key, labels, node.status == "archived")
    found, shas, skipped = _download_versions(env, node, pool, writer, tmpdir, report, [v.created_at for v in versions])
    index = convert.AttachmentIndex(
        [
            convert.AttachmentMeta(
                a.id,
                a.title,
                tuple((v.number, v.created_at) for v in a.versions),
                tuple((v.number, v.title) for v in a.versions if v.title),
            )
            for a in found
        ]
    )
    prepared: list[tuple[source.VersionSource, convert.Converted]] = []
    inferred: dict[tuple[str, int], bool] = {}
    left_links: set[str] = set()
    url = page_url(env, node.id)
    for version in versions:
        env.tick()
        storage = version.storage
        if storage is None:
            storage = source.read_storage(env.client, node.id, version.number)
        if storage is None:
            raise PageUnreadable("storage body missing")
        try:
            rendered = source.read_export_view(env.client, node.id, version.number)
        except ConfluenceError as exc:
            if exc.code in source.SOFT_CODES:
                report["revisions_missing"] = report.get("revisions_missing", 0) + 1
                continue
            raise
        if rendered is None:
            report["revisions_missing"] = report.get("revisions_missing", 0) + 1
            continue
        converted = convert.convert_body(
            rendered,
            site_base=env.site_url,
            index=index,
            shas=shas,
            when=version.created_at,
            strip_macros=env.strip_macros,
            source_url=url,
            page_id=node.id,
            cloud_id=env.cloud_id,
            titles=env.titles.page_id if env.titles is not None else None,
            pages=env.pages.page_of if env.pages is not None else None,
            databases=frozenset(env.sheets),
            children=children if env.strip_macros and convert.has_children_macro(storage) else None,
        )
        left_links |= converted.left_links
        if env.strip_macros:
            expected = convert.storage_macro_counts(storage)
            if macros_unmatched(expected, converted.stripped):
                if version.number != versions[-1].number:
                    report["revisions_missing"] = report.get("revisions_missing", 0) + 1
                    continue
                raise PageUnreadable("macro output could not be matched")
            for name, count in converted.stripped.items():
                report.setdefault("stripped_macros", {})
                report["stripped_macros"][name] = report["stripped_macros"].get(name, 0) + count
        for ref, flag in converted.refs.items():
            inferred[ref] = inferred.get(ref, False) or flag
        prepared.append((version, converted))
    if not prepared:
        raise PageUnreadable("no readable version")
    if left_links:
        report["links_left"] = report.get("links_left", 0) + len(left_links)
    times = [v.created_at for v, _ in prepared]
    items = _assign_items(times, found, shas, skipped, inferred, env, node.id)
    out = _PageOutput()
    previous: int | None = None
    for slot, (version, converted) in enumerate(prepared):
        body_hashes = {sha for (att, num), sha in shas.items() if (att, num) in converted.refs}
        room = max(0, MAX_ASSET_MARKERS - len(body_hashes))
        listed = items.get(slot, [])
        linked = [i for i in listed if i.sha256 is not None]
        if len([i for i in linked if i.sha256 not in body_hashes]) > room:
            keep: list[convert.AttachmentItem] = []
            used = 0
            for item in listed:
                if item.sha256 is not None and item.sha256 not in body_hashes:
                    if used >= room:
                        report["attachments_dropped"] = report.get("attachments_dropped", 0) + 1
                        continue
                    used += 1
                keep.append(item)
            listed = keep
        for item in listed:
            if item.note and "matched by date" in item.note:
                report["attachments_inferred"] = report.get("attachments_inferred", 0) + 1
            if item.sha256 is None:
                report.setdefault("attachments_skipped", []).append(
                    {"page": node.title, "file": item.filename, "version": item.number, "reason": item.note}
                )
        author = env.users.name(version.author_id)
        footer = f"Imported from Confluence, version {version.number}"
        if author:
            footer += f", by {author}"
        footer += f", {version.created_at.date().isoformat()}."
        document = convert.render_document(
            title=version.title,
            body=converted.body,
            attachments=convert.attachments_html(listed),
            source_url=url,
            footer=footer,
        )
        markdown = convert.to_markdown(
            f"<h1>{html_lib.escape(version.title, quote=False)}</h1>"
            + converted.body
            + convert.attachments_html(listed)
        )
        number = version.number
        out.revisions.append(
            _revision_entry(
                env,
                writer,
                key=key,
                node=node,
                number=number,
                base=previous,
                title=version.title,
                note=version.message,
                keywords=keywords,
                author=author,
                created=version.created_at,
                document=document,
                markdown=markdown or version.title,
            )
        )
        out.times.append((number, version.created_at))
        for sha in asset_refs.extract(document, strict=False, limit=None):
            pool.refs.setdefault(sha, []).append(transfer.RevisionTarget(page_id=key, revision=number))
        out.texts.append((number, anchorable_text_of_html(document)))
        previous = number
    out.updated_at = max(times)
    out.comments = _comments(env, node, key, out, report, index, shas)
    return out


def _comments(
    env: BuildEnv,
    node: TreeNode,
    key: str,
    built: _PageOutput,
    report: dict[str, Any],
    index: convert.AttachmentIndex,
    shas: dict[tuple[str, int], str],
) -> list[transfer.CommentEntry]:
    def links(when: datetime | None) -> Callable[[str], str | None]:
        return convert.comment_link_rewriter(
            site_base=env.site_url,
            index=index,
            shas=shas,
            when=when or env.exported_at,
            page_id=node.id,
            cloud_id=env.cloud_id,
            titles=env.titles.page_id if env.titles is not None else None,
            pages=env.pages.page_of if env.pages is not None else None,
            databases=frozenset(env.sheets),
        )

    page = convert.comment_page_resolver(
        cloud_id=env.cloud_id,
        space_key=env.space_key,
        titles=env.titles.page_id if env.titles is not None else None,
        pages=env.pages.page_of if env.pages is not None else None,
    )

    def names(comment: source.CommentSource) -> Callable[[str | None], str | None]:
        missing = [a for a in convert.mention_accounts(comment.body_storage) if env.users.known(a) is None]
        shown = (
            source.mention_names(env.client, comment.kind, comment.id, comment.body_storage, comment.version)
            if missing
            else {}
        )
        return lambda account: env.users.known(account) or shown.get(account or "")

    def markdown(comment: source.CommentSource) -> str:
        when = comment.created_at or env.exported_at
        images = convert.comment_image_resolver(
            index=index,
            shas=shas,
            when=when,
            page_id=node.id,
            cloud_id=env.cloud_id,
            pages=env.pages.page_of if env.pages is not None else None,
        )
        return convert.to_markdown(comment.body_storage, names(comment), links(comment.created_at), host, page, images)

    host = (urlsplit(env.site_url).hostname or "").lower()
    try:
        read = source.read_comments(env.client, node.id)
    except Incomplete:
        report.setdefault("incomplete", []).append({"page": node.title, "reason": "comments incomplete"})
        return []
    except ConfluenceError as exc:
        if exc.code not in source.SOFT_CODES:
            raise
        report.setdefault("incomplete", []).append({"page": node.title, "reason": "comments unreadable"})
        return []
    rows = read.rows
    counters: dict[str, int] = report.setdefault("counters", {})
    if read.truncated:
        counters["comments_truncated"] = counters.get("comments_truncated", 0) + read.truncated
    if read.creation_fallbacks:
        counters["comment_dates_fallback"] = counters.get("comment_dates_fallback", 0) + read.creation_fallbacks
    children: dict[str, list[source.CommentSource]] = {}
    roots: list[source.CommentSource] = []
    by_id = {r.id: r for r in rows}
    for row in rows:
        if row.parent_id is None or row.parent_id not in by_id:
            roots.append(row)
    for row in rows:
        cursor = row
        guard = 0
        while cursor.parent_id is not None and cursor.parent_id in by_id and guard < 1000:
            cursor = by_id[cursor.parent_id]
            guard += 1
        if row.parent_id is not None and cursor is not row:
            children.setdefault(cursor.id, []).append(row)
    numbers = {n for n, _ in built.times}
    out: list[transfer.CommentEntry] = []
    for root in roots:
        author = env.users.name(root.author_id)
        body = markdown(root) or "(empty comment)"
        selection = (root.selection or "").strip() if root.kind == "inline" else ""
        revision: int | None = None
        selector: dict[str, Any] | None = None
        title: str | None = None
        if selection and len(selection) <= MAX_QUOTE_CHARS:
            found, unique = convert.anchor_revision(selection, built.texts)
            if found is not None and unique:
                revision = found
                selector = {"exact": selection, "prefix": "", "suffix": ""}
        if selector is not None:
            body = _clip_comment(body, MAX_BODY_CHARS, counters)
        else:
            if selection:
                quoted = "\n".join("> " + line for line in selection.splitlines() or [selection])
                body = f"{quoted}\n\n{body}"
                counters["comments_document"] = counters.get("comments_document", 0) + 1
            body = _clip_comment(body, MAX_DOCUMENT_COMMENT_CHARS, counters)
        status: Literal["open", "addressed", "dismissed"] = "open"
        addressed: int | None = None
        note: str | None = None
        by: str | None = None
        at: datetime | None = None
        if root.resolution == "resolved":
            at = root.resolved_at or root.created_at
            by = env.users.name(root.resolved_by)
            addressed = convert.addressed_revision(root.resolved_at, built.times)
            if addressed is not None and addressed in numbers:
                status = "addressed"
            else:
                status = "dismissed"
                note = RESOLVED_NOTE
                addressed = None
                counters["resolved_without_revision"] = counters.get("resolved_without_revision", 0) + 1
        replies = [
            transfer.ReplyEntry(
                id=f"rp{reply.id}",
                body=_clip_comment(markdown(reply), MAX_BODY_CHARS, counters),
                author_name=env.users.name(reply.author_id),
                created_at=reply.created_at,
                provenance=transfer.Provenance(
                    author_name=env.users.name(reply.author_id),
                    created_at=reply.created_at,
                    original_id=f"{SOURCE_KIND}:{env.cloud_id}:comment:{reply.id}",
                ),
            )
            for reply in sorted(children.get(root.id, []), key=lambda r: (r.created_at or env.exported_at, r.id))
        ]
        out.append(
            transfer.CommentEntry(
                id=f"cm{root.id}",
                target=transfer.CommentTarget(page_id=key, revision=revision, selector=selector),
                title=title,
                body=body,
                origin="comment",
                status=status,
                addressed_in_revision=addressed,
                status_note=note,
                status_by_name=by,
                status_at=at if status != "open" else None,
                author_name=author,
                created_at=root.created_at,
                provenance=transfer.Provenance(
                    author_name=author,
                    created_at=root.created_at,
                    original_id=f"{SOURCE_KIND}:{env.cloud_id}:comment:{root.id}",
                ),
                replies=replies,
            )
        )
    return out


def build_bundle(
    env: BuildEnv,
    artifact: plan.PlannedArtifact,
    tree_nodes: Mapping[str, TreeNode],
    out_path: str,
    workdir: str,
) -> BuiltBundle:
    nodes = {n.id: plan.Node(n.id, n.kind, n.title, n.parent_id) for n in tree_nodes.values()}
    members = list(artifact.members)
    member_set = set(members)
    source_node = tree_nodes.get(artifact.root_id)
    if artifact.synthetic:
        root = TreeNode(
            id=f"fallback-{artifact.root_id}" if artifact.clean else artifact.root_id,
            kind="folder",
            title=artifact.title,
            parent_id=None,
            parent_type=None,
            status="current",
        )
    else:
        root = tree_nodes[artifact.root_id]
    eff: dict[str, str | None] = {}
    for member in members:
        parent = plan.effective_parent(nodes, nodes[member])
        eff[member] = parent if parent in member_set else None
    kids: dict[str, list[tuple[str, str]]] = {}
    for member in members:
        owner = nodes[member].parent_id
        if owner is not None:
            kids.setdefault(owner, []).append((member, tree_nodes[member].title))
    report: dict[str, Any] = {"excluded": []}
    pool = _Assets()
    pages: list[transfer.PageEntry] = []
    revisions: list[transfer.RevisionEntry] = []
    comments: list[transfer.CommentEntry] = []
    excluded: set[str] = set()
    positions: dict[str | None, int] = {}
    newest: datetime | None = None
    keywords = keywords_for(env.space_key, [], root.status == "archived")
    with open(out_path, "wb") as fileobj:
        writer = ArchiveWriter(
            fileobj,
            max_bytes=env.limits.max_transfer_bytes,
            max_file_bytes=env.limits.max_file_bytes,
            max_manifest_bytes=env.limits.max_manifest_bytes,
        )
        try:
            if artifact.synthetic:
                label = (
                    "Space"
                    if artifact.clean or source_node is None
                    else ("folder" if source_node.kind == "folder" else "page")
                )
                hub_node = replace(root, id=f"hub-{root.id}") if artifact.root_id in env.document_hubs else root
                synthetic = _synthetic_page(env, writer, artifact, hub_node, keywords, label=label)
                pages.append(
                    transfer.PageEntry(
                        id=HOME_PAGE_ID,
                        title=artifact.title[:MAX_TITLE_CHARS] or "Untitled",
                        position=0,
                        trashed=False,
                        displayed_revision=1,
                        latest_revision=1,
                        head_mode="latest",
                        parent_id=None,
                        original_created_at=None,
                        original_updated_at=None,
                    )
                )
                revisions.extend(synthetic.revisions)
                positions[None] = 1
            for member in members:
                env.tick()
                node = tree_nodes[member]
                parent = eff[member]
                if parent in excluded:
                    excluded.add(member)
                    report["excluded"].append({"id": member, "title": node.title, "reason": "parent not imported"})
                    continue
                key = page_key(member, artifact.root_id)
                try:
                    if node.kind == "page":
                        built = _build_page(env, writer, pool, workdir, node, key, report, kids.get(member, ()))
                    else:
                        built = _stub_page(env, writer, node, key, keywords_for(env.space_key, [], False))
                except (PageUnreadable, Incomplete, ConfluenceError, ArtifactError) as exc:
                    if isinstance(exc, ConfluenceError) and exc.code not in source.SOFT_CODES:
                        raise
                    if member == artifact.root_id:
                        raise
                    excluded.add(member)
                    reason = getattr(exc, "reason", None) or getattr(exc, "code", None) or type(exc).__name__
                    report["excluded"].append({"id": member, "title": node.title, "reason": str(reason)})
                    continue
                last = built.revisions[-1].number
                parent_key = (
                    None if parent is None or parent == artifact.root_id else page_key(parent, artifact.root_id)
                )
                position = positions.get(parent_key, 0)
                positions[parent_key] = position + 1
                pages.append(
                    transfer.PageEntry(
                        id=key,
                        title=(built.revisions[-1].title)[:MAX_TITLE_CHARS],
                        position=position,
                        trashed=False,
                        displayed_revision=last,
                        latest_revision=last,
                        head_mode="latest",
                        parent_id=parent_key,
                        original_created_at=node.created_at if key != HOME_PAGE_ID else None,
                        original_updated_at=built.updated_at if key != HOME_PAGE_ID else None,
                    )
                )
                revisions.extend(built.revisions)
                comments.extend(built.comments)
                if built.updated_at and (newest is None or built.updated_at > newest):
                    newest = built.updated_at
            home_entry = next((p for p in pages if p.id == HOME_PAGE_ID), None)
            if home_entry is None:
                raise PageUnreadable("the top page could not be read")
            pages.sort(key=lambda p: (p.id != HOME_PAGE_ID, p.parent_id or "", p.position, p.id))
            asset_list = sorted(pool.entries.values(), key=lambda a: a.id)
            for entry in asset_list:
                entry.referenced_by = pool.refs.get(entry.id, [])
            manifest = _manifest(env, artifact, root, pages, revisions, asset_list, comments, keywords, newest)
            writer.add_manifest(manifest)
        finally:
            writer.close()
    digest = hashlib.sha256()
    with open(out_path, "rb") as fh:
        while block := fh.read(1 << 20):
            digest.update(block)
    report["excluded_total"] = len(report["excluded"])
    counters = report.get("counters") or {}
    reasons = [
        name
        for name, present in (
            ("pages left out", report["excluded"]),
            ("versions missing", report.get("revisions_missing")),
            ("comments incomplete", report.get("incomplete")),
            ("files skipped", report.get("attachments_skipped")),
            ("file references dropped", report.get("attachments_dropped")),
            ("replies cut", counters.get("comments_truncated")),
        )
        if present
    ]
    report["partial"] = reasons
    return BuiltBundle(path=out_path, sha256=digest.hexdigest(), size=os.path.getsize(out_path), report=report)


def _manifest(
    env: BuildEnv,
    artifact: plan.PlannedArtifact,
    root: TreeNode,
    pages: list[transfer.PageEntry],
    revisions: list[transfer.RevisionEntry],
    asset_list: list[transfer.AssetEntry],
    comments: list[transfer.CommentEntry],
    keywords: list[str],
    newest: datetime | None,
) -> transfer.Manifest:
    has_tree = any(p.parent_id is not None for p in pages)
    created = root.created_at
    has_dates = (
        created is not None or newest is not None or any(p.original_created_at or p.original_updated_at for p in pages)
    )
    capabilities = [
        *(["assets"] if asset_list else []),
        *(["asset_names"] if any(a.filename is not None for a in asset_list) else []),
        *(["page_tree"] if has_tree else []),
        *(["original_dates"] if has_dates else []),
        "origin",
    ]
    return transfer.Manifest(
        export_id=artifact.export_id,
        exported_at=env.exported_at,
        source=transfer.SourceInfo(
            base_url=env.site_url.rstrip("/"),
            artifact_id=f"{SOURCE_KIND}:{env.cloud_id}:{artifact.root_id}",
            agnes_version="confluence-import",
        ),
        required_capabilities=capabilities,
        artifact=transfer.ArtifactEntry(
            title=root.title[:MAX_TITLE_CHARS] or "Untitled",
            status="draft",
            keywords=keywords,
            presentation="available",
            comments_open=True,
            comments_visible=True,
            reader_menu=True,
            form_responses=False,
            created_at=created,
            original_created_at=created,
            original_updated_at=newest,
            origin=SOURCE_KIND,
        ),
        pages=pages,
        revisions=revisions,
        assets=asset_list,
        comments=comments,
    )
