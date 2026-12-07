from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError
from src.knowledge_import.convert import clean, mention_keys, parse_ts

LIST_LIMIT = 250
VERSION_BATCH = 20
MAX_LIST_PAGES = 4000
MAX_REPLIES = 500
CONTAINER_PATHS = {"folder": "folders", "whiteboard": "whiteboards", "database": "databases", "embed": "embeds"}
CHILD_PATHS = {"page": "pages", **CONTAINER_PATHS}
SOFT_CODES = frozenset({"forbidden", "not_found", "bad_response", "bad_link", "rejected", "redirect_refused"})
PAGE_UNREADABLE_CODES = SOFT_CODES | {"response_too_large"}
_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class Incomplete(Exception):
    pass


@dataclass(frozen=True)
class SpaceInfo:
    id: str
    key: str
    name: str
    type: str
    status: str
    homepage_id: str | None


@dataclass
class TreeNode:
    id: str
    kind: str
    title: str
    parent_id: str | None
    parent_type: str | None
    status: str
    position: int | None = None
    author_id: str | None = None
    created_at: datetime | None = None
    version: int = 1


@dataclass
class Tree:
    nodes: dict[str, TreeNode] = field(default_factory=dict)
    incomplete: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class VersionSource:
    number: int
    created_at: datetime
    author_id: str | None
    message: str | None
    title: str
    storage: str | None


@dataclass(frozen=True)
class AttachmentVersionSource:
    number: int
    created_at: datetime
    author_id: str | None
    title: str | None = None


@dataclass
class AttachmentSource:
    id: str
    title: str
    media_type: str
    status: str
    size: int | None
    versions: list[AttachmentVersionSource] = field(default_factory=list)


@dataclass
class CommentSource:
    id: str
    kind: str
    parent_id: str | None
    body_storage: str
    author_id: str | None
    created_at: datetime | None
    resolution: str | None = None
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    selection: str | None = None
    marker_ref: str | None = None
    version: int | None = None


def sid(value: Any) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value if isinstance(value, str) and _SEGMENT.fullmatch(value) else None


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def paginate(
    client: ConfluenceClient, path: str, params: dict[str, Any] | None = None, *, limit: int = LIST_LIMIT
) -> Iterator[dict[str, Any]]:
    target = client.target(path, {**(params or {}), "limit": limit})
    seen: set[str] = set()
    for _ in range(MAX_LIST_PAGES):
        page = client.get(target)
        results = page.data.get("results") if isinstance(page.data, dict) else None
        if not isinstance(results, list):
            raise ConfluenceError("bad_response")
        yield from (row for row in results if isinstance(row, dict))
        if page.next_rejected:
            raise Incomplete(path)
        if page.next is None:
            return
        if page.next in seen:
            raise Incomplete(path)
        seen.add(page.next)
        target = page.next
    raise Incomplete(path)


