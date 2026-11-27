#!/usr/bin/env python3
import argparse
import json
import os
import sys
from pathlib import Path

from scripts.ci.nightly_report import bounded
from scripts.ci.shadow_recall import coverage_complete, window_line
from scripts.ci.test_data import missing_config
from scripts.rc.slack_message import escape, field, link, message


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def event_lines(overall: dict, by_event: dict) -> str:
    lines = []
    for name, row in [("all", overall), *sorted(by_event.items())]:
        lines.append(
            f"• {escape(name)}: {row['runs_replayed']} runs, {row['runs_with_real_failures']} with a real defect, "
            f"change-level {percent(row['change_level_recall'])}, test-level {percent(row['test_level_recall'])}, "
            f"size median {percent(row['selection_share_median'])} / p90 {percent(row['selection_share_p90'])}"
        )
    return "\n".join(lines)


def miss_lines(misses: list[dict], total_runs: int, repo: str, withhold: bool, limit: int) -> str:
    if not misses:
        return "none"
    listed = []
    for miss in misses[:limit]:
        commit = link(f"https://github.com/{repo}/commit/{miss['head_sha']}", miss["head_sha"][:10])
        example = "" if withhold else f", e.g. `{escape(miss['missed'][0])}`"
        listed.append(
            f"• run {escape(miss['run_id'])} ({escape(miss['event'])}, {commit}): {miss['missed_count']} tests{example}"
        )
    return bounded(listed, "runs with misses", extra=max(0, total_runs - len(listed)))


def error_lines(section: dict, withhold: bool) -> str:
    if not section["evaluation_errors"] and section["runs_evaluated"]:
        return "none"
    lines = [
        (
            f"• {section['evaluation_errors']} runs failed to evaluate, {section['defect_runs_with_errors']} of them "
            f"with a real defect; {section['runs_evaluated']} runs evaluated"
        )
    ]
    if not withhold:
        lines += [f"• {count} runs: `{escape(reason)}`" for reason, count in section["error_reasons"].items()]
    return "\n".join(lines)


def flaky_lines(flaky: dict, limit: int, withhold: bool) -> str:
    top = flaky.get("top", [])
    if not top:
        return "none"
    if withhold:
        return f"{flaky.get('flaky_candidates', len(top))} candidates; names withheld."
    listed = [f"• `{escape(item['test_id'])}` (score {item['score']}, {item['runs']} runs)" for item in top[:limit]]
    return bounded(listed, "candidates", extra=max(0, flaky.get("flaky_candidates", len(top)) - len(listed)))


