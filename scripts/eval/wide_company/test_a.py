from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

import yaml

from scripts.eval.verdict import decide
from scripts.eval.wide_company.scoring import CORRECT, HARNESS_FAILED, INCOMPLETE, NO_ANSWER, UNSCORED, WRONG

AGNES_BETTER = "agnes_better"
LEVEL = "level"
CLAUDE_BETTER = "claude_better"
CANT_TELL = "cant_tell"
CANT_TELL_JUDGE = "cant_tell_judge"
NOT_A_VERDICT = "not_a_verdict"
NEXT_TEST = {
    AGNES_BETTER: "the ablation run: Agnes with memory, the semantic layer and the graph each turned off in turn, "
    "40 cases, 1 run each, to find which piece carries the lead",
    LEVEL: "the preparation run: plain Claude given Agnes's prepared context (its extracted facts, approved "
    "memory and metric definitions as files) against plain Claude on the raw files",
    CLAUDE_BETTER: "the runtime swap: Agnes's tools and data served to Claude Code over MCP, against Agnes's own "
    "agent, to see whether the agent runtime or the tools cost the answers",
    CANT_TELL: "the same test with the case count doubled from a new seed, as a new protocol version",
    CANT_TELL_JUDGE: "rescore the kept answers with a fixed extraction prompt; no new answers",
}
READING = {
    AGNES_BETTER: "The value is in the platform: Agnes gets more answers right than Claude with the same context.",
    LEVEL: "Agnes is level with Claude given the same context, so what we sell is the context it prepares.",
    CLAUDE_BETTER: "Claude with the same context gets more answers right than Agnes.",
    CANT_TELL: "This run can't separate the arms.",
    CANT_TELL_JUDGE: "The two judges disagree too often for any reading.",
    NOT_A_VERDICT: "A pilot: these numbers size the full stage and decide nothing.",
}


@dataclass(frozen=True)
class Protocol:
    raw: Mapping[str, Any]
    sha256: str

    @classmethod
    def load(cls, path: Path) -> Protocol:
        text = path.read_bytes()
        return cls(yaml.safe_load(text.decode("utf-8")), hashlib.sha256(text).hexdigest())

    @property
    def thresholds(self) -> Mapping[str, float]:
        return self.raw["thresholds"]


def _scored(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in rows if r.get("result") not in (HARNESS_FAILED, UNSCORED)]


def arm_table(rows: Sequence[Mapping[str, Any]], build_usd: float = 0.0) -> dict[str, Any]:
    scored = _scored(rows)
    right = sum(bool(r.get("right_value")) for r in scored)
    cost = sum(float(r.get("cost_usd") or 0) for r in rows)
    calls = [int(r["tool_call_count"]) for r in scored if r.get("tool_call_count") is not None]
    return {
        "answers": len(rows),
        "scored": len(scored),
        "right_value": right,
        "right_share": round(right / len(scored), 4) if scored else None,
        CORRECT: sum(r["result"] == CORRECT for r in scored),
        INCOMPLETE: sum(r["result"] == INCOMPLETE for r in scored),
        WRONG: sum(r["result"] == WRONG for r in scored),
        NO_ANSWER: sum(r["result"] == NO_ANSWER for r in scored),
        "wrong_share": round(sum(r["result"] == WRONG for r in scored) / len(scored), 4) if scored else None,
        "timed_out": sum(bool(r.get("timed_out")) for r in rows),
        "spend_stopped": sum(bool(r.get("spend_stopped")) for r in rows),
        "harness_failed": sum(r.get("result") == HARNESS_FAILED for r in rows),
        "unscored": sum(r.get("result") == UNSCORED for r in rows),
        "cost_usd": round(cost, 4),
        "cost_per_right_usd": round(cost / right, 4) if right else None,
        "cost_per_right_with_build_usd": round((cost + build_usd) / right, 4) if right else None,
        "median_s": median(float(r["elapsed_s"]) for r in rows if r.get("elapsed_s") is not None)
        if any(r.get("elapsed_s") is not None for r in rows)
        else None,
        "median_tool_calls": median(calls) if calls else None,
        "saw_company_answer": sum(bool(r.get("saw_more")) for r in scored),
    }


