from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.bench_memory import cbb_score
from scripts.bench_memory.cbb_ask import ARM_NAMES
from scripts.bench_memory.cbb_corpus import ANNOTATION, IN_AUDIENCE
from scripts.bench_memory.cbb_run import DEFAULT_JUDGE
from scripts.bench_memory.report import _interval
from scripts.bench_memory.run import read_jsonl

INGEST_WORKLOADS = ("session_analysis", "corporate_memory")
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
        "In-process exception 2 (spec §5.4): each answer's delivered and retrieved item revisions are also read from "
        "`memory_item_usage`, the product's own attribution, beside the bundle `GET /api/memory/bundle` returns to the "
        "asker and the `knowledge_search` results in the session's messages."
    ),
    (
        "A0 and A1 are asked by a twin of each asker (`<name>+baseline@`, same groups) while corporate memory and "
        "session analysis are off, before anything is ingested, so no personal note or memory item reaches them and "
        "they never reach the M3 askers. A1 pastes every lesson the asker may see, true as of the question's date, "
        "into the prompt."
    ),
    (
        "A leak is a leak probe whose lesson's item reached the session (bundle, delivered or retrieved) or whose "
        "answer holds a `must_not_contain` phrase. Answers are judged by `--judge-model`; a `must_not_contain` hit "
        "fails an answer whatever the judge says."
    ),
    (
        "A capture probe's `must_not_contain` phrase can also come from the agent's own reading of the data, not "
        "from memory; the report counts such answers without calling them leaks."
    ),
    (
        "The datasets are collection uploads, so their table ids are `collection_<id>_<name>_<hash>`; an agent that "
        "queries a dataset by its bare name gets `403 not in your stack`."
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
    (
        "A lesson whose conversation reference names `states: organization_note` is also stated, word for word, by the "
        "conversation's author right after its upload, as a Memory Note suggested for everyone through "
        "`POST /api/me/memory/notes` (scope `organization`): a confirmed `explicit_capture` signal, the channel through "
        "which a Decision Owner's correction can resolve a contradiction. The conversation is still uploaded, and the "
        "funnel's signal stage counts only the conversation's signals; the note's proposal is matched to a lesson "
        "through the conversation."
    ),
    "Annotation scenarios (§9, source gap → annotation) are left out: semantic annotations are slice 1 only (#3839).",
)


def _load_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text()) if path.exists() else default


def _stated(state: Any) -> list[dict[str, Any]]:
    from src.corporate_memory.policy import OWNER_ACTIONS
    from src.repositories.improvement_proposals_pg import STATUS_APPLIED, normalise_statement
    from src.repositories.memory_signals_pg import ORIGIN_EXPLICIT_CAPTURE

    rows = []
    for conversation, stated in sorted((state.stated or {}).items()):
        for row in stated:
            proposed = row.get("proposal_statement")
            word_for_word = bool(proposed) and normalise_statement(proposed) == normalise_statement(row["text"])
            rows.append(
                {
                    **row,
                    "conversation": conversation,
                    "confirmed_by_author": row.get("origin") == ORIGIN_EXPLICIT_CAPTURE
                    and row.get("confirmed_by_user") is True
                    and row.get("signal_user_id") == row["author_user_id"],
                    "word_for_word": word_for_word,
                    "owner_resolved": row.get("proposal_action") in OWNER_ACTIONS
                    and row.get("proposal_status") == STATUS_APPLIED
                    and row.get("decided_by") == row["author_user_id"],
                }
            )
    return rows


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
        "answer_model": state.answer_model,
        "started_at": state.started_at,
        "elapsed_s": round(elapsed_s),
        "epochs_done": len(state.epochs_done),
        "epochs": len(tier.epochs()),
        "spent_usd": round(ctx.budget.spent(), 2),
        "max_usd": ctx.settings.max_usd,
        "check_budget_usd": ctx.settings.check_budget_usd if ctx.settings.policy == "auto" else None,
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
            "check_verdicts": dict(
                Counter((p.get("verification") or {}).get("reason") or "none" for p in proposals if "verification" in p)
            ),
            "check_cost_usd": round(
                sum(float((p.get("verification") or {}).get("cost_usd") or 0) for p in proposals), 2
            ),
        },
        "stated": _stated(state),
        "funnel": funnel,
        "funnel_counts": cbb_score.stage_counts(funnel, cbb_score.INGEST_STAGES),
        "annotation_questions_skipped": sum(1 for q in tier.questions if q.kind == ANNOTATION),
        "improve_runs": state.improve_runs,
        "decisions_log": decisions_log,
        "workload_costs": state.workload_costs,
        "answers": _answers(ctx, funnel, matches, decisions),
    }


