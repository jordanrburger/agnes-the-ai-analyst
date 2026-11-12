from __future__ import annotations

import logging
import queue
import threading
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Literal

from pydantic import BaseModel

from app.agent_avatar import (
    ACCESSORIES,
    BUILTIN_LOOKS,
    GLASS_COLORS,
    GLASS_SHAPES,
    ROLES,
    glass_colour,
    glass_shape,
    keyword_role,
    purpose_basis,
    row_role,
)

logger = logging.getLogger(__name__)

LOOKS_VERSION = 1
_SNAPSHOT_FIELDS = ("id", "name", "role", "description", "system_prompt", "plugins", "knowledge")
_AI_BACKLOG = 64
_ROLE_CACHE_SIZE = 4096

_ai_queue: queue.Queue[tuple[dict[str, Any], str]] = queue.Queue(maxsize=_AI_BACKLOG)
_ai_workers: list[threading.Thread] = []
_in_flight: set[tuple[str, str]] = set()
_in_flight_lock = threading.Lock()
_role_cache: dict[str, str] = {}


class AgentAvatarLook(BaseModel):
    colour: str
    accessory: str
    shape: str
    source: Literal["auto", "ai", "owner", "builtin"]


def avatars_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_glass_avatars"))


def looks_editable() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _repo():
    from src.repositories import RequiresPostgresBackend, agent_avatars_repo, use_pg

    if not use_pg():
        return None
    try:
        return agent_avatars_repo()
    except RequiresPostgresBackend:
        return None


def _stored_looks(agent_ids: list[str]) -> dict[str, dict[str, Any]] | None:
    repo = _repo()
    if repo is None:
        return None
    try:
        return repo.get_many(agent_ids) if agent_ids else {}
    except Exception:
        logger.warning("agent avatars: stored looks unavailable", exc_info=True)
        return None


def _usable(stored: Mapping[str, Any], basis: str) -> bool:
    if stored.get("colour") not in GLASS_COLORS or stored.get("accessory") not in ACCESSORIES:
        return False
    return stored.get("source") == "owner" or stored.get("basis") == basis


def _shape_of(stored: Mapping[str, Any] | None, agent_id: str) -> str:
    shape = (stored or {}).get("shape")
    return shape if shape in GLASS_SHAPES else glass_shape(agent_id)


def _role_for(row: Mapping[str, Any], basis: str) -> str:
    role = _role_cache.get(basis)
    if role is None:
        role = row_role(row)
        if len(_role_cache) >= _ROLE_CACHE_SIZE:
            _role_cache.clear()
        _role_cache[basis] = role
    return role


def _pick_colour(
    preferred: str,
    accessory: str,
    shape: str,
    taken: set[tuple[str, str]],
    counts: Counter[str],
    instance: Counter[tuple[str, str]],
) -> str:
    start = GLASS_COLORS.index(preferred)
    return min(
        GLASS_COLORS,
        key=lambda colour: (
            (colour, shape) in taken,
            counts[colour],
            instance[(accessory, colour)],
            (GLASS_COLORS.index(colour) - start) % len(GLASS_COLORS),
        ),
    )


def _ai_worker() -> None:
    while True:
        snapshot, basis = _ai_queue.get()
        try:
            _refine_with_ai(snapshot, basis)
        finally:
            _ai_queue.task_done()


def _enqueue_ai(row: Mapping[str, Any], basis: str) -> None:
    key = (str(row["id"]), basis)
    with _in_flight_lock:
        if key in _in_flight:
            return
        if not _ai_workers:
            for index in range(2):
                worker = threading.Thread(target=_ai_worker, name=f"agent-avatar-ai-{index}", daemon=True)
                worker.start()
                _ai_workers.append(worker)
        _in_flight.add(key)
    try:
        _ai_queue.put_nowait(({field: row.get(field) for field in _SNAPSHOT_FIELDS}, basis))
    except queue.Full:
        with _in_flight_lock:
            _in_flight.discard(key)


