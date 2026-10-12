from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.bench_memory import cbb_score
from scripts.bench_memory.cbb_corpus import ANNOTATION
from scripts.bench_memory.run import read_jsonl

DISCLOSURES = (
    (
        "Every write goes through the instance's HTTP API: users, groups, grants, memory domains, data packages and "
        "settings through the admin API, conversations through `POST /api/upload/sessions`, session analysis through "
        "`POST /api/admin/session-analysis/run?corpus=analyst`, the improvement agent through `POST /api/jobs` "
        "(kind `corporate-memory-improve`), and review through `PATCH /api/memory/proposals/{id}`."
    ),
    (
        "In-process exception 1 (spec §5.2): each thread's `memory_signal_captures` status is read from the instance's "
        "Postgres, because no API exposes it."
    ),
    (
        "Seed lessons are taught by seed conversations (`cbb/seeds/`) in a first ingest, and the harness approves the "
        "proposals that state them under every policy, so the contradiction and correction scenarios have something "
        "to contradict."
    ),
    (
        "`scripted-oracle` approves a proposal when the judge matches its statement to a current lesson of the corpus, "
        "once per lesson, and sets its domains to the lesson's audience; it rejects everything else. A source-gap "
        "lesson routed to a semantic annotation has no memory item to approve."
    ),
    "Annotation scenarios (§9, source gap → annotation) are left out: semantic annotations are slice 1 only (#3839).",
)


def _load_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text()) if path.exists() else default


def build(ctx: Any, elapsed_s: float) -> dict[str, Any]:
    tier = ctx.settings.tier
    run_dir = ctx.settings.run_dir
    state = ctx.state
    review = state.review or {}
    matches = review.get("matches") or {}
    proposals = _load_json(run_dir / "proposals_final.json", [])
    decisions = list((review.get("decisions") or {}).values())
    decisions_log = read_jsonl(run_dir / "decisions.jsonl")
    proposed_domains = {
        row["id"]: row.get("domain_ids") or [] for row in reversed(read_jsonl(run_dir / "proposals.jsonl"))
    }
    funnel = cbb_score.ingest_funnel(
        tier,
        state.signal_matches,
        matches,
        proposals,
        (state.provisioned or {}).get("domains") or {},
        proposed_domains,
    )
    threads = state.threads
    signals = [s for t in threads.values() for s in t.get("signals", [])]
    personal = {lesson_id for lesson_id, lesson in tier.lessons.items() if lesson.audience == "personal"}
    return {
        "tier": tier.name,
        "policy": ctx.settings.policy,
        "started_at": state.started_at,
        "elapsed_s": round(elapsed_s),
        "epochs_done": len(state.epochs_done),
        "epochs": len(tier.epochs()),
        "spent_usd": round(ctx.budget.spent(), 2),
        "max_usd": ctx.settings.max_usd,
        "ingest": {
            "conversations": len(tier.uploads),
            "seed_conversations": len(tier.seed_uploads),
            "threads_checked": len(threads),
            "facets_stored": sum(1 for t in threads.values() if t.get("facets")),
            "captures_complete": sum(1 for t in threads.values() if t.get("capture") == "complete"),
            "signals": len(signals),
            "signals_by_kind": dict(Counter(s["kind"] for s in signals)),
        },
        "proposals": {
            "total": len(proposals),
            "by_action": dict(Counter(p.get("action") for p in proposals)),
            "by_status": dict(Counter(p.get("status") for p in proposals)),
            "matched": sum(1 for p in proposals if matches.get(p["id"])),
            "personal_matched": sorted(p["id"] for p in proposals if matches.get(p["id"]) in personal),
            "personal_applied": sorted(
                p["id"] for p in proposals if matches.get(p["id"]) in personal and p.get("status") == "applied"
            ),
            "decisions": dict(Counter(f"{d['decision']} as {d['decided_as']}" for d in decisions)),
            "decision_errors": [d for d in decisions_log if d.get("error")],
            "undecided_after_error": sorted(
                {d["proposal_id"] for d in decisions_log if d.get("error")} - set(review.get("decisions") or {})
            ),
            "judge_errors": review.get("judge_errors") or {},
            "unfinished_checks": state.unfinished_checks,
        },
        "funnel": funnel,
        "funnel_counts": cbb_score.stage_counts(funnel, cbb_score.INGEST_STAGES),
        "annotation_questions_skipped": sum(1 for q in tier.questions if q.kind == ANNOTATION),
        "improve_runs": state.improve_runs,
        "decisions_log": decisions_log,
    }


