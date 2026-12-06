from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError
from src.knowledge_import.convert import clean, parse_ts
from src.knowledge_import.source import CHILD_PATHS, CONTAINER_PATHS, PAGE_UNREADABLE_CODES, SOFT_CODES, sid

LIST_LIMIT = 250
VERSION_BATCH = 20
MAX_LIST_PAGES = 4000
MAX_REASONS = 20
SEARCH_LIMIT = 100
SEARCH_UNAVAILABLE = (
    "Confluence did not list the folders, whiteboards, databases and embeds of the whole Space, so ones that no "
    "page leads to may be missing from this check"
)
_SPACE_KEY = re.compile(r"[A-Za-z0-9~_]{1,255}")
CATEGORIES = (
    "pages",
    "containers",
    "blog_posts",
    "page_versions",
    "attachments",
    "footer_comments",
    "inline_comments",
    "replies",
    "attachment_comments",
)
COMMENT_ROOTS = (("footer", "footer-comments", "footer_comments"), ("inline", "inline-comments", "inline_comments"))


@dataclass
class Listing:
    rows: list[dict[str, Any]]
    complete: bool
    reason: str | None = None


@dataclass
class Coverage:
    reasons: dict[str, list[str]] = field(default_factory=dict)

    def gap(self, category: str, reason: str) -> None:
        found = self.reasons.setdefault(category, [])
        if reason not in found and len(found) < MAX_REASONS:
            found.append(reason)

    def merge(self, other: dict[str, list[str]]) -> None:
        for category, reasons in other.items():
            for reason in reasons:
                self.gap(category, reason)

    def complete(self) -> dict[str, bool]:
        return {category: not self.reasons.get(category) for category in CATEGORIES}


@dataclass(frozen=True)
class SourcePage:
    id: str
    title: str
    status: str
    version: int
    version_at: datetime | None
    created_at: datetime | None
    parent_id: str | None
    parent_type: str | None


@dataclass(frozen=True)
class SourceContainer:
    id: str
    kind: str
    title: str


@dataclass
class SpaceListing:
    pages: dict[str, SourcePage] = field(default_factory=dict)
    containers: dict[str, SourceContainer] = field(default_factory=dict)
    blog_posts: list[dict[str, Any]] = field(default_factory=list)
    coverage: Coverage = field(default_factory=Coverage)


@dataclass(frozen=True)
class SourceVersion:
    number: int
    created_at: datetime | None
    author_id: str | None
    message: str | None
    title: str


@dataclass(frozen=True)
class SourceAttachmentVersion:
    number: int
    created_at: datetime | None
    title: str


@dataclass
class SourceAttachment:
    id: str
    title: str
    status: str
    size: int | None
    versions: list[SourceAttachmentVersion] = field(default_factory=list)


@dataclass
class SourceComment:
    id: str
    kind: str
    parent_id: str | None
    root_id: str
    depth: int
    body: str
    edited_at: datetime | None
    resolution: str | None
    selection: str | None
    created_at: datetime | None = None
    author_id: str | None = None
    creation_known: bool = False
    version: int | None = None


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def listing(
    client: ConfluenceClient, path: str, params: dict[str, Any] | None = None, *, limit: int = LIST_LIMIT
) -> Listing:
    rows: list[dict[str, Any]] = []
    target = client.target(path, {**(params or {}), "limit": limit})
    seen: set[str] = set()
    for _ in range(MAX_LIST_PAGES):
        try:
            page = client.get(target)
        except ConfluenceError as exc:
            if exc.code not in PAGE_UNREADABLE_CODES:
                raise
            return Listing(rows, False, exc.code)
        results = page.data.get("results") if isinstance(page.data, dict) else None
        if not isinstance(results, list):
            return Listing(rows, False, "bad_response")
        for row in results:
            if not isinstance(row, dict):
                return Listing(rows, False, "bad_row")
            rows.append(row)
        if page.next_rejected:
            return Listing(rows, False, "next_link_refused")
        if page.next is None:
            return Listing(rows, True)
        if page.next in seen:
            return Listing(rows, False, "cursor_repeated")
        seen.add(page.next)
        target = page.next
    return Listing(rows, False, "too_many_pages")


