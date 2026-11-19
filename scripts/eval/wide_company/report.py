from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, median, pstdev
from typing import Any

from scripts.eval.verdict import decide
from scripts.eval.wide_company.scoring import CORRECT, HARNESS_FAILED, INCOMPLETE, NO_ANSWER, RESULTS, UNSCORED, WRONG

ARMS = {
    "A": "No graph",
    "B": "Graph, today's tools",
    "C": "Graph with the aggregate tool",
    "D": "Perfect graph",
    "E": "Facts in a table",
    "P": "Plain Claude, same context",
    "Q": "Plain Claude with Agnes's merged facts",
    "J": "Judge controls",
}
TIER_ORDER = ("narrow", "medium", "wide")
HEADLINE_TIERS = frozenset({"medium", "wide"})
MULTI_HOP_SHAPES = frozenset({8, 10, 11, 12, 13, 14, 15})
RESAMPLES = 2000
WITHIN_S = 300.0
Z_95 = 1.96
LEVEL_GAP = 0.15
STOP, GO_ON, RERUN_FIRST = "stop", "go_on", "rerun_first"
HELD_BACK = "held back with the headline"
TRUE, FALSE, UNCLEAR, ABSENT = "true", "false", "unclear", "absent"
STAGE_3_ANSWERS = 40
TOO_LARGE_CASES = 100
YES, NO, CANT_TELL = "yes", "no", "can't tell"
VERDICT_WORDS = {"earns": YES, "does_not_earn": NO, "inconclusive": CANT_TELL}


@dataclass(frozen=True)
class Bar:
    yes_gap: float
    no_below: float
    room_check: float
    narrow_guard: float
    agreement: float
    graph_share: float
    runs: int
    seed: int

    @classmethod
    def from_lock(cls, raw: Mapping[str, Any]) -> Bar:
        thresholds = raw["thresholds"]
        test_b = thresholds["test_b"]
        return cls(
            yes_gap=float(test_b["yes_gap"]),
            no_below=float(test_b["no_below"]),
            room_check=float(test_b["room_check"]),
            narrow_guard=float(test_b["narrow_guard"]),
            agreement=float(thresholds["judge_agreement"]),
            graph_share=float(thresholds["graph_tool_use"]["min_candidate_share"]),
            runs=int(raw["runs_per_case"]),
            seed=int(raw["seed"]),
        )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _points(value: float) -> str:
    return f"{value * 100:+.0f}"


def _or_unknown(value: float | None) -> str:
    return "unknown" if value is None else f"{value:g}"


def _unknown_note(count: int) -> str:
    return f" ({count} unknown)" if count else ""


def _usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:,.2f}"


def _scored(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in rows if r["result"] in RESULTS]


