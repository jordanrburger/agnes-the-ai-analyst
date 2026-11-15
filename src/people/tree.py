from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from src.directory.names import display_name
from src.people.agent_units import inside_any, split_by_lead_visibility, unit_records
from src.people.hidden import hidden_people
from src.people.place import accountability_for
from src.people.search import _is_active, _visible_agents, accounts_by_email, agent_status
from src.people.status import not_reported_by_email, status_fields
from src.people.text import fold
from src.repositories import directory_repo, users_repo
from src.service_accounts import is_person
from src.user_identity import normalize_email

PERSON = "person:"
AGENT = "agent:"
DEPTH_MAX = 64
ROOTS_PAGE = 50
_KIND_ORDER = {"person": 0, "agent": 1}


class TreeNodeNotFound(LookupError):
    def __init__(self, param: str, value: str) -> None:
        super().__init__(value)
        self.param = param
        self.value = value


class FocusOutsideRoot(ValueError):
    pass


@dataclass
class _Graph:
    ids: dict[str, None] = field(default_factory=dict)
    edges: dict[str, tuple[str | None, str | None]] = field(default_factory=dict)
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)
    cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    reason: dict[str, str] = field(default_factory=dict)
    parent: dict[str, str | None] = field(default_factory=dict)
    children: dict[str, list[str]] = field(default_factory=dict)
    roots: list[str] = field(default_factory=list)
    descendants: dict[str, int] = field(default_factory=dict)
    level: dict[str, int] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)
    agent_counts: dict[str, int] = field(default_factory=dict)
    outside: int = 0
    rows: int = 0
    listed: int = 0

    def node(self, nid: str) -> dict[str, Any]:
        found = self.agents.get(nid)
        if found is not None:
            return found
        return self.cache[nid]

    def ensure(self, nids: Iterable[str]) -> None:
        missing = [n for n in dict.fromkeys(nids) if n.startswith(PERSON) and n not in self.cache]
        if not missing:
            return
        emails = [n[len(PERSON) :] for n in missing]
        rows = [u for u in users_repo().list_by_emails_ci(emails) if is_person(u)]
        accounts = accounts_by_email([u for u in rows if _is_active(u)])
        known = {**accounts_by_email(rows), **accounts}
        stale = not_reported_by_email(emails)
        photo_possible = _photo_possible(emails)
        for nid, email in zip(missing, emails, strict=True):
            directory_name = self.edges[email][1]
            account = known.get(email)
            self.cache[nid] = {
                "id": nid,
                "kind": "person",
                "name": display_name(account.get("name") if account else None, directory_name),
                "email": email,
                "user_id": account.get("id") if account else None,
                **status_fields(account, stale.get(email)),
                "has_photo": email in photo_possible,
                "title": None,
                "unit": None,
                "unit_path": None,
                "agent": None,
                "root_reason": self.reason.get(nid) if self.parent[nid] is None else None,
            }


def _photo_possible(emails: list[str]) -> set[str]:
    from src.directory.sync import PHOTO_MISSING_SECONDS, directory_sync_enabled

    if not directory_sync_enabled():
        return set()
    return directory_repo().photo_possible(emails, PHOTO_MISSING_SECONDS)


