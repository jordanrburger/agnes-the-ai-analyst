from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

try:
    from scripts.dev import pr_next_step
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.dev import pr_next_step

from scripts.dev.pr_next_step import RELEASE_CUT_LABEL, Signals, SignalsUnavailable, State, Verdict

LIST_LIMIT = 1000
MARKER = "<!-- stale-pr-sweep:{state}:{head} -->"
MARKER_PREFIX = "<!-- stale-pr-sweep:"
WORKERS = 6
READ_ATTEMPTS = 2
DRAFT_STEP = (
    "It is a draft, so Devin does not review it and nothing can merge it. If it is finished and you want it "
    "shipped: `gh pr ready {n}`; from then on it merges once Devin and CI are green. If it stays a draft on "
    "purpose (a safety net, a CI vehicle, blocked on a question), say why in the PR body, or ignore this if "
    "it already does. If it is no longer needed, close it."
)


class Route(StrEnum):
    AUTHOR = "author"
    HUMAN = "human"
    MOVING = "moving"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class OpenPr:
    number: int
    title: str
    author: str
    author_is_bot: bool
    updated_at: datetime
    release_cut: bool


@dataclass(frozen=True)
class Row:
    pr: int
    title: str
    author: str
    idle_hours: int
    release_cut: bool
    route: Route
    verdict: str
    state: str
    head: str
    step: str

    @property
    def marker(self) -> str:
        return MARKER.format(state=self.state, head=self.head)

    def comment(self) -> str:
        days = self.idle_hours // 24
        opening = f"**Stale-PR sweep** @{self.author}: no activity on this PR for {days} day(s).\n\n"
        if self.state == State.DRAFT:
            return f"{opening}{DRAFT_STEP.format(n=self.pr)}\n\n{self.marker}\n"
        return (
            f"{opening}`pr_next_step` reads it as **{self.verdict}** `[{self.state}]` at `{self.head[:9]}`. "
            "The step it gives whoever works on this PR, you or your agent:\n\n"
            f"> {self.step}\n\n"
            f"Run `python3 scripts/dev/pr_next_step.py {self.pr}` (skill `pr-next-step`) for the live verdict. "
            "If the PR is no longer needed, close it.\n\n"
            f"{self.marker}\n"
        )


def route(pr: OpenPr, decision: pr_next_step.Decision, signals: Signals) -> Route:
    if pr.author_is_bot or signals.author_type != "User":
        return Route.HUMAN
    if decision.verdict in (Verdict.WAIT, Verdict.DONE):
        return Route.MOVING
    if decision.state == State.DRAFT and signals.parent_pr is not None:
        return Route.MOVING
    if not decision.author_can_clear:
        return Route.HUMAN
    return Route.AUTHOR


def _read(number: int, collect_signals: Callable[[int], Signals]) -> Signals:
    for _ in range(READ_ATTEMPTS - 1):
        try:
            return collect_signals(number)
        except SignalsUnavailable:
            continue
    return collect_signals(number)


def classify_pr(pr: OpenPr, collect_signals: Callable[[int], Signals], now: datetime) -> Row:
    idle = int((now - pr.updated_at).total_seconds() // 3600)
    try:
        signals = _read(pr.number, collect_signals)
    except SignalsUnavailable as exc:
        return Row(pr.number, pr.title, pr.author, idle, pr.release_cut, Route.UNKNOWN, "", "", "", str(exc))
    decision = pr_next_step.classify(signals, now=now)
    return Row(
        pr.number,
        pr.title,
        pr.author,
        idle,
        pr.release_cut,
        route(pr, decision, signals),
        str(decision.verdict),
        str(decision.state),
        decision.head,
        decision.step,
    )


def targets(prs: Iterable[OpenPr], *, now: datetime, stale_after: timedelta) -> list[OpenPr]:
    return sorted(
        (pr for pr in prs if pr.release_cut or now - pr.updated_at > stale_after),
        key=lambda pr: (not pr.release_cut, pr.updated_at),
    )


def sweep(
    prs: Iterable[OpenPr],
    collect_signals: Callable[[int], Signals],
    *,
    now: datetime,
    stale_after: timedelta,
    workers: int = WORKERS,
) -> list[Row]:
    chosen = targets(prs, now=now, stale_after=stale_after)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda pr: classify_pr(pr, collect_signals, now), chosen))


def _gh(*args: str) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()}")
    return proc.stdout


