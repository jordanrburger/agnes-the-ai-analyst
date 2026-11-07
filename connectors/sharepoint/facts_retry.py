from __future__ import annotations

from collections.abc import Callable, Sequence

from connectors.sharepoint.facts_quotes import fact_identity


def failed_identities(failures: Sequence[tuple[dict, str]]) -> list[str]:
    return sorted({fact_identity(fact) for fact, _ in failures})


def merge_retry_facts(
    nodes: list[dict],
    edges: list[dict],
    retry_facts: Sequence[dict],
    failed: Sequence[str],
    *,
    passes_gate: Callable[[dict], bool],
    listed: Sequence[dict] = (),
) -> tuple[list[dict], list[dict], int]:
    kept = {fact_identity(fact) for fact in [*nodes, *edges]}
    wanted = set(failed)
    recovered: set[str] = set()
    for fact in retry_facts:
        if not passes_gate(fact):
            continue
        identity = fact_identity(fact)
        if identity in wanted:
            recovered.add(identity)
        if identity in kept:
            continue
        kept.add(identity)
        (edges if "src" in fact and "dst" in fact else nodes).append(fact)
    for fact in listed:
        identity = fact_identity(fact)
        if identity in kept or not passes_gate(fact):
            continue
        kept.add(identity)
        recovered.add(identity)
        (edges if "src" in fact and "dst" in fact else nodes).append(fact)
    return nodes, edges, len(wanted - recovered)
