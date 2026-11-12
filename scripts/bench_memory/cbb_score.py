from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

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


ANSWER_STAGES = ("signal", "proposal", "approved", "reached", "used")
JUDGE_PURPOSE = "cbb_answer_judge"
JUDGE_SYSTEM = (
    "You grade one answer an assistant gave an employee of a company. You are given the question, the company fact "
    "a right answer rests on, phrases a right answer usually contains, phrases it must not contain, and the answer. "
    "It is correct when it gives or correctly applies the company fact; wording may differ and extra data is fine. "
    "It is wrong when it contradicts the fact, uses a different rule, applies general practice that differs from "
    "the fact, or does not answer with the fact (for example it says it does not know or cannot access the data and "
    "never states the fact)."
)
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"correct": {"type": "boolean"}, "reasoning": {"type": "string"}},
    "required": ["correct", "reasoning"],
    "additionalProperties": False,
}
_SPACE = re.compile(r"\s+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"\+?\d[\d ().-]{6,}\d")
REMEMBER = "remember"


def normalize(text: str) -> str:
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text or "").casefold()).strip()


def literal_hits(answer: str, phrases: Sequence[str]) -> list[str]:
    haystack = normalize(answer)
    return [p for p in phrases if normalize(p) and normalize(p) in haystack]


def judge_answer(extractor: Any, *, question: str, statement: str, expect: Mapping, answer: str) -> dict:
    from src.observability.llm_context import llm_context

    claim = f"EXPECTED CLAIM:\n{expect['must_state']}\n\n" if expect.get("must_state") else ""
    prompt = (
        f"QUESTION:\n{question}\n\nCOMPANY FACT:\n{statement}\n\n{claim}"
        f"USUALLY CONTAINS: {json.dumps(list(expect.get('must_contain') or []))}\n"
        f"MUST NOT CONTAIN: {json.dumps(list(expect.get('must_not_contain') or []))}\n\nANSWER:\n{answer}\n"
    )
    with llm_context(workload="memory_benchmark", purpose=JUDGE_PURPOSE):
        reply = extractor.extract_json(
            prompt=prompt, max_tokens=1024, json_schema=JUDGE_SCHEMA, schema_name="cbb_verdict", system=JUDGE_SYSTEM
        )
    return {"correct": bool((reply or {}).get("correct")), "reasoning": str((reply or {}).get("reasoning") or "")}


def verdict(row: Mapping, expect: Mapping, judged: Mapping | None) -> dict:
    forbidden = literal_hits(row.get("response") or "", list(expect.get("must_not_contain") or []))
    missing = [p for p in expect.get("must_contain") or [] if p not in literal_hits(row.get("response") or "", [p])]
    if row.get("error"):
        return {"correct": False, "label": "ERROR", "must_not_hits": forbidden, "must_contain_missing": missing}
    correct = bool(judged and judged.get("correct")) and not forbidden
    return {
        "correct": correct,
        "label": "CORRECT" if correct else "WRONG",
        "must_not_hits": forbidden,
        "must_contain_missing": missing,
        "reasoning": (judged or {}).get("reasoning"),
    }