def arm_stats(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    scored = _scored(rows)
    counts = {name: sum(r["result"] == name for r in scored) for name in RESULTS}
    cost = sum(float(r.get("cost_usd") or 0) for r in rows)
    times = [float(r["elapsed_s"]) for r in rows if r.get("elapsed_s") is not None]
    known = [r for r in scored if r.get("tool_call_count") is not None]
    calls = [int(r["tool_call_count"]) for r in known]
    return {
        "answers": len(rows),
        "scored": len(scored),
        **counts,
        "timed_out": sum(bool(r.get("timed_out")) for r in rows),
        "spend_stopped": sum(bool(r.get("spend_stopped")) for r in rows),
        "harness_failed": sum(r["result"] == HARNESS_FAILED for r in rows),
        "unscored": sum(r["result"] == UNSCORED for r in rows),
        "correct_share": counts[CORRECT] / len(scored) if scored else None,
        "wrong_share": counts[WRONG] / len(scored) if scored else None,
        "cost_usd": round(cost, 4),
        "cost_per_correct": round(cost / counts[CORRECT], 4) if counts[CORRECT] else None,
        "median_s": median(times) if times else None,
        "timed": len(times),
        "within_5_min": sum(t <= WITHIN_S for t in times),
        "median_tool_calls": median(calls) if calls else None,
        "tools_known": len(known),
        "tools_unknown": len(scored) - len(known),
        "called_graph": sum(bool(r.get("graph_called")) for r in known),
        "got_graph_result": sum(bool(r.get("graph_got_result")) for r in known),
    }


def case_rates(rows: Iterable[Mapping[str, Any]]) -> dict[str, float]:
    by_case: dict[str, list[bool]] = {}
    for row in _scored(rows):
        by_case.setdefault(str(row["case_id"]), []).append(row["result"] == CORRECT)
    return {case_id: mean(hits) for case_id, hits in by_case.items()}


def compare(
    rows: Sequence[Mapping[str, Any]], better: str, base: str, case_ids: Sequence[str], bar: Bar
) -> dict[str, Any]:
    high = case_rates(r for r in rows if r["arm"] == better)
    low = case_rates(r for r in rows if r["arm"] == base)
    present = [c for c in case_ids if c in high and c in low]
    diffs = [high[c] - low[c] for c in present]
    decided = decide(
        diffs,
        bar=bar.yes_gap,
        no_below=bar.no_below,
        resamples=RESAMPLES,
        seed=bar.seed,
        next_test="",
    )
    return {
        "better": better,
        "base": base,
        "cases": len(present),
        "missing": sorted(set(case_ids) - set(present)),
        "gap": round(decided.mean_diff, 4),
        "low": round(decided.low, 4),
        "high": round(decided.high, 4),
        "sd": round(pstdev(diffs), 4) if len(diffs) > 1 else 0.0,
        "reading": VERDICT_WORDS[decided.verdict],
    }


def settling_run(comparison: Mapping[str, Any], bar: Bar, cost_per_answer: float) -> dict[str, Any]:
    gap, cases = float(comparison["gap"]), int(comparison["cases"])
    margin = gap if gap >= bar.yes_gap else bar.no_below - gap
    needed = math.ceil((Z_95 * float(comparison["sd"]) / max(margin, 0.02)) ** 2)
    total = max(needed, cases + 1)
    extra = (total - cases) * bar.runs * 2
    return {"cases": total, "extra_answers": extra, "cost_usd": round(extra * cost_per_answer, 2)}


def graph_use(rows: Sequence[Mapping[str, Any]], arms: Iterable[str], bar: Bar) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for arm in arms:
        stats = arm_stats([r for r in rows if r["arm"] == arm])
        share = stats["got_graph_result"] / stats["tools_known"] if stats["tools_known"] else None
        out[arm] = {"called": stats["called_graph"], "got_result": stats["got_graph_result"], "share": share}
    out["rarely_used"] = sorted(
        a for a in out if a in ("B", "C", "D") and (out[a]["share"] is None or out[a]["share"] < bar.graph_share)
    )
    return out


def _guards(rows: Sequence[Mapping[str, Any]], cases: Sequence[Mapping[str, Any]], bar: Bar) -> dict[str, Any]:
    guards: dict[str, Any] = {"saw_more": sorted({str(r["case_id"]) for r in rows if r.get("saw_more")})}
    guards["leak_cases"] = sum("company_answer" in c for c in cases)
    arms = {str(r["arm"]) for r in rows}
    if not {"A", "C"} <= arms:
        return guards
    narrow = [str(c["id"]) for c in cases if c["tier"] == "narrow"]
    head = [str(c["id"]) for c in cases if c["tier"] in HEADLINE_TIERS]
    comparison = compare(rows, "C", "A", narrow, bar)
    high = case_rates(r for r in rows if r["arm"] == "C")
    low = case_rates(r for r in rows if r["arm"] == "A")
    guards["narrow"] = {
        **comparison,
        "holds": comparison["gap"] >= -bar.narrow_guard,
        "dropped": sorted(c for c in narrow if c in high and c in low and high[c] < low[c]),
    }
    wrong = {}
    for arm in ("A", "C"):
        wrong[arm] = arm_stats([r for r in rows if r["arm"] == arm and r["case_id"] in head])["wrong_share"]
    guards["confident_wrong"] = {**wrong, "holds": (wrong["C"] or 0) <= (wrong["A"] or 0)}
    return guards


def _room_check(
    rows: Sequence[Mapping[str, Any]], cases: Sequence[Mapping[str, Any]], bar: Bar
) -> dict[str, Any] | None:
    picked = [r for r in rows if r["arm"] == "A" and r["tier"] in HEADLINE_TIERS]
    if not picked:
        return None
    stats = arm_stats(picked)
    share = stats["correct_share"]
    per_answer = stats["cost_usd"] / stats["answers"] if stats["answers"] else 0.0
    answered = {str(r["case_id"]) for r in picked}
    unasked = sum(1 for c in cases if c["tier"] in HEADLINE_TIERS and str(c["id"]) not in answered)
    not_counted = stats["harness_failed"] + stats["unscored"] + unasked
    if not_counted or share is None:
        decision = RERUN_FIRST
    else:
        decision = STOP if share >= bar.room_check else GO_ON
    return {
        "share": share,
        "correct": stats[CORRECT],
        "scored": stats["scored"],
        "not_counted": not_counted,
        "line": bar.room_check,
        "decision": decision,
        "cost_per_answer": round(per_answer, 4),
        "stage_3_cost": round(per_answer * STAGE_3_ANSWERS, 2),
    }


def _result_rows(
    comparisons: Mapping[str, Mapping[str, Any]], shape_wins: Mapping[str, int] | None
) -> list[dict[str, str]]:
    def lands(*conditions: str) -> str:
        if ABSENT in conditions:
            return "no" if FALSE in conditions else "can't read yet"
        if FALSE in conditions:
            return "no"
        return "not clear" if UNCLEAR in conditions else "yes"

    def wins(name: str) -> str:
        found = comparisons.get(name)
        if found is None:
            return ABSENT
        return {YES: TRUE, NO: FALSE}.get(str(found["reading"]), UNCLEAR)

    def level(name: str) -> str:
        found = comparisons.get(name)
        if found is None:
            return ABSENT
        if found["reading"] == CANT_TELL:
            return UNCLEAR
        return TRUE if found["reading"] == NO and abs(float(found["gap"])) < LEVEL_GAP else FALSE

    tiers = [wins("C_vs_A_medium"), wins("C_vs_A_wide")]
    no_tier_win = ABSENT if ABSENT in tiers else FALSE if TRUE in tiers else TRUE
    rare = ABSENT
    if shape_wins is not None:
        narrow = shape_wins["ahead"] * 2 < shape_wins["shapes"]
        rare = wins("C_vs_A") if wins("C_vs_A") != TRUE else (TRUE if narrow else FALSE)
    return [
        {
            "result": "C well ahead of A, and of E on multi-hop",
            "means": "The graph earns its place",
            "do": "Keep building; size the tool and rollout from the curve",
            "lands": lands(wins("C_vs_A"), wins("C_vs_E_multi_hop")),
        },
        {
            "result": "C well ahead of A, and E about level with C",
            "means": "Structured facts help; the graph itself doesn't add much",
            "do": "Move exact answers to a table route and shrink the graph's job",
            "lands": lands(wins("C_vs_A"), level("C_vs_E")),
        },
        {
            "result": "A about level with C at all tiers",
            "means": "Search and reading are enough on this company",
            "do": "Stop funding extraction for answers until a real instance says otherwise",
            "lands": lands(level("C_vs_A"), no_tier_win),
        },
        {
            "result": "B about level with A, C well ahead",
            "means": "The tool was the gap",
            "do": "Ticket 14 is the priority",
            "lands": lands(level("B_vs_A"), wins("C_vs_A")),
        },
        {
            "result": "D well ahead of C",
            "means": "The idea works and our extraction falls short",
            "do": "Spend on extraction and entity resolution before more tools",
            "lands": lands(wins("D_vs_C")),
        },
        {
            "result": "C wins only on questions rarer than people ask",
            "means": "Real but narrow",
            "do": "Offer it as a specialist tool, not a default",
            "lands": lands(rare),
        },
    ]


def _shape_wins(
    rows: Sequence[Mapping[str, Any]], cases: Sequence[Mapping[str, Any]], bar: Bar
) -> dict[str, int] | None:
    arms = {str(r["arm"]) for r in rows}
    if not {"A", "C"} <= arms:
        return None
    high = case_rates(r for r in rows if r["arm"] == "C")
    low = case_rates(r for r in rows if r["arm"] == "A")
    by_shape: dict[int, list[float]] = {}
    for case in cases:
        case_id = str(case["id"])
        if case["tier"] in HEADLINE_TIERS and case_id in high and case_id in low:
            by_shape.setdefault(int(case["shape"]), []).append(high[case_id] - low[case_id])
    return {"shapes": len(by_shape), "ahead": sum(mean(d) >= bar.yes_gap for d in by_shape.values())}


def build_report(
    rows: Sequence[Mapping[str, Any]],
    cases: Sequence[Mapping[str, Any]],
    raw_lock: Mapping[str, Any],
    agreement: Mapping[str, Any],
    score_cost_usd: float,
) -> dict[str, Any]:
    bar = Bar.from_lock(raw_lock)
    arms = sorted({str(r["arm"]) for r in rows})
    tables: dict[str, dict[str, Any]] = {}
    for arm in arms:
        own = [r for r in rows if r["arm"] == arm]
        tables[arm] = {"all": arm_stats(own)}
        for tier in TIER_ORDER:
            tables[arm][tier] = arm_stats([r for r in own if r["tier"] == tier])
    ids = {
        "head": [str(c["id"]) for c in cases if c["tier"] in HEADLINE_TIERS],
        "covered": [str(c["id"]) for c in cases if c["tier"] in HEADLINE_TIERS and c["covered_by_slice_1"]],
        "medium": [str(c["id"]) for c in cases if c["tier"] == "medium"],
        "wide": [str(c["id"]) for c in cases if c["tier"] == "wide"],
        "multi_hop": [
            str(c["id"]) for c in cases if c["tier"] in HEADLINE_TIERS and int(c["shape"]) in MULTI_HOP_SHAPES
        ],
    }
    wanted = {
        "C_vs_A": ("C", "A", "head"),
        "C_vs_A_covered": ("C", "A", "covered"),
        "C_vs_A_medium": ("C", "A", "medium"),
        "C_vs_A_wide": ("C", "A", "wide"),
        "B_vs_A": ("B", "A", "head"),
        "D_vs_C": ("D", "C", "head"),
        "C_vs_E": ("C", "E", "head"),
        "C_vs_E_multi_hop": ("C", "E", "multi_hop"),
    }
    comparisons = {
        name: compare(rows, better, base, ids[group], bar)
        for name, (better, base, group) in wanted.items()
        if better in arms and base in arms
    }
    use = graph_use(rows, arms, bar)
    report: dict[str, Any] = {
        "lock_version": raw_lock.get("version"),
        "arms": arms,
        "tables": tables,
        "comparisons": comparisons,
        "graph_use": use,
        "guards": _guards(rows, cases, bar),
        "room_check": _room_check(rows, cases, bar),
        "agreement": agreement,
        "agreement_bar": bar.agreement,
        "score_cost_usd": score_cost_usd,
        "answer_cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in rows), 4),
        "results": _result_rows(comparisons, _shape_wins(rows, cases, bar)),
        "thresholds": {"yes_gap": bar.yes_gap, "no_below": bar.no_below},
    }
    report["headline"] = _headline(report, bar, rows)
    if report["headline"].get("blocks"):
        for row in report["results"]:
            if row["lands"] != "can't read yet":
                row["lands"] = HELD_BACK
    return report


def _blocks(report: Mapping[str, Any], bar: Bar) -> list[str]:
    blocks: list[str] = []
    headline = report["comparisons"].get("C_vs_A") or {}
    if headline.get("missing"):
        blocks.append(f"{len(headline['missing'])} cases have no scored answer in one arm, so rerun them")
    share = report["agreement"].get("share")
    if share is None:
        blocks.append("no second judge checked the scoring")
    elif share < bar.agreement:
        blocks.append(f"the second judge agreed on only {share:.0%}, under the {bar.agreement:.0%} bar")
    if report["graph_use"].get("A", {}).get("called"):
        blocks.append("arm A called a graph tool, so the arms aren't distinct")
    if "C" in report["graph_use"].get("rarely_used", []):
        blocks.append("arm C rarely got a graph result, so a small gap doesn't mean the graph has no value")
    return blocks


def _headline(report: Mapping[str, Any], bar: Bar, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    comparison = report["comparisons"].get("C_vs_A")
    if comparison is None:
        return {"kind": "room_check" if report["room_check"] and report["arms"] == ["A"] else "partial"}
    blocks = _blocks(report, bar)
    reading = CANT_TELL if blocks else comparison["reading"]
    out: dict[str, Any] = {"kind": "comparison", "reading": reading, "blocks": blocks}
    if reading == CANT_TELL:
        priced = [r for r in rows if r["arm"] in ("A", "C")]
        per_answer = sum(float(r.get("cost_usd") or 0) for r in priced) / len(priced) if priced else 0.0
        out["settling_run"] = settling_run(comparison, bar, per_answer)
    return out


def _arm_name(arm: str) -> str:
    return f"{arm}. {ARMS.get(arm, 'Arm')}"


def _summary_lines(report: Mapping[str, Any]) -> list[str]:
    headline = report["headline"]
    thresholds = report["thresholds"]
    lines: list[str] = []
    if headline["kind"] == "room_check":
        room = report["room_check"]
        lines.append(
            f"**Room check: the no-graph agent got {_pct(room['share'])} right on the medium and wide cases, "
            f"against a {_pct(room['line'])} line.**"
        )
        if room["decision"] == RERUN_FIRST:
            lines.append(
                f"Rerun first. {room['not_counted']} medium or wide answers are missing or couldn't be scored, so this share covers "
                "only part of the cases and can't say whether to stop or go on."
            )
        elif room["decision"] == STOP:
            lines.append(
                "Stop here. These questions don't leave enough room to show a gap, so make the company bigger or the "
                "questions harder before paying for anything else."
            )
        else:
            lines.append(
                f"There's room to show a gap. The next stage is arm B on all {STAGE_3_ANSWERS} cases, about "
                f"{_usd(room['stage_3_cost'])} at this run's {_usd(room['cost_per_answer'])} per answer. It needs its "
                "own OK."
            )
        share = report["agreement"].get("share")
        if share is None or share < report["agreement_bar"]:
            lines.append(f"The second judge agreed on {_pct(share)} of what it checked, so check the scoring first.")
        return lines
    if headline["kind"] == "partial":
        lines.append(
            f"**Arms so far: {', '.join(report['arms'])}. There's no result yet, because arm A or C is missing.**"
        )
        rarely = report["graph_use"].get("rarely_used") or []
        if rarely:
            lines.append(f"Arm {', '.join(rarely)} rarely got a graph result. Fix that before the comparison.")
        return lines
    comparison = report["comparisons"]["C_vs_A"]
    gap = (
        f"Arm C is {_points(comparison['gap'])} points against arm A, with a likely range of "
        f"{_points(comparison['low'])} to {_points(comparison['high'])}, over {comparison['cases']} medium and wide cases."
    )
    if headline["reading"] == YES:
        lines.append(f"**Yes: the graph helps on these questions.** {gap}")
    elif headline["reading"] == NO:
        lines.append(f"**No: the range rules out a {thresholds['no_below'] * 100:.0f}-point gain.** {gap}")
    else:
        lines.append(f"**Can't tell yet.** {gap}")
        for block in headline["blocks"]:
            lines.append(f"- Held back because {block}.")
        run = headline["settling_run"]
        lines.append(
            f"If this gap holds, settling it takes about {run['cases']} medium and wide cases: {run['extra_answers']} "
            f"more answers, about {_usd(run['cost_usd'])} at this run's cost per answer, as a new lock version."
        )
        if run["cases"] > TOO_LARGE_CASES:
            lines.append(
                "That's a large run for a gap this small. Buy it only if a gain this size would change what we do."
            )
    landed = [row for row in report["results"] if row["lands"] == "yes"]
    for row in landed:
        lines.append(f"**What to do:** {row['do']}. ({row['result']}: {row['means'].lower()}.)")
    if not landed and headline["reading"] != CANT_TELL:
        lines.append("**What to do:** no row of the table below fits yet, so read it against the arms still to run.")
    return lines


def _arm_table(report: Mapping[str, Any]) -> list[str]:
    header = (
        "| Arm | Tier | Answers | Correct | Honest, incomplete | Confident, wrong | No answer (timed out, over spend limit) | Not scored | "
        "Cost per correct | Median time | Within 5 min | Median tool calls | Got a graph result |"
    )
    lines = [header, "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for arm in report["arms"]:
        for tier in (*TIER_ORDER, "all"):
            s = report["tables"][arm][tier]
            if not s["answers"]:
                continue
            within = f"{s['within_5_min']} of {s['timed']}" if s["timed"] else "not recorded"
            seconds = f"{s['median_s']:.0f} s" if s["median_s"] is not None else "not recorded"
            lines.append(
                f"| {arm} | {tier} | {s['answers']} | {s[CORRECT]} ({_pct(s['correct_share'])}) | {s[INCOMPLETE]} | "
                f"{s[WRONG]} | {s[NO_ANSWER]} ({s['timed_out']}, {s['spend_stopped']}) | {s['harness_failed'] + s['unscored']} | "
                f"{_usd(s['cost_per_correct'])} | {seconds} | {within} | {_or_unknown(s['median_tool_calls'])} | "
                f"{s['got_graph_result']}{_unknown_note(s['tools_unknown'])} |"
            )
    return lines


def _comparison_line(label: str, comparison: Mapping[str, Any], note: str = "") -> str:
    missing = f"; {len(comparison['missing'])} cases missing" if comparison["missing"] else ""
    return (
        f"| {label} | {comparison['cases']} | {_points(comparison['gap'])} | {_points(comparison['low'])} to "
        f"{_points(comparison['high'])} | {comparison['reading']}{note}{missing} |"
    )


def _guard_lines(report: Mapping[str, Any]) -> list[str]:
    guards = report["guards"]
    lines: list[str] = []
    narrow = guards.get("narrow")
    if narrow:
        state = "holds" if narrow["holds"] else "fails, so read these cases one by one"
        dropped = f" Cases where C did worse: {', '.join(narrow['dropped'])}." if narrow["dropped"] else ""
        lines.append(
            f"- **Narrow control:** C is {_points(narrow['gap'])} points against A, and this guard {state}.{dropped}"
        )
    wrong = guards.get("confident_wrong")
    if wrong:
        state = "holds" if wrong["holds"] else "fails"
        lines.append(
            f"- **Confident and wrong doesn't rise, on the medium and wide cases:** A {_pct(wrong['A'])}, "
            f"C {_pct(wrong['C'])}, so this guard {state}."
        )
    saw = guards["saw_more"]
    if saw:
        lines.append(
            f"- **Access:** these answers match the company-wide truth, not the asker's, so check them by hand: {', '.join(saw)}."
        )
    else:
        lines.append(
            f"- **Access:** no answer matched the company-wide truth instead of the asker's, on the {guards['leak_cases']} "
            "cases where the two differ. This is the only access check here, so it doesn't prove there was no leak."
        )
    return lines


def render_markdown(report: Mapping[str, Any]) -> str:
    lines = [f"# Test B result: {report['lock_version']}", "", "\n\n".join(_summary_lines(report)), ""]
    lines += ["## Confident and wrong", ""]
    for arm in report["arms"]:
        s = report["tables"][arm]["all"]
        lines.append(f"- {_arm_name(arm)}: {s[WRONG]} of {s['scored']} scored answers ({_pct(s['wrong_share'])})")
    lines += ["", "## Each arm by tier", "", *_arm_table(report), ""]
    comparisons = report["comparisons"]
    if comparisons:
        lines += [
            "## The comparisons",
            "",
            "| Comparison | Cases | Gap (points) | Likely range | Reading |",
            "|---|---:|---:|---|---|",
        ]
        labels = {
            "C_vs_A": ("**C against A, all medium and wide (the headline)**", ""),
            "C_vs_A_covered": (
                "C against A, cases slice 1 covers",
                ", low power: too few cases to show anything but a large gap",
            ),
            "C_vs_A_medium": ("C against A, medium", ", low power"),
            "C_vs_A_wide": ("C against A, wide", ", low power"),
            "B_vs_A": ("B against A", ""),
            "D_vs_C": ("D against C", ""),
            "C_vs_E": ("C against E", ""),
            "C_vs_E_multi_hop": ("C against E, multi-hop", ", low power"),
        }
        for name, (label, note) in labels.items():
            if name in comparisons:
                lines.append(_comparison_line(label, comparisons[name], note))
        lines.append("")
    if report["guards"].get("narrow") or report["guards"]["saw_more"]:
        lines += ["## Guards", "", *_guard_lines(report), ""]
    if report["room_check"] and report["headline"]["kind"] != "room_check":
        room = report["room_check"]
        lines += [
            "## Room check",
            "",
            f"Arm A got {_pct(room['share'])} right on the medium and wide cases, against the {_pct(room['line'])} line.",
            "",
        ]
    lines += [
        "## What each result would mean",
        "",
        (
            "Decided before running. A row reads \"can't read yet\" while an arm it needs hasn't run. The last row also "
            "needs reading by hand, since this test doesn't know how often people ask each shape."
        ),
        "",
        "| Result | What it means | What we'd do | Lands here? |",
        "|---|---|---|---|",
    ]
    lines += [f"| {r['result']} | {r['means']} | {r['do']} | {r['lands']} |" for r in report["results"]]
    agreement = report["agreement"]
    not_counted = sum(
        report["tables"][a]["all"]["harness_failed"] + report["tables"][a]["all"]["unscored"] for a in report["arms"]
    )
    lines += [
        "",
        "## How far to trust this",
        "",
        f"- **Second judge{', repeatability only' if agreement.get('repeatability_only') else ''}:** agreed on "
        f"{agreement['agree']} of {agreement['checked']} answers it checked ({_pct(agreement['share'])}), against a "
        f"{_pct(report['agreement_bar'])} bar."
        + (
            " Both judges were the scripted extractor, so this shows the rules give the same result twice, not that "
            "an independent reader agrees."
            if agreement.get("repeatability_only")
            else ""
        ),
        f"- **Not scored:** {not_counted} answers, from a harness failure or an unreadable claim. They aren't counted as wrong.",
        f"- **Cost:** {_usd(report['answer_cost_usd'])} for answers and an estimated {_usd(report['score_cost_usd'])} for scoring.",
        "- **Scope:** generated company, this agent and this model. A result here can decide what we build and fund next, not how the graph does on a customer's documents.",
        "",
    ]
    return "\n".join(lines)
