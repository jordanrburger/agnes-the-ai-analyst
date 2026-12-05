from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "agnes-confluence-import")
PAGE_LIKE = frozenset({"page", "whiteboard", "database", "embed"})
AVG_REVISION_BYTES = 48 * 1024
BYTES_HEADROOM = 0.8
DEFAULT_ARTIFACT_MAX_PAGES = 100
DEFAULT_SPACE_MAX_DEPTH = 3
MAX_MEMBERS = 1000
ROLE_ARTIFACT = "artifact"
ROLE_SPACE = "space"
SHEET_PART = 2


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    title: str
    parent_id: str | None
    status: str = "current"
    position: int | None = None
    revisions: int = 1
    asset_versions: int = 0
    asset_bytes: int = 0


@dataclass(frozen=True)
class Limits:
    max_revisions: int
    max_entries: int
    max_bytes: int
    max_assets: int
    max_asset_bytes: int
    max_depth: int


@dataclass(frozen=True)
class Skip:
    id: str
    title: str
    kind: str
    reason: str
    descendants: int = 0

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "id": self.id,
            "kind": self.kind,
            "reason": self.reason,
            "descendants": self.descendants,
        }
        if self.reason == "too_large":
            out["title"] = self.title
        return out


@dataclass(frozen=True)
class PlannedArtifact:
    root_id: str
    part: int
    ordinal: int
    title: str
    members: tuple[str, ...]
    export_id: str
    role: str = ROLE_ARTIFACT
    parent_key: str | None = None
    position: int = 0
    synthetic: bool = False
    clean: bool = False

    @property
    def key(self) -> str:
        return artifact_key(self.root_id, self.part)