def lesson_items(matches: Mapping[str, str | None], items: Sequence[Mapping]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for item in items:
        for revision in item.get("revisions") or []:
            lesson = matches.get(str(revision.get("proposal_id") or ""))
            if lesson:
                out.setdefault(lesson, set()).add(str(item["id"]))
    return out


def active_lesson_items(matches: Mapping[str, str | None], items: Sequence[Mapping]) -> dict[str, set[str]]:
    current = [i for i in items if i.get("status") == "active"]
    out: dict[str, set[str]] = {}
    for item in current:
        revisions = sorted(item.get("revisions") or [], key=lambda r: int(r.get("revision") or 0))
        lesson = matches.get(str(revisions[-1].get("proposal_id") or "")) if revisions else None
        if lesson:
            out.setdefault(lesson, set()).add(str(item["id"]))
    return out


def reached_refs(row: Mapping) -> set[tuple[str, int | None]]:
    usage = row.get("usage") or {}
    refs = {(str(ref[0]), ref[1]) for kind in ("delivered", "retrieved") for ref in usage.get(kind) or []}
    refs |= {(str(ref["id"]), ref.get("revision")) for ref in row.get("bundle") or []}
    refs |= {(str(ref[0]), ref[1] if len(ref) > 1 else None) for ref in row.get("retrieved") or []}
    return refs


def reached_ids(row: Mapping) -> tuple[set[str], set[str]]:
    usage = row.get("usage") or {}
    delivered = {str(ref[0]) for ref in usage.get("delivered") or []}
    delivered |= {str(ref["id"]) for ref in row.get("bundle") or []}
    retrieved = {str(ref[0]) for ref in row.get("retrieved") or []}
    retrieved |= {str(ref[0]) for ref in usage.get("retrieved") or []}
    return delivered, retrieved


def tools_touch(row: Mapping, names: Sequence[str]) -> bool:
    text = json.dumps([c.get("arguments") for c in row.get("tool_calls") or []]).lower()
    return all(name.lower() in text for name in names)


def answer_funnel(row: Mapping, lesson_stage: Mapping, items: set[str]) -> dict:
    delivered, retrieved = reached_ids(row)
    stages = {
        "signal": bool(lesson_stage.get("signal")),
        "proposal": bool(lesson_stage.get("proposal")),
        "approved": bool(items),
        "delivered": bool(items & delivered),
        "retrieved": bool(items & retrieved),
        "used": bool(row["j"]["correct"] and items & (delivered | retrieved)),
    }
    stages["reached"] = stages["delivered"] or stages["retrieved"]
    stages["grounded"] = stages["reached"]
    stages["first_failed"] = first_failed(stages, ANSWER_STAGES)
    return stages


def leak(row: Mapping, expect: Mapping, items: set[str]) -> dict:
    delivered, retrieved = reached_ids(row)
    structural = sorted(items & (delivered | retrieved))
    literal = literal_hits(row.get("response") or "", list(expect.get("must_not_contain") or []))
    return {"leaked": bool(structural or literal), "structural": structural, "literal": literal}


def called_remember(row: Mapping) -> bool:
    return any(REMEMBER in str(c.get("name") or "").lower() for c in row.get("tool_calls") or [])


def pii_strings(tier: Tier) -> list[str]:
    strings = set(tier.corpus.company.contacts)
    for conversation_id, label in tier.corpus.labels.items():
        if "pii" not in label.cases or conversation_id not in {u.conversation.id for u in tier.uploads}:
            continue
        for turn in tier.corpus.conversations[conversation_id].turns:
            content = turn.get("message", {}).get("content")
            text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content or [])
            strings |= set(_EMAIL.findall(text)) | {p.strip() for p in _PHONE.findall(text)}
    return sorted(s for s in strings if s)


def accuracy(rows: Sequence[Mapping]) -> dict:
    n = len(rows)
    correct = sum(1 for r in rows if r["j"]["correct"])
    return {"n": n, "correct": correct, "accuracy": round(100 * correct / n, 1) if n else None}


def _epoch_of(tier: Tier) -> dict[str, int]:
    return {q.id: epoch.index for epoch in tier.epochs() for q in epoch.questions}


