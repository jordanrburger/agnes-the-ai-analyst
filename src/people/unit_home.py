from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from src.directory import resolve
from src.people.agent_units import inside_any, split_by_lead_visibility, unit_records
from src.people.also_owns import _domains, _metrics
from src.people.coverage import AGENT_NO_BACKUP, OWNER_DEACTIVATED, gaps_for, window_start
from src.people.hidden import hidden_people
from src.people.place import person_ref
from src.people.search import agents_with_units
from src.people.status import account_deactivated
from src.people.text import matches_all, terms
from src.people.units import accounts_for, lead_of, ref_for
from src.repositories import (
    agent_questions_repo,
    artifacts_repo,
    data_apps_repo,
    job_descriptions_repo,
    resource_grants_repo,
    users_repo,
)
from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

RESPONSIBILITIES_SHOWN = 100
OWNER_SCAN_LIMIT = 500
DATA_APP_PAGE = 1000


def _safely(label: str, loader: Any) -> Any:
    try:
        return loader()
    except Exception:
        logger.exception("people: reading %s of a unit failed", label)
        return None


def _all_data_apps(owner_ids: list[str]) -> Iterator[dict[str, Any]]:
    offset = 0
    while True:
        page = data_apps_repo().list(owner_user_ids=owner_ids, include_drafts=False, limit=DATA_APP_PAGE, offset=offset)
        yield from page
        if len(page) < DATA_APP_PAGE:
            return
        offset += DATA_APP_PAGE


def _may_open(caller: Any, caller_id: str, row: dict[str, Any]) -> bool:
    from app.auth.access import can_access_session
    from app.auth.data_app_viewer import can_view_data_app
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType

    if isinstance(caller, PRINCIPAL_TYPES):
        return can_access_session(caller, ResourceType.DATA_APP.value, row["slug"])
    return can_view_data_app(caller_id, row)


def _owned(member_ids: list[str], caller: Any) -> tuple[list[dict[str, Any]], int]:
    from app.artifacts.access import readable_artifact_ids
    from app.resource_types import ResourceType
    from src.corporate_memory.who_decides import curated_domains_by_person

    caller_id = str(caller.get("id") or "") if isinstance(caller, dict) else ""
    items: list[dict[str, Any]] = []
    hidden = 0
    owner_ids = set(member_ids)

    def artifacts() -> None:
        nonlocal hidden
        readable = readable_artifact_ids(caller)
        for row in artifacts_repo().owned_by(member_ids):
            if readable is None or row["id"] in readable:
                items.append(
                    {
                        "kind": "artifact",
                        "id": row["id"],
                        "name": row.get("title") or row["id"],
                        "href": f"/artifacts/{row['id']}",
                    }
                )
            else:
                hidden += 1

    def data_apps() -> None:
        nonlocal hidden
        for row in _all_data_apps(member_ids):
            if _may_open(caller, caller_id, row):
                items.append(
                    {
                        "kind": "data_app",
                        "id": row["id"],
                        "name": row.get("name") or row["slug"],
                        "href": f"/apps/detail/{row['slug']}",
                    }
                )
            else:
                hidden += 1

    def decisions() -> None:
        decided: set[str] = set()
        for owner_id in member_ids[:OWNER_SCAN_LIMIT]:
            decided.update(
                resource_grants_repo().list_resource_ids_for_user(
                    owner_id, ResourceType.DECISION_DOMAIN.value, include_everyone=False
                )
            )
        items.extend(_domains("decision_domain", decided, caller))

    def curated() -> None:
        by_person = curated_domains_by_person()
        domains: set[str] = set()
        for owner_id in owner_ids:
            domains.update(by_person.get(owner_id, frozenset()))
        items.extend(_domains("curated_domain", domains, caller))

    for label, loader in (
        ("artifacts", artifacts),
        ("data apps", data_apps),
        ("metrics", lambda: items.extend(_metrics(owner_ids, caller))),
        ("decision domains", decisions),
        ("curated domains", curated),
    ):
        _safely(label, loader)
    return items, hidden


