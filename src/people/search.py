from __future__ import annotations

from datetime import date
from collections.abc import Sequence
from typing import Any

from src.directory.absences import ABSENCES_SHOWN_MAX, absences_between, away_by_email
from src.directory.names import display_name
from src.directory.units import placed_unit, placed_units, unit_branches
from src.people import snapshot
from src.people.hidden import hidden_people
from src.people.agent_responsibilities import responsibilities_view
from src.people.place import (
    accountability_for,
    effective_unit,
    nameable_agent_ids,
    person_ref,
    visible_agent_ids,
    without_system_agents,
)
from src.people.status import DEACTIVATED, not_reported_by_email, status_fields
from src.people.switch import people_enabled
from src.people.text import fold, terms
from src.repositories import (
    agent_place_repo,
    agent_questions_repo,
    agents_repo,
    directory_repo,
    job_descriptions_repo,
    users_repo,
)
from src.service_accounts import is_person
from src.user_identity import normalize_email

VIEWS = ("everyone", "my_unit", "leads", "agents", "operations", "coverage", "away")


def _is_active(u: dict[str, Any]) -> bool:
    return u.get("deactivated_at") is None and u.get("active") is not False


def active_people() -> list[dict[str, Any]]:
    return [u for u in users_repo().list_all() if is_person(u) and _is_active(u)]


