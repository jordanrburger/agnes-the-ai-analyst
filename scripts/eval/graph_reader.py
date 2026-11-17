from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa

from scripts.eval.extraction_score import _slug, entity_forms

RESOLVER_ACTOR = "system:graph-resolver"


def read_graph(dsn: str) -> dict[str, Any]:
    engine = sa.create_engine(dsn)
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            aliases = {
                str(k): str(f) for k, f in conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases"))
            }
            merges = Counter(
                str(by)
                for (by,) in conn.execute(
                    sa.text("SELECT applied_by FROM graph_merge_log WHERE applied_by LIKE :actor"),
                    {"actor": f"{RESOLVER_ACTOR}%"},
                )
            )
            review = conn.execute(sa.text("SELECT count(*) FROM edges WHERE type = 'possible_duplicate_of'")).scalar()
    finally:
        engine.dispose()
    return {"aliases": aliases, "resolver_merges": dict(sorted(merges.items())), "duplicate_review_edges": review}


def mixed_nodes(facts: Iterable[Mapping[str, Any]], aliases: Mapping[str, str]) -> list[dict[str, Any]]:
    by_form: dict[tuple[str, str], set[str]] = defaultdict(set)
    for entity, forms in entity_forms(facts).items():
        for form in forms:
            by_form[(entity.split(":", 1)[0], form)].add(entity)
    held: dict[str, list[str]] = defaultdict(list)
    for natural_key, fact_id in aliases.items():
        held[fact_id].append(natural_key)
    out: list[dict[str, Any]] = []
    for fact_id, keys in sorted(held.items()):
        if len(keys) < 2:
            continue
        candidates = [by_form.get((key.split(":", 1)[0], _slug(key)), set()) for key in keys]
        named = [c for c in candidates if c]
        if len(named) > 1 and not set.intersection(*named):
            out.append({"node": fact_id, "aliases": sorted(keys), "entities": sorted(set().union(*named))})
    return out
