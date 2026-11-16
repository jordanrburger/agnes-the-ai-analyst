from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypedDict
from urllib.parse import quote, urlencode

from src.artifacts import page_tree
from src.artifacts.errors import ArtifactError, InvalidContent, NotFound

MAX_MAP_NODES = 400
MAX_MAP_DEPTH = 8
MAX_MAP_EDGES = 800
_SHARE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@dataclass(frozen=True)
class MapAccess:
    readable: bool
    role: str | None = None
    reason: str | None = None


class MapNode(TypedDict):
    id: str
    parent_id: str | None
    artifact_id: str
    share_id: str
    page_id: str | None
    kind: Literal["space", "artifact", "page"]
    title: str
    url: str
    role: str | None
    locked: bool
    access_reason: str | None
    access_url: str | None
    action_label: str | None
    request_access_url: str | None
    settings_url: str | None
    current: bool
    ancestor: bool
    cycle: bool
    group_label: str | None
    position: int
    has_more: bool
    explore_url: str | None
    path: list[str]


class MapEdge(TypedDict):
    id: str
    source: str
    target: str
    kind: Literal["membership", "page", "reference", "related"]


Authorize = Callable[[dict[str, dict]], dict[str, MapAccess]]


def map_enabled() -> bool:
    from app.switches import switch_value
    from src.artifacts.spaces import reader_enabled

    return bool(reader_enabled() and switch_value("artifact_space_map"))


def require_map_enabled() -> None:
    from src.artifacts.spaces import require_reader_enabled

    require_reader_enabled()
    if not map_enabled():
        raise ArtifactError("artifact_space_map_disabled", 404, "Space maps are disabled")


def _default_authorizer(user: Any, artifacts: Any) -> Authorize:
    from app.artifacts.access import effective_levels, role_name

    principal = {**user, "is_admin": False} if isinstance(user, dict) else user

    def authorize(metadata: dict[str, dict]) -> dict[str, MapAccess]:
        levels = effective_levels(principal, metadata, repo=artifacts)
        return {
            key: MapAccess(level is not None, role_name(level), None if level else "no_access")
            for key, level in levels.items()
        }

    if user is None:
        return lambda metadata: {key: MapAccess(False, reason="sign_in") for key in metadata}
    return authorize


def _path(values: list[str] | None, root_share: str) -> list[str]:
    result = [root_share] if values is None or not values else list(values)
    if (
        not 1 <= len(result) <= MAX_MAP_DEPTH
        or result[0] != root_share
        or len(result) != len(set(result))
        or any(not isinstance(value, str) or not _SHARE.fullmatch(value) for value in result)
    ):
        raise InvalidContent("Choose a valid space map path")
    return result


def parse_path(value: str) -> list[str] | None:
    if not value:
        return None
    if len(value) > 1031:
        raise InvalidContent("Space map path is too long")
    values = value.split(",")
    if len(values) > MAX_MAP_DEPTH or any(not _SHARE.fullmatch(item) for item in values):
        raise InvalidContent("Choose a valid space map path")
    return values


def occurrence_id(path: list[str], page_id: str | None = None) -> str:
    return "/".join(path) + ("/pages/" + page_id if page_id else "")


