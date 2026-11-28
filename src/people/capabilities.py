from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from src.directory.names import with_directory_names
from src.directory.units import placed_units
from src.people.hidden import hidden_people, is_hidden
from src.people.place import person_ref, visible_agent_ids
from src.people.text import fold, terms
from src.repositories import (
    agents_repo,
    capabilities_repo,
    capability_evidence_repo,
    directory_repo,
    session_taxonomy_repo,
    users_repo,
)
from src.repositories.capabilities_pg import LISTED_STATES
from src.service_accounts import is_person
from src.user_identity import normalize_email

MAX_ACTIVE = 50
LOOKBACK_DAYS = 180
HOLDER_ONLY_STATES = ("proposed", "dismissed", "retired")
_STATE_RANK = {"confirmed": 0, "declared": 1, "stale": 2}


def _clamped(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def settings() -> dict[str, int]:
    from app.instance_config import get_value

    return {
        "propose_after": _clamped(get_value("capabilities", "propose_after", default=3), 3, 1, 50),
        "stale_after_days": _clamped(get_value("capabilities", "stale_after_days", default=180), 180, 7, 3650),
        "lookback_days": LOOKBACK_DAYS,
    }


def _person_holder(user_id: str, info: dict[str, Any]) -> dict[str, Any]:
    ref = person_ref(info.get("email"), user_id, info.get("name"))
    return {"kind": "person", "person": ref, "agent": None, "accountable": ref}


def _agent_holder(agent: dict[str, Any], owner: dict[str, Any]) -> dict[str, Any]:
    owner_id = agent.get("owner_user_id")
    return {
        "kind": "agent",
        "person": None,
        "agent": {"id": agent["id"], "name": agent.get("name") or ""},
        "accountable": person_ref(owner.get("email"), owner_id, owner.get("name")),
    }


def holder_ref(holder_kind: str, holder_id: str) -> dict[str, Any] | None:
    users = users_repo()
    if holder_kind == "person":
        user = users.get_by_id(holder_id)
        if user is None or not is_person(user) or user.get("deactivated_at") is not None:
            return None
        return _named(_person_holder(holder_id, user))
    if holder_kind == "agent":
        agent = agents_repo().get_by_id(holder_id)
        if agent is None or agent.get("deleted_at") is not None:
            return None
        owner = users.get_by_id(agent.get("owner_user_id") or "") or {}
        return _named(_agent_holder(agent, owner))
    return None


def _named(holder: dict[str, Any]) -> dict[str, Any]:
    with_directory_names([holder["person"], holder["accountable"]])
    return holder


def _is_holder(
    row: dict[str, Any],
    caller_id: str,
    agent_owners: dict[str, str | None],
    own_agents: Collection[str] | None = None,
) -> bool:
    if row.get("holder_kind") == "person":
        return row.get("holder_id") == caller_id
    holder_id = row.get("holder_id") or ""
    if own_agents is not None and holder_id not in own_agents:
        return False
    return bool(caller_id) and agent_owners.get(holder_id) == caller_id


def may_see(
    row: dict[str, Any],
    caller_id: str,
    *,
    visible_agents: set[str],
    agent_owners: dict[str, str | None] | None = None,
    hidden: dict[str, str] | None = None,
    own_agents: Collection[str] | None = None,
) -> bool:
    owners = agent_owners or {}
    if _is_holder(row, caller_id, owners, own_agents):
        return True
    if row.get("state") in HOLDER_ONLY_STATES:
        return False
    if row.get("holder_kind") == "agent":
        return row.get("holder_id") in visible_agents
    if row.get("holder_kind") == "person":
        return not is_hidden({"user_id": row.get("holder_id")}, hidden or {})
    return False


def outputs(
    rows: list[dict[str, Any]], caller_id: str, own_agents: Collection[str] | None = None
) -> list[dict[str, Any]]:
    if not rows:
        return []
    agent_ids = sorted({r["holder_id"] for r in rows if r.get("holder_kind") == "agent"})
    agents = agents_repo().get_by_ids(agent_ids) if agent_ids else {}
    live_agents = {aid: a for aid, a in agents.items() if a.get("deleted_at") is None}
    user_ids = sorted(
        {r["holder_id"] for r in rows if r.get("holder_kind") == "person"}
        | {a["owner_user_id"] for a in live_agents.values() if a.get("owner_user_id")}
    )
    users = users_repo().get_info_by_ids(user_ids) if user_ids else {}
    owners = {aid: a.get("owner_user_id") for aid, a in live_agents.items()}
    since = datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)
    confirmations = capability_evidence_repo().confirmations([r["id"] for r in rows], since)
    mine_topics = {r["topic_id"] for r in rows if r.get("topic_id") and _is_holder(r, caller_id, owners, own_agents)}
    topic_names: dict[str, str | None] = {}
    if mine_topics:
        topic_names = {
            n["id"]: n.get("name") for n in session_taxonomy_repo().nodes(level="topic") if n["id"] in mine_topics
        }
    out: list[dict[str, Any]] = []
    for r in rows:
        holder: dict[str, Any] | None = None
        if r.get("holder_kind") == "person":
            info = users.get(r["holder_id"])
            if info is not None and info.get("active") is not False:
                holder = _person_holder(r["holder_id"], info)
        elif r.get("holder_kind") == "agent":
            agent = live_agents.get(r["holder_id"])
            if agent is not None:
                holder = _agent_holder(agent, users.get(agent.get("owner_user_id") or "") or {})
        if holder is None:
            continue
        mine = _is_holder(r, caller_id, owners, own_agents)
        found = confirmations.get(r["id"]) or {}
        topic_id = r.get("topic_id")
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "description": r.get("description"),
                "state": r["state"],
                "holder": holder,
                "topic": {"id": topic_id, "name": topic_names.get(topic_id)} if mine and topic_id else None,
                "confirmations": int(found.get("confirmations") or 0),
                "kinds": list(found.get("kinds") or []) if mine else [],
                "last_evidence_at": r.get("last_evidence_at"),
                "holder_agreed_at": r.get("confirmed_by_holder_at"),
                "mine": mine,
            }
        )
    with_directory_names(ref for item in out for ref in (item["holder"]["person"], item["holder"]["accountable"]))
    return out


