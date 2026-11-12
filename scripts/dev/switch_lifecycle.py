from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from app.switches import SWITCHES

STATE_NEW = "new"
STATE_STALE = "stale"
STATE_DEFAULT_ON = "default-on"
STATE_OVERDUE = "overdue"
FAILING_STATES = (STATE_STALE, STATE_OVERDUE)


@dataclass(frozen=True)
class RolloutReport:
    name: str
    issue: int | str | None
    introduced: str | None
    age_days: int | None
    default_on_since: str | None
    days_default_on: int | None
    state: str


def days_since(iso_date: str | None, today: date) -> int | None:
    if iso_date is None:
        return None
    return (today - date.fromisoformat(iso_date)).days


def build_reports(today: date, overdue_days: int, stale_days: int) -> list[RolloutReport]:
    reports = []
    for switch in SWITCHES:
        if switch.purpose != "rollout":
            continue
        age_days = days_since(switch.introduced, today)
        days_default_on = days_since(switch.default_on_since, today)
        if days_default_on is None:
            state = STATE_STALE if age_days is not None and age_days > stale_days else STATE_NEW
        elif days_default_on > overdue_days:
            state = STATE_OVERDUE
        else:
            state = STATE_DEFAULT_ON
        reports.append(
            RolloutReport(
                name=switch.name,
                issue=switch.issue,
                introduced=switch.introduced,
                age_days=age_days,
                default_on_since=switch.default_on_since,
                days_default_on=days_default_on,
                state=state,
            )
        )
    return sorted(reports, key=lambda report: (-(report.age_days or 0), report.name))


def render_text(reports: list[RolloutReport], overdue_days: int, stale_days: int) -> str:
    lines = [f"Rollout switches: {len(reports)}", ""]
    lines.append(f"{'switch':<36} {'state':<11} {'age (days)':>10}  default on since")
    for report in reports:
        age = "-" if report.age_days is None else str(report.age_days)
        since = report.default_on_since or "-"
        lines.append(f"{report.name:<36} {report.state:<11} {age:>10}  {since}")
    stale = [report for report in reports if report.state == STATE_STALE]
    if stale:
        lines.append("")
        lines.append(f"STALE: default off for more than {stale_days} days since introduced")
        for report in stale:
            lines.append(
                f"  {report.name}: introduced {report.introduced} ({report.age_days} days), still default off. "
                'Flip it to default=True with default_on_since, remove the feature, or reclassify it as purpose="config" with a one-line reason.'
            )
    overdue = [report for report in reports if report.state == STATE_OVERDUE]
    if overdue:
        lines.append("")
        lines.append(f"OVERDUE: default on for more than {overdue_days} days")
        for report in overdue:
            lines.append(
                f"  {report.name}: default on since {report.default_on_since} ({report.days_default_on} days). "
                'Remove the switch and its off path, or reclassify it as purpose="kill" with a one-line reason.'
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report the lifecycle state of every rollout switch.")
    parser.add_argument(
        "--overdue-days",
        type=int,
        required=True,
        help="a rollout switch default-on for more than this many days is overdue",
    )
    parser.add_argument(
        "--stale-days",
        type=int,
        required=True,
        help="a rollout switch still default-off this many days after it was introduced is stale",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    reports = build_reports(datetime.now(UTC).date(), args.overdue_days, args.stale_days)
    if args.json:
        payload = {
            "overdue_days": args.overdue_days,
            "stale_days": args.stale_days,
            "switches": [report.__dict__ for report in reports],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(render_text(reports, args.overdue_days, args.stale_days))
    return 1 if any(report.state in FAILING_STATES for report in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
