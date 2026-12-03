"""scripts/ci/mq_triage.py on captured merge-queue data: log parsing, classification, the group walk and the queue-conflict check.

The job logs, job lists, timelines and merge-group histories under
tests/fixtures/mq_triage/ were captured from real merge-queue runs of this
repository and trimmed. The group walk and the conflict check run against a real
git repository built in tmp_path.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci import mq_triage as mq

FIXTURES = Path(__file__).parent / "fixtures" / "mq_triage"
CFG = mq.load_config(mq.CONFIG_PATH)
SETUP_RAIL_CRASH = (
    "crash:app/services/admin_dashboard.py:_refresh_setup_rail"
    " < app/services/admin_dashboard.py:resolve_setup_rail"
    " < app/services/admin_dashboard.py:resolve_journey"
)
SPA_PARITY = "tests/test_spa_role_parity.py::test_status_and_redirect_parity[/admin-admin]"
ALEMBIC_DRIFT = "tests/db_pg/test_alembic_roundtrip.py::test_no_model_migration_drift"
LINEAR_TIMING = (
    "tests/test_ingest_convert_image_disclosure.py::TestDiscloseImagePlaceholdersIsLinear::"
    "test_an_unclosed_slide_comment_followed_by_whitespace_stays_linear[mixed]"
)


def _log(name: str, job: str = "test-shard (3)", step: str = "Run tests (shard 3/12)") -> list[mq.Failure]:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return mq.parse_job_log(text, job=job, step=step, completed_at="", cfg=CFG)


def _groups(name: str) -> tuple[mq.Group, list[mq.Group]]:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    groups = [
        mq.Group(
            head_sha=g["head_sha"],
            created_at=datetime.fromisoformat(g["created_at"]),
            entry_pr=g["entry_pr"],
            members=tuple(mq.Member(*m) for m in g["members"]),
            status=g["status"],
            signatures=frozenset(g["signatures"]),
        )
        for g in data["groups"]
    ]
    target = next(g for g in groups if g.head_sha == data["target"])
    return target, groups


def _events(name: str) -> list[dict]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_the_shipped_config_loads_and_a_missing_or_unknown_key_stops(tmp_path):
    raw = json.loads(mq.CONFIG_PATH.read_text(encoding="utf-8"))
    missing = dict(raw)
    del missing["flaky_reenqueue_cap"]
    (tmp_path / "missing.json").write_text(json.dumps(missing))
    with pytest.raises(SystemExit, match="flaky_reenqueue_cap"):
        mq.load_config(tmp_path / "missing.json")
    (tmp_path / "unknown.json").write_text(json.dumps({**raw, "retry_forever": True}))
    with pytest.raises(SystemExit, match="retry_forever"):
        mq.load_config(tmp_path / "unknown.json")


def test_a_segfaulted_worker_is_a_crash_signed_by_the_crashing_threads_outer_frames():
    [failure] = _log("infra_crash_segfault_job115485546624.txt")
    assert failure.kind == mq.CRASH
    assert failure.signature == SETUP_RAIL_CRASH
    assert failure.frames[0] == "src/repositories/data_packages.py:list"
    assert "tests/test_web_csrf.py::test_logout_page_reuses_existing_cookie_token" in failure.detail
    assert "Segmentation fault" in failure.detail


def test_an_aborted_worker_of_the_same_race_gets_the_same_signature():
    [failure] = _log("infra_crash_abort_job115485552145.txt", job="test-pg (2)", step="Run Postgres contract tests")
    assert failure.kind == mq.CRASH
    assert failure.signature == SETUP_RAIL_CRASH
    assert failure.frames[0] == "app/logging_config.py:format"
    assert "Aborted" in failure.detail


def test_a_deterministic_assertion_is_a_test_failure_named_by_its_node_id():
    [failure] = _log("own_defect_alembic_job115501851612.txt", job="test-pg (8)", step="Run Postgres contract tests")
    assert (failure.kind, failure.signature) == (mq.TEST, ALEMBIC_DRIFT)
    assert failure.test_file == "tests/db_pg/test_alembic_roundtrip.py"
    assert failure.detail.startswith("AssertionError: model vs migration drift")


def test_a_crash_dump_of_a_test_that_crashes_a_subprocess_on_purpose_is_not_a_crash():
    [failure] = _log("caused_by_ahead_spa_job115480820120.txt", job="test-shard (6)")
    assert (failure.kind, failure.signature) == (mq.TEST, SPA_PARITY)
    assert "spa=200 legacy=404" in failure.detail


def test_a_timing_assertion_is_a_test_failure():
    [failure] = _log("flaky_single_linear_job115485570837.txt", job="test-shard (5)")
    assert (failure.kind, failure.signature) == (mq.TEST, LINEAR_TIMING)


def test_a_parameter_id_with_spaces_keeps_the_whole_node_id():
    node = "tests/test_chat_durable_turns.py::test_stop[Saved output-None-completed]"
    log = f"=== short test summary info ===\nFAILED {node} - AssertionError: x\nERROR {node}\n=== 2 failed in 1s ==="
    failures = mq.parse_job_log(log, job="test-shard (1)", step="Run tests (shard 1/1)", completed_at="", cfg=CFG)
    assert [(f.kind, f.signature, f.detail) for f in failures] == [
        (mq.TEST, node, "AssertionError: x"),
        (mq.TEST, node, ""),
    ]


def test_a_vitest_unhandled_rejection_names_the_test_file_it_came_from():
    [failure] = _log("vitest_unhandled_job115697012054.txt", job="Web unit tests (shard 3/3)", step="Unit tests")
    assert failure.signature == "vitest-unhandled:src/routes/admin/improvement/index.test.tsx"
    assert failure.detail == "ReferenceError: window is not defined"


def test_a_playwright_failure_is_named_by_spec_and_title_without_line_numbers():
    [failure] = _log("playwright_failed_job115688214144.txt", job="frontend-gates", step="Run gates")
    assert failure.signature == (
        "playwright:gates/parity.spec.ts › parity: selftest (each page against itself) › /home renders deterministically"
    )


def test_a_failed_step_with_no_test_output_is_killed_when_it_runs_tests_and_a_step_failure_otherwise():
    head = "\n".join((FIXTURES / "flaky_single_linear_job115485570837.txt").read_text().splitlines()[:2])
    [killed] = mq.parse_job_log(head, job="test-shard (5)", step="Run tests (shard 5/12)", completed_at="", cfg=CFG)
    assert (killed.kind, killed.signature) == (mq.KILLED, "killed:test-shard/Run tests")
    [step] = mq.parse_job_log(head, job="lint", step="ruff check", completed_at="", cfg=CFG)
    assert (step.kind, step.signature) == (mq.STEP, "step:lint/ruff check")


def test_a_log_line_keeps_its_text_and_loses_every_terminal_control():
    line = "2026-10-24T10:00:00Z \x1b[1;31mFAILED\x1b[0m \x1b]8;;https://x\x1b\\link\x1b]8;;\x07 OK\b\bNO \x1b[?25l\x1b(B\a žluťoučký\x1b]0;title"
    assert mq.clean_line(line) == "FAILED link OKNO  žluťoučký"


@pytest.mark.parametrize(
    ("help_text", "flag"),
    [("      --allow-escape-sequences   Allow printing terminal escape sequences", True), ("  -i, --include", False)],
)
def test_a_job_log_is_fetched_with_escape_sequences_allowed_only_when_gh_supports_it(monkeypatch, help_text, flag):
    calls: list[list[str]] = []

    def run(argv, **_):
        calls.append(argv)
        out = help_text if argv[1:] == ["api", "--help"] else "\x1b[31mlog\x1b[0m"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(mq.subprocess, "run", run)
    gh = mq.GitHub("o/r")
    assert gh.text("repos/o/r/actions/jobs/1/logs") == "\x1b[31mlog\x1b[0m"
    gh.text("repos/o/r/actions/jobs/2/logs")
    fetches = [argv for argv in calls if argv[1:] != ["api", "--help"]]
    assert len(calls) - len(fetches) == 1
    assert all(("--allow-escape-sequences" in argv) is flag for argv in fetches)


def test_a_job_whose_log_is_gone_is_reported_instead_of_crashing_the_triage(monkeypatch):
    jobs = _events("jobs_run38452104346.json")

    def run(argv, **_):
        if argv[1:] == ["api", "--help"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if "--paginate" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout="\n".join(json.dumps(j) for j in jobs), stderr="")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="gh: Not Found (HTTP 404)")

    monkeypatch.setattr(mq.subprocess, "run", run)
    [failure] = mq._run_failures(mq.GitHub("o/r"), {"id": 1}, CFG)
    assert (failure.kind, failure.signature) == (mq.LOG_UNAVAILABLE, "log-unavailable:test-shard/Run tests")
    groups = [
        mq.Group(
            f"sha{i}",
            datetime(2026, 11, 11, tzinfo=UTC),
            1,
            (mq.Member(1, "head", "c1"), mq.Member(i + 2, f"h{i}", f"c{i}")),
            "failure",
            signatures=frozenset({failure.signature}),
        )
        for i in range(3)
    ]
    verdict = mq.assess(failure, 1, groups[0], groups, frozenset(), 5, head_green=False)
    assert (verdict.cls, verdict.confidence) == (mq.UNKNOWN, "low")


def test_failing_jobs_go_by_the_failed_step_and_skip_the_aggregators():
    jobs = _events("jobs_run38452104346.json")
    picked = mq.failing_jobs(jobs, CFG)
    assert [(job["name"], step["name"]) for job, step in picked] == [("test-shard (3)", "Run tests (shard 3/12)")]
    assert picked[0][0]["conclusion"] == "cancelled"


def test_a_failure_that_follows_one_pr_queued_ahead_is_caused_by_it():
    target, groups = _groups("groups_caused_by_ahead_run38450687489.json")
    [failure] = _log("caused_by_ahead_spa_job115480820120.txt", job="test-shard (6)")
    verdict = mq.assess(failure, 4345, target, groups, frozenset(), CFG.evidence_max_groups, head_green=False)
    assert (verdict.cls, verdict.culprit) == (mq.CAUSED_BY_AHEAD, 4294)
    assert verdict.confidence == "high"


def test_a_failure_in_every_group_of_one_pr_whatever_its_companions_is_its_own_defect():
    target, groups = _groups("groups_own_defect_pr3463.json")
    [failure] = _log("own_defect_alembic_job115501851612.txt", job="test-pg (8)", step="Run Postgres contract tests")
    verdict = mq.assess(failure, 3463, target, groups, frozenset(), CFG.evidence_max_groups, head_green=False)
    assert verdict.cls == mq.OWN_DEFECT
    assert verdict.confidence == "high"


def test_own_defect_outranks_a_flaky_failure_in_the_same_group():
    target, groups = _groups("groups_own_defect_pr3463.json")
    failures = [
        *_log("vitest_unhandled_job115697012054.txt", job="Web unit tests (shard 3/3)", step="Unit tests"),
        *_log("own_defect_alembic_job115501851612.txt", job="test-pg (8)", step="Run Postgres contract tests"),
    ]
    verdicts = [
        mq.assess(f, 3463, target, groups, frozenset(), CFG.evidence_max_groups, head_green=True) for f in failures
    ]
    assert [v.cls for v in verdicts] == [mq.FLAKY_SINGLE, mq.OWN_DEFECT]
    assert mq.combine(verdicts).cls == mq.OWN_DEFECT


def test_a_failing_test_the_pr_changed_is_its_own_defect_on_first_sight():
    target, groups = _groups("groups_flaky_single_run38452105877.json")
    [failure] = _log("flaky_single_linear_job115485570837.txt", job="test-shard (5)")
    diff = frozenset({"tests/test_ingest_convert_image_disclosure.py"})
    verdict = mq.assess(failure, 4349, target, groups, diff, CFG.evidence_max_groups, head_green=False)
    assert (verdict.cls, verdict.confidence) == (mq.OWN_DEFECT, "high")


@pytest.mark.parametrize(
    ("head_green", "expected"),
    [
        pytest.param(True, mq.FLAKY_SINGLE, id="passed-at-the-same-head"),
        pytest.param(False, mq.UNKNOWN, id="first-failure-without-a-pass"),
    ],
)
def test_a_failure_seen_in_no_other_group_is_flaky_only_when_the_head_passed_it(head_green, expected):
    target, groups = _groups("groups_flaky_single_run38452105877.json")
    [failure] = _log("flaky_single_linear_job115485570837.txt", job="test-shard (5)")
    verdict = mq.assess(failure, 4349, target, groups, frozenset(), CFG.evidence_max_groups, head_green=head_green)
    assert verdict.cls == expected


@pytest.mark.parametrize(
    ("earlier_head", "expected"),
    [
        pytest.param("b" * 40, mq.OWN_DEFECT, id="same-head-recurs"),
        pytest.param("a" * 40, mq.UNKNOWN, id="earlier-revision-does-not-count"),
    ],
)
def test_recurrence_follows_a_pr_only_at_the_same_head(earlier_head, expected):
    def group(sha: str, members: list[tuple[int, str]]) -> mq.Group:
        return mq.Group(
            head_sha=sha,
            created_at=datetime(2026, 10, 14, tzinfo=UTC),
            entry_pr=members[-1][0],
            members=tuple(mq.Member(pr, head, sha) for pr, head in members),
            status="failed",
            signatures=frozenset({LINEAR_TIMING}),
        )

    target = group("1" * 40, [(11, "c" * 40), (7, "b" * 40)])
    earlier = group("2" * 40, [(12, "d" * 40), (7, earlier_head)])
    [failure] = _log("flaky_single_linear_job115485570837.txt", job="test-shard (5)")
    verdict = mq.assess(failure, 7, target, [target, earlier], frozenset(), CFG.evidence_max_groups, head_green=False)
    assert verdict.cls == expected


def test_a_worker_crash_is_infra_and_counts_the_groups_it_recurs_in():
    target, groups = _groups("groups_caused_by_ahead_run38450687489.json")
    [failure] = _log("infra_crash_segfault_job115485546624.txt")
    verdict = mq.assess(failure, 4289, target, groups, frozenset(), CFG.evidence_max_groups, head_green=False)
    assert verdict.cls == mq.INFRA_CRASH
    hits = sum(SETUP_RAIL_CRASH in g.signatures for g in groups)
    assert hits > 1
    assert any(f"same signature in {hits} group(s)" in line for line in verdict.evidence)


def test_caused_by_ahead_outranks_a_crash_in_the_same_group():
    crash = mq.Verdict(mq.INFRA_CRASH, "high")
    ahead = mq.Verdict(mq.CAUSED_BY_AHEAD, "high", 4294)
    combined = mq.combine([crash, ahead])
    assert (combined.cls, combined.culprit) == (mq.CAUSED_BY_AHEAD, 4294)
    assert mq.combine([mq.Verdict(mq.FLAKY_SINGLE, "medium"), mq.Verdict(mq.UNKNOWN, "low")]).cls == mq.UNKNOWN


def test_queue_state_reads_the_latest_queue_event():
    ejected = mq.queue_state(_events("timeline_pr4294.json"))
    assert (ejected.state, ejected.removal and ejected.removal.reason) == ("ejected", "failed_checks")
    landed = mq.queue_state(_events("timeline_pr4349.json"))
    assert landed.state == "landed"


def test_the_latest_ejection_skips_the_landing_and_carries_the_group_commit():
    removal = mq.latest_ejection(_events("timeline_pr4349.json"))
    assert removal is not None
    assert removal.reason == "failed_checks"
    assert removal.at == datetime(2026, 10, 14, 5, 7, 51, tzinfo=UTC)
    assert removal.before_commit and len(removal.before_commit) == 40


def test_a_manual_dequeue_does_not_hide_the_ejection_before_it():
    events = [
        {"__typename": "RemovedFromMergeQueueEvent", "createdAt": "2026-10-14T20:32:53Z", "reason": "failed_checks"},
        {"__typename": "AddedToMergeQueueEvent", "createdAt": "2026-10-15T08:06:21Z"},
        {"__typename": "RemovedFromMergeQueueEvent", "createdAt": "2026-10-15T08:06:43Z", "reason": "manual"},
    ]
    removal = mq.latest_ejection(events)
    assert removal is not None and removal.reason == "failed_checks"
    guard = [*events[:2], {**events[2], "actor": {"login": mq.QUEUE_GUARD_ACTOR}}]
    assert (mq.queue_state(guard).state, mq.queue_state(guard).removal.reason) == ("ejected", "failed_checks")
    person = [*events[:2], {**events[2], "actor": {"login": "someone"}}]
    assert mq.queue_state(person).state == "removed_manually"


def test_the_timeline_is_read_back_to_its_first_page():
    events = _events("timeline_pr4349.json")

    class Pages:
        owner, name = "o", "r"

        def graphql(self, query: str, **variables: object) -> dict:
            assert variables["before"] == "c1"
            page = {"nodes": events[:10], "pageInfo": {"hasPreviousPage": False, "startCursor": "c0"}}
            return {"repository": {"pullRequest": {"timelineItems": page}}}

    latest = {"nodes": events[10:], "pageInfo": {"hasPreviousPage": True, "startCursor": "c1"}}
    read = mq.timeline_events(Pages(), 4349, latest)
    assert read == events
    assert mq.attempts_since(read, datetime(2026, 10, 14, 2, 0, tzinfo=UTC)) == 3


def test_attempts_count_only_ci_removals_since_the_head_commit():
    events = _events("timeline_pr4349.json")
    assert mq.attempts_since(events, datetime(2026, 10, 14, 2, 0, tzinfo=UTC)) == 3
    assert mq.attempts_since(events, datetime(2026, 10, 14, 6, 0, tzinfo=UTC)) == 0


WHO = mq.Identity("jhvlk-keb", frozenset({"jan@example.com"}))


@pytest.mark.parametrize(
    ("author", "commit", "expected"),
    [
        ("jhvlk-keb", {"authors": [], "message": "x"}, "author"),
        ("someone", {"authors": [{"email": "x@y", "user": {"login": "jhvlk-keb"}}], "message": "x"}, "commit author"),
        ("someone", {"authors": [{"email": "JAN@example.com", "user": None}], "message": "x"}, "commit author"),
        ("someone", {"authors": [], "message": "Fix\n\nCo-Authored-By: Jan <jan@example.com>"}, "Co-Authored-By"),
        (
            "someone",
            {"authors": [], "message": "Fix\n\nCo-authored-by: J <241774208+jhvlk-keb@users.noreply.github.com>"},
            "Co-Authored-By",
        ),
        ("someone", {"authors": [], "message": "Fix\n\nCo-Authored-By: Jan <other@example.com>"}, None),
        ("someone", {"authors": [{"email": "a@b", "user": {"login": "someone"}}], "message": "Jan did it"}, None),
    ],
)
def test_ownership_is_author_commit_author_or_co_author_by_login_or_email(author, commit, expected):
    assert mq.is_own(author, [commit], WHO) == expected


def test_own_rows_list_only_own_prs_that_are_queued_or_out_of_the_queue():
    def pr(number: int, author: str, events: list[dict]) -> dict:
        return {
            "number": number,
            "title": f"PR {number}",
            "author": {"login": author},
            "autoMergeRequest": None,
            "timelineItems": {"nodes": events},
            "commits": {"nodes": []},
        }

    prs = [
        pr(4294, "jhvlk-keb", _events("timeline_pr4294.json")),
        pr(4349, "jhvlk-keb", _events("timeline_pr4349.json")),
        pr(9001, "someone", _events("timeline_pr4294.json")),
        pr(9002, "jhvlk-keb", []),
        pr(9003, "jhvlk-keb", []),
    ]
    rows = mq.own_rows(prs, {9003: 1}, WHO)
    assert [(r.number, r.state) for r in rows] == [(4294, "ejected"), (9003, "queued")]


def _verdict(cls: str, culprit: int | None = None, conflicts: bool = False, blocker: int | None = None) -> mq.Verdict:
    return mq.Verdict(cls, "high", culprit, conflicts=conflicts, blocker=blocker)


@pytest.mark.parametrize(
    ("verdict", "kwargs", "starts"),
    [
        (_verdict(mq.OWN_DEFECT), {}, "fix"),
        (_verdict(mq.OWN_DEFECT), {"own": False}, "none: not an own PR"),
        (_verdict(mq.OWN_DEFECT), {"state": "queued"}, "fix: queued again"),
        (_verdict(mq.OWN_DEFECT), {"state": "queued", "attempts": 0}, "none: the PR is in the queue"),
        (_verdict(mq.INFRA_CRASH), {"state": "queued"}, "none: the PR is in the queue"),
        (_verdict(mq.OWN_DEFECT), {"state": "landed"}, "none: the PR has landed"),
        (_verdict(mq.CAUSED_BY_AHEAD, 4294), {"in_queue": {4294}}, "wait: #4294"),
        (_verdict(mq.CAUSED_BY_AHEAD, 4294), {}, "reenqueue"),
        (_verdict(mq.INFRA_CRASH), {"attempts": CFG.infra_reenqueue_cap}, "reenqueue"),
        (_verdict(mq.INFRA_CRASH), {"attempts": CFG.infra_reenqueue_cap + 1}, "report"),
        (_verdict(mq.FLAKY_SINGLE), {"attempts": CFG.flaky_reenqueue_cap}, "reenqueue"),
        (_verdict(mq.FLAKY_SINGLE), {"attempts": CFG.flaky_reenqueue_cap + 1}, "report"),
        (_verdict(mq.QUEUE_CONFLICT, 7, True, 7), {"in_queue": {7}}, "wait: #7"),
        (_verdict(mq.QUEUE_CONFLICT, None, True, 8), {"in_queue": {8}}, "wait: #8"),
        (_verdict(mq.QUEUE_CONFLICT, None, True), {}, "rebase"),
        (_verdict(mq.QUEUE_CONFLICT), {}, "reenqueue"),
        (_verdict(mq.UNKNOWN), {}, "report"),
        (_verdict(mq.FLAKY_SINGLE), {"stale": True}, "review"),
        (_verdict(mq.OWN_DEFECT), {"stale": True, "state": "queued"}, "none: the PR is in the queue again"),
    ],
)
def test_next_action_only_acts_on_own_prs_out_of_the_queue(verdict, kwargs, starts):
    args = {"own": True, "state": "ejected", "in_queue": set(), "attempts": 1, "stale": False, **kwargs}
    assert mq.next_action(verdict, cfg=CFG, **args).startswith(starts)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "notes.md").write_text("one\ntwo\nthree\n")
    (path / "other.md").write_text("alpha\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "base")
    return path


def _branch(repo: Path, name: str, base: str, files: dict[str, str]) -> str:
    _git(repo, "switch", "-q", "-c", name, base)
    for path, text in files.items():
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name)
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "switch", "-q", "main")
    return head


def _queue_merge(repo: Path, onto: str, pr: int, head: str) -> str:
    _git(repo, "switch", "-q", "--detach", onto)
    _git(repo, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{pr} from org/pr-{pr}", head)
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "switch", "-q", "main")
    return sha


def test_the_group_walk_stops_at_the_commit_that_had_landed_before_the_run(repo):
    base = _git(repo, "rev-parse", "main")
    a = _branch(repo, "a", base, {"other.md": "alpha\nbeta\n"})
    b = _branch(repo, "b", base, {"notes.md": "zero\none\ntwo\nthree\n"})
    c = _branch(repo, "c", base, {"notes.md": "one\ntwo\nthree\nfour\n"})
    landed_a = _queue_merge(repo, base, 101, a)
    entry_b = _queue_merge(repo, landed_a, 102, b)
    entry_c = _queue_merge(repo, entry_b, 103, c)
    run_started = datetime(2026, 10, 13, 19, 0, tzinfo=UTC)
    landings = {
        101: (landed_a, run_started - timedelta(minutes=5)),
        102: (entry_b, run_started + timedelta(minutes=20)),
    }
    members, stop = mq.walk_group(repo, entry_c, mq.landed_predicate(landings, run_started), CFG.max_walk_depth)
    assert [(m.pr, m.head, m.commit) for m in members] == [(102, b, entry_b), (103, c, entry_c)]
    assert stop == landed_a
    assert mq.chain_prs(mq.first_parent_chain(repo, entry_c, CFG.max_walk_depth)) == {101, 102, 103}


def test_the_group_walk_goes_down_to_a_plain_commit_when_nothing_had_landed(repo):
    base = _git(repo, "rev-parse", "main")
    a = _branch(repo, "a", base, {"other.md": "alpha\nbeta\n"})
    entry_a = _queue_merge(repo, base, 101, a)
    members, stop = mq.walk_group(repo, entry_a, mq.landed_predicate({}, datetime.now(UTC)), CFG.max_walk_depth)
    assert [m.pr for m in members] == [101]
    assert stop == base


def test_a_walk_that_never_reaches_the_base_is_an_error(repo):
    base = _git(repo, "rev-parse", "main")
    head = base
    for pr in (1, 2, 3):
        head = _queue_merge(repo, head, pr, _branch(repo, f"p{pr}", base, {f"f{pr}.md": f"{pr}\n"}))
    with pytest.raises(RuntimeError, match="did not reach the base"):
        mq.walk_group(repo, head, mq.landed_predicate({}, datetime.now(UTC)), 2)


def test_a_pr_that_conflicts_only_with_one_queued_ahead_names_it_and_the_files(repo):
    base = _git(repo, "rev-parse", "main")
    clean = _branch(repo, "clean", base, {"other.md": "alpha\nbeta\n"})
    ahead = _branch(repo, "ahead", base, {"notes.md": "one\ntwo\nthree\nfrom ahead\n"})
    own = _branch(repo, "own", base, {"notes.md": "one\ntwo\nthree\nfrom own\n"})
    objects = _git(repo, "count-objects", "-v")
    result = mq.check_conflict(repo, base, [(11, clean), (12, ahead)], own)
    assert result == mq.Conflict(True, 12, ("notes.md",))
    assert _git(repo, "count-objects", "-v") == objects


REMOVED = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("enqueued", "culprit"),
    [
        pytest.param(REMOVED - timedelta(minutes=15), 12, id="ahead-at-the-removal"),
        pytest.param(REMOVED - timedelta(minutes=5), None, id="behind-at-the-removal"),
        pytest.param(REMOVED + timedelta(minutes=5), None, id="entered-after-the-removal"),
    ],
)
def test_a_queue_conflict_blames_only_a_pr_that_was_ahead_at_the_removal(enqueued, culprit):
    result = mq.Conflict(True, 12, ("notes.md",))
    entered = REMOVED - timedelta(minutes=10)
    verdict = mq.classify_conflict(result, "merge_conflict", {12: enqueued}, REMOVED, "checked", "main", entered)
    assert (verdict.cls, verdict.culprit, verdict.blocker) == (mq.QUEUE_CONFLICT, culprit, 12)


def test_a_pr_that_conflicts_with_the_base_itself_names_no_pr(repo):
    base = _git(repo, "rev-parse", "main")
    own = _branch(repo, "own", base, {"notes.md": "one\nTWO\nthree\n"})
    (repo / "notes.md").write_text("one\n2\nthree\n")
    _git(repo, "commit", "-q", "-am", "main moved")
    result = mq.check_conflict(repo, _git(repo, "rev-parse", "main"), [], own)
    assert (result.conflicts, result.with_pr, result.files) == (True, None, ("notes.md",))


def test_a_clean_queue_merges_and_skips_a_queued_pr_that_cannot_merge_itself(repo):
    base = _git(repo, "rev-parse", "main")
    broken = _branch(repo, "broken", base, {"notes.md": "one\nBROKEN\nthree\n"})
    own = _branch(repo, "own", base, {"other.md": "alpha\nown\n"})
    (repo / "notes.md").write_text("one\nmain\nthree\n")
    _git(repo, "commit", "-q", "-am", "main moved")
    result = mq.check_conflict(repo, _git(repo, "rev-parse", "main"), [(21, broken)], own)
    assert result == mq.Conflict(False, None, (), (21,))