def _age_days(moment: datetime | None, now: datetime) -> float | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (now - moment).total_seconds() / 86400


def recompute(capability_id: str) -> dict[str, Any] | None:
    repo = capabilities_repo()
    row = repo.get(capability_id)
    if row is None:
        return None
    state = row["state"]
    if state not in _STATE_RANK:
        return row
    config = settings()
    stale_after = config["stale_after_days"]
    now = datetime.now(UTC)
    window = max(config["lookback_days"], 2 * stale_after)
    found = (
        capability_evidence_repo().confirmations([capability_id], now - timedelta(days=window)).get(capability_id) or {}
    )
    last = found.get("last_evidence_at")
    confirmed = bool(row.get("confirmed_by_holder_at")) and int(found.get("confirmations") or 0) > 0
    age = _age_days(last or row.get("confirmed_by_holder_at"), now)
    if age is not None and age > 2 * stale_after and state == "stale":
        new_state = "retired"
    elif age is not None and age > stale_after:
        new_state = "stale"
    elif confirmed:
        new_state = "confirmed"
    elif state in ("stale", "confirmed"):
        new_state = "declared"
    else:
        new_state = state
    if new_state == state and last == row.get("last_evidence_at"):
        return row
    updated = repo.update(capability_id, expect_states=(state,), state=new_state, last_evidence_at=last)
    return updated if updated is not None else repo.get(capability_id)


def rank_key(out: dict[str, Any]) -> tuple[int, int, float, str, str]:
    last = out.get("last_evidence_at")
    stamp = -last.timestamp() if isinstance(last, datetime) else 0.0
    return (
        _STATE_RANK.get(out.get("state") or "", len(_STATE_RANK)),
        -int(out.get("confirmations") or 0),
        stamp,
        (out.get("name") or "").casefold(),
        out.get("id") or "",
    )


SHOWN_PER_HOLDER = 5