def parse_open_prs(raw: list[dict], *, limit: int = LIST_LIMIT) -> list[OpenPr]:
    if len(raw) >= limit:
        raise SystemExit(f"gh pr list returned {len(raw)} PRs, the limit; the list is truncated. Raise LIST_LIMIT.")
    return [
        OpenPr(
            number=item["number"],
            title=item["title"],
            author=(item.get("author") or {}).get("login") or "",
            author_is_bot=bool((item.get("author") or {}).get("is_bot")),
            updated_at=datetime.fromisoformat(item["updatedAt"]),
            release_cut=any(label["name"] == RELEASE_CUT_LABEL for label in item.get("labels") or []),
        )
        for item in raw
    ]


def list_open_prs(repo: str) -> list[OpenPr]:
    raw = json.loads(
        _gh(
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            str(LIST_LIMIT),
            "--json",
            "number,title,author,updatedAt,labels",
        )
    )
    return parse_open_prs(raw)


def already_posted(repo: str, row: Row) -> bool:
    bodies = _gh(
        "api",
        "--paginate",
        f"repos/{repo}/issues/{row.pr}/comments?per_page=100",
        "--jq",
        f'.[] | select(.body | contains("{MARKER_PREFIX}")) | .body',
    )
    return row.marker in bodies


def post(repo: str, row: Row) -> bool:
    if already_posted(repo, row):
        return False
    subprocess.run(
        ["gh", "pr", "comment", str(row.pr), "-R", repo, "-F", "-"], input=row.comment(), text=True, check=True
    )
    return True


SECTIONS = (
    (Route.HUMAN, "Only a person can clear these"),
    (Route.AUTHOR, "The author has the next step (a comment goes to each)"),
    (Route.UNKNOWN, "Signals could not be read; look at these by hand"),
    (Route.MOVING, "Still moving on their own"),
)


def _line(row: Row) -> str:
    verdict = f"{row.verdict} [{row.state}]" if row.verdict else "unknown"
    return f"- #{row.pr} {row.title} (@{row.author}, idle {row.idle_hours} h): {verdict}\n  {row.step}"


def bridge_stalled(last_success: datetime | None, now: datetime) -> bool:
    return last_success is None or now - last_success > pr_next_step.BRIDGE_STALE_AFTER


def report(rows: list[Row], *, posted: dict[int, bool] | None = None, stalled: bool | None = False) -> str:
    lines: list[str] = []
    cuts = [r for r in rows if r.release_cut]
    if cuts:
        lines.append("## Release cut open (daily-cut.yml skips while one is open)")
        lines.extend(_line(r) for r in cuts)
    if stalled is None:
        lines.append("## The Devin approval bridge's state could not be read; check it by hand")
    elif stalled:
        lines.append("## The Devin approval bridge is not running; no PR gets approved until it is fixed")
    for section, title in SECTIONS:
        chosen = [r for r in rows if r.route == section and not r.release_cut]
        if not chosen:
            continue
        lines.append(f"## {title} ({len(chosen)})")
        for r in chosen:
            note = ""
            if posted is not None and r.route == Route.AUTHOR:
                note = " (commented)" if posted.get(r.pr) else " (same comment already there)"
            lines.append(_line(r) + note)
    return "\n".join(lines) if lines else "No stale PRs."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify every open PR idle longer than --hours with pr_next_step, and say who has the next "
        "step: the author (a PR comment) or a person. Posts nothing without --post."
    )
    parser.add_argument("--repo", default=None, help="owner/name; defaults to the current checkout's repository")
    parser.add_argument("--hours", type=int, default=24, help="a PR is stale when not updated for this long")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--post", action="store_true", help="comment on each PR whose author has the next step")
    args = parser.parse_args(argv)
    repo = args.repo or pr_next_step._repo()
    now = datetime.now(UTC)
    try:
        stalled: bool | None = bridge_stalled(pr_next_step.bridge_last_success(repo), now)
    except SignalsUnavailable:
        stalled = None
    rows = sweep(
        list_open_prs(repo),
        lambda n: pr_next_step.collect(repo, n),
        now=now,
        stale_after=timedelta(hours=args.hours),
    )
    posted = {r.pr: post(repo, r) for r in rows if r.route == Route.AUTHOR} if args.post else None
    if args.json:
        print(
            json.dumps(
                {
                    "bridge_stalled": stalled,
                    "rows": [{**asdict(r), "posted": (posted or {}).get(r.pr)} for r in rows],
                },
                default=str,
            )
        )
    else:
        print(report(rows, posted=posted, stalled=stalled))
    return 0


if __name__ == "__main__":
    sys.exit(main())