class _Snapshot:
    def __init__(
        self,
        *,
        user: Any,
        root: dict,
        authorize: Authorize | None,
        focus_path: list[str] | None,
        current_path: list[str] | None,
        current_page_id: str | None,
        current_version: int | None,
        offset: int,
        limit: int,
        include_links: bool,
    ):
        from src.repositories import artifact_spaces_repo, artifact_pages_repo, artifacts_repo

        self.artifacts = artifacts_repo()
        self.spaces = artifact_spaces_repo()
        self.pages = artifact_pages_repo()
        self.user = user
        self.root = root
        self.root_share = str(root["share_id"])
        self.focus_path = _path(focus_path, self.root_share)
        self.current_path = _path(current_path, self.root_share)
        self.current_page_id = None if current_page_id == "home" else current_page_id
        self.current_version = current_version
        self.offset = offset
        self.limit = limit
        self.include_links = include_links
        self.authorize = authorize or _default_authorizer(user, self.artifacts)
        self.metadata: dict[str, dict] = {}
        self.access: dict[str, MapAccess] = {}
        self.space_rows: dict[str, dict | None] = {}
        self.nodes: list[MapNode] = []
        self.by_occurrence: dict[str, MapNode] = {}
        self.edges: list[MapEdge] = []
        self.partial = False
        self.focus_has_more = False
        self.current_url = ""
        self.current_id = occurrence_id(self.current_path, self.current_page_id)

    def _load(self, ids: list[str]) -> dict[str, dict]:
        missing = list(dict.fromkeys(key for key in ids if key not in self.metadata))
        if missing:
            rows = self.artifacts.get_many_with_heads(missing)
            live = {
                key: row
                for key, row in rows.items()
                if row.get("status") != "trashed" and row.get("index_head_state") == "live"
            }
            self.metadata.update(live)
            self.access.update(self.authorize(live))
        return {key: self.metadata[key] for key in ids if key in self.metadata}

    def _space(self, artifact: dict) -> dict | None:
        key = str(artifact["id"])
        if not self.access.get(key, MapAccess(False)).readable:
            return None
        if key not in self.space_rows:
            self.space_rows[key] = self.spaces.get(key)
        return self.space_rows[key]

    def _validate_path(self, path: list[str]) -> list[dict]:
        rows: list[dict] = []
        for index, share in enumerate(path):
            artifact = self.root if index == 0 else self.artifacts.get_by_share_id(share)
            if artifact is None:
                raise NotFound("Space map path is unavailable")
            if index and not self.spaces.has_member(rows[-1]["id"], artifact["id"]):
                raise NotFound("Space map path is unavailable")
            live = self._load([artifact["id"]]).get(artifact["id"])
            if live is None or str(live["share_id"]) != share:
                raise NotFound("Space map path is unavailable")
            if not self.access.get(live["id"], MapAccess(False)).readable:
                raise NotFound("Space map path is unavailable")
            if index < len(path) - 1 and self._space(live) is None:
                raise NotFound("Space map path is unavailable")
            rows.append(live)
        return rows

    def _context(self, path: list[str]) -> dict[str, str]:
        ancestors = path[:-1]
        return {"space": ancestors[-1], "space_path": ",".join(ancestors)} if ancestors else {}

    def _document_url(self, artifact: dict, path: list[str], page: dict | None = None) -> str:
        url = "/p/" + quote(str(artifact["share_id"]), safe="")
        if page is not None:
            url += "/pages/" + quote(str(page["id"]), safe="")
        is_current = path == self.current_path and (page is not None) == (self.current_page_id is not None)
        if page is not None:
            is_current = is_current and page["id"] == self.current_page_id
        if is_current and self.current_version is not None:
            url += "/v/" + str(self.current_version)
        query = {**self._context(path), "space_map": "open"}
        return url + "?" + urlencode(query)

    def _map_url(self, path: list[str], *, offset: int = 0, as_root: bool = False) -> str:
        share = path[-1] if as_root else self.root_share
        query: dict[str, str | int] = {"limit": self.limit, "offset": offset}
        if not as_root:
            query["focus_path"] = ",".join(path)
            query["current_path"] = ",".join(self.current_path)
            if self.current_page_id:
                query["current_page_id"] = self.current_page_id
            if self.current_version is not None:
                query["current_version"] = self.current_version
        if self.include_links:
            query["include_links"] = "true"
        return "/p/" + quote(share, safe="") + "/map?" + urlencode(query)

    def _settings(self, artifact: dict, access: MapAccess) -> str | None:
        from app.artifacts.access import human_id
        from app.artifacts.headers import main_origin

        if (
            not isinstance(self.user, dict)
            or access.role != "Owner"
            or artifact["owner_user_id"] != human_id(self.user)
        ):
            return None
        return main_origin() + "/artifacts/" + quote(str(artifact["id"]), safe="")

    def _add(self, artifact: dict, path: list[str], *, member: dict | None = None) -> MapNode | None:
        key = occurrence_id(path)
        if key in self.by_occurrence:
            existing = self.by_occurrence[key]
            if member is not None and existing["group_label"] is None:
                existing["group_label"] = member.get("group_label")
                existing["position"] = int(member.get("position", 0))
            return existing
        if len(self.nodes) >= MAX_MAP_NODES:
            self.partial = True
            return None
        access = self.access.get(artifact["id"], MapAccess(False, reason="no_access"))
        space = self._space(artifact) if access.readable else None
        cycle = path[-1] in path[:-1]
        can_continue = access.readable and not cycle
        url = self._document_url(artifact, path)
        node: MapNode = {
            "id": key,
            "parent_id": occurrence_id(path[:-1]) if len(path) > 1 else None,
            "artifact_id": str(artifact["id"]),
            "share_id": str(artifact["share_id"]),
            "page_id": None,
            "kind": "space" if space else "artifact",
            "title": str(artifact.get("title") or "Artifact")[:500],
            "url": url,
            "role": access.role if access.readable else None,
            "locked": not access.readable,
            "access_reason": access.reason if not access.readable else None,
            "access_url": url if not access.readable and access.reason in {"password", "sign_in"} else None,
            "action_label": "Unlock"
            if access.reason == "password"
            else "Sign in"
            if access.reason == "sign_in"
            else None,
            "request_access_url": None,
            "settings_url": self._settings(artifact, access) if space else None,
            "current": key == self.current_id,
            "ancestor": self.current_path[: len(path)] == path and key != self.current_id,
            "cycle": cycle,
            "group_label": member.get("group_label") if member else None,
            "position": int(member.get("position", 0)) if member else 0,
            "has_more": can_continue,
            "explore_url": self._map_url(path, as_root=space is not None and len(path) >= MAX_MAP_DEPTH)
            if can_continue
            else None,
            "path": path,
        }
        self.nodes.append(node)
        self.by_occurrence[key] = node
        if node["parent_id"]:
            self.edges.append(
                {"id": node["parent_id"] + ">" + key, "source": node["parent_id"], "target": key, "kind": "membership"}
            )
        if node["current"]:
            self.current_url = url
        return node

    def _add_page(self, artifact: dict, path: list[str], page: dict) -> None:
        key = occurrence_id(path, page["id"])
        if key in self.by_occurrence:
            return
        if len(self.nodes) >= MAX_MAP_NODES:
            self.partial = True
            return
        parent = self.by_occurrence[occurrence_id(path)]
        node: MapNode = {
            **parent,
            "id": key,
            "parent_id": parent["id"],
            "kind": "page",
            "page_id": str(page["id"]),
            "title": str(page["title"])[:500],
            "url": self._document_url(artifact, path, page),
            "settings_url": None,
            "current": key == self.current_id,
            "ancestor": False,
            "cycle": False,
            "group_label": None,
            "position": int(page.get("position", 0)),
            "has_more": False,
            "explore_url": None,
        }
        self.nodes.append(node)
        self.by_occurrence[key] = node
        self.edges.append({"id": parent["id"] + ">" + key, "source": parent["id"], "target": key, "kind": "page"})
        if node["current"]:
            self.current_url = node["url"]

    def _expand(self, path: list[str], artifact: dict, node: MapNode) -> list[tuple[list[str], dict, MapNode]]:
        if node["locked"] or node["cycle"]:
            return []
        space = self._space(artifact)
        focused = path == self.focus_path
        limit = self.limit if focused else 5
        offset = self.offset if focused else 0
        if len(self.nodes) >= MAX_MAP_NODES:
            self.partial = True
            return []
        page_rows, page_more = self.pages.navigation_pages(
            artifact["id"], limit=limit, offset=offset, tree=page_tree.enabled()
        )
        clipped = False
        for page in page_rows:
            if len(self.nodes) >= MAX_MAP_NODES:
                page_more = True
                clipped = True
                break
            self._add_page(artifact, path, page)
        member_more = False
        next_nodes = []
        if space and len(path) < MAX_MAP_DEPTH:
            members, member_more = self.spaces.navigation_members(artifact["id"], limit=limit, offset=offset)
            metadata = self._load([row["member_artifact_id"] for row in members])
            for member in members:
                child = metadata.get(member["member_artifact_id"])
                if child is None:
                    continue
                child_path = [*path, str(child["share_id"])]
                child_node = self._add(child, child_path, member=member)
                if child_node is None:
                    member_more = True
                    clipped = True
                    break
                if child_node is not None and not child_node["locked"] and not child_node["cycle"]:
                    next_nodes.append((child_path, child, child_node))
        elif space:
            boundary_members, _ = self.spaces.navigation_members(artifact["id"], limit=1, offset=0)
            member_more = bool(boundary_members)
        node["has_more"] = page_more or member_more
        if focused:
            self.focus_has_more = page_more or (member_more and len(path) < MAX_MAP_DEPTH)
        if node["has_more"]:
            self.partial = True
            if len(path) < MAX_MAP_DEPTH or space is None:
                node["explore_url"] = self._map_url(path, offset=offset if clipped else offset + limit)
        return next_nodes

    def build(self) -> dict:
        focus = self._validate_path(self.focus_path)
        current = self._validate_path(self.current_path)
        from src.artifacts.pages import resolve_page

        if self.current_page_id is not None:
            try:
                ref = resolve_page(current[-1]["id"], self.current_page_id, repo=self.pages)
            except NotFound:
                ref = None
            if ref is not None and ref.is_home:
                self.current_page_id = None
                self.current_id = occurrence_id(self.current_path, None)
            elif ref is not None:
                self.current_page_id = ref.canonical_id
                self.current_id = occurrence_id(self.current_path, self.current_page_id)
        root = focus[0]
        space = self._space(root)
        if space is None:
            raise NotFound("No such Space")
        if self.current_page_id is None and self.current_version is not None:
            version = self.artifacts.get_version(current[-1]["id"], self.current_version)
            if version is None or version.get("state") != "live":
                raise NotFound("Current Artifact version is unavailable")
        for path, rows in ((self.focus_path, focus), (self.current_path, current)):
            for index, artifact in enumerate(rows):
                self._add(artifact, path[: index + 1])
        if self.current_page_id is not None:
            if not _SHARE.fullmatch(self.current_page_id):
                raise InvalidContent("Choose a valid Artifact Page")
            page = self.pages.get(current[-1]["id"], self.current_page_id)
            if page is None or page.get("trashed_at") is not None or page.get("head_version") is None:
                raise NotFound("Current Artifact Page is unavailable")
            version = self.pages.version(page["id"], self.current_version or page["head_version"])
            if version is None:
                raise NotFound("Current Artifact Page version is unavailable")
            self._add_page(current[-1], self.current_path, {**page, "title": version["title"]})
        queue = deque([(self.focus_path, focus[-1], self.by_occurrence[occurrence_id(self.focus_path)])])
        for path, rows in ((self.current_path, current), (self.focus_path[:1], focus[:1])):
            queue.extend(
                (path[: index + 1], artifact, self.by_occurrence[occurrence_id(path[: index + 1])])
                for index, artifact in enumerate(rows)
            )
        expanded: set[str] = set()
        while queue and len(self.nodes) < MAX_MAP_NODES:
            path, artifact, node = queue.popleft()
            if node["id"] in expanded:
                continue
            expanded.add(node["id"])
            queue.extend(self._expand(path, artifact, node))
        if queue:
            self.partial = True
        if self.include_links:
            readable: dict[str, list[MapNode]] = {}
            for node in self.nodes:
                if not node["locked"] and node["page_id"] is None:
                    readable.setdefault(node["artifact_id"], []).append(node)
            for link in self.artifacts.navigation_links(list(readable), limit=MAX_MAP_EDGES):
                for source in readable.get(link["source_id"], []):
                    for target in readable.get(link["target_id"], []):
                        if len(self.edges) >= MAX_MAP_EDGES:
                            self.partial = True
                            break
                        self.edges.append(
                            {
                                "id": source["id"] + ">" + target["id"] + ":" + link["kind"],
                                "source": source["id"],
                                "target": target["id"],
                                "kind": "related" if link["kind"] == "related" else "reference",
                            }
                        )
        root_node = self.by_occurrence[occurrence_id([self.root_share])]
        return {
            "root": {key: root_node[key] for key in ("id", "artifact_id", "share_id", "title", "url", "settings_url")},
            "current_id": self.current_id,
            "current_url": self.current_url,
            "initially_open": bool(space.get("map_initially_open", False)),
            "nodes": self.nodes,
            "edges": self.edges,
            "focus_path": self.focus_path,
            "offset": self.offset,
            "limit": self.limit,
            "has_more": self.focus_has_more,
            "previous_url": self._map_url(self.focus_path, offset=max(0, self.offset - self.limit))
            if self.offset
            else None,
            "next_url": self._map_url(self.focus_path, offset=self.offset + self.limit)
            if self.focus_has_more
            else None,
            "map_url": self._map_url(self.focus_path, offset=self.offset),
            "partial": self.partial,
            "source": "server",
        }