def _single(client: ConfluenceClient, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    data = client.get(client.target(path, params)).data
    if not isinstance(data, dict):
        raise ConfluenceError("bad_response")
    return data


def read_space(client: ConfluenceClient, space_id: str) -> SpaceInfo:
    safe = sid(space_id)
    if safe is None:
        raise ConfluenceError("bad_link")
    data = _single(client, f"/api/v2/spaces/{quote(safe, safe='')}")
    return SpaceInfo(
        id=safe,
        key=str(data.get("key") or ""),
        name=str(data.get("name") or ""),
        type=str(data.get("type") or ""),
        status=str(data.get("status") or ""),
        homepage_id=sid(data.get("homepageId")),
    )


def _page_node(row: dict[str, Any]) -> TreeNode | None:
    node_id = sid(row.get("id"))
    if node_id is None:
        return None
    version = _obj(row.get("version"))
    return TreeNode(
        id=node_id,
        kind="page",
        title=clean(row.get("title")) or "Untitled",
        parent_id=sid(row.get("parentId")),
        parent_type=row.get("parentType") if isinstance(row.get("parentType"), str) else None,
        status="archived" if row.get("status") == "archived" else "current",
        position=_int(row.get("position")),
        author_id=row.get("authorId") if isinstance(row.get("authorId"), str) else None,
        created_at=parse_ts(row.get("createdAt")),
        version=max(1, _int(version.get("number")) or 1),
    )


def _container_node(kind: str, node_id: str, row: dict[str, Any]) -> TreeNode:
    return TreeNode(
        id=node_id,
        kind=kind,
        title=clean(row.get("title")) or "Untitled",
        parent_id=sid(row.get("parentId")),
        parent_type=row.get("parentType") if isinstance(row.get("parentType"), str) else None,
        status="archived" if row.get("status") == "archived" else "current",
        position=_int(row.get("position")),
        author_id=row.get("authorId") if isinstance(row.get("authorId"), str) else None,
        created_at=parse_ts(row.get("createdAt")),
    )


def read_tree(
    client: ConfluenceClient, space_id: str, tick: Callable[[], None] | None = None, workers: int = 1
) -> Tree:
    tree = Tree()
    safe = quote(space_id, safe="")
    for status in ("current", "archived"):
        try:
            for row in paginate(client, f"/api/v2/spaces/{safe}/pages", {"status": status, "sort": "id"}):
                node = _page_node(row)
                if node is not None:
                    tree.nodes[node.id] = node
        except Incomplete:
            tree.incomplete[f"pages:{status}"] = "page list incomplete"
            raise
    pending = True
    while pending:
        pending = False
        wanted: dict[str, str] = {}
        for node in list(tree.nodes.values()):
            if node.parent_id and node.parent_id not in tree.nodes and node.parent_type in CONTAINER_PATHS:
                wanted[node.parent_id] = node.parent_type
        for node_id, kind in sorted(wanted.items()):
            if tick is not None:
                tick()
            try:
                row = _single(client, f"/api/v2/{CONTAINER_PATHS[kind]}/{quote(node_id, safe='')}")
            except ConfluenceError as exc:
                if exc.code not in SOFT_CODES:
                    raise
                tree.incomplete[node_id] = exc.code
                continue
            tree.nodes[node_id] = _container_node(kind, node_id, row)
            pending = True
    visited: set[str] = set()
    queue = sorted(tree.nodes)
    if workers <= 1:
        _walk(tree, queue, visited, tick, lambda node_id: _children(client, _children_path(tree, node_id)))
        return tree
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="knowledge-tree") as pool:
        ahead: dict[str, Future[list[dict[str, Any]]]] = {}

        def take(node_id: str) -> list[dict[str, Any]]:
            if node_id not in ahead:
                batch = [node_id]
                room = max(1, workers - len(ahead))
                for later in reversed(queue):
                    if len(batch) >= room:
                        break
                    if later in visited or later not in tree.nodes or later in ahead or later in batch:
                        continue
                    batch.append(later)
                for item in batch:
                    ahead[item] = pool.submit(_children, client, _children_path(tree, item))
                while wait_futures([ahead[item] for item in batch], timeout=1.0).not_done:
                    if tick is not None:
                        tick()
            return ahead.pop(node_id).result()

        try:
            _walk(tree, queue, visited, tick, take)
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    return tree


def _children(client: ConfluenceClient, path: str) -> list[dict[str, Any]]:
    return list(paginate(client, path))


def _children_path(tree: Tree, node_id: str) -> str:
    return f"/api/v2/{CHILD_PATHS[tree.nodes[node_id].kind]}/{quote(node_id, safe='')}/direct-children"


def _walk(
    tree: Tree,
    queue: list[str],
    visited: set[str],
    tick: Callable[[], None] | None,
    children_of: Callable[[str], list[dict[str, Any]]],
) -> None:
    while queue:
        node_id = queue.pop()
        if node_id in visited or node_id not in tree.nodes:
            continue
        visited.add(node_id)
        if tick is not None:
            tick()
        node = tree.nodes[node_id]
        try:
            children = children_of(node_id)
        except Incomplete:
            tree.incomplete[node_id] = "children incomplete"
            continue
        except ConfluenceError as exc:
            if exc.code not in SOFT_CODES:
                raise
            tree.incomplete[node_id] = exc.code
            continue
        for row in children:
            child_id = sid(row.get("id"))
            child_kind = row.get("type")
            if child_id is None or child_kind not in CHILD_PATHS:
                continue
            position = _int(row.get("childPosition"))
            known = tree.nodes.get(child_id)
            if known is None:
                tree.nodes[child_id] = TreeNode(
                    id=child_id,
                    kind=str(child_kind),
                    title=clean(row.get("title")) or "Untitled",
                    parent_id=node_id,
                    parent_type=node.kind,
                    status="archived" if row.get("status") == "archived" else "current",
                    position=position,
                )
                queue.append(child_id)
            elif known.position is None:
                known.position = position


