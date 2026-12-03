from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.instance_mirror.entities import ROOTS, WIRE_VERSION, child, root
from src.instance_mirror.wire import Encoder

MAX_ROWS = 500
MAX_CHILD_ROWS = 2000
MAX_IDS = 2000
MAX_ROOT_IDS = 50
FILTERS = ("since",)

BRAIN_SWITCHES = (
    "session_analysis",
    "corporate_memory_v2",
    "personal_memory_capture",
    "brain_autopilot",
    "brain_fast_path",
    "brain_pages",
)


def _repo() -> Any:
    from src.repositories import instance_mirror_repo

    return instance_mirror_repo()


def _strict() -> bool:
    from app.auth.session_sensitivity import sensitivity_on

    return bool(sensitivity_on())


def _switches() -> dict[str, bool]:
    from app.switches import switch_value

    states: dict[str, bool] = {}
    for name in BRAIN_SWITCHES:
        try:
            states[name] = bool(switch_value(name))
        except Exception:  # noqa: BLE001
            continue
    return states


def manifest() -> dict[str, Any]:
    from app.instance_config import get_instance_id
    from src.session_analysis.record import facets_prompt_version

    repo = _repo()
    strict = _strict()
    return {
        "wire": WIRE_VERSION,
        "instance_id": get_instance_id(),
        "facets_prompt_version": facets_prompt_version(knowledge_signals=True, personal_signals=True),
        "switches": _switches(),
        "filters": list(FILTERS),
        "entities": [
            {
                "name": entity.name,
                "part": entity.part,
                "page_size": entity.page_size,
                "children": [c.name for c in entity.children],
                "eligible": repo.eligible_count(entity, strict=strict),
            }
            for entity in ROOTS
        ],
    }


def rows_page(
    entity: str,
    after_at: str | None,
    after_key: str | None,
    limit: int,
    ids: Sequence[str] | None = None,
    since: str | None = None,
) -> dict[str, Any]:
    spec = root(entity)
    wanted = [str(value) for value in ids][:MAX_ROOT_IDS] if ids is not None else None
    size = MAX_ROOT_IDS if wanted is not None else max(1, min(limit, spec.page_size, MAX_ROWS))
    rows = _repo().export_roots(spec, after_at, after_key, size, strict=_strict(), ids=wanted, since=since)
    cursors = [(row.pop("_mirror_cursor"), str(row[spec.key])) for row in rows]
    encoder = Encoder(_repo())
    encoded = encoder.encode(rows, spec.refs)
    last = cursors[-1] if cursors else None
    return {
        "wire": WIRE_VERSION,
        "entity": spec.name,
        "rows": encoded,
        "refs": encoder.side_tables(),
        "next": {"at": last[0], "key": last[1]} if last else None,
    }


def child_page(
    entity: str,
    child_name: str,
    root_ids: Sequence[str],
    after: Sequence[str] | None,
    limit: int,
    since: str | None = None,
) -> dict[str, Any]:
    spec = root(entity)
    sub = child(entity, child_name)
    ids = [str(value) for value in root_ids][:MAX_ROOT_IDS]
    size = max(1, min(limit, MAX_CHILD_ROWS))
    rows = _repo().export_children(spec, sub, ids, after, size, strict=_strict(), since=since)
    width = 1 + len(sub.key)
    positions = []
    for row in rows:
        positions.append([row.pop(f"_mirror_k{index}") for index in range(width)])
        row["_mirror_root"] = positions[-1][0]
    encoder = Encoder(_repo())
    encoded = encoder.encode(rows, sub.refs)
    return {
        "wire": WIRE_VERSION,
        "entity": spec.name,
        "child": sub.name,
        "rows": encoded,
        "refs": encoder.side_tables(),
        "next": positions[-1] if len(rows) == size else None,
    }


def eligible_page(entity: str, after: str | None, limit: int, since: str | None = None) -> dict[str, Any]:
    spec = root(entity)
    size = max(1, min(limit, MAX_IDS))
    ids = _repo().eligible_ids(spec, after, size, strict=_strict(), since=since)
    return {"wire": WIRE_VERSION, "entity": spec.name, "ids": ids, "next": ids[-1] if len(ids) == size else None}


def eligible_children_page(
    entity: str, child_name: str, root_ids: Sequence[str], since: str | None = None
) -> dict[str, Any]:
    spec = root(entity)
    sub = child(entity, child_name)
    ids = [str(value) for value in root_ids][:MAX_ROOT_IDS]
    pairs = _repo().eligible_child_ids(spec, sub, ids, strict=_strict(), since=since)
    return {
        "wire": WIRE_VERSION,
        "entity": spec.name,
        "child": sub.name,
        "ids": [child_id for _, child_id in pairs],
        "roots": [root_id for root_id, _ in pairs],
        "next": None,
    }