def slack_payload(
    repo: str,
    run_id: str,
    sha: str,
    report: dict | None,
    flaky: dict,
    *,
    green: str,
    red: str,
    max_misses: int,
    max_flaky: int,
    gate_runs: int,
    pr_selector: str,
    withhold_details: bool = False,
) -> dict:
    run = link(f"https://github.com/{repo}/actions/runs/{run_id}", f"run {run_id}")
    commit = link(f"https://github.com/{repo}/commit/{sha}", sha[:10])
    if report is None:
        absent = missing_config(dict(os.environ))
        reason = (
            f"Keboola is not configured, missing: {', '.join(absent)}"
            if absent
            else "Keboola is configured but returned no recorded runs"
        )
        return message(
            f"Selection recall weekly: no data ({sha[:10]})",
            [field("Data", escape(reason))],
            colour=green,
            fields=[field("Selection recall weekly", "no data"), field("Commit", commit), field("Run", run)],
        )
    current = report["overall"]
    section = report.get("coverage_selector")
    deciding = "coverage" if pr_selector == "coverage" else "impacted"
    gate_unusable = not section or not coverage_complete(section)
    pr_lane = section.get("pr_lane") if section else None
    if deciding == "coverage":
        miss_runs = len(pr_lane["missed_run_ids"]) if pr_lane else 0
        all_scored = section is not None and section["defect_runs_evaluated"] == section["defect_runs"]
        incomplete = gate_unusable or not pr_lane or not all_scored
    else:
        miss_runs = len(report["missed_run_ids"])
        incomplete = False
    if miss_runs:
        colour, verdict = red, "red"
    elif incomplete:
        colour, verdict = red, "incomplete"
    else:
        colour, verdict = green, "green"
    window = report.get("window")
    sections = [
        *([field("Window", escape(window_line(window)))] if window else []),
        field(f"Impacted selector, last {report['window_days']} days", event_lines(current, report["by_event"])),
        field(
            "Impacted selector misses",
            miss_lines(report["misses"], current["runs_with_missed_tests"], repo, withhold_details, max_misses),
        ),
    ]
    if section:
        basis = "rule layer plus coverage map" if section["map_used"] else "rule layer only, no coverage map built yet"
        sections += [
            field(
                f"Coverage selector ({basis})",
                event_lines(section["overall"], section["by_event"])
                + f"\n• evaluated: every run with a real defect plus {section['green_runs_sampled']} sampled green runs "
                f"(cap {section['green_sample_cap']}); the rest not evaluated: {section['runs_not_evaluated']}"
                + (
                    f"\n• runs with a real defect left out by the cap of {section['defect_run_cap']}: "
                    f"{section['defect_runs_over_cap']}"
                    if section.get("defect_runs_over_cap")
                    else ""
                ),
            ),
            field("Coverage selector evaluation failures", error_lines(section, withhold_details)),
            field(
                "Coverage selector misses",
                miss_lines(
                    section["misses"], section["overall"]["runs_with_missed_tests"], repo, withhold_details, max_misses
                ),
            ),
        ]
        if pr_lane:
            sections.append(
                field(
                    "Coverage selector, pull-request lane (hot scopes sampled as pull requests run them)",
                    event_lines(pr_lane["overall"], {})
                    + "\n"
                    + miss_lines(
                        pr_lane["misses"],
                        pr_lane["overall"]["runs_with_missed_tests"],
                        repo,
                        withhold_details,
                        max_misses,
                    ),
                )
            )
        gate_runs_seen = section["current_selector_on_same_runs"]["runs_with_real_failures"]
        gate = (
            (
                f"Gate for switching selectors: not usable this window. {section['runs_evaluated']} runs evaluated, "
                f"{section['defect_runs_evaluated']} of {section['defect_runs']} runs with a real defect, "
                f"{section['defect_runs_with_errors']} runs with a real defect could not be evaluated."
            )
            if gate_unusable
            else (
                f"Gate for switching selectors: at least {gate_runs} red runs with a real defect and 0 misses over 2 to 4 weeks. "
                f"This window: {gate_runs_seen} runs with a real defect on the runs both selectors could evaluate, "
                f"{section['overall']['runs_with_missed_tests']} coverage misses, "
                f"{section['current_selector_on_same_runs']['runs_with_missed_tests']} impacted-selector misses."
            )
        )
        sections.append(field("Gate", gate))
    sections.append(field("Top flakiness candidates", flaky_lines(flaky, max_flaky, withhold_details)))
    return message(
        f"Selection recall weekly: {verdict}, {miss_runs} runs with misses by the {deciding} selector ({sha[:10]})",
        sections,
        colour=colour,
        fields=[
            field("Selection recall weekly", verdict),
            field("Decided by", f"the {deciding} selector, the one pull requests use"),
            field("Real-defect runs", str(current["runs_with_real_failures"])),
            field("Data", f"{escape(report.get('source', 'keboola'))}, configured"),
            field("Commit", commit),
            field("Run", run),
        ],
    )


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Slack message for the weekly selection recall report.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--recall", type=Path, required=True, help="shadow_recall.py JSON report; may be absent")
    parser.add_argument("--flaky", type=Path, required=True, help="flakiness_score.py JSON report; may be absent")
    parser.add_argument("--slack-out", type=Path, required=True)
    parser.add_argument("--green", required=True, help="attachment colour when the deciding selector missed nothing")
    parser.add_argument("--red", required=True, help="attachment colour when the deciding selector missed, #RRGGBB")
    parser.add_argument(
        "--pr-selector",
        required=True,
        help="the PR_SELECTION repository variable: coverage, or anything else (also empty) for impacted",
    )
    parser.add_argument("--max-misses", type=int, required=True, help="missed runs listed per selector")
    parser.add_argument("--max-flaky", type=int, required=True, help="flakiness candidates listed")
    parser.add_argument("--gate-runs", type=int, required=True, help="red runs with a real defect the gate asks for")
    parser.add_argument("--withhold-details", action="store_true", help="leave test names out of the message")
    args = parser.parse_args()
    payload = slack_payload(
        args.repo,
        args.run_id,
        args.sha,
        read_json(args.recall),
        read_json(args.flaky) or {},
        green=args.green,
        red=args.red,
        max_misses=args.max_misses,
        max_flaky=args.max_flaky,
        gate_runs=args.gate_runs,
        pr_selector=args.pr_selector,
        withhold_details=args.withhold_details,
    )
    args.slack_out.write_text(json.dumps(payload), encoding="utf-8")
    print(payload["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