def read_restriction(client: ConfluenceClient, node_id: str) -> bool | None:
    safe = quote(node_id, safe="")
    for who in ("user", "group"):
        try:
            page = client.get(
                client.target(
                    f"/rest/api/content/{safe}/restriction/byOperation/read",
                    {"expand": f"restrictions.{who}", "start": 0, "limit": 200},
                )
            )
        except ConfluenceError as exc:
            if exc.code not in SOFT_CODES:
                raise
            return None
        data = _obj(page.data)
        part = _obj(_obj(data.get("restrictions")).get(who))
        results = part.get("results")
        if page.next_rejected or data.get("operation") != "read" or not isinstance(results, list):
            return None
        if _obj(part.get("_links")).get("next"):
            return None
        if "size" in part:
            size = part["size"]
            if not isinstance(size, int) or isinstance(size, bool) or size < 0 or size != len(results):
                return None
        if results:
            return True
        if page.next is not None:
            return None
    return False


def read_parent(client: ConfluenceClient, kind: str, node_id: str) -> tuple[str | None, str | None]:
    data = _single(client, f"/api/v2/{CHILD_PATHS[kind]}/{quote(node_id, safe='')}")
    parent_type = data.get("parentType")
    return sid(data.get("parentId")), parent_type if isinstance(parent_type, str) else None


def read_sizes(client: ConfluenceClient, page_id: str) -> tuple[int, int]:
    versions = 0
    total = 0
    safe = quote(page_id, safe="")
    for status in ("current", "archived"):
        for row in paginate(client, f"/api/v2/pages/{safe}/attachments", {"status": status}):
            count = max(1, _int(_obj(row.get("version")).get("number")) or 1)
            versions += count
            total += (_int(row.get("fileSize")) or 0) * count
    return versions, total


def read_versions(client: ConfluenceClient, page_id: str) -> list[VersionSource]:
    try:
        return _read_versions(client, page_id, {"body-format": "storage"})
    except ConfluenceError as exc:
        if exc.code != "response_too_large":
            raise
    return _read_versions(client, page_id, {})


def _read_versions(client: ConfluenceClient, page_id: str, params: dict[str, Any]) -> list[VersionSource]:
    out: dict[int, VersionSource] = {}
    safe = quote(page_id, safe="")
    for row in paginate(client, f"/api/v2/pages/{safe}/versions", params, limit=VERSION_BATCH):
        number = _int(row.get("number"))
        created = parse_ts(row.get("createdAt"))
        if number is None or number < 1 or created is None:
            raise Incomplete(f"version of {page_id}")
        page = _obj(row.get("page"))
        storage = _obj(_obj(page.get("body")).get("storage")).get("value")
        message = row.get("message")
        out[number] = VersionSource(
            number=number,
            created_at=created,
            author_id=row.get("authorId") if isinstance(row.get("authorId"), str) else None,
            message=clean(message) if isinstance(message, str) and message.strip() else None,
            title=clean(page.get("title")) or "Untitled",
            storage=clean(storage) if isinstance(storage, str) else None,
        )
    return [out[n] for n in sorted(out)]


def read_storage(client: ConfluenceClient, page_id: str, number: int) -> str | None:
    data = _single(client, f"/api/v2/pages/{quote(page_id, safe='')}", {"version": number, "body-format": "storage"})
    value = _obj(_obj(data.get("body")).get("storage")).get("value")
    return value if isinstance(value, str) else None


def read_export_view(client: ConfluenceClient, page_id: str, number: int) -> str | None:
    data = _single(
        client, f"/api/v2/pages/{quote(page_id, safe='')}", {"version": number, "body-format": "export_view"}
    )
    value = _obj(_obj(data.get("body")).get("export_view")).get("value")
    return value if isinstance(value, str) else None