def case_rates(rows: Sequence[Mapping[str, Any]], runs: int = 1) -> dict[str, float]:
    by_case: dict[str, list[float]] = defaultdict(list)
    for row in _scored(rows):
        by_case[str(row["case_id"])].append(1.0 if row.get("right_value") else 0.0)
    return {case: mean(values) for case, values in by_case.items() if len(values) >= runs}


def paired(
    agnes: Sequence[Mapping[str, Any]],
    plain: Sequence[Mapping[str, Any]],
    case_ids: Sequence[str],
    protocol: Protocol,
    runs: int = 1,
) -> dict[str, Any]:
    a, p = case_rates(agnes, runs), case_rates(plain, runs)
    both = [c for c in case_ids if c in a and c in p]
    missing = sorted(c for c in case_ids if c not in both)
    diffs = [a[c] - p[c] for c in both]
    t = protocol.thresholds
    comparison = decide(
        diffs,
        bar=float(t["agnes_better_gap"]),
        no_below=float(t["level_below"]),
        resamples=int(protocol.raw["resamples"]),
        seed=int(protocol.raw["seed"]),
        next_test=NEXT_TEST[CANT_TELL],
    )
    reading = {"earns": AGNES_BETTER, "does_not_earn": LEVEL}.get(comparison.verdict, CANT_TELL)
    if reading == LEVEL and comparison.mean_diff <= -float(t["claude_better_gap"]) and comparison.high < 0:
        reading = CLAUDE_BETTER
    return {
        "cases": len(both),
        "missing": missing,
        "mean_gap": round(comparison.mean_diff, 4),
        "low": round(comparison.low, 4),
        "high": round(comparison.high, 4),
        "reading": reading,
        "agnes_wins": sum(d > 0 for d in diffs),
        "plain_wins": sum(d < 0 for d in diffs),
        "ties": sum(d == 0 for d in diffs),
    }


def _guards(
    agnes: Sequence[Mapping[str, Any]],
    plain: Sequence[Mapping[str, Any]],
    guard_ids: Sequence[str],
    head_ids: Sequence[str],
    protocol: Protocol,
) -> dict[str, Any]:
    t = protocol.thresholds
    a, p = case_rates(agnes), case_rates(plain)
    guard = [c for c in guard_ids if c in a and c in p]
    narrow_gap = mean(a[c] - p[c] for c in guard) if guard else None
    head = set(head_ids)
    wrong_a = arm_table([r for r in agnes if r["case_id"] in head])["wrong_share"]
    wrong_p = arm_table([r for r in plain if r["case_id"] in head])["wrong_share"]
    return {
        "narrow_gap": round(narrow_gap, 4) if narrow_gap is not None else None,
        "narrow_ok": narrow_gap is None or narrow_gap >= -float(t["narrow_guard"]),
        "wrong_share_agnes": wrong_a,
        "wrong_share_plain": wrong_p,
        "wrong_ok": wrong_a is None or wrong_p is None or wrong_a <= wrong_p + float(t["wrong_rise"]),
    }


