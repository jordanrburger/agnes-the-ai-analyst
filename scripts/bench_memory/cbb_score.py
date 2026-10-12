from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

from scripts.bench_memory.cbb_corpus import SCORED_ROUTES, Tier

APPLIED = "applied"
APPLYING_ACTIONS = frozenset({"create", "update", "resolve_conflict"})
INGEST_STAGES = ("signal", "proposal", "approved")


def scored_lessons(tier: Tier) -> list[str]:
    return sorted(lesson_id for lesson_id, lesson in tier.lessons.items() if lesson.route in SCORED_ROUTES)


def lesson_threads(tier: Tier, lesson_id: str) -> list[str]:
    return [str(ref["id"]) for ref in tier.lessons[lesson_id].conversations]


def approved_proposals(
    proposals: Sequence[Mapping], matches: Mapping[str, str | None], lesson_id: str
) -> list[Mapping]:
    return [
        p
        for p in proposals
        if matches.get(p["id"]) == lesson_id and p.get("status") == APPLIED and p.get("action") in APPLYING_ACTIONS
    ]


def ingest_funnel(
    tier: Tier,
    signal_matches: Mapping[str, str | None],
    matches: Mapping[str, str | None],
    proposals: Sequence[Mapping],
    domain_ids: Mapping[str, str],
    proposed_domains: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, dict]:
    signalled = {lesson for lesson in signal_matches.values() if lesson}
    proposed = Counter(lesson for lesson in matches.values() if lesson)
    out: dict[str, dict] = {}
    for lesson_id in scored_lessons(tier):
        lesson = tier.lessons[lesson_id]
        applied = approved_proposals(proposals, matches, lesson_id)
        mine = [p for p in proposals if matches.get(p["id"]) == lesson_id]
        wanted_domain = domain_ids.get(lesson.audience)
        out[lesson_id] = {
            "audience": lesson.audience,
            "signal": lesson_id in signalled,
            "proposal": proposed[lesson_id] > 0,
            "approved": bool(applied),
            "proposals": proposed[lesson_id],
            "actions": sorted({str(p.get("action")) for p in mine}),
            "agent_domain_right": (
                any(
                    list((proposed_domains or {}).get(p["id"], p.get("domain_ids") or [])) == [wanted_domain]
                    for p in mine
                )
                if wanted_domain
                else None
            ),
        }
    return out


def first_failed(row: Mapping, stages: Sequence[str]) -> str | None:
    return next((stage for stage in stages if not row.get(stage)), None)


def stage_counts(funnel: Mapping[str, Mapping], stages: Sequence[str]) -> dict[str, int]:
    return {stage: sum(1 for row in funnel.values() if row.get(stage)) for stage in stages}