def read_labels(client: ConfluenceClient, page_id: str) -> list[str]:
    names: list[str] = []
    for row in paginate(client, f"/api/v2/pages/{quote(page_id, safe='')}/labels"):
        name = row.get("name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


def read_attachments(client: ConfluenceClient, page_id: str) -> list[AttachmentSource]:
    out: dict[str, AttachmentSource] = {}
    safe = quote(page_id, safe="")
    for status in ("current", "archived"):
        for row in paginate(client, f"/api/v2/pages/{safe}/attachments", {"status": status}):
            att_id = sid(row.get("id"))
            if att_id is None or att_id in out:
                continue
            out[att_id] = AttachmentSource(
                id=att_id,
                title=clean(row.get("title")) or att_id,
                media_type=str(row.get("mediaType") or "application/octet-stream"),
                status="archived" if status == "archived" or row.get("status") == "archived" else "current",
                size=_int(row.get("fileSize")),
            )
    for attachment in out.values():
        for row in paginate(client, f"/api/v2/attachments/{quote(attachment.id, safe='')}/versions"):
            number = _int(row.get("number"))
            created = parse_ts(row.get("createdAt"))
            if number is None or number < 1 or created is None:
                raise Incomplete(f"attachment version of {attachment.id}")
            attachment.versions.append(
                AttachmentVersionSource(
                    number=number,
                    created_at=created,
                    author_id=row.get("authorId") if isinstance(row.get("authorId"), str) else None,
                    title=clean(_obj(row.get("attachment")).get("title")) or None,
                )
            )
        attachment.versions.sort(key=lambda v: v.number)
    return list(out.values())


def download_attachment(
    client: ConfluenceClient,
    page_id: str,
    attachment: AttachmentSource,
    number: int,
    write: Callable[[bytes], None],
    *,
    max_bytes: int,
) -> int:
    numeric = attachment.id.removeprefix("att")
    params: dict[str, Any] = {"version": number}
    if attachment.status == "archived":
        params["status"] = "archived"
    return client.download(
        f"/rest/api/content/{quote(page_id, safe='')}/child/attachment/{quote(numeric, safe='')}/download",
        params,
        write,
        max_bytes=max_bytes,
    )


def _comment(row: dict[str, Any], kind: str, parent: str | None) -> CommentSource | None:
    comment_id = sid(row.get("id"))
    if comment_id is None:
        return None
    version = _obj(row.get("version"))
    body = _obj(_obj(row.get("body")).get("storage")).get("value")
    properties = _obj(row.get("properties"))
    selection = properties.get("inlineOriginalSelection")
    marker = properties.get("inlineMarkerRef")
    resolution = row.get("resolutionStatus")
    return CommentSource(
        id=comment_id,
        kind=kind,
        parent_id=parent,
        body_storage=clean(body),
        author_id=version.get("authorId") if isinstance(version.get("authorId"), str) else None,
        created_at=parse_ts(version.get("createdAt")),
        resolution=resolution if isinstance(resolution, str) else None,
        resolved_at=parse_ts(row.get("resolutionLastModifiedAt")),
        resolved_by=row.get("resolutionLastModifierId")
        if isinstance(row.get("resolutionLastModifierId"), str)
        else None,
        selection=clean(selection) if isinstance(selection, str) else None,
        marker_ref=marker if isinstance(marker, str) else None,
        version=_int(version.get("number")),
    )


@dataclass
class CommentsRead:
    rows: list[CommentSource] = field(default_factory=list)
    truncated: int = 0
    creation_fallbacks: int = 0


def _creation(client: ConfluenceClient, root: str, comment: CommentSource) -> bool:
    try:
        first = None
        for row in paginate(client, f"/api/v2/{root}/{quote(comment.id, safe='')}/versions"):
            number = _int(row.get("number"))
            if number is not None and (first is None or number < first[0]):
                first = (number, row)
            if number == 1:
                break
    except (ConfluenceError, Incomplete) as exc:
        if isinstance(exc, ConfluenceError) and exc.code not in SOFT_CODES:
            raise
        return False
    if first is None or first[0] != 1:
        return False
    created = parse_ts(first[1].get("createdAt"))
    author = first[1].get("authorId")
    if created is None or not isinstance(author, str) or not author:
        return False
    comment.created_at = created
    comment.author_id = author
    return True


def read_comments(client: ConfluenceClient, page_id: str) -> CommentsRead:
    result = CommentsRead()
    safe = quote(page_id, safe="")
    for kind, root in (("footer", "footer-comments"), ("inline", "inline-comments")):
        for row in paginate(client, f"/api/v2/pages/{safe}/{root}", {"body-format": "storage"}):
            top = _comment(row, kind, None)
            if top is None:
                continue
            thread = [top]
            queue = [top.id]
            while queue:
                parent = queue.pop(0)
                for child_row in paginate(
                    client, f"/api/v2/{root}/{quote(parent, safe='')}/children", {"body-format": "storage"}
                ):
                    child = _comment(child_row, kind, parent)
                    if child is None:
                        continue
                    if len(thread) > MAX_REPLIES:
                        result.truncated += 1
                        continue
                    thread.append(child)
                    queue.append(child.id)
            for comment in thread:
                if not _creation(client, root, comment):
                    result.creation_fallbacks += 1
            result.rows.extend(thread)
    return result


class UserNames:
    def __init__(self, client: ConfluenceClient) -> None:
        self._client = client
        self._cache: dict[str, str] = {}

    def name(self, account_id: str | None) -> str | None:
        if not account_id:
            return None
        if account_id not in self._cache:
            try:
                data = _single(self._client, "/rest/api/user", {"accountId": account_id})
                shown = data.get("displayName") or data.get("publicName")
                self._cache[account_id] = (
                    clean(shown).strip() if isinstance(shown, str) and clean(shown).strip() else "Unknown user"
                )
            except ConfluenceError as exc:
                if exc.code not in SOFT_CODES:
                    raise
                self._cache[account_id] = "Unknown user"
        return self._cache[account_id]

    def known(self, account_id: str | None) -> str | None:
        shown = self.name(account_id)
        return None if shown in (None, "Unknown user") else shown


COMMENT_ROOTS = {"footer": "footer-comments", "inline": "inline-comments"}
MAX_MENTION_NODES = 20_000


def mention_names(
    client: ConfluenceClient, kind: str, comment_id: str, storage: str = "", version: int | None = None
) -> dict[str, str]:
    root = COMMENT_ROOTS.get(kind)
    safe = sid(comment_id)
    if root is None or safe is None:
        return {}
    try:
        data = _single(client, f"/api/v2/{root}/{quote(safe, safe='')}", {"body-format": "atlas_doc_format"})
    except ConfluenceError as exc:
        if exc.code not in SOFT_CODES:
            raise
        return {}
    value = _obj(_obj(data.get("body")).get("atlas_doc_format")).get("value")
    try:
        document = json.loads(value) if isinstance(value, str) else None
    except ValueError:
        return {}
    ordered: list[tuple[str, str]] = []
    stack: list[Any] = [document]
    seen = 0
    while stack and seen < MAX_MENTION_NODES:
        node = stack.pop()
        seen += 1
        if isinstance(node, list):
            stack.extend(reversed(node))
            continue
        if not isinstance(node, dict):
            continue
        attrs = _obj(node.get("attrs"))
        account = attrs.get("id")
        text = attrs.get("text")
        if node.get("type") == "mention" and isinstance(account, str):
            ordered.append((account, clean(text).strip().lstrip("@").strip() if isinstance(text, str) else ""))
        stack.append(node.get("content"))
    found: dict[str, str] = {}
    for account, shown in ordered:
        if shown and account not in found:
            found[account] = shown
    stated = _int(_obj(data.get("version")).get("number"))
    if stack or version is None or stated != version:
        return found
    return {**_paired(mention_keys(storage), ordered, found), **found}


def _paired(keys: list[str], ordered: list[tuple[str, str]], found: dict[str, str]) -> dict[str, str]:
    if not keys or len(keys) != len(ordered):
        return {}
    ids = {account for account, _ in ordered}
    if any(key != account and key in ids for key, (account, _) in zip(keys, ordered, strict=True)):
        return {}
    names: dict[str, str | None] = {}
    for key, (account, shown) in zip(keys, ordered, strict=True):
        if key in found:
            continue
        name = shown or found.get(account) or None
        names[key] = name if names.get(key, name) == name else None
    return {key: name for key, name in names.items() if name}


class PageIds:
    def __init__(self, client: ConfluenceClient) -> None:
        self._client = client
        self._cache: dict[str, str] = {}
        self.known: frozenset[str] = frozenset()

    def page_of(self, content_id: str) -> str:
        if content_id in self.known or sid(content_id) is None:
            return content_id
        if content_id not in self._cache:
            self._cache[content_id] = self._lookup(content_id)
        return self._cache[content_id]

    def _lookup(self, content_id: str) -> str:
        try:
            data = _single(self._client, f"/api/v2/pages/{quote(content_id, safe='')}")
        except ConfluenceError as exc:
            if exc.code not in SOFT_CODES:
                raise
            return content_id
        page = sid(data.get("id"))
        if data.get("status") == "historical" and page is not None and page.isdigit():
            return page
        return content_id


class TitleIndex:
    def __init__(self, client: ConfluenceClient) -> None:
        self._client = client
        self._spaces: dict[str, str | None] = {}
        self._pages: dict[tuple[str, str], str | None] = {}

    def page_id(self, space_key: str, title: str) -> str | None:
        key = (space_key, title)
        if key not in self._pages:
            self._pages[key] = self._lookup(space_key, title)
        return self._pages[key]

    def _rows(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            rows = _single(self._client, path, params).get("results")
        except ConfluenceError as exc:
            if exc.code not in SOFT_CODES:
                raise
            return []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def _lookup(self, space_key: str, title: str) -> str | None:
        if space_key not in self._spaces:
            found = [
                sid(r.get("id")) for r in self._rows("/api/v2/spaces", {"keys": space_key}) if r.get("key") == space_key
            ]
            self._spaces[space_key] = found[0] if len(found) == 1 else None
        space_id = self._spaces[space_key]
        if space_id is None or not title:
            return None
        rows = self._rows("/api/v2/pages", {"space-id": space_id, "title": title})
        ids = {sid(r.get("id")) for r in rows if r.get("title") == title} - {None}
        return next(iter(ids)) if len(ids) == 1 else None