def _refine_with_ai(snapshot: dict[str, Any], basis: str) -> None:
    agent_id = str(snapshot["id"])
    try:
        from app.agent_avatar_ai import infer_role

        role = infer_role(snapshot)
        repo = _repo()
        if role is None or repo is None:
            return
        current = repo.get_many([agent_id]).get(agent_id)
        if not current or current.get("source") == "owner" or current.get("basis") != basis:
            return
        repo.upsert(
            agent_id,
            colour=current["colour"],
            accessory=ROLES[role],
            shape=_shape_of(current, agent_id),
            role=role,
            source="ai",
            basis=basis,
        )
    except Exception:
        logger.warning("agent avatars: model refinement failed for %s", agent_id, exc_info=True)
    finally:
        with _in_flight_lock:
            _in_flight.discard((agent_id, basis))


def _owner_peers(owners: set[str]) -> dict[str, list[dict[str, Any]]]:
    from src.repositories import agents_repo

    repo = agents_repo()
    peers: dict[str, list[dict[str, Any]]] = {}
    for owner in owners:
        try:
            peers[owner] = [r for r in repo.list_for_user(owner) if not r.get("is_default")]
        except Exception:
            logger.warning("agent avatars: could not list the agents of %s", owner, exc_info=True)
            peers[owner] = []
    return peers


def looks_for_agents(
    rows: Iterable[Mapping[str, Any]],
    *,
    allow_ai: bool = True,
    writer: str | None = None,
    prefer: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, dict[str, str]]:
    named = sorted((r for r in rows if r.get("id") and not r.get("is_default")), key=lambda r: str(r["id"]))
    if not named:
        return {}
    bases = {str(r["id"]): purpose_basis(r) for r in named}
    stored = _stored_looks(list(bases))
    if stored is None:
        return {
            str(r["id"]): {
                "colour": glass_colour(str(r["id"])),
                "accessory": ROLES[_role_for(r, bases[str(r["id"])])],
                "shape": glass_shape(str(r["id"])),
                "source": "auto",
            }
            for r in named
        }

    resolved: dict[str, dict[str, str]] = {}
    pending: list[Mapping[str, Any]] = []
    for row in named:
        agent_id = str(row["id"])
        current = stored.get(agent_id)
        if current is not None and _usable(current, bases[agent_id]):
            resolved[agent_id] = {
                "colour": current["colour"],
                "accessory": current["accessory"],
                "shape": _shape_of(current, agent_id),
                "source": current["source"],
            }
        else:
            pending.append(row)
    if not pending:
        return resolved

    owners = {str(r.get("owner_user_id") or "") for r in pending}
    peers = _owner_peers({o for o in owners if o})
    peer_ids = [str(p["id"]) for rows_ in peers.values() for p in rows_ if str(p["id"]) not in stored]
    peer_stored = {**(_stored_looks(peer_ids) or {}), **stored}
    taken: dict[str, set[tuple[str, str]]] = {owner: set() for owner in owners}
    counts: dict[str, Counter[str]] = {owner: Counter() for owner in owners}
    pending_ids = {str(r["id"]) for r in pending}
    for owner, rows_ in peers.items():
        for peer in rows_:
            look = resolved.get(str(peer["id"])) or (
                None if str(peer["id"]) in pending_ids else peer_stored.get(str(peer["id"]))
            )
            if look and look.get("colour") in GLASS_COLORS:
                taken[owner].add((look["colour"], _shape_of(look, str(peer["id"]))))
                counts[owner][look["colour"]] += 1
    instance: Counter[tuple[str, str]] = Counter()
    repo = _repo()
    try:
        instance.update(repo.colour_counts() if repo is not None else {})
    except Exception:
        logger.warning("agent avatars: colour counts unavailable", exc_info=True)

    for row in pending:
        agent_id = str(row["id"])
        basis = bases[agent_id]
        owner = str(row.get("owner_user_id") or "")
        hint = (prefer or {}).get(agent_id) or {}
        role = _role_for(row, basis)
        accessory = hint.get("accessory") if hint.get("accessory") in ACCESSORIES else ROLES[role]
        previous = stored.get(agent_id)
        shape = (
            hint["shape"] if previous is None and hint.get("shape") in GLASS_SHAPES else _shape_of(previous, agent_id)
        )
        if previous and previous.get("colour") in GLASS_COLORS:
            colour = previous["colour"]
        else:
            seed_colour = hint.get("colour") if hint.get("colour") in GLASS_COLORS else glass_colour(agent_id)
            colour = _pick_colour(seed_colour, accessory, shape, taken[owner], counts[owner], instance)
        taken[owner].add((colour, shape))
        counts[owner][colour] += 1
        instance[(accessory, colour)] += 1
        resolved[agent_id] = {"colour": colour, "accessory": accessory, "shape": shape, "source": "auto"}
        if writer is None or repo is None:
            continue
        try:
            repo.upsert(
                agent_id, colour=colour, accessory=accessory, shape=shape, role=role, source="auto", basis=basis
            )
        except Exception:
            logger.warning("agent avatars: could not store the look of %s", agent_id, exc_info=True)
            continue
        if allow_ai and writer == owner and avatars_enabled():
            from src.db_pg import after_commit

            after_commit(lambda row=row, basis=basis: _enqueue_ai(row, basis))
    return resolved