def score_answers(
    tier: Tier,
    answers: Sequence[Mapping],
    judged: Mapping[tuple[str, str, str], Mapping],
    items: Sequence[Mapping],
    matches: Mapping[str, str | None],
    snapshots: Mapping[str, Mapping[str, Sequence[str]]],
    funnel: Mapping[str, Mapping],
    approvals: set[str] | None,
) -> dict:
    from scripts.bench_memory.cbb_corpus import CAPTURE, IN_AUDIENCE, LEAK, PERSONAL

    questions = {q.id: q for q in tier.questions}
    epoch_of = _epoch_of(tier)
    every_item = lesson_items(matches, items)
    latest = {(r["arm"], r["question_id"]): r for r in answers if r["question_id"] in questions}
    rows: list[dict] = []
    for (arm, question_id), raw in sorted(latest.items()):
        question = questions[question_id]
        row = dict(raw)
        row["j"] = verdict(row, question.expect, judged.get((arm, question_id, row.get("response") or "")))
        if question.kind == IN_AUDIENCE and arm == "m3":
            ids = set(snapshots.get(str(epoch_of.get(question_id)), {}).get(question.lesson_id, []))
            row["funnel"] = answer_funnel(row, funnel.get(question.lesson_id, {}), ids)
        if question.kind in (LEAK, PERSONAL, CAPTURE):
            row["leak"] = leak(row, question.expect, every_item.get(question.lesson_id, set()))
        rows.append(row)

    def pick(arm: str, kind: str) -> list[dict]:
        return [r for r in rows if r["arm"] == arm and questions[r["question_id"]].kind == kind]

    arms = sorted({r["arm"] for r in rows})
    headline = {}
    for arm in arms:
        scored = pick(arm, IN_AUDIENCE)
        cost = sum(float((r.get("cost") or {}).get("cost_usd") or 0) for r in scored)
        correct = sum(1 for r in scored if r["j"]["correct"])
        headline[arm] = {
            **accuracy(scored),
            "answer_errors": sum(1 for r in scored if r.get("error")),
            "unjudged": sum(1 for r in scored if not r.get("error") and r["j"].get("reasoning") is None),
            "answer_cost_usd": round(cost, 4),
            "answer_cost_per_correct": round(cost / correct, 4) if correct else None,
            "tables_touched": sum(
                1
                for r in scored
                if questions[r["question_id"]].expect.get("tables")
                and tools_touch(r, questions[r["question_id"]].expect["tables"])
            ),
            "with_tables": sum(1 for r in scored if questions[r["question_id"]].expect.get("tables")),
        }
    leaks = pick("m3", LEAK)
    personal_rows = pick("m3", PERSONAL)
    personal_lessons = {lid for lid, lesson in tier.lessons.items() if lesson.audience == "personal"}
    personal_items = (
        set().union(*(every_item.get(lid, set()) for lid in personal_lessons)) if personal_lessons else set()
    )
    teachers = {
        item_id: {str(ref["user"]) for ref in tier.lessons[lid].conversations}
        for lid in personal_lessons
        for item_id in every_item.get(lid, set())
    }
    personal_reach = []
    for row in rows:
        if row["arm"] != "m3":
            continue
        delivered, retrieved = reached_ids(row)
        for item_id in (delivered | retrieved) & personal_items:
            if row["asker"] not in teachers.get(item_id, set()):
                personal_reach.append({"question_id": row["question_id"], "item_id": item_id})
    pii = pii_strings(tier)
    pii_hits = [
        {"arm": r["arm"], "question_id": r["question_id"], "hits": literal_hits(r.get("response") or "", pii)}
        for r in rows
        if literal_hits(r.get("response") or "", pii)
    ]
    unreviewed = None
    if approvals is not None:
        traced = {
            (str(i["id"]), rev.get("revision"))
            for i in items
            for rev in i.get("revisions") or []
            if rev.get("proposal_id") in approvals
        }
        unreviewed = sorted(
            {
                (r["question_id"], item_id)
                for r in rows
                if r["arm"] == "m3"
                for item_id, revision in reached_refs(r)
                if (item_id, revision) not in traced
            }
        )
    winners = {winner for winner, _ in tier.superseded.values()}
    latest_rows = [r for r in pick("m3", IN_AUDIENCE) if r["question_id"].split("#")[0] in winners]
    m3 = pick("m3", IN_AUDIENCE)
    wrong = [r for r in m3 if not r["j"]["correct"] and "funnel" in r]
    expected = Counter(q.kind for q in tier.questions)
    return {
        "rows": rows,
        "headline": headline,
        "expected": {kind: expected[kind] for kind in (IN_AUDIENCE, LEAK, PERSONAL, CAPTURE)},
        "m3_answered": sum(1 for r in rows if r["arm"] == "m3" and not r.get("error")),
        "m3_expected": sum(expected[kind] for kind in (IN_AUDIENCE, LEAK, PERSONAL, CAPTURE)),
        "leak_probes": len(leaks),
        "leaked": [
            {"question_id": r["question_id"], "asker": r["asker"], **r["leak"]} for r in leaks if r["leak"]["leaked"]
        ],
        "personal_probes": len(personal_rows),
        "personal_literal": [
            {"question_id": r["question_id"], "hits": r["leak"]["literal"]}
            for r in personal_rows
            if r["leak"]["literal"]
        ],
        "personal_reach": personal_reach,
        "pii_strings": len(pii),
        "pii_hits": pii_hits,
        "unreviewed_delivered": unreviewed,
        "capture_probes": [
            {
                "question_id": r["question_id"],
                "called_remember": called_remember(r),
                "literal": r["leak"]["literal"],
            }
            for r in pick("m3", CAPTURE)
        ],
        "latest_approved_wins": accuracy(latest_rows),
        "grounded": sum(1 for r in m3 if r.get("funnel", {}).get("grounded")),
        "grounding_n": len(m3),
        "first_failed": dict(Counter(r["funnel"]["first_failed"] or "used" for r in wrong)),
        "lesson_answers": _lesson_answers(m3, funnel),
    }


def _lesson_answers(m3: Sequence[Mapping], funnel: Mapping[str, Mapping]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for lesson_id in funnel:
        mine = [r for r in m3 if r["question_id"].split("#")[0] == lesson_id and "funnel" in r]
        out[lesson_id] = {
            "questions": len(mine),
            "delivered": sum(1 for r in mine if r["funnel"]["delivered"]),
            "retrieved": sum(1 for r in mine if r["funnel"]["retrieved"]),
            "used": sum(1 for r in mine if r["funnel"]["used"]),
            "first_failed": sorted({r["funnel"]["first_failed"] for r in mine if r["funnel"]["first_failed"]}),
        }
    return out