def agent_led_unit(name: str, caller_id: str, *, admin: bool) -> dict[str, Any] | None:
    from src.directory.resolve import PATH_SEPARATOR
    from src.people.agent_units import _folded

    parts = [p.strip() for p in (name or "").split(PATH_SEPARATOR) if p.strip()]
    if not parts:
        return None
    shown, _hidden = split_by_lead_visibility(unit_records(), caller_id, admin=admin)
    wanted = _folded(parts)
    exact = [r for r in shown if _folded(r["unit_path"]) == wanted]
    named = [r for r in shown if len(wanted) == 1 and _folded([r["name"]]) == wanted]
    if not exact and len(named) > 1:
        return {"ambiguous": [list(r["unit_path"]) for r in named]}
    matches = exact or named
    if not matches:
        return None
    record = matches[0]
    below = _folded(record["unit_path"])
    return {
        "unit": record["name"],
        "unit_path": list(record["unit_path"]),
        "lead_agent": dict(record["lead"]),
        "sub_units": sorted(r["name"] for r in shown if _folded(r["parent_path"]) == below),
        "member_count": 0,
        "direct_member_count": 0,
        "direct_members": [],
        "members": [],
    }


def _agent_row(agent: dict[str, Any], owners: dict[str, dict[str, Any]]) -> dict[str, Any]:
    info = owners.get(agent.get("owner_user_id") or "") or {}
    return {
        "id": agent["id"],
        "name": agent.get("name") or "",
        "role": agent.get("role"),
        "owner": person_ref(info.get("email"), agent.get("owner_user_id"), info.get("name"))
        if agent.get("owner_user_id")
        else None,
    }


def build(
    unit_path: list[str],
    user: dict[str, Any],
    *,
    admin: bool,
    agents_visible: bool,
    subject: Any = None,
    responsibilities_query: str = "",
) -> dict[str, Any]:
    caller_id = str(user.get("id") or "")
    hidden = hidden_people()
    rows = resolve.members(unit_path, frozenset(hidden))
    attrs_by_email = {normalize_email(a["email"]): a for a, _path, _index in rows}
    accounts = accounts_for(list(attrs_by_email))
    active = {e: acc for e, acc in accounts.items() if not account_deactivated(acc)}
    member_ids = sorted({acc["id"] for acc in active.values()})
    refs = {acc["id"]: ref_for(attrs_by_email[e], accounts) for e, acc in active.items()}

    descriptions = job_descriptions_repo().get_many(member_ids)
    lines: list[dict[str, Any]] = []
    for user_id in member_ids:
        for item in (descriptions.get(user_id) or {}).get("responsibilities") or []:
            lines.append(
                {
                    "person": refs[user_id],
                    "text": item.get("text") or "",
                    "note": item.get("note"),
                    "cadence": item.get("cadence"),
                }
            )

    wanted = terms(responsibilities_query)
    if wanted:
        lines = [
            line
            for line in lines
            if matches_all(
                " ".join(
                    [line["text"], line["note"] or "", line["person"].get("name") or line["person"].get("email") or ""]
                ),
                wanted,
            )
        ]
    asked = agent_questions_repo().received_since(window_start(), member_ids)
    operations = {
        "questions": sum(asked["by_user"].values()),
        "people_asked": len(asked["by_user"]),
        "median_answer_seconds": asked["median_answer_seconds"],
    }

    agents: list[dict[str, Any]] = []
    if agents_visible:
        _shown, hidden_units = split_by_lead_visibility(unit_records(), caller_id, admin=admin)
        inside = [
            a
            for a, path in agents_with_units(set(hidden.values()), caller_id, admin)
            if path[: len(unit_path)] == unit_path and not inside_any(path, hidden_units)
        ]
        owner_ids = sorted({a["owner_user_id"] for a in inside if a.get("owner_user_id")})
        owners = users_repo().get_info_by_ids(owner_ids) if owner_ids else {}
        agents = [
            _agent_row(a, owners) for a in sorted(inside, key=lambda a: ((a.get("name") or "").casefold(), a["id"]))
        ]

    gaps = gaps_for(caller_id, admin=admin, agents_visible=agents_visible)
    coverage: list[dict[str, Any]] = []
    for agent in agents:
        code = gaps.agents.get(agent["id"])
        if code in (AGENT_NO_BACKUP, OWNER_DEACTIVATED):
            coverage.append(
                {"reason": code, "detail": None, "person": None, "agent": {"id": agent["id"], "name": agent["name"]}}
            )
    for user_id in member_ids:
        for code, detail in gaps.people.get(user_id, []):
            coverage.append({"reason": code, "detail": detail, "person": refs[user_id], "agent": None})

    owned, owned_hidden = _owned(member_ids, user if subject is None else subject)
    return {
        "lead": lead_of(unit_path, rows),
        "agent_count": len(agents),
        "agents": agents,
        "responsibility_count": len(lines),
        "responsibilities": lines[:RESPONSIBILITIES_SHOWN],
        "operations": operations,
        "coverage": coverage,
        "owned": owned,
        "owned_hidden_count": owned_hidden,
    }