def access_request_url(artifact: dict | None, user: Any) -> str | None:
    from app.artifacts.headers import main_origin
    from src.artifacts import access_requests

    if artifact is None or not access_requests.request_eligible(artifact, user):
        return None
    return f"{main_origin()}/artifacts-access?share={quote(str(artifact['share_id']), safe='')}"


def offer_access_request(node: MapNode, user: Any, repo: Any) -> None:
    from src.artifacts.access_requests import may_ask_for_access

    if not node.get("locked") or node.get("access_reason") in {"password", "sign_in"}:
        return
    if not may_ask_for_access(user):
        return
    url = access_request_url(repo.get_by_share_id(node["share_id"]), user)
    if url is None:
        return
    node["request_access_url"] = url
    node["access_url"] = url
    node["action_label"] = "Request access"


def snapshot(
    *,
    user: Any,
    root: dict,
    authorize: Authorize | None = None,
    focus_path: list[str] | None = None,
    current_path: list[str] | None = None,
    current_page_id: str | None = None,
    current_version: int | None = None,
    offset: int = 0,
    limit: int = 50,
    include_links: bool = False,
) -> dict:
    require_map_enabled()
    if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
        raise InvalidContent("Choose a map page size from 1 to 100 and a valid offset")
    if current_version is not None and (
        isinstance(current_version, bool) or not isinstance(current_version, int) or current_version < 1
    ):
        raise InvalidContent("Choose a positive current version")
    return _Snapshot(
        user=user,
        root=root,
        authorize=authorize,
        focus_path=focus_path,
        current_path=current_path,
        current_page_id=current_page_id,
        current_version=current_version,
        offset=offset,
        limit=limit,
        include_links=include_links,
    ).build()
