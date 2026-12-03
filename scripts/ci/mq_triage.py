"""Explain why the merge queue ejected a PR, and say what its owner does next.

The Claude Code desktop CI monitor wakes a session on CI failures on the PR
head, on PR-vs-main merge conflicts and on review comments. It never sees the
merge queue: merge-group CI runs on temporary ``gh-readonly-queue/main/pr-<N>-<sha>``
branches, so the PR head stays green while the queue removes the PR
(``RemovedFromMergeQueueEvent``) and turns auto-merge off. This script reads
those removals for the skill ``merge-queue-babysit``. It is read-only on GitHub:
it never enqueues, dequeues, pushes or comments. Locally it fetches the commits it
reads without writing a ref, and builds its trial merges in a throwaway object
directory, so the repository it runs in gains no ref, no working-tree change and
no object from them.

``own`` lists the session user's own open PRs that are in the queue, or were
removed from it and not queued again. A PR is own when the user ``gh`` runs as
is its author, or a commit on it carries that user as author or as a
``Co-Authored-By`` trailer, matched by login or by one of the user's email
addresses (``gh api user/emails`` when the token has the ``user`` scope, the
GitHub noreply forms, ``git config user.email``, and ``--email``).

``triage <PR>`` takes the PR's latest removal that was not a landing (or the
merge-group run given with ``--run``) and:

1. finds the merge-group workflow runs of that group: the removal event's
   ``beforeCommit`` is the merge-group head commit, so the runs are the
   ``merge_group`` runs whose ``head_sha`` it is;
2. reads every job with a failed step, except the aggregator jobs. fail-fast
   marks sibling jobs ``cancelled``, and even the failing job can end
   ``cancelled`` while its test step is ``failure``, so the step decides. From
   each log it takes the pytest short summary (``FAILED``/``ERROR``), a
   ``worker 'gwN' crashed`` line, a ``Fatal Python error`` dump with the frames
   of its crashing thread, and the vitest and Playwright failure lists;
3. rebuilds the group by walking the first-parent chain of the merge-group head
   down to the base: each step is a ``Merge pull request #N`` commit whose
   second parent is that PR's head; the walk stops at a commit that had landed
   on the base branch before the run started (its PR's merge commit, merged
   earlier) or at a commit that is not a PR merge;
4. reads the other merge groups of a window around the removal, with their
   compositions and failure signatures, and classifies the removal into one
   class:

   ``own_defect``       the failing test file is in the PR's diff, or the
                        failure recurs in two or more groups and the PR is the
                        only one present in all of them that no green group
                        cleared at the same head.
   ``caused_by_ahead``  the same test reasoning names exactly one PR queued
                        ahead of this one instead, and this PR does not track
                        the failure.
   ``infra_crash``      a worker crash, a ``Fatal Python error``, or a test
                        step that failed with no test summary at all. The crash
                        signature is the outermost frames of the crashing
                        thread in repository code, so one race shows as one
                        signature across PRs.
   ``queue_conflict``   the removal reason is a merge conflict, or no
                        merge-group run exists; confirmed with
                        ``git merge-tree --write-tree`` of the PR head against
                        the base branch plus the PRs in the queue, applied in
                        queue order. The first PR whose addition makes the
                        merge conflict, and the files, are named.
   ``flaky_single``     one test failure that occurs in no other group and is
                        not in the PR's diff, while the same PR head passed that
                        workflow on its own CI or in a green merge group. A first
                        failure without such a pass is ``unknown``.
   ``unknown``          anything else, never a guess.

   With several failures in one group the strongest wins: ``own_defect``, then
   ``caused_by_ahead``, then ``unknown``, then ``infra_crash``, then
   ``flaky_single``.

   Recurrence counts a PR at one head: a group that held an earlier revision
   of a PR says nothing about its current one. When the ejected group tested
   an earlier head than the PR has now, the class still describes that group,
   but the next step is to wait for the review of the current head, never to
   re-enqueue. A ``queue_conflict`` names a PR as the culprit only when it was
   already in the queue at the removal; a PR that entered later and conflicts
   now is reported as the blocker of a re-enqueue, not as the cause.

Removal reasons seen on GitHub (``RemovedFromMergeQueueEvent.reason`` is an
undocumented string): ``merged`` and ``already_merged`` (landed),
``failed_checks`` and ``checks_timed_out`` (CI), ``merge_conflict`` and
``invalid_merge_commit`` (the group could not be built), ``manual``. A reason
outside these is ``unknown``.

The tunables live in ``scripts/ci/mq_triage.json`` next to this script (or
``--config``): base branch, workflows read, aggregator jobs skipped, test step
names, the history window and caps, crash-signature depth, re-enqueue caps and
the queue cycle a babysitting loop paces to. Every key is required; a missing
or unknown key stops the script. ``gh`` supplies authentication; no token is
read, printed or passed on a command line.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(__file__).with_name("mq_triage.json")

OWN_DEFECT = "own_defect"
CAUSED_BY_AHEAD = "caused_by_ahead"
INFRA_CRASH = "infra_crash"
QUEUE_CONFLICT = "queue_conflict"
FLAKY_SINGLE = "flaky_single"
UNKNOWN = "unknown"
CLASS_RANK = (OWN_DEFECT, CAUSED_BY_AHEAD, UNKNOWN, INFRA_CRASH, FLAKY_SINGLE)

LANDED_REASONS = frozenset({"merged", "already_merged"})
CI_REASONS = frozenset({"failed_checks", "checks_timed_out"})
CONFLICT_REASONS = frozenset({"merge_conflict"})
BUILD_REASONS = frozenset({"invalid_merge_commit"})
MANUAL_REASONS = frozenset({"manual"})
QUEUE_GUARD_ACTOR = "github-actions"

TEST = "test"
CRASH = "crash"
KILLED = "killed"
STEP = "step"
LOG_UNAVAILABLE = "log_unavailable"

_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\x1b[ -/]*[0-~]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_PYTEST_SUMMARY = re.compile(r"^=+ short test summary info =+$")
_PYTEST_RESULT = re.compile(r"^(FAILED|ERROR) (\S+?(?:\[[^\]]*\])?)(?: - (.*))?$")
_PYTEST_END = re.compile(r"^=+ .*\bin [0-9.]+s\b.*=+$")
_WORKER_CRASH = re.compile(r"worker '(gw\d+)' crashed while running '([^']+)'")
_WORKER_REPLACED = re.compile(r"replacing crashed worker (gw\d+)|\[(gw\d+)\] node down")
_FATAL = re.compile(r"^Fatal Python error: (.+)$")
_THREAD = re.compile(r"^(Current thread|Thread) 0x[0-9a-f]+ \(most recent call first\):$")
_FRAME = re.compile(r'^\s+File "([^"]+)", line (\S+) in (\S+)$')
_CHECKOUT = re.compile(r"/work/[^/]+/[^/]+/(.+)$")
_VITEST_FAIL = re.compile(r"^\s*FAIL\s+(?:\S+\s+)?(\S+\.(?:test|spec)\.[cm]?[jt]sx?)\s+>\s+(.+?)\s*$")
_VITEST_ORIGIN = re.compile(r'This error originated in "([^"]+)" test file')
_VITEST_UNHANDLED = re.compile(r"Unhandled (?:Errors|Rejection)")
_JS_ERROR = re.compile(r"^[A-Za-z]*(?:Error|Exception)(?: \[[^\]]+\])?: ")
_PLAYWRIGHT_COUNT = re.compile(r"^\s+(\d+) (failed|flaky|skipped|passed|did not run|interrupted)\b")
_PLAYWRIGHT_TEST = re.compile(r"^\s+\[[^\]]+\] › (\S+?):\d+:\d+ › (.+?)\s*$")
_GH_ERROR = re.compile(r"^##\[error\](.*)$")
_MATRIX_SUFFIX = re.compile(r"\s*\((?:shard )?[^()]*\)$")
_MERGE_SUBJECT = re.compile(r"^Merge pull request #(\d+) from ")
_QUEUE_BRANCH = re.compile(r"^gh-readonly-queue/[^/]+/pr-(\d+)-([0-9a-f]{40})$")
_CO_AUTHOR = re.compile(r"^co-authored-by:\s*(.*?)\s*<([^>]+)>\s*$", re.IGNORECASE | re.MULTILINE)
_NOREPLY = re.compile(r"^(?:\d+\+)?([^@]+)@users\.noreply\.github\.com$", re.IGNORECASE)


@dataclass(frozen=True)
class Config:
    base_branch: str
    workflows: tuple[str, ...]
    aggregator_jobs: frozenset[str]
    test_steps: tuple[str, ...]
    history_hours_before: float
    history_hours_after: float
    history_max_groups: int
    max_walk_depth: int
    crash_signature_frames: int
    crash_report_frames: int
    evidence_max_groups: int
    infra_reenqueue_cap: int
    flaky_reenqueue_cap: int
    queue_cycle_minutes: int
    workers: int
    page_size: int


def load_config(path: Path) -> Config:
    raw = json.loads(path.read_text(encoding="utf-8"))
    names = {f.name for f in fields(Config)}
    missing = sorted(names - raw.keys())
    unknown = sorted(raw.keys() - names)
    if missing or unknown:
        raise SystemExit(f"{path}: missing keys {missing}, unknown keys {unknown}")
    return Config(
        base_branch=str(raw["base_branch"]),
        workflows=tuple(raw["workflows"]),
        aggregator_jobs=frozenset(raw["aggregator_jobs"]),
        test_steps=tuple(raw["test_steps"]),
        history_hours_before=float(raw["history_hours_before"]),
        history_hours_after=float(raw["history_hours_after"]),
        history_max_groups=int(raw["history_max_groups"]),
        max_walk_depth=int(raw["max_walk_depth"]),
        crash_signature_frames=int(raw["crash_signature_frames"]),
        crash_report_frames=int(raw["crash_report_frames"]),
        evidence_max_groups=int(raw["evidence_max_groups"]),
        infra_reenqueue_cap=int(raw["infra_reenqueue_cap"]),
        flaky_reenqueue_cap=int(raw["flaky_reenqueue_cap"]),
        queue_cycle_minutes=int(raw["queue_cycle_minutes"]),
        workers=int(raw["workers"]),
        page_size=int(raw["page_size"]),
    )


@dataclass(frozen=True)
class Failure:
    kind: str
    signature: str
    job: str
    step: str
    detail: str = ""
    test_file: str = ""
    frames: tuple[str, ...] = ()
    completed_at: str = ""


@dataclass(frozen=True)
class Member:
    pr: int
    head: str
    commit: str


@dataclass(frozen=True)
class Group:
    head_sha: str
    created_at: datetime
    entry_pr: int
    members: tuple[Member, ...]
    status: str
    run_ids: tuple[int, ...] = ()
    signatures: frozenset[str] = frozenset()

    @property
    def prs(self) -> frozenset[int]:
        return frozenset(m.pr for m in self.members)

    def ahead_of(self, pr: int) -> list[Member]:
        out: list[Member] = []
        for member in self.members:
            if member.pr == pr:
                return out
            out.append(member)
        return out


@dataclass(frozen=True)
class Conflict:
    conflicts: bool
    with_pr: int | None
    files: tuple[str, ...]
    skipped: tuple[int, ...] = ()


@dataclass
class Verdict:
    cls: str
    confidence: str
    culprit: int | None = None
    evidence: list[str] = field(default_factory=list)
    action: str = ""
    conflicts: bool = False
    blocker: int | None = None


def clean_line(line: str) -> str:
    return _CONTROL.sub("", _ANSI.sub("", _TIMESTAMP.sub("", line.rstrip("\r\n"))))


def job_base(name: str) -> str:
    return _MATRIX_SUFFIX.sub("", name).strip()


def repo_path(path: str) -> str | None:
    if "/site-packages/" in path or "/lib/python" in path or not path.startswith("/"):
        return None
    match = _CHECKOUT.search(path)
    return match.group(1) if match else None


def _crash_dumps(lines: Sequence[str]) -> list[tuple[int, str, list[tuple[bool, list[str]]]]]:
    dumps: list[tuple[int, str, list[tuple[bool, list[str]]]]] = []
    index = 0
    while index < len(lines):
        fatal = _FATAL.match(lines[index])
        if not fatal:
            index += 1
            continue
        start = index
        threads: list[tuple[bool, list[str]]] = []
        index += 1
        while index < len(lines) and not lines[index].startswith("Extension modules:"):
            if _FATAL.match(lines[index]):
                break
            thread = _THREAD.match(lines[index])
            if thread:
                threads.append((thread.group(1) == "Current thread", []))
            else:
                frame = _FRAME.match(lines[index])
                if frame and threads:
                    threads[-1][1].append(f"{frame.group(1)}:{frame.group(3)}")
            index += 1
        dumps.append((start, fatal.group(1).strip(), threads))
    return dumps


def crash_frames(threads: list[tuple[bool, list[str]]]) -> list[str]:
    def repo_frames(frames: list[str]) -> list[str]:
        out = []
        for frame in frames:
            path, _, func = frame.rpartition(":")
            rel = repo_path(path)
            if rel is not None:
                out.append(f"{rel}:{func}")
        return out

    current = [frames for is_current, frames in threads if is_current]
    candidates = current or [frames for _, frames in threads if repo_frames(frames)]
    return repo_frames(candidates[0]) if candidates else []


def crash_signature(frames: Sequence[str], depth: int) -> str:
    outermost = list(reversed(frames))[:depth]
    return f"crash:{' < '.join(outermost) if outermost else 'no repository frame'}"


def parse_job_log(text: str, *, job: str, step: str, completed_at: str, cfg: Config) -> list[Failure]:
    lines = [clean_line(line) for line in text.splitlines()]
    base = job_base(job)

    def failure(
        kind: str, signature: str, detail: str = "", test_file: str = "", frames: Sequence[str] = ()
    ) -> Failure:
        return Failure(kind, signature, job, step, detail, test_file, tuple(frames), completed_at)

    results: list[tuple[str, str, str]] = []
    in_summary = False
    for line in lines:
        if _PYTEST_SUMMARY.match(line):
            in_summary = True
            continue
        if in_summary:
            match = _PYTEST_RESULT.match(line)
            if match:
                results.append((match.group(1), match.group(2), match.group(3) or ""))
            elif _PYTEST_END.match(line):
                in_summary = False

    crashed = [r for r in results if _WORKER_CRASH.search(r[2])]
    real = [r for r in results if not _WORKER_CRASH.search(r[2])]
    out: list[Failure] = []
    for _, test_id, message in real:
        out.append(failure(TEST, test_id, detail=message, test_file=test_id.split("::", 1)[0]))

    dumps = _crash_dumps(lines)
    if crashed or (not results and dumps):
        replaced_at = next((i for i, line in enumerate(lines) if _WORKER_REPLACED.search(line)), len(lines))
        before = [d for d in dumps if d[0] < replaced_at] or dumps
        if before:
            _, fatal, threads = before[-1]
            frames = crash_frames(threads)
            signature = crash_signature(frames, cfg.crash_signature_frames)
        else:
            fatal, frames, signature = "", [], f"crash:worker:{base}"
        test = crashed[0][1] if crashed else ""
        detail = f"worker crashed while running {test}" if test else f"Fatal Python error: {fatal}"
        if test and fatal:
            detail += f" (Fatal Python error: {fatal})"
        out.append(failure(CRASH, signature, detail=detail, frames=tuple(frames[: cfg.crash_report_frames])))

    out.extend(_frontend_failures(lines, failure))
    if out:
        return out
    errors = [m.group(1).strip() for line in lines if (m := _GH_ERROR.match(line))]
    detail = errors[-1] if errors else ""
    if step.startswith(cfg.test_steps):
        return [failure(KILLED, f"killed:{base}/{job_base(step)}", detail=detail or "no test summary in the log")]
    return [failure(STEP, f"step:{base}/{job_base(step)}", detail=detail)]


def _frontend_failures(lines: Sequence[str], failure: Callable[..., Failure]) -> list[Failure]:
    out: list[Failure] = []
    seen: set[str] = set()
    for line in lines:
        match = _VITEST_FAIL.match(line)
        if match:
            signature = f"vitest:{match.group(1)} > {match.group(2)}"
            if signature not in seen:
                seen.add(signature)
                out.append(failure(TEST, signature, test_file=match.group(1)))
    if any(_VITEST_UNHANDLED.search(line) for line in lines):
        origins = [m.group(1) for line in lines if (m := _VITEST_ORIGIN.search(line))]
        start = next(i for i, line in enumerate(lines) if _VITEST_UNHANDLED.search(line))
        first_error = next((ln.strip() for ln in lines[start:] if _JS_ERROR.match(ln.strip())), "")
        origin = origins[0] if origins else "unknown origin"
        out.append(
            failure(TEST, f"vitest-unhandled:{origin}", detail=first_error, test_file=origins[0] if origins else "")
        )
    section = False
    for line in lines:
        count = _PLAYWRIGHT_COUNT.match(line)
        if count:
            section = count.group(2) == "failed"
            continue
        if section:
            match = _PLAYWRIGHT_TEST.match(line)
            if match:
                signature = f"playwright:{match.group(1)} › {match.group(2)}"
                if signature not in seen:
                    seen.add(signature)
                    out.append(failure(TEST, signature, test_file=match.group(1)))
            elif line.strip():
                section = False
    return out


def failing_jobs(jobs: Iterable[dict], cfg: Config) -> list[tuple[dict, dict]]:
    out = []
    for job in jobs:
        if job.get("name") in cfg.aggregator_jobs:
            continue
        failed = [s for s in job.get("steps") or [] if s.get("conclusion") == "failure"]
        if failed:
            out.append((job, failed[0]))
    return sorted(out, key=lambda pair: pair[1].get("completed_at") or "")


def git(repo: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()}")
    return proc


def first_parent_chain(repo: Path, head: str, depth: int) -> list[tuple[str, list[str], str]]:
    out = git(repo, "log", "--first-parent", f"-n{depth + 1}", "--format=%H%x1f%P%x1f%s", head).stdout
    chain = []
    for line in out.splitlines():
        sha, parents, subject = line.split("\x1f", 2)
        chain.append((sha, parents.split(), subject))
    return chain


def chain_prs(chain: Iterable[tuple[str, list[str], str]]) -> set[int]:
    return {int(m.group(1)) for _, _, subject in chain if (m := _MERGE_SUBJECT.match(subject))}


def walk_group(
    repo: Path, head: str, landed: Callable[[int, str], bool], max_depth: int
) -> tuple[tuple[Member, ...], str]:
    chain = first_parent_chain(repo, head, max_depth)
    members: list[Member] = []
    for sha, parents, subject in chain:
        match = _MERGE_SUBJECT.match(subject)
        if not match or len(parents) < 2 or landed(int(match.group(1)), sha):
            return tuple(reversed(members)), sha
        members.append(Member(int(match.group(1)), parents[1], sha))
    raise RuntimeError(f"walking {head[:10]} did not reach the base within {max_depth} commits")


def landed_predicate(
    landings: dict[int, tuple[str | None, datetime | None]], before: datetime
) -> Callable[[int, str], bool]:
    def landed(pr: int, sha: str) -> bool:
        merge_commit, merged_at = landings.get(pr, (None, None))
        return merge_commit == sha and merged_at is not None and merged_at <= before

    return landed


_GIT_ENV = {
    "GIT_AUTHOR_NAME": "mq-triage",
    "GIT_AUTHOR_EMAIL": "mq-triage@invalid",
    "GIT_COMMITTER_NAME": "mq-triage",
    "GIT_COMMITTER_EMAIL": "mq-triage@invalid",
}


def _merge_tree(repo: Path, ours: str, theirs: str, env: dict[str, str]) -> tuple[bool, str, tuple[str, ...]]:
    proc = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs, env=env, check=False)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"git merge-tree failed: {proc.stderr.strip()}")
    lines = [line for line in proc.stdout.splitlines() if line]
    return proc.returncode == 1, lines[0] if lines else "", tuple(lines[1:])


def check_conflict(repo: Path, base: str, ahead: Sequence[tuple[int, str]], own_head: str) -> Conflict:
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    with tempfile.TemporaryDirectory(prefix="mq-triage-objects-") as scratch:
        env = {
            **os.environ,
            **_GIT_ENV,
            "GIT_OBJECT_DIRECTORY": scratch,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(Path(common) / "objects"),
        }
        return _replay(repo, base, ahead, own_head, env)


def _replay(repo: Path, base: str, ahead: Sequence[tuple[int, str]], own_head: str, env: dict[str, str]) -> Conflict:
    conflicts, _, files = _merge_tree(repo, base, own_head, env)
    if conflicts:
        return Conflict(True, None, files)
    current = base
    skipped: list[int] = []
    for pr, head in ahead:
        broken, tree, _ = _merge_tree(repo, current, head, env)
        if broken:
            skipped.append(pr)
            continue
        current = git(repo, "commit-tree", tree, "-p", current, "-p", head, "-m", f"#{pr}", env=env).stdout.strip()
        conflicts, _, files = _merge_tree(repo, current, own_head, env)
        if conflicts:
            return Conflict(True, pr, files, tuple(skipped))
    return Conflict(False, None, (), tuple(skipped))


def _groups_with(signature: str, groups: Sequence[Group]) -> list[Group]:
    return [g for g in groups if signature in g.signatures]


def _cleared(pr: int, head: str | None, groups: Sequence[Group]) -> bool:
    return any(g.status == "success" and any(m.pr == pr and m.head == head for m in g.members) for g in groups)


def assess(
    failure: Failure,
    pr: int,
    target: Group,
    groups: Sequence[Group],
    diff: frozenset[str],
    shown: int,
    *,
    head_green: bool,
) -> Verdict:
    if failure.kind == LOG_UNAVAILABLE:
        return Verdict(UNKNOWN, "low", evidence=[f"{failure.job} / {failure.step}: {failure.detail}"])
    hits = _groups_with(failure.signature, groups)
    others = [g for g in hits if g.head_sha != target.head_sha]
    entries = sorted({g.entry_pr for g in hits})
    if failure.kind in (CRASH, KILLED):
        verdict = Verdict(INFRA_CRASH, "high" if failure.kind == CRASH else "medium")
        verdict.evidence.append(f"{failure.signature} ({failure.job})")
        verdict.evidence.extend(f"  at {frame}" for frame in failure.frames)
        named = ", ".join(f"#{n}" for n in entries[:shown]) + (
            f" and {len(entries) - shown} more" if len(entries) > shown else ""
        )
        verdict.evidence.append(f"same signature in {len(hits)} group(s) of the window, entries {named}")
        return verdict
    if failure.test_file and failure.test_file in diff:
        return Verdict(OWN_DEFECT, "high", evidence=[f"{failure.signature}: {failure.test_file} is in this PR's diff"])
    heads = {m.pr: m.head for m in target.members}
    shared = (
        frozenset.intersection(*(frozenset((m.pr, m.head) for m in g.members) for g in hits)) if hits else frozenset()
    )
    common = frozenset(p for p, _ in shared)
    suspects = {p for p, head in shared if not _cleared(p, head, groups)}
    listed = "; ".join(f"#{g.entry_pr}@{g.head_sha[:10]}" for g in hits[:shown])
    more = f"; {len(hits) - shown} more" if len(hits) > shown else ""
    where = f"{failure.signature} failed in {len(hits)} group(s): {listed}{more}"
    if not others:
        if failure.kind != TEST:
            return Verdict(UNKNOWN, "low", evidence=[f"{where}; a non-test step that does not recur"])
        if head_green or _cleared(pr, heads.get(pr), groups):
            confidence = "medium" if len(groups) > 1 else "low"
            return Verdict(
                FLAKY_SINGLE,
                confidence,
                evidence=[f"{where}; no other group in the window has it, and #{pr} passed it at the same head"],
            )
        return Verdict(
            UNKNOWN,
            "low",
            evidence=[f"{where}; a first failure, and #{pr} never passed it at the same head: reproduce it"],
        )
    if suspects == {pr}:
        confidence = "high" if len(hits) >= 3 else "medium"
        companions = {frozenset(g.prs - {pr}) for g in hits}
        return Verdict(
            OWN_DEFECT,
            confidence,
            evidence=[where, f"#{pr} is the only PR in all of them ({len(companions)} distinct companion sets)"],
        )
    ahead = {m.pr for m in target.ahead_of(pr)}
    culprits = sorted(suspects & ahead)
    if pr not in suspects and len(culprits) == 1:
        culprit = culprits[0]
        reasons = [where, f"#{culprit} (ahead) is in every one of them and never in a green group at that head"]
        if pr not in common:
            reasons.append(f"#{pr} is missing from some of them")
        else:
            reasons.append(f"#{pr} passed in a green group at the same head")
        return Verdict(CAUSED_BY_AHEAD, "high" if len(hits) >= 3 else "medium", culprit, reasons)
    if suspects:
        named = ", ".join(f"#{p}" for p in sorted(suspects))
        return Verdict(UNKNOWN, "low", evidence=[where, f"more than one PR tracks it: {named}"])
    return Verdict(UNKNOWN, "low", evidence=[where, "no PR is in every failing group: a flake or a break on main"])


def combine(verdicts: Sequence[Verdict]) -> Verdict:
    best = min(verdicts, key=lambda v: CLASS_RANK.index(v.cls))
    merged = Verdict(best.cls, best.confidence, best.culprit)
    for verdict in verdicts:
        merged.evidence.extend(f"[{verdict.cls}] {line}" for line in verdict.evidence)
    return merged


@dataclass(frozen=True)
class Removal:
    at: datetime
    reason: str
    before_commit: str | None
    actor: str


@dataclass(frozen=True)
class QueueState:
    state: str
    removal: Removal | None
    auto_merge_disabled: bool


def queue_state(events: Sequence[dict]) -> QueueState:
    last: dict | None = None
    disabled = False
    for event in sorted(events, key=lambda e: e["createdAt"]):
        kind = event["__typename"]
        if kind in ("AddedToMergeQueueEvent", "RemovedFromMergeQueueEvent"):
            last = event
            disabled = False
        elif kind == "AutoMergeDisabledEvent":
            disabled = True
    if last is None:
        return QueueState("never_queued", None, disabled)
    if last["__typename"] == "AddedToMergeQueueEvent":
        return QueueState("queued", None, disabled)
    removal = _removal(last)
    if removal.reason in LANDED_REASONS:
        return QueueState("landed", removal, disabled)
    if removal.reason in MANUAL_REASONS:
        ejection = latest_ejection(events) if removal.actor == QUEUE_GUARD_ACTOR else None
        if ejection is not None:
            return QueueState("ejected", ejection, disabled)
        return QueueState("removed_manually", removal, disabled)
    return QueueState("ejected", removal, disabled)


def _removal(event: dict) -> Removal:
    return Removal(
        at=datetime.fromisoformat(event["createdAt"]),
        reason=event.get("reason") or "",
        before_commit=(event.get("beforeCommit") or {}).get("oid"),
        actor=((event.get("actor") or {}).get("login")) or "",
    )


def entered_queue_before(events: Sequence[dict], at: datetime) -> datetime | None:
    added = [
        datetime.fromisoformat(e["createdAt"])
        for e in events
        if e["__typename"] == "AddedToMergeQueueEvent" and datetime.fromisoformat(e["createdAt"]) <= at
    ]
    return max(added, default=None)


def latest_ejection(events: Sequence[dict]) -> Removal | None:
    removals = [_removal(e) for e in events if e["__typename"] == "RemovedFromMergeQueueEvent"]
    removals = [r for r in removals if r.reason not in LANDED_REASONS | MANUAL_REASONS]
    return max(removals, key=lambda r: r.at, default=None)


@dataclass(frozen=True)
class Identity:
    login: str
    emails: frozenset[str]


def is_own(author: str | None, commits: Iterable[dict], who: Identity) -> str | None:
    login = who.login.lower()
    emails = {e.lower() for e in who.emails}

    def matches(email: str) -> bool:
        email = email.lower()
        noreply = _NOREPLY.match(email)
        return email in emails or bool(noreply and noreply.group(1).lower() == login)

    if author and author.lower() == login:
        return "author"
    for commit in commits:
        for person in commit.get("authors") or []:
            user = (person.get("user") or {}).get("login") or ""
            if user.lower() == login or matches(person.get("email") or ""):
                return "commit author"
        for _, email in _CO_AUTHOR.findall(commit.get("message") or ""):
            if matches(email):
                return "Co-Authored-By"
    return None


def attempts_since(events: Sequence[dict], since: datetime) -> int:
    return sum(
        1
        for e in events
        if e["__typename"] == "RemovedFromMergeQueueEvent"
        and (e.get("reason") or "") in CI_REASONS
        and datetime.fromisoformat(e["createdAt"]) >= since
    )


def next_action(
    verdict: Verdict, *, own: bool, state: str, in_queue: set[int], attempts: int, stale: bool, cfg: Config
) -> str:
    if not own:
        return "none: not an own PR, read-only"
    if state == "landed":
        return "none: the PR has landed"
    if stale and state == "queued":
        return "none: the PR is in the queue again, at a newer head than the one ejected"
    if stale:
        return "review: the ejection tested an earlier head; queue the current head once Devin's review is on it"
    if state == "queued" and verdict.cls == OWN_DEFECT and attempts > 0:
        return "fix: queued again on the failing head; the queue re-entry guard takes it back out, fix it meanwhile"
    if state == "queued":
        return "none: the PR is in the queue again"
    if verdict.cls == OWN_DEFECT:
        return "fix: keep it out of the queue, reproduce on PR + base in a detached worktree, fix, push"
    if verdict.cls == CAUSED_BY_AHEAD and verdict.culprit is not None:
        if verdict.culprit in in_queue:
            return f"wait: #{verdict.culprit} is still in the queue; re-enqueue once it has left"
        return f"reenqueue: #{verdict.culprit} has left the queue"
    if verdict.cls == QUEUE_CONFLICT:
        if verdict.blocker is not None and verdict.blocker in in_queue:
            return f"wait: #{verdict.blocker} is still in the queue; then rebase on the base branch and re-enqueue"
        if verdict.conflicts:
            return "rebase: rebase on the base branch, then re-enqueue"
        return "reenqueue: no conflict against the base branch and the queue now"
    caps = {INFRA_CRASH: cfg.infra_reenqueue_cap, FLAKY_SINGLE: cfg.flaky_reenqueue_cap}
    if verdict.cls in caps:
        cap = caps[verdict.cls]
        if attempts <= cap:
            return f"reenqueue: CI removal {attempts} of cap {cap} on this head"
        return f"report: {attempts} CI removals on this head, over the cap of {cap}"
    return "report: tell the user, take no action"


class GitHub:
    def __init__(self, repo: str) -> None:
        self.repo = repo
        self.owner, self.name = repo.split("/", 1)
        self._raw = ["--allow-escape-sequences"] if "--allow-escape-sequences" in self._gh("api", "--help") else []

    @staticmethod
    def _gh(*args: str) -> str:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()}")
        return proc.stdout

    def rest(self, path: str) -> dict:
        return json.loads(self._gh("api", path))

    def rest_lines(self, path: str, jq: str) -> list[dict]:
        out = self._gh("api", "--paginate", path, "--jq", jq)
        return [json.loads(line) for line in out.splitlines() if line.strip()]

    def text(self, path: str) -> str:
        return self._gh("api", *self._raw, path)

    def graphql(self, query: str, **variables: object) -> dict:
        args = ["api", "graphql", "-f", f"query={query}"]
        for key, value in variables.items():
            if value is None:
                continue
            args += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
        payload = json.loads(self._gh(*args))
        if payload.get("errors"):
            raise RuntimeError(f"GraphQL error: {payload['errors']}")
        return payload["data"]

    def identity(self, extra_emails: Sequence[str]) -> Identity:
        user = self.rest("user")
        emails = {e for e in extra_emails if e}
        if user.get("email"):
            emails.add(user["email"])
        try:
            emails.update(e["email"] for e in self.rest("user/emails"))
        except RuntimeError:
            pass
        local = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "config", "user.email"], capture_output=True, text=True, check=False
        )
        if local.stdout.strip():
            emails.add(local.stdout.strip())
        emails.add(f"{user['id']}+{user['login']}@users.noreply.github.com")
        return Identity(user["login"], frozenset(emails))


_EVENT_TYPES = "itemTypes: [ADDED_TO_MERGE_QUEUE_EVENT, REMOVED_FROM_MERGE_QUEUE_EVENT, AUTO_MERGE_DISABLED_EVENT]"

_EVENT_PAGE = """
  pageInfo { hasPreviousPage startCursor }
  nodes {
    __typename
    ... on AddedToMergeQueueEvent { createdAt }
    ... on RemovedFromMergeQueueEvent { createdAt reason actor { login } beforeCommit { oid } }
    ... on AutoMergeDisabledEvent { createdAt reason }
  }