def _ranked(outs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(outs, key=rank_key)


def matches(out: dict[str, Any], wanted: list[str]) -> bool:
    if not wanted:
        return True
    parts = [out.get("name") or "", out.get("description") or ""]
    topic = out.get("topic") or {}
    if topic.get("name"):
        parts.append(topic["name"])
    folded = fold(" ".join(parts))
    return all(term in folded for term in wanted)


def holds_term(out: dict[str, Any], wanted: list[str]) -> bool:
    if not wanted:
        return False
    folded = fold(f"{out.get('name') or ''} {out.get('description') or ''}")
    return any(term in folded for term in wanted)


def _distance(path: list[str] | None, own: list[str] | None) -> int:
    if not path or not own:
        return 2
    if path == own:
        return 0
    if path == own[:-1] or path[:-1] == own[:-1]:
        return 1
    return 2


def _owners(rows: list[dict[str, Any]], visible: set[str]) -> dict[str, str | None]:
    ids = sorted({r["holder_id"] for r in rows if r.get("holder_kind") == "agent" and r["holder_id"] in visible})
    agents = agents_repo().get_by_ids(ids) if ids else {}
    return {aid: a.get("owner_user_id") for aid, a in agents.items() if a.get("deleted_at") is None}


def find(
    caller: dict[str, Any],
    *,
    q: str,
    person: str | None,
    agent_id: str | None,
    limit: int,
    offset: int,
    visible_agents: set[str] | None = None,
    own_agents: Collection[str] | None = None,
) -> dict[str, Any]:
    caller_id = str(caller.get("id") or "")
    response: dict[str, Any] = {"items": [], "total": 0, "limit": limit, "offset": offset}
    visible = visible_agent_ids(caller_id) if visible_agents is None else set(visible_agents)
    rows = capabilities_repo().active_rows()
    if person:
        account = users_repo().get_by_email(normalize_email(person) or "")
        if account is None:
            return response
        rows = [r for r in rows if r["holder_kind"] == "person" and r["holder_id"] == account["id"]]
    if agent_id:
        rows = [r for r in rows if r["holder_kind"] == "agent" and r["holder_id"] == agent_id]
    owners = _owners(rows, visible)
    hidden = hidden_people()
    seen = [
        r
        for r in rows
        if may_see(r, caller_id, visible_agents=visible, agent_owners=owners, hidden=hidden, own_agents=own_agents)
    ]
    wanted = terms(q)
    found = [o for o in outputs(seen, caller_id, own_agents) if matches(o, wanted)]
    candidates = [o["holder"]["accountable"].get("email") for o in found] + [caller.get("email")]
    emails = sorted({e for e in (normalize_email(c) for c in candidates) if e})
    paths = placed_units(directory_repo().attributes_by_email(emails), emails) if emails else {}
    own = paths.get(normalize_email(caller.get("email")) or "")

    def order(out: dict[str, Any]) -> tuple[Any, ...]:
        key = rank_key(out)
        path = paths.get(normalize_email(out["holder"]["accountable"].get("email")) or "")
        return (*key[:3], _distance(path, own), *key[3:])

    found.sort(key=order)
    response["total"] = len(found)
    response["items"] = found[offset : offset + limit]
    return response


def visible_rows(rows: list[dict[str, Any]], caller_id: str) -> list[dict[str, Any]]:
    if not rows:
        return []
    visible = visible_agent_ids(caller_id)
    owners = _owners(rows, visible)
    hidden = hidden_people()
    return [r for r in rows if may_see(r, caller_id, visible_agents=visible, agent_owners=owners, hidden=hidden)]


def listed_for(
    holders: list[tuple[str, str]], caller_id: str, shown: int | None = SHOWN_PER_HOLDER
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    found = capabilities_repo().for_holders(holders, LISTED_STATES)
    rows = [r for group in found.values() for r in group]
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for out in outputs(rows, caller_id):
        holder = out["holder"]
        key = ("agent", holder["agent"]["id"]) if holder["kind"] == "agent" else ("person", holder["person"]["user_id"])
        grouped.setdefault(key, []).append(out)
    return {key: _ranked(outs)[:shown] for key, outs in grouped.items()}


def for_person_card(user_id: str, caller_id: str) -> list[dict[str, Any]]:
    states = (*LISTED_STATES, "proposed") if user_id == caller_id else LISTED_STATES
    rows = capabilities_repo().for_holders([("person", user_id)], states).get(("person", user_id)) or []
    return _ranked(outputs(rows, caller_id))


def for_agent(agent_id: str, caller_id: str) -> list[dict[str, Any]]:
    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        return []
    states = (*LISTED_STATES, "proposed") if agent.get("owner_user_id") == caller_id else LISTED_STATES
    rows = capabilities_repo().for_holders([("agent", agent_id)], states).get(("agent", agent_id)) or []
    return _ranked(outputs(rows, caller_id))