def single(client: ConfluenceClient, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        data = client.get(client.target(path, params)).data
    except ConfluenceError as exc:
        if exc.code not in PAGE_UNREADABLE_CODES:
            raise
        return None
    return data if isinstance(data, dict) else None


class TitleLookup:
    def __init__(self, client: ConfluenceClient) -> None:
        self.client = client
        self.spaces: dict[str, str | None] = {}
        self.pages: dict[tuple[str, str], str | None] = {}

    def page_id(self, space_key: str, title: str) -> str | None:
        if (space_key, title) not in self.pages:
            self.pages[(space_key, title)] = self._find(space_key, title)
        return self.pages[(space_key, title)]

    def _find(self, space_key: str, title: str) -> str | None:
        if space_key not in self.spaces:
            data = single(self.client, "/api/v2/spaces", {"keys": space_key}) or {}
            rows = [r for r in data.get("results") or [] if isinstance(r, dict) and r.get("key") == space_key]
            self.spaces[space_key] = sid(rows[0].get("id")) if len(rows) == 1 else None
        space_id = self.spaces[space_key]
        if space_id is None or not title:
            return None
        data = single(self.client, "/api/v2/pages", {"space-id": space_id, "title": title}) or {}
        ids = {sid(r.get("id")) for r in data.get("results") or [] if isinstance(r, dict) and r.get("title") == title}
        ids.discard(None)
        return next(iter(ids)) if len(ids) == 1 else None


def _page(row: dict[str, Any]) -> SourcePage | None:
    page_id = sid(row.get("id"))
    if page_id is None:
        return None
    version = _obj(row.get("version"))
    number = _int(version.get("number"))
    if number is None or number < 1:
        return None
    return SourcePage(
        id=page_id,
        title=clean(row.get("title")) or "Untitled",
        status="archived" if row.get("status") == "archived" else "current",
        version=number,
        version_at=parse_ts(version.get("createdAt")),
        created_at=parse_ts(row.get("createdAt")),
        parent_id=sid(row.get("parentId")),
        parent_type=row.get("parentType") if isinstance(row.get("parentType"), str) else None,
    )


def read_space_listing(
    client: ConfluenceClient, space_id: str, space_key: str, tick: Callable[[], None]
) -> SpaceListing:
    out = SpaceListing()
    safe = quote(space_id, safe="")
    out.pages, page_gaps = read_page_list(client, space_id)
    for reason in page_gaps:
        out.coverage.gap("pages", reason)
    blogs = listing(client, f"/api/v2/spaces/{safe}/blogposts")
    if not blogs.complete:
        out.coverage.gap("blog_posts", f"blog post list: {blogs.reason}")
    for row in blogs.rows:
        blog_id = sid(row.get("id"))
        if blog_id is None:
            out.coverage.gap("blog_posts", "a blog post without a readable id")
            continue
        out.blog_posts.append({"id": blog_id, "title": clean(row.get("title")) or "Untitled"})
    wanted: dict[str, str] = {}
    for page in out.pages.values():
        if page.parent_id and page.parent_type in CONTAINER_PATHS:
            wanted[page.parent_id] = page.parent_type
    while wanted:
        node_id, kind = sorted(wanted.items())[0]
        del wanted[node_id]
        if node_id in out.containers:
            continue
        tick()
        data = single(client, f"/api/v2/{CONTAINER_PATHS[kind]}/{quote(node_id, safe='')}")
        if data is None:
            out.coverage.gap("containers", f"{kind} {node_id} could not be read")
            continue
        out.containers[node_id] = SourceContainer(node_id, kind, clean(data.get("title")) or "Untitled")
        parent = sid(data.get("parentId"))
        parent_type = data.get("parentType")
        if parent and parent_type in CONTAINER_PATHS and parent not in out.containers:
            wanted[parent] = str(parent_type)
    queue = [(page_id, "page") for page_id in sorted(out.pages)] + [
        (c.id, c.kind) for c in sorted(out.containers.values(), key=lambda c: c.id)
    ]
    visited: set[str] = set()
    while queue:
        node_id, kind = queue.pop(0)
        if node_id in visited:
            continue
        visited.add(node_id)
        tick()
        children = listing(client, f"/api/v2/{CHILD_PATHS[kind]}/{quote(node_id, safe='')}/direct-children")
        if not children.complete:
            out.coverage.gap("containers", f"children of {kind} {node_id}: {children.reason}")
        for row in children.rows:
            child_id = sid(row.get("id"))
            child_kind = row.get("type")
            if child_id is None or child_kind not in CHILD_PATHS:
                out.coverage.gap("containers", f"a child of {kind} {node_id} has no readable id or type")
                continue
            if child_kind == "page":
                if child_id not in out.pages:
                    out.coverage.gap("pages", f"page {child_id} is under {kind} {node_id} but not in the page list")
                continue
            if child_id not in out.containers:
                out.containers[child_id] = SourceContainer(
                    child_id, str(child_kind), clean(row.get("title")) or "Untitled"
                )
                queue.append((child_id, str(child_kind)))
    search_containers(client, space_key, out)
    return out


def search_containers(client: ConfluenceClient, space_key: str, out: SpaceListing) -> None:
    if not _SPACE_KEY.fullmatch(space_key or ""):
        out.coverage.gap("containers", SEARCH_UNAVAILABLE)
        return
    found = listing(
        client,
        "/rest/api/search",
        {"cql": f'space = "{space_key}" AND type IN ({", ".join(CONTAINER_PATHS)})'},
        limit=SEARCH_LIMIT,
    )
    if not found.complete:
        out.coverage.gap("containers", f"{SEARCH_UNAVAILABLE} ({found.reason})")
        return
    listed: set[str] = set()
    for row in found.rows:
        found_content = _obj(row.get("content"))
        node_id = sid(found_content.get("id"))
        kind = found_content.get("type")
        if node_id is None or kind not in CONTAINER_PATHS:
            out.coverage.gap("containers", "a search result has no readable id or type")
            continue
        listed.add(node_id)
        if node_id not in out.containers:
            out.containers[node_id] = SourceContainer(
                node_id, str(kind), clean(found_content.get("title")) or "Untitled"
            )
    for node_id in sorted(set(out.containers) - listed):
        out.coverage.gap(
            "containers",
            f"the search of the Space did not return {out.containers[node_id].kind} {node_id}, so it may miss others",
        )


def _marker_rows(found: Listing) -> list[list[str]]:
    return sorted(
        [str(row.get("id")), str(_obj(row.get("version")).get("number")), str(row.get("fileSize"))]
        for row in found.rows
    )


def page_marker(client: ConfluenceClient, page_id: str, tick: Callable[[], None] | None = None) -> str:
    safe = quote(page_id, safe="")
    parts: list[Any] = []
    for _, root, _ in COMMENT_ROOTS:
        path = f"/api/v2/pages/{safe}/{root}"
        found = listing(client, path)
        parts.append([path, found.complete, found.reason, _marker_rows(found)])
        queue = [str(row.get("id")) for row in found.rows]
        seen: set[str] = set()
        while queue:
            comment_id = queue.pop(0)
            if comment_id in seen:
                continue
            seen.add(comment_id)
            if tick is not None:
                tick()
            children_path = f"/api/v2/{root}/{quote(comment_id, safe='')}/children"
            children = listing(client, children_path)
            parts.append([children_path, children.complete, children.reason, _marker_rows(children)])
            queue.extend(str(row.get("id")) for row in children.rows)
    for status in ("current", "archived"):
        path = f"/api/v2/pages/{safe}/attachments"
        found = listing(client, path, {"status": status})
        parts.append([path, status, found.complete, found.reason, _marker_rows(found)])
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def read_page_list(client: ConfluenceClient, space_id: str) -> tuple[dict[str, SourcePage], list[str]]:
    pages: dict[str, SourcePage] = {}
    gaps: list[str] = []
    safe = quote(space_id, safe="")
    for status in ("current", "archived"):
        found = listing(client, f"/api/v2/spaces/{safe}/pages", {"status": status, "sort": "id"})
        if not found.complete:
            gaps.append(f"{status} page list: {found.reason}")
        for row in found.rows:
            page = _page(row)
            if page is None:
                gaps.append(f"a {status} page without a readable id or version")
                continue
            pages[page.id] = page
    return pages, gaps


def read_versions(client: ConfluenceClient, page_id: str, coverage: Coverage) -> list[SourceVersion]:
    path = f"/api/v2/pages/{quote(page_id, safe='')}/versions"
    found = listing(client, path, {"body-format": "storage"}, limit=VERSION_BATCH)
    if found.reason == "response_too_large":
        found = listing(client, path, {}, limit=VERSION_BATCH)
    if not found.complete:
        coverage.gap("page_versions", f"versions of page {page_id}: {found.reason}")
    out: dict[int, SourceVersion] = {}
    for row in found.rows:
        number = _int(row.get("number"))
        if number is None or number < 1:
            coverage.gap("page_versions", f"a version of page {page_id} has no number")
            continue
        page = _obj(row.get("page"))
        message = row.get("message")
        out[number] = SourceVersion(
            number=number,
            created_at=parse_ts(row.get("createdAt")),
            author_id=row.get("authorId") if isinstance(row.get("authorId"), str) else None,
            message=clean(message) if isinstance(message, str) and message.strip() else None,
            title=clean(page.get("title")) or "Untitled",
        )
    return [out[n] for n in sorted(out)]


def read_export_view(client: ConfluenceClient, page_id: str, number: int) -> str | None:
    data = single(client, f"/api/v2/pages/{quote(page_id, safe='')}", {"version": number, "body-format": "export_view"})
    if data is None:
        return None
    value = _obj(_obj(data.get("body")).get("export_view")).get("value")
    return value if isinstance(value, str) else None


def read_attachments(client: ConfluenceClient, page_id: str, coverage: Coverage) -> list[SourceAttachment]:
    out: dict[str, SourceAttachment] = {}
    safe = quote(page_id, safe="")
    for status in ("current", "archived"):
        found = listing(client, f"/api/v2/pages/{safe}/attachments", {"status": status})
        if not found.complete:
            coverage.gap("attachments", f"{status} attachments of page {page_id}: {found.reason}")
        for row in found.rows:
            att_id = sid(row.get("id"))
            if att_id is None:
                coverage.gap("attachments", f"an attachment of page {page_id} has no readable id")
                continue
            out.setdefault(
                att_id,
                SourceAttachment(
                    id=att_id,
                    title=clean(row.get("title")) or att_id,
                    status="archived" if status == "archived" or row.get("status") == "archived" else "current",
                    size=_int(row.get("fileSize")),
                ),
            )
    for attachment in out.values():
        found = listing(client, f"/api/v2/attachments/{quote(attachment.id, safe='')}/versions")
        if not found.complete:
            coverage.gap("attachments", f"versions of attachment {attachment.id}: {found.reason}")
        numbers: dict[int, SourceAttachmentVersion] = {}
        for row in found.rows:
            number = _int(row.get("number"))
            if number is None or number < 1:
                coverage.gap("attachments", f"a version of attachment {attachment.id} has no number")
                continue
            numbers[number] = SourceAttachmentVersion(
                number=number,
                created_at=parse_ts(row.get("createdAt")),
                title=clean(_obj(row.get("attachment")).get("title")) or attachment.title,
            )
        attachment.versions = [numbers[n] for n in sorted(numbers)]
    return [out[a] for a in sorted(out)]


def count_attachment_comments(client: ConfluenceClient, attachment_id: str, coverage: Coverage) -> list[str]:
    found = listing(client, f"/api/v2/attachments/{quote(attachment_id, safe='')}/footer-comments")
    if not found.complete:
        coverage.gap("attachment_comments", f"comments of attachment {attachment_id}: {found.reason}")
    out: list[str] = []
    for row in found.rows:
        comment_id = sid(row.get("id"))
        if comment_id is None:
            coverage.gap("attachment_comments", f"a comment of attachment {attachment_id} has no readable id")
            continue
        out.append(comment_id)
    return out


def _comment(row: dict[str, Any], kind: str, parent: str | None, root: str | None, depth: int) -> SourceComment | None:
    comment_id = sid(row.get("id"))
    if comment_id is None:
        return None
    body = _obj(_obj(row.get("body")).get("storage")).get("value")
    selection = _obj(row.get("properties")).get("inlineOriginalSelection")
    resolution = row.get("resolutionStatus")
    return SourceComment(
        id=comment_id,
        kind=kind,
        parent_id=parent,
        root_id=root or comment_id,
        depth=depth,
        body=clean(body),
        edited_at=parse_ts(_obj(row.get("version")).get("createdAt")),
        resolution=resolution if isinstance(resolution, str) else None,
        selection=clean(selection) if isinstance(selection, str) else None,
        version=_int(_obj(row.get("version")).get("number")),
    )


def read_comments(
    client: ConfluenceClient, page_id: str, coverage: Coverage, tick: Callable[[], None]
) -> list[SourceComment]:
    out: list[SourceComment] = []
    safe = quote(page_id, safe="")
    for kind, root, category in COMMENT_ROOTS:
        found = listing(client, f"/api/v2/pages/{safe}/{root}", {"body-format": "storage"})
        if not found.complete:
            coverage.gap(category, f"{kind} comments of page {page_id}: {found.reason}")
        queue: list[SourceComment] = []
        for row in found.rows:
            top = _comment(row, kind, None, None, 0)
            if top is None:
                coverage.gap(category, f"a {kind} comment of page {page_id} has no readable id")
                continue
            queue.append(top)
        seen: set[str] = set()
        while queue:
            comment = queue.pop(0)
            if comment.id in seen:
                continue
            seen.add(comment.id)
            tick()
            out.append(comment)
            children = listing(
                client, f"/api/v2/{root}/{quote(comment.id, safe='')}/children", {"body-format": "storage"}
            )
            if not children.complete:
                coverage.gap("replies", f"replies to comment {comment.id}: {children.reason}")
            for row in children.rows:
                child = _comment(row, kind, comment.id, comment.root_id, comment.depth + 1)
                if child is None:
                    coverage.gap("replies", f"a reply to comment {comment.id} has no readable id")
                    continue
                queue.append(child)
            _creation(client, root, comment)
    return out


def _creation(client: ConfluenceClient, root: str, comment: SourceComment) -> None:
    found = listing(client, f"/api/v2/{root}/{quote(comment.id, safe='')}/versions")
    first = None
    for row in found.rows:
        if _int(row.get("number")) == 1:
            first = row
            break
    if first is None:
        return
    created = parse_ts(first.get("createdAt"))
    author = first.get("authorId")
    if created is None or not isinstance(author, str) or not author:
        return
    comment.created_at = created
    comment.author_id = author
    comment.creation_known = True


@dataclass
class Download:
    sha256: str | None
    size: int
    problem: str | None


def hash_attachment(
    client: ConfluenceClient, page_id: str, attachment: SourceAttachment, number: int, *, max_bytes: int
) -> Download:
    digest = hashlib.sha256()
    numeric = attachment.id.removeprefix("att")
    params: dict[str, Any] = {"version": number}
    if attachment.status == "archived":
        params["status"] = "archived"
    try:
        size = client.download(
            f"/rest/api/content/{quote(page_id, safe='')}/child/attachment/{quote(numeric, safe='')}/download",
            params,
            digest.update,
            max_bytes=max_bytes,
        )
    except ConfluenceError as exc:
        if exc.code == "file_too_large":
            return Download(None, 0, "over_cap")
        if exc.code in SOFT_CODES:
            return Download(None, 0, "download_failed")
        raise
    if size == 0:
        return Download(None, 0, "empty")
    return Download(digest.hexdigest(), size, None)