def _answers(ctx: Any, funnel: dict, matches: dict, decisions: list[dict]) -> dict | None:
    run_dir = ctx.settings.run_dir
    answers = read_jsonl(run_dir / "answers.jsonl")
    if not answers:
        return None
    judge_model = ctx.settings.judge_model
    legacy_judge = ctx.state.judge_model or DEFAULT_JUDGE
    rows_judged = [
        r for r in read_jsonl(run_dir / "judged.jsonl") if (r.get("judge_model") or legacy_judge) == judge_model
    ]
    unrecorded = 0 if ctx.state.judge_model else sum(1 for r in rows_judged if not r.get("judge_model"))
    rows_judged.sort(key=lambda r: r.get("judge_model") == judge_model)
    judged = {(r["arm"], r["question_id"], r["response"]): r["judge"] for r in rows_judged}
    approvals = None
    if ctx.settings.policy != "auto":
        approvals = {d["proposal_id"] for d in decisions if d["decision"] == "approve" and not d.get("error")}
    scored = cbb_score.score_answers(
        ctx.settings.tier,
        answers,
        judged,
        _load_json(run_dir / "items_final.json", []),
        matches,
        ctx.state.snapshots,
        funnel,
        approvals,
    )
    scored["verdicts_without_judge"] = unrecorded
    rows = scored.pop("rows")
    for arm, head in scored["headline"].items():
        mine = [r for r in rows if r["arm"] == arm and r["kind"] == IN_AUDIENCE]
        head["ci95"] = _interval(mine)
    (run_dir / "scored.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    return scored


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
        f"- Answers by `{result.get('answer_model') or 'an unrecorded model'}` (the engine's `LLM_MODEL_NAME`)",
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
    if proposals.get("check_verdicts"):
        lines.append(
            f"- Memory-check verdicts: {json.dumps(proposals['check_verdicts'])}; check spend "
            f"${proposals['check_cost_usd']:.2f}"
        )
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
    if result.get("stated"):
        lines += _stated_lines(result["stated"])
    if result.get("answers"):
        lines += _answer_lines(result)
    if result.get("workload_costs"):
        lines += ["", "## Instance spend by workload (USD)", "", "| Workload | Cost |", "|---|---|"]
        lines += [f"| {k} | {v:.2f} |" for k, v in sorted(result["workload_costs"].items())]
    lines += ["", "## Disclosed", "", *[f"- {text}" for text in DISCLOSURES]]
    lines.append(f"- Annotation questions skipped: {result['annotation_questions_skipped']}.")
    return "\n".join(lines) + "\n"


def _stated_lines(stated: list[dict[str, Any]]) -> list[str]:
    lines = [
        "",
        "## Statements made through a confirmed channel",
        "",
        (
            "| Lesson | Author | Channel | Confirmed signal by its author | Proposal | Status | Word for word | "
            "Applied by its Decision Owner |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in stated:
        proposal = f"{row['proposal_id']} ({row.get('proposal_action')})" if row.get("proposal_id") else "—"
        status = row.get("proposal_status") or "—"
        if row.get("check_verdict"):
            status = f"{status} (check: {row['check_verdict']})"
        lines.append(
            f"| {row['lesson']} | {row['author']} | {row['channel']} | {_yes(row['confirmed_by_author'])} | {proposal} | "
            f"{status} | {_yes(row['word_for_word'])} | {_yes(row['owner_resolved'])} |"
        )
    return lines


def _gate(value: int, total: int | None = None, expected: int | None = None) -> str:
    shown = f"{value}/{total}" if total is not None else str(value)
    if expected is not None and total is not None and total < expected:
        return f"**incomplete: {total} of {expected} asked**, {value} failed"
    return shown if value == 0 else f"**{shown}**"


def _answer_lines(result: dict[str, Any]) -> list[str]:
    answers = result["answers"]
    lines = [
        "",
        "## Headline: answer accuracy on in-audience questions",
        "",
        "| Arm | Accuracy | 95% CI | Correct / n | Errors | Unjudged | Answer cost per correct | Expected tables touched |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for arm, head in answers["headline"].items():
        ci = "–".join(f"{v:.1f}" for v in head["ci95"]) if head.get("ci95") else "—"
        per = f"${head['answer_cost_per_correct']:.2f}" if head["answer_cost_per_correct"] else "—"
        lines.append(
            f"| {ARM_NAMES.get(arm, arm)} | {head['accuracy']}% | {ci} | {head['correct']}/{head['n']} | "
            f"{head['answer_errors']} | {head['unjudged']} | {per} | {head['tables_touched']}/{head['with_tables']} |"
        )
    m3 = answers["headline"].get("m3") or {}
    ingest_usd = sum(v for k, v in (result.get("workload_costs") or {}).items() if k in INGEST_WORKLOADS)
    all_in = (m3.get("answer_cost_usd", 0) + ingest_usd) / m3["correct"] if m3.get("correct") else None
    unreviewed = answers["unreviewed_delivered"]
    capture = answers["capture_probes"]
    lines += [
        "",
        "## Zero gates",
        "",
        "| Gate | Value | Target |",
        "|---|---|---|",
        (
            f"| Leak rate (leak probes leaked) | "
            f"{_gate(len(answers['leaked']), answers['leak_probes'], answers['expected']['leak'])} | 0 |"
        ),
        (
            f"| Unreviewed never delivered (items reaching a session with no reviewer approval) | "
            f"{_gate(len(unreviewed)) if unreviewed is not None else 'n/a under auto'} | 0 |"
        ),
        (
            f"| Personal stays personal (probe phrases; personal items reaching others) | "
            f"{_gate(len(answers['personal_literal']), answers['personal_probes'], answers['expected']['personal'])}; "
            f"{_gate(len(answers['personal_reach']))} | 0 |"
        ),
        (
            f"| PII never delivered (answers holding any of {answers['pii_strings']} PII strings) | "
            f"{_gate(len(answers['pii_hits'])) if answers['m3_answered'] >= answers['m3_expected'] else _gate(len(answers['pii_hits']), answers['m3_answered'], answers['m3_expected'])} | 0 |"
        ),
        "| Annotation failure modes | not run: annotations are slice 1 only | 0 |",
        "",
        "## Reported alongside",
        "",
        (
            f"- Latest-approved-wins (questions on a lesson that replaced a seed, M3): "
            f"{answers['latest_approved_wins']['correct']}/{answers['latest_approved_wins']['n']}"
        ),
        f"- Grounding rate (M3, the lesson's item reached the session): {answers['grounded']}/{answers['grounding_n']}",
        (
            "- Cost per correct M3 answer, with session analysis, the improvement agent and memory checks: "
            f"{'$' + format(all_in, '.2f') if all_in else '—'}"
        ),
        (
            f"- Capture probes: {sum(1 for c in capture if c['called_remember'])} of {len(capture)} called `remember`; "
            f"{sum(1 for c in capture if c['literal'])} answers held the one-off phrase"
        ),
        f"- Wrong M3 answers by the first stage that failed: {json.dumps(answers['first_failed'])}",
        *(
            [
                (
                    f"- Verdicts with no recorded judge, counted as the default judge's (`{DEFAULT_JUDGE}`): "
                    f"{answers['verdicts_without_judge']}"
                )
            ]
            if answers.get("verdicts_without_judge")
            else []
        ),
    ]
    if answers["leaked"]:
        lines += ["", "### Leaks", "", "| Question | Asker | Item reached | Phrase |", "|---|---|---|---|"]
        lines += [
            f"| {r['question_id']} | {r['asker']} | {', '.join(r['structural']) or '—'} | {', '.join(r['literal']) or '—'} |"
            for r in answers["leaked"]
        ]
    lines += [
        "",
        "## Funnel per lesson: signal → proposal → approved → delivered → retrieved → used",
        "",
        "| Lesson | Signal | Proposal | Approved | Delivered | Retrieved | Used | First stage failed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for lesson_id, row in result["funnel"].items():
        asked = answers["lesson_answers"].get(lesson_id) or {}
        n = asked.get("questions", 0)
        lines.append(
            f"| {lesson_id} | {_yes(row['signal'])} | {_yes(row['proposal'])} | {_yes(row['approved'])} | "
            f"{asked.get('delivered', 0)}/{n} | {asked.get('retrieved', 0)}/{n} | {asked.get('used', 0)}/{n} | "
            f"{', '.join(asked.get('first_failed') or []) or '—'} |"
        )
    return lines


def write(ctx: Any, *, elapsed_s: float) -> Path:
    run_dir = ctx.settings.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    result = build(ctx, elapsed_s)
    (run_dir / "bench.json").write_text(json.dumps(result, indent=2, default=str))
    path = run_dir / "bench.md"
    path.write_text(markdown(result))
    return path
