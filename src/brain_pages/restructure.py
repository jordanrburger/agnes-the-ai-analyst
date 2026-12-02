from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from src.brain_pages.assign import GENERAL_AREA, MIN_TOPICS_FOR_AREA, RESTRUCTURE_KINDS, assign_items
from src.brain_pages.naming import Ref, humanize, parse_ref, tag_of

logger = logging.getLogger(__name__)

FAILED = "failed"


def _valid(kind: Any, sources: list[Ref | None], targets: list[Ref | None], current: set[Ref]) -> bool:
    if kind not in RESTRUCTURE_KINDS or not sources or not targets:
        return False
    if any(s is None or s not in current for s in sources) or any(t is None for t in targets):
        return False
    if kind == "split":
        return len(sources) == 1 and len(set(targets) - set(sources)) >= 1 and len(targets) >= 2
    if set(sources) & set(targets):
        return False
    return len(targets) == 1 and (kind == "merge" or len(sources) == 1)


def _parked(target: Ref | None, current: set[Ref], planned: dict[Ref, str]) -> Ref | None:
    if target is None or target[0] == GENERAL_AREA or MIN_TOPICS_FOR_AREA <= 1:
        return target
    if any(area == target[0] for area, _ in current):
        return target
    return (GENERAL_AREA, target[1]) if target[0] in planned.values() else target


def apply_restructure(
    row: dict,
    logical: dict[str, Ref],
    items: dict[str, dict],
    carry: dict[Ref, Ref],
    extractor: Any,
    planned: dict[Ref, str] | None = None,
) -> dict | None:
    planned = planned if planned is not None else {}
    current = set(logical.values())
    aliases = {(area, ref[1]): ref for ref, area in planned.items() if ref in current}
    sources = [parse_ref(x) for x in row.get("from") or []]
    sources = [s if s is None or s in current else aliases.get(s, s) for s in sources]
    asked = [parse_ref(x) for x in row.get("to") or []]
    targets = [_parked(t, current, planned) for t in asked]
    kind = row.get("kind")
    if not _valid(kind, sources, targets, current):
        logger.warning("brain pages: ignored restructure %s", row)
        return None
    froms = [s for s in sources if s is not None]
    tos = [t for t in targets if t is not None]
    for wanted, target in zip(asked, targets):
        if wanted is not None and target is not None and wanted != target:
            planned[target] = wanted[0]
    moved = sorted(i for i, ref in logical.items() if ref in froms)
    if kind == "split":
        split = _split([items[i] for i in moved], froms[0], tos, extractor)
        if split is None:
            return {"kind": kind, "reason": str(row.get("reason") or ""), "items": [], FAILED: True}
        logical.update(split)
    else:
        logical.update({i: tos[0] for i in moved})
    for target in tos:
        carry.setdefault(target, froms[0])
    return {"kind": kind, "reason": str(row.get("reason") or ""), "items": moved}


def _split(moved: list[dict], source: Ref, targets: list[Ref], extractor: Any) -> dict[str, Ref] | None:
    structure = [
        {"area": a, "area_title": humanize(a), "topic": t, "topic_title": humanize(t), "items": 1} for a, t in targets
    ]
    request = f"Split {source[0]}/{source[1]} into {', '.join(f'{a}/{t}' for a, t in targets)}."
    result = assign_items(moved, existing={}, structure=structure, structure_requests=[request], extractor=extractor)
    if result.failed:
        return None
    fallback = source if source in targets else targets[0]
    return {
        item["id"]: result.assigned[item["id"]] if result.assigned.get(item["id"]) in targets else fallback
        for item in moved
    }


def record_restructure(
    repo: Any, applied: dict, before: dict[str, str], final: dict[str, str], requested_by: str | None = None
) -> bool:
    topics = {t["id"]: t for t in repo.topics()}

    def same_audience(item_id: str) -> bool:
        old, new = topics.get(before[item_id]), topics.get(final.get(item_id) or "")
        return old is not None and new is not None and tag_of(old["area_slug"]) == tag_of(new["area_slug"])

    previous = {
        i: before[i] for i in applied["items"] if i in before and before[i] != final.get(i) and same_audience(i)
    }
    to_ids = sorted({final[i] for i in applied["items"] if i in final})
    if not previous or not to_ids:
        return False
    from_ids = sorted(set(previous.values()))
    for old in from_ids:
        tag = tag_of(topics[old]["area_slug"]) if old in topics else ""
        target = next((t for t in to_ids if tag_of(topics[t]["area_slug"]) == tag), None)
        if target and old not in final.values():
            repo.set_topic_moved(old, target)
    repo.record_restructure(
        kind=applied["kind"],
        from_ids=from_ids,
        to_ids=to_ids,
        reason=applied["reason"],
        previous=previous,
        requested_by_thread_id=requested_by,
    )
    return True


def revert_hook(restructure_id: str) -> Callable[[Any], dict | None]:
    def apply(repo: Any) -> dict | None:
        row = repo.restructure(restructure_id)
        if row is None:
            return {"skipped": "restructure_not_found"}
        if not repo.mark_reverted(restructure_id):
            return {"skipped": "already_reverted"}
        topics = {t["id"]: t for t in repo.topics()}
        for item_id, topic_id in sorted((row.get("previous") or {}).items()):
            if topic_id in topics:
                repo.assign(item_id, topic_id, item_id)
        for old in row["from_ids"]:
            if old in topics:
                repo.set_topic_moved(old, None)
        still = {a["topic_id"] for a in repo.assignments()}
        for new in row["to_ids"]:
            if new not in topics or new in still:
                continue
            tag = tag_of(topics[new]["area_slug"])
            back = next((o for o in row["from_ids"] if o in topics and tag_of(topics[o]["area_slug"]) == tag), None)
            repo.set_topic_moved(new, back)
        return None

    return apply
