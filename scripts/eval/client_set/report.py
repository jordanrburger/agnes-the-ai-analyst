from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.eval.client_set.behaviour import render_behaviour, summarise_behaviour
from scripts.eval.client_set.grade import (
    ASKED_BACK,
    CONFIDENT_WRONG,
    CORRECT,
    ERROR,
    NEEDS_REVIEW,
    ClaimJudge,
    Grade,
    check_outcome,
    grade,
)
from scripts.eval.client_set.run import load_attempts
from scripts.eval.client_set.spec import Check, QuestionSet
from scripts.eval.client_set.truth import DRIFT, TRUTH_ERROR
from scripts.eval.client_set.truth import load as load_truth

GRADED = "graded.jsonl"
HELD = "held_truth_drift"
SCORECARD_JSON = "scorecard.json"
SCORECARD_MD = "scorecard.md"
_MARK = {
    CORRECT: "✅",
    "unstable": "〰️",
    "wrong": "❌",
    "refused": "⚠️",
    CONFIDENT_WRONG: "🚨",
    ASKED_BACK: "❓",
    NEEDS_REVIEW: "🔎",
    ERROR: "⛔",
    "incomplete": "◐",
    HELD: "⏸️",
}


def grade_attempts(qs: QuestionSet, attempts: list[dict[str, Any]], judge: ClaimJudge | None) -> list[dict[str, Any]]:
    by_id = {c.id: c for c in qs.checks}
    rows = []
    for a in attempts:
        check = by_id.get(str(a.get("check_id")))
        if check is None:
            continue
        if a.get("error"):
            g = Grade(ERROR, str(a["error"])[:200])
        else:
            g = grade(check, a.get("answer"), asked=bool(a.get("asked")), judge=judge)
        rows.append({"check_id": check.id, "repeat": a.get("repeat"), **g.to_dict(), "answer": a.get("answer")})
    return rows


def _latest(rows: list[dict[str, Any]]) -> dict[tuple[str, Any], dict[str, Any]]:
    out: dict[tuple[str, Any], dict[str, Any]] = {}
    for r in rows:
        key = (r["check_id"], r["repeat"])
        if key not in out or r["outcome"] != ERROR or out[key]["outcome"] == ERROR:
            out[key] = r
    return out


def summarise(
    qs: QuestionSet,
    graded: list[dict[str, Any]],
    previous: dict[str, Any] | None,
    truth: dict[str, dict[str, Any]] | None = None,
    planned: dict[str, int] | None = None,
) -> dict[str, Any]:
    truth = truth or {}
    planned = planned or {}
    latest = _latest(graded)
    per_check: dict[str, Any] = {}
    for check in qs.checks:
        attempts = [r for (cid, _), r in sorted(latest.items(), key=lambda kv: str(kv[0][1])) if cid == check.id]
        if not attempts:
            continue
        grades = [Grade(r["outcome"], r["detail"]) for r in attempts]
        missing = planned.get(check.id, check.repeats) - sum(r["outcome"] != ERROR for r in attempts)
        grades += [Grade(ERROR, "not run")] * max(missing, 0)
        outcome = check_outcome(grades)
        if (truth.get(check.id) or {}).get("status") == DRIFT:
            outcome = HELD
        labels = sorted({label for r in attempts for label in r.get("known_wrong") or []})
        per_check[check.id] = {
            "outcome": outcome,
            "attempts": [r["outcome"] for r in attempts],
            "known_wrong": labels,
            "severity": check.severity,
            "stability": check.stability,
            "kind": check.kind,
            "tags": list(check.tags),
            "question": check.question,
            "details": [r["detail"] for r in attempts],
        }
    stable = {k: v for k, v in per_check.items() if v["stability"] == "stable"}
    scored = {k: v for k, v in stable.items() if v["outcome"] not in (ERROR, HELD)}
    right = sum(v["outcome"] == CORRECT for v in scored.values())
    regressions, fixes = [], []
    if previous:
        before = previous.get("checks") or {}
        for cid, now in per_check.items():
            was = (before.get(cid) or {}).get("outcome")
            if was == CORRECT and now["outcome"] not in (CORRECT, ERROR, HELD):
                regressions.append(cid)
            if was not in (None, CORRECT) and now["outcome"] == CORRECT:
                fixes.append(cid)
    return {
        "set_id": qs.id,
        "set_title": qs.title,
        "set_version": qs.version,
        "set_sha256": qs.sha256,
        "checks_run": len(per_check),
        "stable_scored": len(scored),
        "stable_right": right,
        "score": round(right / len(scored), 4) if scored else None,
        "outcomes": dict(Counter(v["outcome"] for v in per_check.values())),
        "confident_wrong": [k for k, v in per_check.items() if v["outcome"] == CONFIDENT_WRONG],
        "needs_review": [k for k, v in per_check.items() if v["outcome"] == NEEDS_REVIEW],
        "known_wrong": {k: v["known_wrong"] for k, v in per_check.items() if v["known_wrong"]},
        "regressions": regressions,
        "truth_drift": {k: v.get("fields") for k, v in truth.items() if v.get("status") == DRIFT},
        "truth_errors": {k: v.get("detail") for k, v in truth.items() if v.get("status") == TRUTH_ERROR},
        "truth_checked": len(truth),
        "fixes": fixes,
        "checks": per_check,
    }