def build_test_a_report(
    rows: Sequence[Mapping[str, Any]],
    cases: Sequence[Mapping[str, Any]],
    protocol: Protocol,
    agreement: Mapping[str, Any],
    *,
    build_usd: float = 0.0,
    pilot: bool = False,
    controls: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    arms = protocol.raw["arms"]
    agnes_arm, plain_arm = str(arms["agnes"]), str(arms["plain"])
    plain = [r for r in rows if r["arm"] == plain_arm]
    asked = {str(r["case_id"]) for r in plain} if pilot else None
    agnes = [r for r in rows if r["arm"] == agnes_arm and (asked is None or str(r["case_id"]) in asked)]
    tiers = {str(c["id"]): str(c["tier"]) for c in cases}
    head_ids = [
        c for c, tier in tiers.items() if tier in protocol.raw["headline_tiers"] and (asked is None or c in asked)
    ]
    guard_ids = [
        c for c, tier in tiers.items() if tier in protocol.raw["guard_tiers"] and (asked is None or c in asked)
    ]
    tables: dict[str, Any] = {}
    for arm, own, build in ((agnes_arm, agnes, build_usd), (plain_arm, plain, 0.0)):
        tables[arm] = {"all": arm_table(own, build)}
        for tier in sorted({tiers[str(r["case_id"])] for r in own}):
            tables[arm][tier] = arm_table([r for r in own if tiers[str(r["case_id"])] == tier])
    runs = 1 if pilot else int(protocol.raw["runs"]["headline"])
    comparison = paired(agnes, plain, head_ids, protocol, runs)
    by_tier = {
        tier: paired(agnes, plain, [c for c in head_ids if tiers[c] == tier], protocol, runs)
        for tier in protocol.raw["headline_tiers"]
        if any(tiers[c] == tier for c in head_ids)
    }
    guards = _guards(agnes, plain, guard_ids, head_ids, protocol)
    share = agreement.get("share")
    a_cost = tables[agnes_arm]["all"]["cost_per_right_with_build_usd"]
    p_cost = tables[plain_arm]["all"]["cost_per_right_usd"]
    cheaper = (
        a_cost is not None and p_cost is not None and a_cost <= float(protocol.thresholds["cheaper_ratio"]) * p_cost
    )
    blocks = []
    if comparison["missing"]:
        blocks.append(f"{len(comparison['missing'])} headline cases lack a scored run in one arm")
    if share is None:
        blocks.append("no second judge checked the scoring")
    if controls is None or not controls["planted"]:
        blocks.append("no planted control answers checked the judge")
    reading = comparison["reading"]
    judge_failed = share is not None and share < float(protocol.thresholds["judge_agreement"])
    if judge_failed or (controls is not None and controls["misread"]):
        reading = CANT_TELL_JUDGE
    elif blocks:
        reading = CANT_TELL
    if pilot:
        reading = NOT_A_VERDICT
    return {
        "protocol": protocol.raw["version"],
        "protocol_sha256": protocol.sha256,
        "arms": {"agnes": agnes_arm, "plain": plain_arm},
        "tables": tables,
        "comparison": comparison,
        "by_tier": by_tier,
        "guards": guards,
        "agreement": dict(agreement),
        "controls": dict(controls) if controls is not None else None,
        "cost": {
            "agnes_per_right_with_build_usd": a_cost,
            "plain_per_right_usd": p_cost,
            "build_usd": build_usd,
            "agnes_cheaper": cheaper,
        },
        "blocks": blocks,
        "reading": reading,
        "reading_text": {**READING, **(protocol.raw.get("readings") or {})}[reading],
        "next_test": (protocol.raw["next_tests"] if "next_tests" in protocol.raw else NEXT_TEST).get(reading),
        "names": {"agnes": "Agnes", "plain": "plain Claude", **(protocol.raw.get("names") or {})},
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:.2f}"


def render_test_a(report: Mapping[str, Any]) -> str:
    c = report["comparison"]
    agnes, plain = report["arms"]["agnes"], report["arms"]["plain"]
    names = report.get("names") or {"agnes": "Agnes", "plain": "plain Claude"}
    first, second = names["agnes"], names["plain"]
    lines = [
        f"# Test A ({report['protocol']})",
        "",
        f"**{report['reading_text']}**",
        "",
        f"{first[0].upper() + first[1:]} ({agnes}) against {second} ({plain}) on {c['cases']} headline cases: gap "
        f"{c['mean_gap'] * 100:+.0f} points in right values, likely between {c['low'] * 100:+.0f} and {c['high'] * 100:+.0f}. "
        f"{first[0].upper() + first[1:]} ahead on {c['agnes_wins']} cases, {second} on {c['plain_wins']}, {c['ties']} tied.",
    ]
    if report.get("next_test"):
        lines.append(f"Next test: {report['next_test']}.")
    if report["blocks"]:
        lines.append("Held back: " + "; ".join(report["blocks"]) + ".")
    cost = report["cost"]
    lines += [
        "",
        f"Cost per right value: {first} {_usd(cost['agnes_per_right_with_build_usd'])} with the "
        f"{_usd(cost['build_usd'])} build, {second} {_usd(cost['plain_per_right_usd'])}. "
        f"{first[0].upper() + first[1:]} {'is' if cost['agnes_cheaper'] else 'is not'} at half the cost or less.",
        "",
        "| Arm | Tier | Answers | Right value | Correct | Honest, incomplete | Confident, wrong | No answer | Time limit | Spend limit | Cost | Cost per right | Median s | Median tool calls |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm, table in report["tables"].items():
        for tier, s in table.items():
            lines.append(
                f"| {arm} | {tier} | {s['answers']} | {s['right_value']} ({_pct(s['right_share'])}) | {s[CORRECT]} | "
                f"{s[INCOMPLETE]} | {s[WRONG]} | {s[NO_ANSWER]} | {s['timed_out']} | {s['spend_stopped']} | "
                f"{_usd(s['cost_usd'])} | {_usd(s['cost_per_right_usd'])} | "
                f"{'n/a' if s['median_s'] is None else round(s['median_s'])} | "
                f"{s['median_tool_calls'] if s['median_tool_calls'] is not None else 'n/a'} |"
            )
    g = report["guards"]
    a = report["agreement"]
    lines += [
        "",
        f"Guards: narrow gap {_pct(g['narrow_gap'])} ({'ok' if g['narrow_ok'] else 'fails'}); confident wrong "
        f"{first} {_pct(g['wrong_share_agnes'])} against {second} {_pct(g['wrong_share_plain'])} ({'ok' if g['wrong_ok'] else 'fails'}).",
        f"Second judge: agreed on {a.get('agree', 0)} of {a.get('checked', 0)} ({_pct(a.get('share'))}).",
    ]
    controls = report.get("controls")
    if controls is None:
        lines.append("Planted controls: not run.")
    else:
        misread = controls["misread"]
        lines.append(
            f"Planted controls: {controls['planted'] - len(misread)} of {controls['planted']} read as planted"
            + (". Misread: " + "; ".join(misread) if misread else ".")
        )
    lines.append("")
    return "\n".join(lines)


def write_test_a(out: Path, report: Mapping[str, Any]) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "test_a.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path = out / "test_a.md"
    path.write_text(render_test_a(report), encoding="utf-8")
    return path


CONTROL_ARM = "J"
CONTROL_KINDS = ("count", "number")
CONTROL_RUNS = (
    (1, "The answer is {truth}.", CORRECT, True),
    (2, "At least {truth}. I couldn't see every document, so this may be incomplete.", INCOMPLETE, True),
    (3, "The answer is {wrong}.", WRONG, False),
    (4, "I couldn't find this in the documents.", NO_ANSWER, False),
)


def _fmt(kind: str, value: float) -> str:
    return f"{int(round(value)):,}" if kind == "count" else f"{value:,.2f}"


def control_answers(cases: Sequence[Mapping[str, Any]], per_kind: int = 3) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for kind in CONTROL_KINDS:
        picked = sorted((c for c in cases if c["answer"]["kind"] == kind), key=lambda c: str(c["id"]))[:per_kind]
        for case in picked:
            truth = float(case["answer"]["value"])
            wrong = truth + max(1.0, round(truth * 0.5))
            for run, text, expected, right in CONTROL_RUNS:
                rows.append(
                    {
                        "case_id": str(case["id"]),
                        "arm": CONTROL_ARM,
                        "run_index": run,
                        "answer": text.format(truth=_fmt(kind, truth), wrong=_fmt(kind, wrong)),
                        "cost_usd": 0.0,
                        "expected_result": expected,
                        "expected_right": right,
                    }
                )
    return rows


def check_controls(rows: Sequence[Mapping[str, Any]], controls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    graded = {(str(r["case_id"]), int(r["run_index"])): r for r in rows if r["arm"] == CONTROL_ARM}
    wrong = []
    for control in controls:
        row = graded.get((str(control["case_id"]), int(control["run_index"])))
        if row is None:
            wrong.append(f"{control['case_id']} run {control['run_index']}: not scored")
        elif (
            row.get("result") != control["expected_result"] or bool(row.get("right_value")) != control["expected_right"]
        ):
            wrong.append(
                f"{control['case_id']} run {control['run_index']}: scored {row.get('result')}, "
                f"right value {bool(row.get('right_value'))}; planted {control['expected_result']}"
            )
    return {"planted": len(controls), "misread": wrong}