class PlanInvalid(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Plan:
    artifacts: list[PlannedArtifact] = field(default_factory=list)
    skipped: list[Skip] = field(default_factory=list)
    refused: dict[str, Any] | None = None

    @property
    def strip_macros(self) -> bool:
        return bool(self.skipped)


def artifact_key(root_id: str, part: int) -> str:
    return f"{root_id}:{part}"


def export_id(cloud_id: str, root_id: str, part: int) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{cloud_id}:{root_id}:{part}"))


def synthetic_root_id(space_id: str) -> str:
    return f"space-{space_id}"


def _order(node: Node) -> tuple[int, int, str, str]:
    return (node.position is None, node.position or 0, node.title.casefold(), node.id)


def _blocked(nodes: Mapping[str, Node], restricted: Mapping[str, bool | None]) -> dict[str, str]:
    reasons: dict[str, str] = {}
    kids: dict[str | None, list[str]] = {}
    for node in nodes.values():
        parent = node.parent_id if node.parent_id in nodes else None
        kids.setdefault(parent, []).append(node.id)
        if node.parent_id is not None and node.parent_id not in nodes:
            reasons[node.id] = "ancestor_missing"
    for node_id in nodes:
        found = restricted.get(node_id)
        if found is True:
            reasons[node_id] = "restricted"
        elif found is not False:
            reasons[node_id] = "restriction_unknown"
    seen: set[str] = set()
    stack = list(kids.get(None, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for child in kids.get(current, []):
            if current in reasons and child not in reasons:
                reasons[child] = "ancestor_" + (
                    "restricted" if reasons[current] != "restriction_unknown" else "unknown"
                )
            stack.append(child)
    for node_id in nodes:
        if node_id not in seen:
            reasons.setdefault(node_id, "unreachable")
    return reasons


def _is_root_reason(reason: str) -> bool:
    return reason == "ancestor_missing" or not reason.startswith("ancestor_")


def effective_parent(nodes: Mapping[str, Node], node: Node) -> str | None:
    cursor = node.parent_id
    guard = 0
    while cursor is not None and cursor in nodes and guard < 10_000:
        parent = nodes[cursor]
        if parent.kind in PAGE_LIKE:
            return cursor
        cursor = parent.parent_id
        guard += 1
    return None


def _fits(members: list[Node], height: int, limits: Limits) -> bool:
    revisions = sum(n.revisions for n in members)
    assets = sum(n.asset_versions for n in members)
    asset_bytes = sum(n.asset_bytes for n in members)
    entries = 2 * revisions + assets + 4
    expanded = asset_bytes + revisions * AVG_REVISION_BYTES
    return (
        revisions <= limits.max_revisions
        and entries <= limits.max_entries
        and assets <= limits.max_assets
        and asset_bytes <= limits.max_asset_bytes
        and expanded <= limits.max_bytes * BYTES_HEADROOM
        and height <= limits.max_depth
    )


def _sizes(children: Mapping[str | None, list[Node]]) -> dict[str, int]:
    out: dict[str, int] = {}
    order: list[Node] = []
    stack = list(children.get(None, []))
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(children.get(node.id, []))
    for node in reversed(order):
        own = 1 if node.kind in PAGE_LIKE else 0
        out[node.id] = own + sum(out.get(c.id, 0) for c in children.get(node.id, []))
    return out


def build_plan(
    nodes: Mapping[str, Node],
    restricted: Mapping[str, bool | None],
    *,
    home_id: str | None,
    cloud_id: str,
    limits: Limits,
    space_id: str = "",
    space_name: str = "",
    artifact_max_pages: int = DEFAULT_ARTIFACT_MAX_PAGES,
    space_max_depth: int = DEFAULT_SPACE_MAX_DEPTH,
    max_members: int = MAX_MEMBERS,
    document_roots: Collection[str] = (),
) -> Plan:
    plan = Plan()
    reasons = _blocked(nodes, restricted)
    descendants: dict[str, int] = {}
    parent_of: dict[str, str | None] = {n.id: n.parent_id if n.parent_id in nodes else None for n in nodes.values()}
    for node_id, reason in reasons.items():
        if _is_root_reason(reason):
            continue
        cursor = parent_of.get(node_id)
        guard = 0
        while cursor is not None and guard < 10_000:
            if cursor in reasons and _is_root_reason(reasons[cursor]):
                descendants[cursor] = descendants.get(cursor, 0) + 1
                break
            cursor = parent_of.get(cursor)
            guard += 1
    for node_id in sorted(reasons, key=lambda i: (nodes[i].title.casefold(), i)):
        if _is_root_reason(reasons[node_id]):
            node = nodes[node_id]
            plan.skipped.append(Skip(node.id, node.title, node.kind, reasons[node_id], descendants.get(node_id, 0)))
    live = {i: n for i, n in nodes.items() if i not in reasons and (n.kind in PAGE_LIKE or n.kind == "folder")}
    children: dict[str | None, list[Node]] = {}
    for node in live.values():
        parent = node.parent_id if node.parent_id in live else None
        children.setdefault(parent, []).append(node)
    for siblings in children.values():
        siblings.sort(key=_order)
    sizes = _sizes(children)
    ordinal = 0
    last_position: dict[str | None, int] = {}

    def add(
        root_id: str,
        title: str,
        members: list[Node],
        *,
        role: str,
        parent_key: str | None,
        synthetic: bool,
        part: int = 0,
    ) -> PlannedArtifact:
        nonlocal ordinal
        position = last_position.get(parent_key, -1) + 1
        last_position[parent_key] = position
        item = PlannedArtifact(
            root_id=root_id,
            part=part,
            ordinal=ordinal,
            title=title,
            members=tuple(n.id for n in members),
            export_id=export_id(cloud_id, root_id, part),
            role=role,
            parent_key=parent_key,
            position=position,
            synthetic=synthetic,
        )
        plan.artifacts.append(item)
        ordinal += 1
        return item

    def page_hub(page: Node, parent_key: str | None) -> PlannedArtifact:
        if page.id not in document_roots:
            return add(page.id, page.title, [page], role=ROLE_SPACE, parent_key=parent_key, synthetic=False)
        hub = add(page.id, page.title, [], role=ROLE_SPACE, parent_key=parent_key, synthetic=True)
        add(page.id, page.title, [page], role=ROLE_ARTIFACT, parent_key=hub.key, synthetic=False, part=1)
        return hub

    def subtree(root: Node) -> tuple[list[Node], int]:
        out: list[Node] = []
        height = 0
        stack = [(root, 1 if root.kind in PAGE_LIKE else 0)]
        while stack:
            node, level = stack.pop()
            if node.kind in PAGE_LIKE:
                out.append(node)
                height = max(height, level)
            for child in reversed(children.get(node.id, [])):
                stack.append((child, level + (1 if child.kind in PAGE_LIKE else 0)))
        return out, height

    def emit(root: Node, container: str) -> None:
        if root.kind == "folder":
            for child in children.get(root.id, []):
                emit(child, container)
            return
        members, height = subtree(root)
        if _fits(members, height, limits):
            add(root.id, root.title, members, role=ROLE_ARTIFACT, parent_key=container, synthetic=False)
            return
        if _fits([root], 1, limits):
            add(root.id, root.title, [root], role=ROLE_ARTIFACT, parent_key=container, synthetic=False)
        else:
            plan.skipped.append(Skip(root.id, root.title, root.kind, "too_large", 0))
        for child in children.get(root.id, []):
            emit(child, container)

    def sole(node: Node) -> Node:
        current = node
        while current.kind == "folder":
            current = next(c for c in children.get(current.id, []) if sizes.get(c.id, 0) > 0)
        return current

    def bundle_folder(kid: Node, container: str) -> None:
        members, height = subtree(kid)
        if _fits(members, height, limits):
            add(kid.id, kid.title, members, role=ROLE_ARTIFACT, parent_key=container, synthetic=True)
        else:
            for child in children.get(kid.id, []):
                emit(child, container)

    def place(kid: Node, container: str, depth: int) -> None:
        size = sizes.get(kid.id, 0)
        if size == 0:
            return
        if size == 1:
            emit(sole(kid), container)
            return
        if size <= artifact_max_pages:
            if kid.kind == "folder":
                bundle_folder(kid, container)
            else:
                emit(kid, container)
            return
        if depth >= space_max_depth:
            if kid.kind == "folder":
                bundle_folder(kid, container)
            else:
                emit(kid, container)
            return
        if kid.kind != "folder" and _fits([kid], 1, limits):
            hub = page_hub(kid, container)
        else:
            if kid.kind != "folder":
                plan.skipped.append(Skip(kid.id, kid.title, kid.kind, "too_large", 0))
            hub = add(kid.id, kid.title, [], role=ROLE_SPACE, parent_key=container, synthetic=True)
        for child in children.get(kid.id, []):
            place(child, hub.key, depth + 1)

    top_level = children.get(None, [])
    home = live.get(home_id) if home_id else None
    if home is not None and home.parent_id in live:
        home = None
    top_kids = list(top_level)
    if home is not None:
        top_kids = [*children.get(home.id, []), *[n for n in top_level if n.id != home.id]]
    if home is not None and _fits([home], 1, limits):
        root = page_hub(home, None)
    else:
        if home is not None:
            plan.skipped.append(Skip(home.id, home.title, home.kind, "too_large", 0))
        root = add(
            synthetic_root_id(space_id),
            space_name or "Confluence Space",
            [],
            role=ROLE_SPACE,
            parent_key=None,
            synthetic=True,
        )
    for kid in top_kids:
        place(kid, root.key, 1)
    members_of: dict[str, int] = {}
    for item in plan.artifacts:
        if item.parent_key is not None:
            members_of[item.parent_key] = members_of.get(item.parent_key, 0) + 1
    if not members_of.get(root.key) and root.synthetic:
        plan.artifacts.clear()
        plan.refused = {"code": "nothing_to_import"}
    for item in plan.artifacts:
        count = members_of.get(item.key, 0)
        if count > max_members:
            plan.refused = {"code": "too_many_members", "title": item.title, "count": count, "limit": max_members}
            break
    plan.skipped.sort(key=lambda s: (s.reason, s.title.casefold(), s.id))
    return plan


def add_sheets(artifacts: Sequence[PlannedArtifact], nodes: Mapping[str, Node], cloud_id: str) -> list[PlannedArtifact]:
    out = list(artifacts)
    last: dict[str | None, int] = {}
    for item in artifacts:
        last[item.parent_key] = max(last.get(item.parent_key, -1), item.position)
    for item in artifacts:
        container = item.key if item.role == ROLE_SPACE else item.parent_key
        for member in item.members:
            node = nodes.get(member)
            if node is None or node.kind != "database" or container is None:
                continue
            position = last.get(container, -1) + 1
            last[container] = position
            out.append(
                PlannedArtifact(
                    root_id=member,
                    part=SHEET_PART,
                    ordinal=len(out),
                    title=node.title,
                    members=(),
                    export_id=export_id(cloud_id, member, SHEET_PART),
                    role=ROLE_ARTIFACT,
                    parent_key=container,
                    position=position,
                )
            )
    return out


def is_sheet(row: Mapping[str, Any]) -> bool:
    return int(row.get("part") or 0) == SHEET_PART and not row.get("members")


def validate(artifacts: Sequence[PlannedArtifact], *, max_depth: int, max_members: int = MAX_MEMBERS) -> None:
    by_key: dict[str, PlannedArtifact] = {}
    for item in artifacts:
        if item.role not in (ROLE_ARTIFACT, ROLE_SPACE):
            raise PlanInvalid("bad_role")
        if item.key in by_key:
            raise PlanInvalid("duplicate_artifact")
        by_key[item.key] = item
    if sum(1 for item in artifacts if item.parent_key is None) != 1:
        raise PlanInvalid("not_rooted")
    assigned: set[str] = set()
    positions: set[tuple[str | None, int]] = set()
    counts: dict[str, int] = {}
    for item in artifacts:
        for member in item.members:
            if member in assigned:
                raise PlanInvalid("page_assigned_twice")
            assigned.add(member)
        place = (item.parent_key, item.position)
        if place in positions:
            raise PlanInvalid("position_taken")
        positions.add(place)
        if item.parent_key is not None:
            parent = by_key.get(item.parent_key)
            if parent is None or parent.role != ROLE_SPACE:
                raise PlanInvalid("parent_missing")
            counts[item.parent_key] = counts.get(item.parent_key, 0) + 1
    for item in artifacts:
        depth = 0
        cursor: PlannedArtifact | None = item
        seen: set[str] = set()
        while cursor is not None:
            if cursor.key in seen:
                raise PlanInvalid("cycle")
            seen.add(cursor.key)
            if cursor.role == ROLE_SPACE:
                depth += 1
            cursor = by_key.get(cursor.parent_key) if cursor.parent_key is not None else None
        if depth > max_depth:
            raise PlanInvalid("too_deep")
    if any(count > max_members for count in counts.values()):
        raise PlanInvalid("too_many_members")


def artifact_dict(item: PlannedArtifact, title_limit: int = 300) -> dict[str, Any]:
    return {
        "root_page_id": item.root_id,
        "part": item.part,
        "ordinal": item.ordinal,
        "title": item.title[:title_limit],
        "export_id": item.export_id,
        "members": list(item.members),
        "role": item.role,
        "parent_key": item.parent_key,
        "position": item.position,
        "synthetic": item.synthetic,
    }


def artifact_from_dict(row: Mapping[str, Any]) -> PlannedArtifact:
    return PlannedArtifact(
        root_id=str(row["root_page_id"]),
        part=int(row["part"]),
        ordinal=int(row["ordinal"]),
        title=str(row["title"]),
        members=tuple(str(m) for m in row["members"]),
        export_id=str(row["export_id"]),
        role=str(row.get("role") or ROLE_ARTIFACT),
        parent_key=row.get("parent_key"),
        position=int(row.get("position") or 0),
        synthetic=bool(row.get("synthetic")),
        clean=bool(row.get("clean")),
    )


def digest_of(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def summarize(artifacts: Sequence[PlannedArtifact], skipped_total: int) -> dict[str, Any]:
    by_parent: dict[str | None, list[PlannedArtifact]] = {}
    for item in artifacts:
        by_parent.setdefault(item.parent_key, []).append(item)
    for group in by_parent.values():
        group.sort(key=lambda a: a.position)
    pages_under: dict[str, int] = {}

    def total(item: PlannedArtifact) -> int:
        if item.key not in pages_under:
            pages_under[item.key] = len(item.members) + sum(total(c) for c in by_parent.get(item.key, []))
        return pages_under[item.key]

    tree: list[dict[str, Any]] = []

    def walk(item: PlannedArtifact, depth: int) -> None:
        if item.role != ROLE_SPACE:
            return
        kids = by_parent.get(item.key, [])
        tree.append(
            {
                "key": item.key,
                "title": item.title,
                "depth": depth,
                "pages": total(item),
                "artifacts": sum(1 for c in kids if c.role == ROLE_ARTIFACT),
                "spaces": sum(1 for c in kids if c.role == ROLE_SPACE),
            }
        )
        for kid in kids:
            walk(kid, depth + 1)

    for top in by_parent.get(None, []):
        walk(top, 1)
    return {
        "spaces": sum(1 for a in artifacts if a.role == ROLE_SPACE),
        "artifacts": sum(1 for a in artifacts if a.role == ROLE_ARTIFACT),
        "pages": sum(len(a.members) for a in artifacts),
        "skipped": skipped_total,
        "tree": tree,
    }