"""

_EVENTS = (
    "timelineItems(last: 100, "
    + _EVENT_TYPES
    + ") {"
    + _EVENT_PAGE
    + """}
commits(last: 100) {
  nodes { commit { oid message committedDate authors(first: 10) { nodes { email user { login } } } } }
}
"""
)

_TIMELINE_QUERY = (
    """
query($owner: String!, $name: String!, $number: Int!, $before: String!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) { timelineItems(last: 100, before: $before, """
    + _EVENT_TYPES
    + ") {"
    + _EVENT_PAGE
    + """} }
  }
}
"""
)

_PR_FIELDS = "number title url isDraft headRefOid author { login } autoMergeRequest { enabledAt }" + _EVENTS

_QUEUE_QUERY = """
query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    mergeQueue(branch: $branch) {
      entries(first: 100) { nodes { position state enqueuedAt pullRequest { number } } }
    }
  }
}
"""

_OPEN_QUERY = (
    """
query($owner: String!, $name: String!, $first: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: $first, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { """
    + _PR_FIELDS
    + """ }
    }
  }
}
"""
)

_PR_QUERY = (
    """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) { state """
    + _PR_FIELDS
    + """ }
  }
}
"""
)


def _commits(pr: dict) -> list[dict]:
    out = []
    for node in pr["commits"]["nodes"]:
        commit = node["commit"]
        out.append({**commit, "authors": commit["authors"]["nodes"]})
    return out


def queue_entries(gh: GitHub, cfg: Config) -> dict[int, tuple[int, datetime]]:
    data = gh.graphql(_QUEUE_QUERY, owner=gh.owner, name=gh.name, branch=cfg.base_branch)
    queue = data["repository"]["mergeQueue"]
    if queue is None:
        return {}
    return {
        n["pullRequest"]["number"]: (n["position"], datetime.fromisoformat(n["enqueuedAt"]))
        for n in queue["entries"]["nodes"]
    }


def queue_positions(gh: GitHub, cfg: Config) -> dict[int, int]:
    return {n: position for n, (position, _) in queue_entries(gh, cfg).items()}


def timeline_events(gh: GitHub, number: int, page: dict) -> list[dict]:
    events = list(page["nodes"])
    info = page["pageInfo"]
    while info["hasPreviousPage"]:
        data = gh.graphql(_TIMELINE_QUERY, owner=gh.owner, name=gh.name, number=number, before=info["startCursor"])
        earlier = data["repository"]["pullRequest"]["timelineItems"]
        events = [*earlier["nodes"], *events]
        info = earlier["pageInfo"]
    return events


def open_prs(gh: GitHub, cfg: Config) -> list[dict]:
    prs: list[dict] = []
    cursor: str | None = None
    while True:
        data = gh.graphql(_OPEN_QUERY, owner=gh.owner, name=gh.name, first=cfg.page_size, cursor=cursor)
        page = data["repository"]["pullRequests"]
        prs.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return prs
        cursor = page["pageInfo"]["endCursor"]


@dataclass(frozen=True)
class OwnRow:
    number: int
    title: str
    state: str
    reason: str
    removed_at: str
    position: int | None
    auto_merge: bool
    auto_merge_disabled: bool
    own_because: str


def own_rows(prs: Iterable[dict], positions: dict[int, int], who: Identity) -> list[OwnRow]:
    rows = []
    for pr in prs:
        because = is_own((pr.get("author") or {}).get("login"), _commits(pr), who)
        if because is None:
            continue
        state = queue_state(pr["timelineItems"]["nodes"])
        status = "queued" if pr["number"] in positions else state.state
        if status not in ("queued", "ejected", "removed_manually"):
            continue
        removal = state.removal if status != "queued" else None
        rows.append(
            OwnRow(
                pr["number"],
                pr["title"],
                status,
                removal.reason if removal else "",
                removal.at.isoformat() if removal else "",
                positions.get(pr["number"]),
                pr.get("autoMergeRequest") is not None,
                state.auto_merge_disabled,
                because,
            )
        )
    return sorted(rows, key=lambda r: r.number)


def _runs_for_sha(gh: GitHub, sha: str, cfg: Config) -> list[dict]:
    runs = gh.rest_lines(
        f"repos/{gh.repo}/actions/runs?event=merge_group&head_sha={sha}&per_page=100", ".workflow_runs[]"
    )
    return [r for r in runs if r["name"] in cfg.workflows]


def _runs_in_window(gh: GitHub, start: datetime, end: datetime, cfg: Config) -> list[dict]:
    span = f"{start.strftime('%Y-%m-%dT%H:%M:%SZ')}..{end.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    runs = gh.rest_lines(
        f"repos/{gh.repo}/actions/runs?event=merge_group&per_page=100&created={span}", ".workflow_runs[]"
    )
    return [r for r in runs if r["name"] in cfg.workflows]


def passed_own_ci(gh: GitHub, head: str, workflows: Iterable[str]) -> bool:
    wanted = set(workflows)
    runs = gh.rest_lines(
        f"repos/{gh.repo}/actions/runs?event=pull_request&head_sha={head}&per_page=100", ".workflow_runs[]"
    )
    latest: dict[str, dict] = {}
    for run in runs:
        if run["name"] in wanted and (
            run["name"] not in latest or run["created_at"] > latest[run["name"]]["created_at"]
        ):
            latest[run["name"]] = run
    return bool(wanted) and wanted <= latest.keys() and all(r.get("conclusion") == "success" for r in latest.values())


def _run_failures(gh: GitHub, run: dict, cfg: Config) -> list[Failure]:
    jobs = gh.rest_lines(f"repos/{gh.repo}/actions/runs/{run['id']}/jobs?per_page=100", ".jobs[]")
    out: list[Failure] = []
    for job, step in failing_jobs(jobs, cfg):
        try:
            log = gh.text(f"repos/{gh.repo}/actions/jobs/{job['id']}/logs")
        except RuntimeError as exc:
            if "HTTP 404" not in str(exc):
                raise
            out.append(
                Failure(
                    LOG_UNAVAILABLE,
                    f"log-unavailable:{job_base(job['name'])}/{job_base(step['name'])}",
                    job["name"],
                    step["name"],
                    detail="the job log is not available (HTTP 404)",
                    completed_at=step.get("completed_at") or "",
                )
            )
            continue
        out.extend(
            parse_job_log(log, job=job["name"], step=step["name"], completed_at=step.get("completed_at") or "", cfg=cfg)
        )
    return out


def _landings(gh: GitHub, numbers: Iterable[int]) -> dict[int, tuple[str | None, datetime | None]]:
    numbers = sorted(set(numbers))
    out: dict[int, tuple[str | None, datetime | None]] = {}
    for start in range(0, len(numbers), 50):
        chunk = numbers[start : start + 50]
        body = " ".join(f"p{n}: pullRequest(number: {n}) {{ mergedAt mergeCommit {{ oid }} }}" for n in chunk)
        query = f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {body} }} }}"
        data = gh.graphql(query, owner=gh.owner, name=gh.name)["repository"]
        for n in chunk:
            node = data.get(f"p{n}") or {}
            merged = node.get("mergedAt")
            out[n] = ((node.get("mergeCommit") or {}).get("oid"), datetime.fromisoformat(merged) if merged else None)
    return out


def _status(runs: Sequence[dict], failures: Sequence[Failure]) -> str:
    if failures:
        return "failed"
    if runs and all(r.get("conclusion") == "success" for r in runs):
        return "success"
    return "other"


def build_groups(
    gh: GitHub, runs: Sequence[dict], cfg: Config, repo: Path
) -> tuple[list[Group], dict[str, list[Failure]]]:
    by_sha: dict[str, list[dict]] = {}
    for run in runs:
        if _QUEUE_BRANCH.match(run.get("head_branch") or ""):
            by_sha.setdefault(run["head_sha"], []).append(run)
    if not by_sha:
        return [], {}
    git(repo, "fetch", "--no-tags", "--quiet", "--no-write-fetch-head", "origin", *by_sha)

    def failures_of(sha: str) -> list[Failure]:
        found = [f for run in by_sha[sha] if run.get("conclusion") != "success" for f in _run_failures(gh, run, cfg)]
        return sorted(found, key=lambda f: f.completed_at)

    with ThreadPoolExecutor(max_workers=cfg.workers) as pool:
        failures = dict(zip(by_sha, pool.map(failures_of, by_sha), strict=True))
    chains = {sha: first_parent_chain(repo, sha, cfg.max_walk_depth) for sha in by_sha}
    landings = _landings(gh, set().union(*(chain_prs(c) for c in chains.values())))
    groups = []
    for sha, sha_runs in by_sha.items():
        created = min(datetime.fromisoformat(r["created_at"]) for r in sha_runs)
        entry = _QUEUE_BRANCH.match(sha_runs[0]["head_branch"])
        members, _ = walk_group(repo, sha, landed_predicate(landings, created), cfg.max_walk_depth)
        groups.append(
            Group(
                head_sha=sha,
                created_at=created,
                entry_pr=int(entry.group(1)) if entry else 0,
                members=members,
                status=_status(sha_runs, failures[sha]),
                run_ids=tuple(sorted(r["id"] for r in sha_runs)),
                signatures=frozenset(f.signature for f in failures[sha]),
            )
        )
    return groups, failures


def nearest(runs: Sequence[dict], around: datetime, limit: int) -> list[dict]:
    shas: dict[str, datetime] = {}
    for run in runs:
        created = datetime.fromisoformat(run["created_at"])
        shas[run["head_sha"]] = min(shas.get(run["head_sha"], created), created)
    keep = set(sorted(shas, key=lambda s: abs(shas[s] - around))[:limit])
    return [r for r in runs if r["head_sha"] in keep]


@dataclass
class Report:
    pr: int
    title: str
    author: str
    own: bool
    own_because: str
    state: str
    reason: str = ""
    removed_at: str = ""
    group_head: str = ""
    runs: list[int] = field(default_factory=list)
    group: list[int] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    verdict: Verdict = field(default_factory=lambda: Verdict(UNKNOWN, "low"))
    attempts: int = 0
    history_groups: int = 0
    head: str = ""
    ejected_head: str = ""


def triage(gh: GitHub, number: int, run_id: int | None, who: Identity, cfg: Config, repo: Path) -> Report:
    pr = gh.graphql(_PR_QUERY, owner=gh.owner, name=gh.name, number=number)["repository"]["pullRequest"]
    events = timeline_events(gh, number, pr["timelineItems"])
    commits = _commits(pr)
    because = is_own((pr.get("author") or {}).get("login"), commits, who)
    entries = queue_entries(gh, cfg)
    positions = {n: position for n, (position, _) in entries.items()}
    report = Report(
        number,
        pr["title"],
        (pr.get("author") or {}).get("login") or "",
        because is not None,
        because or "",
        "queued" if number in positions else queue_state(events).state,
        head=pr["headRefOid"],
    )
    head_time = datetime.fromisoformat(commits[-1]["committedDate"]) if commits else datetime.min.replace(tzinfo=UTC)
    report.attempts = attempts_since(events, head_time)

    def finish(verdict: Verdict) -> Report:
        verdict.action = next_action(
            verdict,
            own=report.own,
            state=report.state,
            in_queue=set(positions),
            attempts=report.attempts,
            stale=bool(report.ejected_head) and report.ejected_head != report.head,
            cfg=cfg,
        )
        report.verdict = verdict
        return report

    removal = latest_ejection(events)
    target_runs: list[dict] = []
    if run_id is not None:
        picked = gh.rest(f"repos/{gh.repo}/actions/runs/{run_id}")
        target_runs = _runs_for_sha(gh, picked["head_sha"], cfg) or [picked]
        report.reason, at = "run", datetime.fromisoformat(picked["created_at"])
    elif removal is not None:
        report.reason, at = removal.reason, removal.at
        if removal.before_commit:
            target_runs = _runs_for_sha(gh, removal.before_commit, cfg)
    else:
        return finish(Verdict(UNKNOWN, "high", evidence=[f"#{number} has no removal from the merge queue"]))
    report.removed_at = at.isoformat()

    reason = report.reason
    if reason in CONFLICT_REASONS | BUILD_REASONS or (reason in CI_REASONS and not target_runs):
        entered = entered_queue_before(events, at)
        return finish(conflict_verdict(gh, number, pr["headRefOid"], reason, entries, at, entered, cfg, repo))
    if reason not in CI_REASONS and reason != "run":
        actor = removal.actor if removal else ""
        return finish(
            Verdict(UNKNOWN, "high", evidence=[f"removal reason {reason!r} (by @{actor}) is not a CI failure"])
        )

    head_sha = target_runs[0]["head_sha"]
    start = at - timedelta(hours=cfg.history_hours_before)
    end = at + timedelta(hours=cfg.history_hours_after)
    window = [r for r in _runs_in_window(gh, start, end, cfg) if r["head_sha"] != head_sha]
    window = nearest(window, at, cfg.history_max_groups - 1)
    groups, failures_by_sha = build_groups(gh, [*target_runs, *window], cfg, repo)
    target = next(g for g in groups if g.head_sha == head_sha)
    report.group_head = head_sha
    report.runs = list(target.run_ids)
    report.group = [m.pr for m in target.members]
    report.failures = failures_by_sha[head_sha]
    report.history_groups = len(groups)
    report.ejected_head = next((m.head for m in target.members if m.pr == number), "")
    files = gh.rest_lines(f"repos/{gh.repo}/pulls/{number}/files?per_page=100", ".[]")
    diff = frozenset(f["filename"] for f in files)
    if report.failures:
        failed = {r["name"] for r in target_runs if r.get("conclusion") != "success"}
        green = bool(report.ejected_head) and passed_own_ci(gh, report.ejected_head, failed)
        verdict = combine(
            [
                assess(f, number, target, groups, diff, cfg.evidence_max_groups, head_green=green)
                for f in report.failures
            ]
        )
        if report.ejected_head and report.ejected_head != report.head:
            verdict.evidence.append(
                f"the group tested #{number} at {report.ejected_head[:10]}; the PR head is now {report.head[:10]}"
            )
        return finish(verdict)
    note = "checks timed out" if reason == "checks_timed_out" else "no failed step"
    return finish(Verdict(UNKNOWN, "low", evidence=[f"{note} in runs {', '.join(map(str, report.runs))}"]))


def conflict_verdict(
    gh: GitHub,
    number: int,
    own_head: str,
    reason: str,
    entries: dict[int, tuple[int, datetime]],
    removed_at: datetime,
    entered_at: datetime | None,
    cfg: Config,
    repo: Path,
) -> Verdict:
    base = gh.rest(f"repos/{gh.repo}/commits/{cfg.base_branch}")["sha"]
    ahead = [n for n, _ in sorted(entries.items(), key=lambda kv: kv[1][0]) if n != number]
    heads = {
        n: gh.graphql(_PR_QUERY, owner=gh.owner, name=gh.name, number=n)["repository"]["pullRequest"]["headRefOid"]
        for n in ahead
    }
    git(repo, "fetch", "--no-tags", "--quiet", "--no-write-fetch-head", "origin", base, own_head, *heads.values())
    result = check_conflict(repo, base, [(n, heads[n]) for n in ahead], own_head)
    queue = ", ".join(f"#{n}" for n in ahead) or "nothing"
    checked = f"checked {cfg.base_branch}@{base[:10]} + queue {queue} in queue order, as it is now"
    enqueued = {n: at for n, (_, at) in entries.items()}
    return classify_conflict(result, reason, enqueued, removed_at, checked, cfg.base_branch, entered_at)


def classify_conflict(
    result: Conflict,
    reason: str,
    enqueued: dict[int, datetime],
    removed_at: datetime,
    checked: str,
    base: str,
    entered_at: datetime | None = None,
) -> Verdict:
    if result.conflicts:
        partner = f"#{result.with_pr}" if result.with_pr else base
        evidence = [f"conflicts now with {partner} in {', '.join(result.files)}", checked]
        culprit = result.with_pr
        partner_at = enqueued.get(result.with_pr, removed_at) if result.with_pr is not None else removed_at
        if result.with_pr is not None and partner_at > removed_at:
            culprit = None
            evidence.append(
                f"#{result.with_pr} entered the queue at {partner_at.isoformat()}, after the removal: "
                "it did not cause the removal, it blocks a re-enqueue"
            )
        elif result.with_pr is not None and entered_at is not None and partner_at > entered_at:
            culprit = None
            evidence.append(
                f"#{result.with_pr} entered the queue at {partner_at.isoformat()}, behind this PR: "
                "it did not cause the removal, it blocks a re-enqueue"
            )
        if result.skipped:
            evidence.append(
                f"skipped {', '.join(f'#{n}' for n in result.skipped)}: they conflict with the base already"
            )
        return Verdict(QUEUE_CONFLICT, "high", culprit, evidence, conflicts=True, blocker=result.with_pr)
    if reason in CONFLICT_REASONS:
        return Verdict(QUEUE_CONFLICT, "low", evidence=[f"removed for {reason}, but merges cleanly now", checked])
    return Verdict(UNKNOWN, "low", evidence=[f"removal reason {reason}: no merge-group run and no conflict", checked])


def render_triage(report: Report) -> str:
    verdict = report.verdict
    own = f"own ({report.own_because})" if report.own else "not own"
    lines = [
        f"PR #{report.pr} {report.title} (@{report.author}, {own})",
        (
            f"Removal: {report.removed_at or '-'} {report.reason or '-'}; queue state now: {report.state}; "
            f"CI removals on this head: {report.attempts}"
        ),
    ]
    if report.group_head:
        group = " + ".join(f"#{n}" for n in report.group)
        runs = ", ".join(map(str, report.runs))
        lines.append(f"Group {report.group_head[:10]} (runs {runs}): base + {group}")
        lines.append(f"History: {report.history_groups} merge groups read around the removal")
    if report.failures:
        lines.append("Failures, first first:")
        for index, f in enumerate(report.failures, 1):
            lines.append(f"  {index}. {f.job} / {f.step} @ {f.completed_at} [{f.kind}] {f.signature}")
            if f.detail:
                lines.append(f"       {f.detail}")
            lines.extend(f"       at {frame}" for frame in f.frames)
    culprit = f" -> #{verdict.culprit}" if verdict.culprit else ""
    lines.append(f"Class: {verdict.cls}{culprit} (confidence {verdict.confidence})")
    lines.append("Evidence:")
    lines.extend(f"  - {line}" for line in verdict.evidence)
    lines.append(f"Next step: {verdict.action}")
    return "\n".join(lines)


def render_own(rows: Sequence[OwnRow], who: Identity, cfg: Config) -> str:
    lines = [f"Own PRs of @{who.login} in or out of the {cfg.base_branch} merge queue: {len(rows)}"]
    for row in rows:
        where = f"position {row.position}" if row.position is not None else f"{row.reason} at {row.removed_at}"
        armed = "auto-merge on" if row.auto_merge else "auto-merge off"
        lines.append(f"  #{row.number} [{row.state}] {where}; {armed}; own by {row.own_because} - {row.title}")
    lines.append(f"Re-check in {cfg.queue_cycle_minutes} min (one merge-queue cycle).")
    return "\n".join(lines)


def _default_repo() -> str:
    return GitHub._gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repo", help="owner/name (default: the repository gh resolves here)")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--email", action="append", default=[], help="another email address of yours")
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("own", help="list your PRs in the queue or removed from it")
    one = sub.add_parser("triage", help="classify the latest removal of one PR")
    one.add_argument("pr", type=int)
    one.add_argument("--run", type=int, help="triage this merge-group run instead of the latest removal")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    gh = GitHub(args.repo or _default_repo())
    who = gh.identity(args.email)
    if args.mode == "own":
        rows = own_rows(open_prs(gh, cfg), queue_positions(gh, cfg), who)
        print(json.dumps([asdict(r) for r in rows], indent=2) if args.json else render_own(rows, who, cfg))
        return 0
    report = triage(gh, args.pr, args.run, who, cfg, REPO_ROOT)
    print(json.dumps(asdict(report), indent=2, default=str) if args.json else render_triage(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