def accounts_by_email(people: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ordered = sorted(people, key=lambda u: (u.get("created_at") is None, str(u.get("created_at") or ""), u["id"]))
    found: dict[str, dict[str, Any]] = {}
    for u in ordered:
        email = normalize_email(u.get("email"))
        if email:
            found.setdefault(email, u)
    return found


def accounts_preferring_active(people: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {**accounts_by_email(people), **accounts_by_email([u for u in people if _is_active(u)])}


def agent_status(agent: dict[str, Any]) -> str:
    return "ready" if agent.get("status") == "ready" else "draft"


def _starts_with(path: list[str] | None, prefix: list[str]) -> bool:
    return path is not None and len(path) >= len(prefix) and path[: len(prefix)] == prefix


def _in_scope(row: dict[str, Any], scopes: list[list[str]]) -> bool:
    return any(_starts_with(row["_path"], scope) or tuple(scope) in row["_candidates"] for scope in scopes)


def _ref(
    email: str | None, accounts: dict[str, dict[str, Any]], attributes: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    normalized = normalize_email(email)
    if not normalized:
        return None
    account = accounts.get(normalized)
    name = display_name(account.get("name") if account else None, (attributes.get(normalized) or {}).get("name"))
    return person_ref(normalized, account.get("id") if account else None, name)


def _matched(responsibilities: list[dict[str, Any]], wanted: list[str]) -> int | None:
    if not wanted:
        return None
    for index, item in enumerate(responsibilities):
        folded = fold(f"{item.get('text') or ''} {item.get('note') or ''}")
        if any(term in folded for term in wanted):
            return index
    return None


def _visible_agents(caller_id: str, admin: bool = False) -> list[dict[str, Any]]:
    if admin:
        rows = {a["id"]: a for a in agents_repo().list_for_admin()}
    else:
        ids = visible_agent_ids(caller_id)
        rows = agents_repo().get_by_ids(sorted(ids)) if ids else {}
    return without_system_agents(
        [
            a
            for a in rows.values()
            if a.get("deleted_at") is None
            and not a.get("is_default")
            and (agent_status(a) == "ready" or a.get("owner_user_id") == caller_id)
        ]
    )


def _needs(rows: list[dict[str, Any]], caller_id: str) -> None:
    from app.services.agent_activity import run_states_for_owner

    owners = sorted({r["_owner_id"] for r in rows if r["kind"] == "agent" and r.get("_owner_id")})
    attention = {owner: run_states_for_owner(owner).attention for owner in owners}
    for r in rows:
        if r["kind"] != "agent" or not r.get("_owner_id"):
            continue
        if r["key"] in attention.get(r["_owner_id"], {}):
            r["agent"]["needs"] = "you" if r["_owner_id"] == caller_id else "owner"


VIEW_ORDER = ("leads", "agents", "operations", "coverage", "away")


class ViewNotCombinable(ValueError):
    pass


def search(
    user: dict[str, Any],
    *,
    q: str,
    views: Sequence[str] = ("everyone",),
    unit: list[str] | None,
    include_agents: bool,
    limit: int,
    offset: int,
    agents_visible: bool = True,
    admin: bool = False,
    away_range: tuple[date, date] | None = None,
) -> dict[str, Any]:
    lit = [v for v in VIEW_ORDER if v in views]
    plain = [v for v in dict.fromkeys(views) if v not in VIEW_ORDER]
    if plain and len(plain) + len(lit) > 1:
        raise ViewNotCombinable("everyone and my_unit do not combine with other views")
    view = plain[0] if plain else ""
    caller_id = str(user.get("id") or "")
    caller_email = normalize_email(user.get("email"))
    directory = directory_repo()
    loaded = snapshot.load_many(
        {
            "attributes": directory.attributes_by_email,
            "users": users_repo().list_all,
            "descriptions": job_descriptions_repo().all_rows,
        }
    )
    attributes = loaded["attributes"]
    people = [u for u in loaded["users"] if is_person(u)]
    accounts = accounts_by_email([u for u in people if _is_active(u)])
    known = {**accounts_by_email(people), **accounts}
    descriptions = loaded["descriptions"]
    leads = {normalize_email(m) for m in directory.managers()}
    wanted = terms(q)
    email_asked = any("@" in t for t in wanted)
    response: dict[str, Any] = {
        "items": [],
        "total": 0,
        "limit": limit,
        "offset": offset,
        "directory_empty": not directory.has_any_source(),
        "view_unavailable": None,
        "views": lit or [view],
    }
    branches = unit_branches(a.get("unit_path") for a in attributes.values())
    caller_path, caller_candidates = placed_unit(attributes.get(caller_email), branches)
    caller_scopes = [list(c) for c in caller_candidates] or ([caller_path] if caller_path else [])
    own_scopes: list[list[str]] = []
    if view == "my_unit":
        own_scopes = caller_scopes
        if not own_scopes:
            response["view_unavailable"] = "not_in_directory"
            response["views"] = []

    agents = _visible_agents(caller_id, admin) if agents_visible else []
    agent_count: dict[str, int] = {}
    for a in agents:
        if agent_status(a) == "ready" and a.get("owner_user_id"):
            agent_count[a["owner_user_id"]] = agent_count.get(a["owner_user_id"], 0) + 1

    hidden = hidden_people()
    departed = directory.departed_emails()
    from src.people.agent_units import inside_any, split_by_lead_visibility, unit_records

    visible_records, hidden_units = split_by_lead_visibility(unit_records(), caller_id, admin=admin)
    agent_units, accountable_units = _agent_led_names(visible_records)
    stale = not_reported_by_email(sorted(set(attributes) | set(accounts)))
    rows: list[dict[str, Any]] = []
    for email in sorted(set(attributes) | set(accounts)):
        if email in hidden or email in departed:
            continue
        attrs = attributes.get(email)
        account = known.get(email)
        user_id = account.get("id") if account else None
        account_name = account.get("name") if account else None
        name = display_name(account_name, (attrs or {}).get("name"))
        person_status = status_fields(account, stale.get(email))
        responsibilities = (
            []
            if person_status["status"] == DEACTIVATED
            else list((descriptions.get(user_id or "") or {}).get("responsibilities") or [])
        )
        path, candidates = placed_unit(attrs, branches)
        haystack = " ".join(
            [
                name or "",
                (attrs or {}).get("name") or "",
                email if email_asked else email.split("@", 1)[0],
                (attrs or {}).get("title") or "",
                " / ".join(path or []),
                *accountable_units.get(user_id or "", []),
                *(f"{r.get('text') or ''} {r.get('note') or ''}" for r in responsibilities),
            ]
        )
        rows.append(
            {
                "kind": "person",
                "key": email,
                "name": name,
                "email": email,
                "user_id": user_id,
                "in_directory": attrs is not None,
                **person_status,
                "title": (attrs or {}).get("title"),
                "unit": (attrs or {}).get("unit"),
                "unit_path": (attrs or {}).get("unit_path"),
                "manager": _ref((attrs or {}).get("manager_email"), known, attributes),
                "accountable": None,
                "under": None,
                "responsibilities": responsibilities,
                "matched_responsibility": _matched(responsibilities, wanted),
                "agent_count": agent_count.get(user_id or "", 0),
                "agent": None,
                "_haystack": fold(haystack),
                "_path": path,
                "_candidates": candidates,
                "_lead": email in leads,
            }
        )

    if agents_visible:
        hidden_ids = set(hidden.values())
        listed = [a for a in agents if a.get("owner_user_id") == caller_id or a.get("owner_user_id") not in hidden_ids]
        places = accountability_for(listed, caller_id, admin=admin)
        agent_duties = responsibilities_view([a["id"] for a in listed]) if people_enabled() else {}
        for a in listed:
            place = places.get(a["id"]) or {}
            duties = agent_duties.get(a["id"], [])
            if inside_any(place.get("unit_path"), hidden_units):
                continue
            owner = place.get("owner") or {}
            rows.append(
                {
                    "kind": "agent",
                    "key": a["id"],
                    "name": a.get("name"),
                    "email": None,
                    "user_id": None,
                    "in_directory": place.get("unit_source") is not None,
                    "title": None,
                    "unit": (place.get("unit_path") or [None])[-1],
                    "unit_path": place.get("unit_path"),
                    "manager": None,
                    "accountable": owner or None,
                    "under": place.get("parent"),
                    "responsibilities": duties,
                    "matched_responsibility": _matched(duties, wanted),
                    "agent_count": 0,
                    "agent": {
                        "description": a.get("description"),
                        "role": a.get("role"),
                        "status": agent_status(a),
                        "trust": place.get("trust"),
                        "needs": None,
                    },
                    "_haystack": fold(
                        " ".join(
                            [
                                a.get("name") or "",
                                a.get("role") or "",
                                a.get("description") or "",
                                owner.get("name") or "",
                                " / ".join(place.get("unit_path") or []),
                                *agent_units.get(a["id"], []),
                                *(d["text"] for d in duties),
                            ]
                        )
                    ),
                    "_path": place.get("unit_path"),
                    "_candidates": [],
                    "_lead": False,
                    "_owner_id": a.get("owner_user_id"),
                }
            )

    if people_enabled():
        _with_capabilities(rows, caller_id, wanted)
    found = [r for r in rows if all(term in r["_haystack"] for term in wanted)]
    if unit:
        found = [r for r in found if _starts_with(r["_path"], unit)]
    people = [r for r in found if r["kind"] == "person"]
    agent_rows = [r for r in found if r["kind"] == "agent"]
    operations: dict[str, int] = {}
    gaps = None
    if people_enabled():
        from src.people.coverage import gaps_for, window_start

        operations = agent_questions_repo().received_since(window_start())["by_user"]
        if "coverage" in lit:
            gaps = gaps_for(caller_id, admin=admin, agents_visible=agents_visible)
    for r in people:
        if "operations" in lit and operations.get(r["user_id"] or ""):
            r["operations_count"] = operations[r["user_id"]]
        if gaps is not None and r["user_id"] in gaps.people:
            r["coverage_reason"], r["coverage_detail"] = gaps.people[r["user_id"]][0]
    for r in agent_rows:
        if gaps is not None and r["key"] in gaps.agents:
            r["coverage_reason"] = gaps.agents[r["key"]]
    away = away_by_email([r["email"] for r in people]) if people else {}
    for r in people:
        r["away"] = away.get(r["email"])
    if away_range is not None:
        between = absences_between([r["email"] for r in people], *away_range) if people else {}
        for r in people:
            found_absences = between.get(r["email"], [])
            r["absences"] = found_absences[:ABSENCES_SHOWN_MAX]
            r["absences_truncated"] = len(found_absences) > ABSENCES_SHOWN_MAX
        away_now = [r for r in people if r["absences"]]
    else:
        away_now = [r for r in people if r["away"] and r["away"]["today"]]
    covered = [r for r in found if "coverage_reason" in r]
    response["view_counts"] = {
        "everyone": len(people),
        "my_unit": sum(1 for r in people if _in_scope(r, caller_scopes)) if caller_scopes else None,
        "leads": sum(1 for r in people if r["_lead"]),
        "agents": len(agent_rows),
        "operations": sum(1 for r in people if operations.get(r["user_id"] or "")),
        "coverage": len(covered) if gaps is not None else None,
        "away": len(away_now),
    }
    if lit:
        of_view = {
            "leads": {id(r) for r in people if r["_lead"]},
            "agents": {id(r) for r in agent_rows},
            "operations": {id(r) for r in people if "operations_count" in r},
            "coverage": {id(r) for r in covered},
            "away": {id(r) for r in away_now},
        }
        matched = []
        for r in found:
            r["matched_views"] = [v for v in lit if id(r) in of_view[v]]
            if r["matched_views"]:
                matched.append(r)
    elif view == "my_unit" and not own_scopes:
        matched = []
    else:
        matched = people + agent_rows if include_agents else people
        if own_scopes:
            matched = [r for r in matched if _in_scope(r, own_scopes)]
    asked = " ".join(wanted)
    by_questions = lit == ["operations"]
    matched.sort(
        key=lambda r: (
            -r.get("operations_count", 0) if by_questions else 0,
            _named(r, asked),
            _tier(r),
            fold(r["name"] or r["email"] or r["key"]),
            r["key"],
        )
    )
    page = matched[offset : offset + limit]
    _needs(page, caller_id)
    response["total"] = len(matched)
    response["items"] = [{k: v for k, v in r.items() if not k.startswith("_")} for r in page]
    return response


def _agent_led_names(records: list[dict[str, Any]]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    by_agent: dict[str, list[str]] = {}
    by_person: dict[str, list[str]] = {}
    for record in records:
        for agent_id in [record["lead"]["id"], *record["members"]]:
            by_agent.setdefault(agent_id, []).append(record["name"])
        accountable = record["accountable"].get("user_id")
        if accountable:
            by_person.setdefault(accountable, []).append(record["name"])
    return by_agent, by_person


def _holder(row: dict[str, Any]) -> tuple[str, str] | None:
    if row["kind"] == "agent":
        return ("agent", row["key"])
    return ("person", row["user_id"]) if row.get("user_id") else None


def _with_capabilities(rows: list[dict[str, Any]], caller_id: str, wanted: list[str]) -> None:
    from src.people.capabilities import SHOWN_PER_HOLDER, holds_term, listed_for

    holders = [h for h in (_holder(r) for r in rows) if h is not None]
    found = listed_for(holders, caller_id, shown=None) if holders else {}
    for r in rows:
        holder = _holder(r)
        listed = found.get(holder, []) if holder else []
        if not listed:
            continue
        matched = next((i for i, c in enumerate(listed) if holds_term(c, wanted)), None)
        shown = listed[:SHOWN_PER_HOLDER]
        if matched is not None and matched >= SHOWN_PER_HOLDER:
            shown = [*listed[: SHOWN_PER_HOLDER - 1], listed[matched]]
            matched = SHOWN_PER_HOLDER - 1
        r["capabilities"] = shown
        r["matched_capability"] = matched
        r["_haystack"] = fold(
            " ".join([r["_haystack"], *(f"{c.get('name') or ''} {c.get('description') or ''}" for c in listed)])
        )


def _named(row: dict[str, Any], asked: str) -> int:
    if not asked:
        return 2
    name = " ".join(fold(row["name"]).split())
    if name == asked or (row["email"] or "") == asked:
        return 0
    return 1 if name.startswith(asked) else 2


def _tier(row: dict[str, Any]) -> int:
    index = row.get("matched_capability")
    state = (row.get("capabilities") or [])[index]["state"] if index is not None else None
    if state == "confirmed":
        return 0
    if row["matched_responsibility"] is not None:
        return 1
    if state == "declared":
        return 2
    return 3


def _all_effective_units(hidden_ids: set[str], caller_id: str, admin: bool) -> list[list[str]]:
    return [path for _agent, path in agents_with_units(hidden_ids, caller_id, admin)]


def agents_with_units(hidden_ids: set[str], caller_id: str, admin: bool) -> list[tuple[dict[str, Any], list[str]]]:
    every = agents_repo().list_for_admin()
    agents = without_system_agents(
        [
            a
            for a in every
            if a.get("deleted_at") is None
            and not a.get("is_default")
            and agent_status(a) == "ready"
            and a.get("owner_user_id") not in hidden_ids
        ]
    )
    allowed = nameable_agent_ids(caller_id, [a["id"] for a in agents], admin=admin)
    agents = [a for a in agents if a["id"] in allowed]
    if not agents:
        return []
    places = agent_place_repo().places([a["id"] for a in every])
    owners = users_repo().get_info_by_ids(sorted({a["owner_user_id"] for a in every if a.get("owner_user_id")}))
    emails = sorted({normalize_email(o.get("email")) for o in owners.values() if o.get("email")})
    placed = placed_units(directory_repo().attributes_by_email(emails), emails)
    owner_paths: dict[str, list[str] | None] = {}
    for a in every:
        info = owners.get(a.get("owner_user_id") or "") or {}
        owner_paths[a["id"]] = placed.get(normalize_email(info.get("email")))
    from src.people.agent_units import led_names

    led = led_names()
    found: list[tuple[dict[str, Any], list[str]]] = []
    for a in agents:
        path, _source = effective_unit(a["id"], places, owner_paths, led)
        if path:
            found.append((a, path))
    return found


def _node(name: str, path: list[str]) -> dict[str, Any]:
    return {"name": name, "unit_path": path, "member_count": 0, "agent_count": 0, "children": []}


def _sorted(nodes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for name in sorted(nodes, key=lambda n: (fold(n), n)):
        node = nodes[name]
        node["children"] = _sorted(node.pop("_children"))
        out.append(node)
    return out


def unit_tree(caller_id: str, *, admin: bool) -> dict[str, Any]:
    hidden = hidden_people()
    attributes = {e: a for e, a in directory_repo().attributes_by_email().items() if e not in hidden}
    roots: dict[str, dict[str, Any]] = {}
    by_path: dict[tuple[str, ...], dict[str, Any]] = {}

    def ensure(path: list[str]) -> list[dict[str, Any]]:
        level = roots
        chain: list[dict[str, Any]] = []
        for depth, part in enumerate(path):
            node = level.get(part)
            if node is None:
                node = {**_node(part, path[: depth + 1]), "_children": {}}
                level[part] = node
                by_path[tuple(path[: depth + 1])] = node
            chain.append(node)
            level = node["_children"]
        return chain

    branches = unit_branches(a.get("unit_path") for a in attributes.values())
    for attrs in attributes.values():
        path = placed_unit(attrs, branches)[0]
        if path:
            for node in ensure(path):
                node["member_count"] += 1
    hidden_units = _add_agent_led(roots, by_path, set(hidden.values()), caller_id, admin)
    from src.people.agent_units import inside_any

    for path in _all_effective_units(set(hidden.values()), caller_id, admin):
        if inside_any(path, hidden_units):
            continue
        for depth in range(1, len(path) + 1):
            found = by_path.get(tuple(path[:depth]))
            if found is not None:
                found["agent_count"] += 1
    return {"units": _sorted(roots)}


def _add_agent_led(
    roots: dict[str, dict[str, Any]],
    by_path: dict[tuple[str, ...], dict[str, Any]],
    hidden_ids: set[str],
    caller_id: str,
    admin: bool,
) -> list[list[str]]:
    from src.people.agent_units import split_by_lead_visibility, unit_records

    records, hidden_units = split_by_lead_visibility(
        [r for r in unit_records() if r["accountable"].get("user_id") not in hidden_ids], caller_id, admin=admin
    )
    for record in sorted(records, key=lambda r: len(r["parent_path"])):
        parent = by_path.get(tuple(record["parent_path"]))
        level = parent["_children"] if parent is not None else roots
        node = {
            **_node(record["name"], list(record["unit_path"])),
            "kind": "agent_led",
            "unit_id": record["id"],
            "lead": record["lead"],
            "accountable": record["accountable"],
            "_children": {},
        }
        key = record["name"] if record["name"] not in level else f"{record['name']}\0{record['id']}"
        level[key] = node
        by_path.setdefault(tuple(record["unit_path"]), node)
    return hidden_units
