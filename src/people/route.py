from __future__ import annotations

from typing import Any

from src.directory.names import with_directory_names
from src.people import cards, place
from src.people import search as people_search
from src.people.hidden import hidden_people, is_hidden
from src.people.status import ACTIVE
from src.people.text import fold, terms
from src.repositories import agent_questions_repo, agents_repo, directory_repo, job_descriptions_repo, users_repo
from src.user_identity import normalize_email

ESCALATION_MAX = 3
NEAR_MAX = 5
MANAGER_STEPS = 12
SEARCH_LIMIT = 200


def _is_active(account: dict[str, Any] | None) -> bool:
    return account is not None and account.get("active") is not False and account.get("deactivated_at") is None


def _matched_line(row: dict[str, Any]) -> str:
    index = row.get("matched_responsibility")
    if index is None:
        return ""
    item = row["responsibilities"][index]
    return str(item.get("text") or "").strip()


def _ref(email: str | None, user_id: str | None, name: str | None) -> dict[str, Any]:
    return place.person_ref(email, user_id, name)


def manager_line(email: str, hidden: dict[str, str]) -> list[dict[str, Any]]:
    current = normalize_email(email)
    seen = {current}
    line: list[dict[str, Any]] = []
    for _ in range(MANAGER_STEPS):
        attributes = directory_repo().attributes_by_email([current]).get(current) or {}
        manager = normalize_email(attributes.get("manager_email"))
        if not manager or manager in seen:
            break
        seen.add(manager)
        current = manager
        account = users_repo().get_by_email_ci(manager)
        if not _is_active(account) or account is None:
            continue
        ref = _ref(manager, account["id"], account.get("name"))
        if is_hidden(ref, hidden):
            continue
        line.append(ref)
        if len(line) == ESCALATION_MAX:
            break
    return line


def _eligible_person(row: dict[str, Any]) -> bool:
    return (
        row["kind"] == "person"
        and row.get("status") == ACTIVE
        and row.get("matched_responsibility") is not None
        and bool(row.get("user_id"))
    )


def _eligible_agent(row: dict[str, Any]) -> bool:
    return (
        row["kind"] == "agent"
        and row.get("matched_responsibility") is not None
        and (row.get("agent") or {}).get("status") == "ready"
    )


def _topic_hits(agent: dict[str, Any], wanted: list[str]) -> int:
    folded = fold(" ".join(str(agent.get(field) or "") for field in ("name", "role", "description")))
    return sum(1 for term in wanted if term in folded)


def _ready_runnable(owner_id: str, caller_id: str, topic: str) -> dict[str, Any] | None:
    visible = place.visible_agent_ids(caller_id)
    ready = [
        agent
        for agent in sorted(cards._owned(owner_id), key=cards._created)
        if people_search.agent_status(agent) == "ready" and agent["id"] in visible
    ]
    if not ready:
        return None
    wanted = terms(topic)
    return max(ready, key=lambda agent: _topic_hits(agent, wanted))


def _backup_of_agent(agent_id: str, hidden: dict[str, str]) -> dict[str, Any] | None:
    found = agent_questions_repo().backups_for([agent_id]).get(agent_id)
    if not found:
        return None
    return place.shown_ref(_ref(found.get("email"), found.get("user_id"), found.get("name")), hidden)


def _hours() -> int:
    from src.agent_tasks.handover import hours

    return hours()


def route(topic: str, caller: dict[str, Any], *, agents_visible: bool = True) -> dict[str, Any]:
    caller_id = str(caller.get("id") or "")
    hidden = hidden_people()
    rows: list[dict[str, Any]] = []
    while True:
        found = people_search.search(
            caller,
            q=topic,
            views=("everyone",),
            unit=None,
            include_agents=True,
            limit=SEARCH_LIMIT,
            offset=len(rows),
            agents_visible=agents_visible,
        )
        rows.extend(found["items"])
        if not found["items"] or len(rows) >= found["total"]:
            break
        if any(_eligible_person(r) for r in rows) and any(_eligible_agent(r) for r in rows):
            break
    people = [r for r in rows if r["kind"] == "person" and r.get("status") == ACTIVE]
    matched_people = [r for r in people if _eligible_person(r)]
    matched_agents = [r for r in rows if _eligible_agent(r)]
    answer: dict[str, Any] = {
        "topic": topic,
        "answers_for": None,
        "can_do_now": None,
        "backup": None,
        "escalation": [],
        "sources": {},
        "near": [],
    }
    sources: dict[str, str] = answer["sources"]
    best = matched_people[0] if matched_people else None
    owner_id: str | None = None
    if best is not None:
        owner_id = str(best["user_id"])
        description = job_descriptions_repo().get(owner_id) or {}
        answer["answers_for"] = {
            "person": _ref(best["email"], owner_id, best["name"]),
            "title": best.get("title"),
            "why": f"Responsibility: {_matched_line(best)}",
            "source": {"by": "self", "updated_at": description.get("updated_at")},
        }
        sources["answers_for"] = "job_description"

    agent: dict[str, Any] | None = None
    accountable: dict[str, Any] | None = None
    if matched_agents:
        row = matched_agents[0]
        agent = agents_repo().get_by_id(row["key"])
        owner = row.get("accountable") or {}
        accountable = _ref(owner.get("email"), owner.get("user_id"), owner.get("name"))
        sources["can_do_now"] = "agent_responsibility"
    elif owner_id and agents_visible:
        agent = _ready_runnable(owner_id, caller_id, topic)
        if agent is not None:
            accountable = answer["answers_for"]["person"]
            sources["can_do_now"] = "owner_agent"
    if agent is not None and accountable is not None:
        answer["can_do_now"] = {
            "agent": {"id": agent["id"], "name": agent.get("name") or ""},
            "accountable": accountable,
        }

    backup_ref: dict[str, Any] | None = None
    if agent is not None:
        backup_ref = _backup_of_agent(str(agent["id"]), hidden)
        if backup_ref is not None:
            sources["backup"] = "agent_backup"
    if backup_ref is None and owner_id:
        backup_ref = place.shown_ref(cards._backup(owner_id), hidden)
        if backup_ref is not None:
            sources["backup"] = "derived_from_agents"
    if backup_ref is not None:
        answer["backup"] = {"person": backup_ref, "after_hours": _hours()}

    if best is not None:
        answer["escalation"] = manager_line(best["email"], hidden)
        if answer["escalation"]:
            sources["escalation"] = "directory"
    else:
        wanted = terms(topic)
        answer["near"] = [
            {
                "person": _ref(r["email"], r.get("user_id"), r["name"]),
                "title": r.get("title"),
                "unit": r.get("unit"),
            }
            for r in people
            if wanted
        ][:NEAR_MAX]

    with_directory_names(
        [
            (answer["answers_for"] or {}).get("person"),
            (answer["can_do_now"] or {}).get("accountable"),
            (answer["backup"] or {}).get("person"),
            *answer["escalation"],
            *(n["person"] for n in answer["near"]),
        ]
    )
    return answer