def node_id(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.startswith(PERSON):
        email = normalize_email(text[len(PERSON) :])
        return PERSON + email if email else None
    if text.startswith(AGENT):
        agent = text[len(AGENT) :].strip()
        return AGENT + agent if agent else None
    if "@" in text:
        return PERSON + normalize_email(text)
    return AGENT + text


def _person_nodes(
    graph: _Graph, wanted_parent: dict[str, list[str]], reason: dict[str, str], hidden: dict[str, str]
) -> None:
    edges = {email: (manager, name) for email, manager, name in directory_repo().reporting_edges()}
    graph.rows = len(edges)
    graph.edges = edges
    for email, (manager, _name) in edges.items():
        if email in hidden:
            continue
        nid = PERSON + email
        graph.ids[nid] = None
        manager = normalize_email(manager) if manager else ""
        if manager == email:
            wanted_parent[nid] = []
            reason[nid] = "manager_cycle"
        elif manager:
            wanted_parent[nid] = [PERSON + manager]
        else:
            wanted_parent[nid] = []
            reason[nid] = "no_manager"
    graph.outside = sum(
        1 for email in users_repo().active_person_emails() if email not in edges and email not in hidden
    )
    graph.listed = len(graph.ids)


def _agent_nodes(
    graph: _Graph,
    wanted_parent: dict[str, list[str]],
    caller_id: str,
    admin: bool,
    hidden: dict[str, str],
) -> None:
    hidden_ids = set(hidden.values())
    agents = [
        a
        for a in _visible_agents(caller_id, admin)
        if a.get("owner_user_id") == caller_id or a.get("owner_user_id") not in hidden_ids
    ]
    places = accountability_for(agents, caller_id, admin=admin)
    _shown, hidden_units = split_by_lead_visibility(unit_records(), caller_id, admin=admin)
    for a in agents:
        place = places.get(a["id"]) or {}
        if inside_any(place.get("unit_path"), hidden_units):
            continue
        owner = place.get("owner") or {}
        nid = AGENT + a["id"]
        leads = place.get("leads_unit")
        graph.ids[nid] = None
        graph.agents[nid] = {
            "id": nid,
            "kind": "agent",
            "name": a.get("name") or "",
            "email": None,
            "user_id": None,
            "title": a.get("role"),
            "unit": (place.get("unit_path") or [None])[-1],
            "unit_path": place.get("unit_path"),
            "agent": {
                "status": agent_status(a),
                "needs": None,
                "accountable": owner or None,
                "leads_unit": dict(leads) if leads else None,
            },
            "root_reason": None,
        }
        if a.get("owner_user_id"):
            owner_id = str(a["owner_user_id"])
            graph.owners[nid] = owner_id
            if agent_status(a) == "ready" or owner_id == caller_id:
                graph.agent_counts[owner_id] = graph.agent_counts.get(owner_id, 0) + 1
        under = (place.get("parent") or {}).get("id")
        owner_email = normalize_email(owner.get("email"))
        wanted_parent[nid] = [*([AGENT + under] if under else []), *([PERSON + owner_email] if owner_email else [])]


def _cycle_members(parent: dict[str, str | None]) -> set[str]:
    state: dict[str, int] = {}
    on_cycle: set[str] = set()
    for start in parent:
        if start in state:
            continue
        path: list[str] = []
        index: dict[str, int] = {}
        current: str | None = start
        while current is not None and current not in state:
            state[current] = 1
            index[current] = len(path)
            path.append(current)
            current = parent.get(current)
        if current is not None and state.get(current) == 1 and current in index:
            on_cycle.update(path[index[current] :])
        for member in path:
            state[member] = 2
    return on_cycle


def _build(user: dict[str, Any], *, include_agents: bool, agents_visible: bool, admin: bool) -> _Graph:
    caller_id = str(user.get("id") or "")
    graph = _Graph()
    wanted: dict[str, list[str]] = {}
    reason: dict[str, str] = {}
    hidden = hidden_people()
    _person_nodes(graph, wanted, reason, hidden)
    if include_agents and agents_visible:
        _agent_nodes(graph, wanted, caller_id, admin, hidden)
    for nid, candidates in wanted.items():
        target = next((c for c in candidates if c in graph.ids), None)
        if target is None and nid not in reason:
            reason[nid] = "manager_not_listed" if nid.startswith(PERSON) else "accountable_not_listed"
        graph.parent[nid] = target
    for nid in _cycle_members(graph.parent):
        graph.parent[nid] = None
        reason[nid] = "manager_cycle"
    graph.reason = reason
    for nid in graph.ids:
        graph.children[nid] = []
    for nid, target in graph.parent.items():
        if target is None:
            graph.roots.append(nid)
        else:
            graph.children[target].append(nid)
    return graph


def _measure(graph: _Graph, starts: list[str], base_level: int) -> None:
    walk: list[str] = []
    stack = [(nid, base_level) for nid in reversed(starts)]
    while stack:
        nid, depth = stack.pop()
        graph.level[nid] = depth
        walk.append(nid)
        stack.extend((child, depth + 1) for child in reversed(graph.children[nid]))
    for nid in reversed(walk):
        graph.descendants[nid] = sum(1 + graph.descendants[c] for c in graph.children[nid])


def _sorted(graph: _Graph, ids: list[str]) -> list[str]:
    def order(nid: str) -> tuple[int, str, str]:
        node = graph.node(nid)
        return (_KIND_ORDER[node["kind"]], fold(node["name"] or node["email"] or ""), nid)

    return sorted(ids, key=order)


def _top_order(graph: _Graph, ids: list[str]) -> list[str]:
    def order(nid: str) -> tuple[int, int, str, str]:
        node = graph.node(nid)
        return (-graph.descendants[nid], _KIND_ORDER[node["kind"]], fold(node["name"] or node["email"] or ""), nid)

    return sorted(ids, key=order)


def _with_attributes(nodes: list[dict[str, Any]]) -> None:
    emails = [n["email"] for n in nodes if n["kind"] == "person"]
    found = directory_repo().attributes_by_email(emails) if emails else {}
    for node in nodes:
        attrs = found.get(node["email"]) if node["kind"] == "person" else None
        if attrs:
            node["title"] = attrs.get("title")
            node["unit"] = attrs.get("unit")
            node["unit_path"] = attrs.get("unit_path")


def _needs(graph: _Graph, ids: list[str], caller_id: str) -> None:
    from app.services.agent_activity import run_states_for_owner

    owners = sorted({graph.owners[i] for i in ids if i in graph.owners})
    attention = {owner: run_states_for_owner(owner).attention for owner in owners}
    for nid in ids:
        owner = graph.owners.get(nid)
        if owner and nid[len(AGENT) :] in attention.get(owner, {}):
            graph.node(nid)["agent"]["needs"] = "you" if owner == caller_id else "owner"


def _chain(graph: _Graph, nid: str) -> list[str]:
    chain = [nid]
    current = graph.parent.get(nid)
    while current is not None:
        chain.append(current)
        current = graph.parent.get(current)
    return list(reversed(chain))


def reporting_lines(
    user: dict[str, Any],
    *,
    root: str | None,
    depth: int,
    focus: str | None,
    include_agents: bool,
    agents_visible: bool,
    admin: bool,
    roots_offset: int = 0,
) -> dict[str, Any]:
    graph = _build(user, include_agents=include_agents, agents_visible=agents_visible, admin=admin)
    if graph.listed == 0:
        return {
            "nodes": [],
            "root_ids": [],
            "roots_total": 0,
            "focus_id": None,
            "total": 0,
            "outside_directory_count": graph.outside,
            "directory_empty": graph.rows == 0,
            "viewer_outside_directory": False,
        }
    root_id = node_id(root)
    focus_id = node_id(focus)
    viewer_id = node_id(normalize_email(user.get("email")) or None)
    viewer_outside = viewer_id is not None and viewer_id not in graph.ids
    if focus_id is not None and focus_id == viewer_id and viewer_outside:
        focus, focus_id = None, None
    if root and (root_id is None or root_id not in graph.ids):
        raise TreeNodeNotFound("root", root)
    if focus and (focus_id is None or focus_id not in graph.ids):
        raise TreeNodeNotFound("focus", focus)
    included: set[str] = set()
    if root_id:
        _measure(graph, [root_id], len(_chain(graph, root_id)) - 1)
        starts = [root_id]
    else:
        _measure(graph, list(graph.roots), 0)
        graph.ensure(graph.roots)
        starts = _top_order(graph, list(graph.roots))[roots_offset : roots_offset + ROOTS_PAGE]

    def expand(nid: str, levels: int) -> None:
        stack = [(nid, levels)]
        while stack:
            current, left = stack.pop()
            included.add(current)
            if left <= 0:
                continue
            for child in graph.children[current]:
                included.add(child)
                stack.append((child, left - 1))

    for start in starts:
        expand(start, depth)
    if focus_id:
        chain = _chain(graph, focus_id)
        if root_id:
            if root_id not in chain:
                raise FocusOutsideRoot(focus_id)
            chain = chain[chain.index(root_id) :]
        elif chain[0] not in starts:
            starts.append(chain[0])
        included.update(chain)
        above = graph.parent.get(focus_id)
        if above is not None and focus_id != root_id:
            included.update(graph.children[above])
        expand(focus_id, 1)
    graph.ensure(included)
    top = [nid for nid in starts if nid in included] if root_id else _top_order(graph, starts)
    ordered: list[str] = []
    stack = list(reversed(top))
    while stack:
        nid = stack.pop()
        ordered.append(nid)
        stack.extend(reversed(_sorted(graph, [child for child in graph.children[nid] if child in included])))
    _needs(graph, [nid for nid in ordered if nid.startswith(AGENT)], str(user.get("id") or ""))
    nodes = []
    agents_placed = include_agents and agents_visible
    for nid in ordered:
        kids = graph.children[nid]
        is_person = nid.startswith(PERSON)
        owner_id = graph.node(nid).get("user_id")
        nodes.append(
            {
                **graph.node(nid),
                "reports_count": sum(1 for kid in kids if kid.startswith(PERSON)) if is_person else None,
                "agent_count": (graph.agent_counts.get(str(owner_id), 0) if owner_id else 0)
                if is_person and agents_placed
                else None,
                "parent_id": graph.parent[nid],
                "level": graph.level[nid],
                "children_count": len(kids),
                "descendants_count": graph.descendants[nid],
                "children_included": all(child in included for child in kids),
            }
        )
    _with_attributes(nodes)
    return {
        "nodes": nodes,
        "root_ids": top,
        "roots_total": len(graph.roots),
        "focus_id": focus_id,
        "total": len(graph.ids),
        "outside_directory_count": graph.outside,
        "directory_empty": False,
        "viewer_outside_directory": viewer_outside,
    }