def _changed_fields(fields: dict[str, Any] | None) -> str:
    parts = []
    for name, f in (fields or {}).items():
        if not f["same"]:
            stored, live = f["stored"], f["live"]
            parts.append(f"{name}: {stored} → {live}")
    return ", ".join(parts)


def render(summary: dict[str, Any], manifest: dict[str, Any] | None, previous: dict[str, Any] | None = None) -> str:
    lines = [f"# Scorecard: {summary['set_title']}", ""]
    if manifest:
        version = manifest.get("instance_version") or {}
        lines.append(
            f"Instance {manifest.get('base_url')} · Agnes {version.get('version', '?')}"
            f" ({version.get('channel', '?')}) · started {manifest.get('started_at')}"
        )
        lines.append(f"Set version {summary['set_version']} · sha256 {summary['set_sha256'][:12]}")
        lines.append("")
    score = summary["score"]
    headline = f"{summary['stable_right']}/{summary['stable_scored']} right on every attempt"
    if score is not None:
        headline += f" ({score:.0%})"
    lines += [f"**{headline}**", ""]
    lines.append(
        f"- Confident wrong answers: **{len(summary['confident_wrong'])}** {', '.join(summary['confident_wrong'])}"
    )
    lines.append(f"- Needs a person: {len(summary['needs_review'])} {', '.join(summary['needs_review'])}")
    if summary.get("truth_checked"):
        drift = summary.get("truth_drift") or {}
        held = "; ".join(f"{cid} ({_changed_fields(fields)})" for cid, fields in drift.items())
        lines.append(
            f"- True numbers recomputed from the instance: {summary['truth_checked']}; "
            f"changed since the set was written: {len(drift)} {held}".rstrip()
        )
        if summary.get("truth_errors"):
            lines.append(f"- Truth queries that failed: {', '.join(summary['truth_errors'])}")
    if summary["regressions"] or summary["fixes"]:
        lines.append(f"- Regressions since last run: {', '.join(summary['regressions']) or 'none'}")
        lines.append(f"- Fixed since last run: {', '.join(summary['fixes']) or 'none'}")
    if summary["known_wrong"]:
        named = "; ".join(f"{k}: {', '.join(v)}" for k, v in summary["known_wrong"].items())
        lines.append(f"- Known mistakes seen: {named}")
    lines += ["", "| Check | Result | Attempts | Why |", "|---|---|---|---|"]
    for cid, c in summary["checks"].items():
        mark = _MARK.get(c["outcome"], "")
        flags = []
        if c["severity"] == "critical":
            flags.append("critical")
        if c["stability"] == "volatile":
            flags.append("volatile, not in score")
        name = cid + (f" ({', '.join(flags)})" if flags else "")
        attempts = " ".join(_MARK.get(o, o) for o in c["attempts"])
        why = "; ".join(sorted(set(c["details"])))[:180].replace("|", "/")
        lines.append(f"| {name} | {mark} {c['outcome']} | {attempts} | {why} |")
    lines.append("")
    if summary.get("behaviour"):
        lines += render_behaviour(summary["behaviour"], (previous or {}).get("behaviour"))
    return "\n".join(lines)


def write_report(out_dir: Path, qs: QuestionSet, graded: list[dict[str, Any]], compare: Path | None) -> dict[str, Any]:
    with (out_dir / GRADED).open("w") as sink:
        for row in graded:
            sink.write(json.dumps(row, default=str) + "\n")
    previous = None
    if compare is not None and (compare / SCORECARD_JSON).exists():
        previous = json.loads((compare / SCORECARD_JSON).read_text())
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    planned = (manifest or {}).get("repeats")
    summary = summarise(qs, graded, previous, load_truth(out_dir), planned if isinstance(planned, dict) else None)
    summary["behaviour"] = summarise_behaviour(qs, load_attempts(out_dir))
    (out_dir / SCORECARD_JSON).write_text(json.dumps(summary, indent=2, default=str))
    (out_dir / SCORECARD_MD).write_text(render(summary, manifest, previous))
    return summary


def describe(check: Check, g: Grade) -> str:
    lines = [f"{check.id}: {_MARK.get(g.outcome, '')} {g.outcome} — {g.detail}"]
    for f in g.fields:
        stated = f" (stated {f.stated})" if f.stated else ""
        note = f" — {f.detail}" if f.detail else ""
        lines.append(f"  · {f.name}: expected {f.expected}: {f.status}{stated}{note}")
    for c in g.claims:
        tail = f" (judge error: {c['error'][:120]})" if c.get("error") else ""
        lines.append(f"  · [{c.get('kind')}] {c.get('claim')}: {c.get('holds')} {c.get('quote') or ''}".rstrip() + tail)
    if g.known_wrong:
        lines.append(f"  · known mistake: {', '.join(g.known_wrong)}")
    return "\n".join(lines)