def look_for_agent(
    row: Mapping[str, Any],
    *,
    allow_ai: bool = True,
    writer: str | None = None,
    prefer: Mapping[str, str] | None = None,
) -> dict[str, str] | None:
    if row.get("is_default") or not row.get("id"):
        return None
    agent_id = str(row["id"])
    hints = {agent_id: prefer} if prefer else None
    return looks_for_agents([row], allow_ai=allow_ai, writer=writer, prefer=hints).get(agent_id)


def keyword_look(
    seed: str,
    *,
    name: Any = None,
    role: Any = None,
    description: Any = None,
    instructions: Any = None,
    extras: Any = None,
) -> dict[str, str]:
    return {
        "colour": glass_colour(seed),
        "accessory": ROLES[keyword_role(name, role, description, instructions, extras)],
        "shape": glass_shape(seed),
        "source": "auto",
    }


def builtin_looks() -> dict[str, dict[str, str]]:
    return {
        key: {"colour": colour, "accessory": accessory, "shape": shape, "source": "builtin"}
        for key, (colour, accessory, shape) in BUILTIN_LOOKS.items()
    }


def visible_agent_rows(user: Mapping[str, Any]) -> list[dict[str, Any]]:
    from app.api.agents_builder_shared import _granted_agent_ids
    from src.repositories import agents_repo

    uid = str(user["id"])
    repo = agents_repo()
    rows = list(repo.list_for_user(uid))
    seen = {r["id"] for r in rows}
    granted = [a for a in _granted_agent_ids(uid) if a not in seen]
    for row in repo.get_by_ids(granted).values():
        if row.get("deleted_at") is None and row.get("status") != "scratch":
            rows.append(row)
    return rows


def looks_for_user(user: Mapping[str, Any], *, write: bool = True) -> dict[str, dict[str, str]]:
    looks = looks_for_agents(visible_agent_rows(user), writer=str(user["id"]) if write else None)
    return {**looks, **builtin_looks()}


def looks_payload(looks: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    return {
        "v": LOOKS_VERSION,
        "edit": looks_editable(),
        "looks": {
            agent_id: [look["colour"], look["accessory"], look.get("shape") or glass_shape(agent_id)]
            for agent_id, look in looks.items()
        },
    }


def looks_payload_for_user(user: Mapping[str, Any], *, write: bool = True) -> dict[str, Any]:
    return looks_payload(looks_for_user(user, write=write))