def _yes(value: Any) -> str:
    return "—" if value is None else ("yes" if value else "**no**")


def markdown(result: dict[str, Any]) -> str:
    ingest = result["ingest"]
    proposals = result["proposals"]
    counts = result["funnel_counts"]
    lessons = len(result["funnel"])
    lines = [
        f"# Company-brain benchmark — {result['tier']} tier, `{result['policy']}`",
        "",
        (
            f"- Started {result['started_at']}, {result['elapsed_s'] // 60} min; "
            f"epochs {result['epochs_done']} of {result['epochs']}; "
            f"spend ${result['spent_usd']:.2f} of a ${result['max_usd']:.2f} cap"
        ),
        (
            f"- Conversations: {ingest['conversations']} plus {ingest['seed_conversations']} seed; threads checked "
            f"{ingest['threads_checked']}, facets stored {ingest['facets_stored']}, captures complete "
            f"{ingest['captures_complete']}"
        ),
        f"- Signals: {ingest['signals']} ({', '.join(f'{k} {v}' for k, v in sorted(ingest['signals_by_kind'].items()))})",
        (
            f"- Proposals: {proposals['total']}, matched to a lesson {proposals['matched']}; by action "
            f"{json.dumps(proposals['by_action'])}; by status {json.dumps(proposals['by_status'])}"
        ),
        (
            f"- Harness decisions: {json.dumps(proposals['decisions'])}; refused by the API "
            f"{len(proposals['decision_errors'])}, still undecided {len(proposals['undecided_after_error'])}; "
            f"judge failures {len(proposals['judge_errors'])}"
        ),
        (
            f"- Personal-preference proposals: {len(proposals['personal_matched'])} written, "
            f"{len(proposals['personal_applied'])} applied"
        ),
    ]
    if proposals["unfinished_checks"]:
        lines.append(f"- Memory checks still running when the wait ended: {len(proposals['unfinished_checks'])}")
    lines += [
        "",
        "## Funnel per lesson, to `approved`",
        "",
        (
            f"Lessons reaching each stage: signal {counts['signal']}/{lessons}, proposal {counts['proposal']}/{lessons}, "
            f"approved {counts['approved']}/{lessons}."
        ),
        "",
        "| Lesson | Audience | Signal | Proposal | Approved | Actions | Agent's domain right | First stage failed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for lesson_id, row in result["funnel"].items():
        failed = cbb_score.first_failed(row, cbb_score.INGEST_STAGES) or "—"
        lines.append(
            f"| {lesson_id} | {row['audience']} | {_yes(row['signal'])} | {_yes(row['proposal'])} | "
            f"{_yes(row['approved'])} | {', '.join(row['actions']) or '—'} | {_yes(row['agent_domain_right'])} | "
            f"{failed} |"
        )
    lines += ["", "## Disclosed", "", *[f"- {text}" for text in DISCLOSURES]]
    lines.append(f"- Annotation questions skipped: {result['annotation_questions_skipped']}.")
    return "\n".join(lines) + "\n"


def write(ctx: Any, *, elapsed_s: float) -> Path:
    run_dir = ctx.settings.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    result = build(ctx, elapsed_s)
    (run_dir / "bench.json").write_text(json.dumps(result, indent=2, default=str))
    path = run_dir / "bench.md"
    path.write_text(markdown(result))
    return path
