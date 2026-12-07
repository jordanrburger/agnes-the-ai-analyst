"""Root conftest — test-lane selection.

Why this file exists
--------------------
The pre-push gate used to be the whole suite: ~24 000 tests, 12 CI jobs, and
locally somewhere between 20 and 60 minutes depending on how contended the
machine was. CI runs that same suite again on the push, so a review cycle that
touched three files paid for the full suite three or four times over. The
dominant cost was never the assertions — it is that a test which creates a
``system.duckdb`` pays ~150 ms building the schema before its first line runs.

The fast lane keeps every test
whose *recorded* runtime (setup + call + teardown, from ``.test_durations``) is
below ``--lane-budget-ms``, which sits under that DuckDB-creation floor — so
what survives is, by construction, the half of the suite that never builds a
database: parsers, validators, redirect guards, registry ratchets, schema
projections. Half the tests, ~2% of the wall-clock.

* **The budget is a recorded-time threshold, not a wall-clock one.**
  ``.test_durations`` holds times measured on CI runners
  (``scripts/ci/queue_durations.py`` builds it from merge-queue runs), so its
  absolute numbers drift with runner contention, and a test that shares cached
  setup with a slower test of its file is recorded without that setup. The
  lane's recorded total is therefore not its run time; since the impacted lane
  became the local gate the fast lane is only the fallback behind
  ``--broad-local``.

``--lane impacted`` answers the other half: of the tests that exist, which ones
could *this diff* have broken? The selection lives in
``scripts/dev/impacted_tests.py`` (runnable on its own with ``--json`` when you
want to see what it picked and why). When the diff is too broad to target
honestly — a merge magnet like ``src/db.py``, or a match set covering a quarter
of the suite's runtime — it does not quietly expand to the whole suite: it says
so and stops, because CI runs the full suite for exactly that diff.

The full suite still runs — in CI, on every push, where it is parallel and free
of the developer's attention. See ``CONTRIBUTING.md`` → *Verification loop*.
"""

from __future__ import annotations

import datetime
import faulthandler
import json
import os
import platform
import socket
import statistics
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import argon2
import pytest

pytest_plugins = ["tests._process_state_guard"]

DURATIONS_PATH = Path(__file__).parent / ".test_durations"


class _TestPasswordHasher(argon2.PasswordHasher):
    """``PasswordHasher()`` at argon2's cheapest cost, for the test session.

    - Production defaults (t=3, m=64 MiB, p=4) cost ~140 ms per hash or verify.
    - Only the default construction changes; explicit parameters and hash/salt lengths are kept.
    - Installed here, before any ``src``/``app`` module binds ``argon2.PasswordHasher``.
    """

    def __init__(self, *args, **kwargs) -> None:
        if not args and not kwargs:
            kwargs = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
        super().__init__(*args, **kwargs)


argon2.PasswordHasher = _TestPasswordHasher

# Default threshold in milliseconds of RECORDED duration, tuned to the scale
# `.test_durations` was last measured on: the lane splits almost exactly along
# "does this test create a database", so the threshold sits in the valley
# between the plain tests and the ones that pay for a fresh `get_system_db()`
# schema build. The 2026-09-20 regeneration measured everything ~1.35x slower
# than the previous one and put that valley at 180-200 ms (it was 200-260 ms,
# hence the old 250). A regeneration that moves the scale again moves this
# number too; `tests/test_test_lanes.py` says when.
DEFAULT_LANE_BUDGET_MS = 70.0


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("lane", "test lane selection")
    group.addoption(
        "--lane",
        action="store",
        default="full",
        choices=("full", "fast", "impacted", "smoke", "guards"),
        help=(
            "full (default) = every collected test. "
            "smoke = the curated smoke set (scripts/dev/impacted_tests.py), the local gate. "
            "guards = the cheap whole-surface guards and registry sweeps listed in scripts/dev/guards_lane.txt "
            "(files or node ids), the pre-PR gate. "
            "fast = only tests whose recorded duration is under --lane-budget-ms, "
            "plus every test with no recorded duration in a file this branch changed; "
            "an unrecorded test elsewhere is judged by its file's or directory's recorded tests. "
            "impacted = only test files this branch's diff plausibly touches, "
            "falling back to the fast lane when the diff is too broad to target."
        ),
    )
    group.addoption(
        "--lane-base",
        action="store",
        default="origin/main",
        help="Base ref --lane impacted and --lane fast diff against (default: origin/main).",
    )
    group.addoption(
        "--lane-budget-ms",
        action="store",
        type=float,
        default=DEFAULT_LANE_BUDGET_MS,
        help=(f"Recorded-duration ceiling for --lane fast, in milliseconds (default {DEFAULT_LANE_BUDGET_MS:g})."),
    )
    group.addoption(
        "--broad-local",
        action="store_true",
        default=False,
        help=(
            "Allow a broad run (--lane fast, an impacted lane too broad to target, or the whole suite) "
            "outside CI. Without it such a run stops before collection: CI runs the full suite on the PR."
        ),
    )
    parser.addoption(
        "--quarantine",
        action="store_true",
        default=False,
        help="Run the tests in tests/quarantine.json without letting their failure fail the run (always on in pull_request and merge_group CI).",
    )
    parser.addoption(
        "--shard-files",
        action="store",
        default=None,
        metavar="PATH",
        help="Collect only the test files listed in PATH (one repo-relative path per line); ci.yml's test-shard.",
    )
    parser.addoption(
        "--shard-durations",
        action="store",
        default=None,
        metavar="PATH",
        help="The durations file the --shard-files list was packed with (default: .test_durations).",
    )


def _running_in_ci() -> bool:
    return os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}


def _whole_suite_arg(config: pytest.Config) -> str | None:
    root = config.rootpath.resolve()
    whole_suite = {root, root / "tests", root / "connectors"}
    invoked_from = Path(config.invocation_params.dir)
    for arg in config.args:
        if (invoked_from / arg.split("::")[0]).resolve() in whole_suite:
            return arg
    return None


def _broad_local_run(config: pytest.Config) -> str | None:
    if config.getoption("--shard-files") is not None or config.getoption("keyword"):
        return None
    arg = _whole_suite_arg(config)
    if arg is None:
        return None
    lane = config.getoption("--lane")
    if lane in ("smoke", "guards"):
        return None
    if lane == "impacted":
        files, reason = _impacted_files(config)
        if files is None:
            return f"--lane impacted cannot target this diff ({reason}) and would fall back to the fast lane"
        return None
    if lane == "fast":
        return "--lane fast keeps tens of thousands of tests"
    return f"`{arg}` collects the whole suite"


def pytest_sessionstart(session: pytest.Session) -> None:
    from scripts.ci import quarantine

    config = session.config
    if quarantine.gating_run() or config.getoption("--quarantine"):
        config.pluginmanager.register(quarantine.QuarantinePlugin(quarantine.load()), "agnes-quarantine")


def pytest_configure(config: pytest.Config) -> None:
    if hasattr(config, "workerinput") or _running_in_ci() or config.getoption("--broad-local"):
        return
    if config.getoption("collectonly"):
        return
    reason = _broad_local_run(config)
    if reason is None:
        return
    raise pytest.UsageError(
        f"refusing a broad local test run: {reason}.\n"
        "Locally run the smoke lane: `pytest tests/ connectors/ --lane smoke -n 4 -q` or the guards lane (`--lane guards`), "
        "`--lane impacted` for the tests your diff touches, or the test files you changed by path. "
        "CI runs the smoke set plus the impacted tests (or a stratified sample) on every pull request "
        "and the full suite in the merge queue, so push and read the result there.\n"
        "Reproducing a CI failure that needs the broad run? Add --broad-local."
    )


_SHARD_FILES: pytest.StashKey[frozenset[Path]] = pytest.StashKey()
_SHARD_CHUNKS: pytest.StashKey[dict[str, tuple[frozenset[int], int]]] = pytest.StashKey()
_SHARD_IDS: pytest.StashKey[dict[str, frozenset[str]]] = pytest.StashKey()


def _shard_files(config: pytest.Config) -> frozenset[Path] | None:
    """The ``--shard-files`` list as resolved paths, or ``None`` without the option."""
    listing = config.getoption("--shard-files")
    if listing is None:
        return None
    if _SHARD_FILES not in config.stash:
        from scripts.ci.shard_files import ID_SEPARATOR, is_test_id, parse_entry

        root = config.rootpath
        whole: set[str] = set()
        chunked: dict[str, tuple[set[int], int]] = {}
        ids: dict[str, set[str]] = {}
        for line in Path(listing).read_text().splitlines():
            entry = line.strip()
            if not entry:
                continue
            if is_test_id(entry):
                ids.setdefault(entry.split(ID_SEPARATOR, 1)[0], set()).add(entry)
                continue
            parsed = parse_entry(entry)
            if parsed is None:
                whole.add(entry)
                continue
            path, chunk, chunks = parsed
            chunked.setdefault(path, (set(), chunks))[0].add(chunk)
        if not whole and not chunked and not ids:
            raise pytest.UsageError(f"--shard-files {listing} lists no test files")
        config.stash[_SHARD_FILES] = frozenset((root / path).resolve() for path in whole | set(chunked) | set(ids))
        config.stash[_SHARD_IDS] = {
            path: frozenset(held) for path, held in ids.items() if path not in whole and path not in chunked
        }
        config.stash[_SHARD_CHUNKS] = {
            path: (frozenset(held), chunks) for path, (held, chunks) in chunked.items() if path not in whole
        }
    return config.stash[_SHARD_FILES]


def _shard_ids_matching(nodeid: str, held: frozenset[str]) -> set[str]:
    base = nodeid.split("[", 1)[0]
    return {entry for entry in held if base == entry or base.startswith(f"{entry}::")}


def _keep_shard_ids(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _shard_files(config) is None:
        return
    restricted = config.stash[_SHARD_IDS]
    if not restricted:
        return
    found: dict[str, set[str]] = {path: set() for path in restricted}
    for item in items:
        path = item.nodeid.split("::", 1)[0]
        if path in restricted:
            found[path].update(_shard_ids_matching(item.nodeid, restricted[path]))
    narrowed = {path: held for path, held in restricted.items() if found[path] == held}
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        held = narrowed.get(item.nodeid.split("::", 1)[0])
        wanted = held is None or bool(_shard_ids_matching(item.nodeid, held))
        (kept if wanted else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


def _keep_shard_chunks(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _shard_files(config) is None:
        return
    chunked = config.stash[_SHARD_CHUNKS]
    if not chunked:
        return
    from scripts.ci.shard_files import assign_chunks, chunk_of, file_node_weights

    packed_with = config.getoption("--shard-durations")
    durations = load_recorded_durations(Path(packed_with)) if packed_with else load_recorded_durations()
    assignments = {
        path: assign_chunks(file_node_weights(path, durations), chunks) for path, (_, chunks) in chunked.items()
    }
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        path = item.nodeid.split("::", 1)[0]
        if path not in chunked:
            kept.append(item)
            continue
        held, chunks = chunked[path]
        (kept if chunk_of(item.nodeid, assignments[path], chunks) in held else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


_IMPACTED_FILES: pytest.StashKey[frozenset[Path] | None] = pytest.StashKey()


def _lane_collect_files(config: pytest.Config) -> frozenset[Path] | None:
    lane = config.getoption("--lane")
    if lane == "smoke":
        return frozenset((config.rootpath / path).resolve() for path in _smoke_files(config))
    if lane == "guards":
        return frozenset((config.rootpath / entry.split("::", 1)[0]).resolve() for entry in _guards_entries(config))
    if lane != "impacted":
        return None
    if _IMPACTED_FILES not in config.stash:
        files, _ = _impacted_files(config)
        root = config.rootpath
        config.stash[_IMPACTED_FILES] = None if files is None else frozenset((root / f).resolve() for f in files)
    return config.stash[_IMPACTED_FILES]


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Skip test files outside ``--shard-files``.

    - pytest re-collects the enclosing package for every file given on the
      command line, so ci.yml passes directories plus this list instead of
      ~200 file paths.
    - Only ``test_*.py`` / ``*_test.py`` files are filtered; directories and
      conftests are always collected.
    """
    if collection_path.suffix != ".py":
        return None
    name = collection_path.name
    if not (name.startswith("test_") or name.endswith("_test.py")):
        return None
    keep = _shard_files(config)
    if keep is None:
        keep = _lane_collect_files(config)
    if keep is not None:
        return True if collection_path.resolve() not in keep else None
    plan = _fast_lane_plan(config)
    if plan is not None and plan.drops_whole_file(_repo_relative(collection_path, config)):
        config.stash[_FAST_LANE_SKIPPED_FILES] = config.stash.get(_FAST_LANE_SKIPPED_FILES, 0) + 1
        return True
    return None


def _repo_relative(path: Path, config: pytest.Config) -> str:
    try:
        return path.resolve().relative_to(config.rootpath.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_recorded_durations(path: Path = DURATIONS_PATH) -> dict[str, float]:
    """Recorded per-test durations, or ``{}`` when the file is absent/unreadable.

    An empty mapping makes every test "unknown", which the fast lane keeps —
    a missing durations file degrades to the full suite rather than to a gate
    that silently asserts nothing.
    """
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}


@dataclass(frozen=True)
class FastLanePlan:
    durations: dict[str, float]
    ceiling: float
    changed: frozenset[str] | None
    _file_min: dict[str, float] = field(init=False, repr=False)
    _file_median: dict[str, float] = field(init=False, repr=False)
    _dir_median: dict[str, float] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        by_file: dict[str, list[float]] = {}
        by_dir: dict[str, list[float]] = {}
        for nodeid, seconds in self.durations.items():
            path = nodeid.split("::", 1)[0]
            by_file.setdefault(path, []).append(seconds)
            by_dir.setdefault(str(PurePosixPath(path).parent), []).append(seconds)
        object.__setattr__(self, "_file_min", {f: min(v) for f, v in by_file.items()})
        object.__setattr__(self, "_file_median", {f: statistics.median(v) for f, v in by_file.items()})
        object.__setattr__(self, "_dir_median", {d: statistics.median(v) for d, v in by_dir.items()})

    def estimate(self, path: str) -> float | None:
        if path in self._file_median:
            return self._file_median[path]
        for parent in PurePosixPath(path).parents:
            if str(parent) in self._dir_median:
                return self._dir_median[str(parent)]
        return None

    def _yours(self, path: str) -> bool:
        return self.changed is None or path in self.changed

    def keeps(self, nodeid: str) -> bool:
        recorded = self.durations.get(nodeid)
        if recorded is not None:
            return recorded < self.ceiling
        path = nodeid.split("::", 1)[0]
        if self._yours(path):
            return True
        estimate = self.estimate(path)
        return estimate is None or estimate < self.ceiling

    def drops_whole_file(self, path: str) -> bool:
        if self._yours(path):
            return False
        if path in self._file_min:
            return self._file_min[path] >= self.ceiling
        estimate = self.estimate(path)
        return estimate is not None and estimate >= self.ceiling


def partition_fast_lane(
    nodeids: list[str],
    durations: dict[str, float],
    budget_ms: float,
    changed: frozenset[str] | None = None,
) -> tuple[list[str], list[str]]:
    plan = FastLanePlan(durations, budget_ms / 1000.0, changed)
    kept: list[str] = []
    dropped: list[str] = []
    for nodeid in nodeids:
        (kept if plan.keeps(nodeid) else dropped).append(nodeid)
    return kept, dropped


_FAST_LANE_PLAN: pytest.StashKey[FastLanePlan | None] = pytest.StashKey()
_FAST_LANE_SKIPPED_FILES: pytest.StashKey[int] = pytest.StashKey()


def _changed_files(config: pytest.Config) -> frozenset[str] | None:
    from scripts.dev.impacted_tests import changed_paths, run_git

    repo = Path(__file__).parent
    base = config.getoption("--lane-base")
    try:
        run_git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}", cwd=repo)
        return frozenset(changed_paths(repo, base))
    except Exception:  # noqa: BLE001
        return None


def _fast_lane_plan(config: pytest.Config) -> FastLanePlan | None:
    lane = config.getoption("--lane")
    if lane == "impacted" and _impacted_files(config)[0] is None:
        lane = "fast"
    if lane != "fast":
        return None
    if _FAST_LANE_PLAN not in config.stash:
        config.stash[_FAST_LANE_PLAN] = FastLanePlan(
            load_recorded_durations(),
            config.getoption("--lane-budget-ms") / 1000.0,
            _changed_files(config),
        )
    return config.stash[_FAST_LANE_PLAN]


_IMPACTED_SELECTION: pytest.StashKey[tuple[list[str] | None, str]] = pytest.StashKey()


def _smoke_files(config: pytest.Config) -> list[str]:
    from scripts.dev.impacted_tests import smoke_tests

    return smoke_tests(config.rootpath)


def _guards_entries(config: pytest.Config) -> list[str]:
    from scripts.dev.impacted_tests import guards_tests

    return guards_tests(config.rootpath)


def _impacted_files(config: pytest.Config) -> tuple[list[str] | None, str]:
    """``(test files, reason)`` for --lane impacted; ``None`` = too broad."""
    if _IMPACTED_SELECTION not in config.stash:
        config.stash[_IMPACTED_SELECTION] = _select_impacted_files(config)
    return config.stash[_IMPACTED_SELECTION]


def _select_impacted_files(config: pytest.Config) -> tuple[list[str] | None, str]:
    from scripts.dev.impacted_tests import select

    try:
        paths, reason = select(Path(__file__).parent, config.getoption("--lane-base"))
    except Exception as exc:  # a broken selector must not silently narrow the run
        return None, f"selector failed ({exc}) — falling back to the fast lane"
    # An EMPTY selection collapses to the same `None` as "too broad", and that
    # is deliberate: running zero tests is a green run that asserted nothing,
    # which is the one outcome a gate must never produce. The reason string
    # still distinguishes the two cases for whoever reads the summary line.
    return (paths or None), reason


def pytest_collection_modifyitems(
    config: pytest.Config,
    items: list[pytest.Item],
) -> None:
    _keep_shard_chunks(config, items)
    _keep_shard_ids(config, items)
    lane = config.getoption("--lane")
    if lane == "full":
        return

    notes: list[str] = []
    # Fail open: an unrecognised lane keeps everything rather than deselecting
    # everything. The `choices=` above makes that unreachable today; it stops a
    # lane added later from silently emptying the run before anyone notices.
    keep: set[str] = {item.nodeid for item in items}

    if lane == "smoke":
        wanted = set(_smoke_files(config))
        keep = {item.nodeid for item in items if item.nodeid.split("::")[0] in wanted}
        notes.append(f"smoke: {len(wanted)} test files")

    if lane == "guards":
        from scripts.dev.impacted_tests import guards_selects

        entries = _guards_entries(config)
        keep = {item.nodeid for item in items if guards_selects(entries, item.nodeid)}
        notes.append(f"guards: {len(entries)} entries")

    if lane == "impacted":
        files, reason = _impacted_files(config)
        notes.append(f"impacted: {reason}")
        if files is not None:
            wanted = set(files)
            keep = {item.nodeid for item in items if item.nodeid.split("::")[0] in wanted}
            lane = "impacted"
        else:
            notes.append("degraded to lane=fast")
            lane = "fast"

    if lane == "fast":
        plan = _fast_lane_plan(config)
        assert plan is not None
        kept_ids = [item.nodeid for item in items if plan.keeps(item.nodeid)]
        keep = set(kept_ids)
        unknown = sum(1 for nodeid in kept_ids if nodeid not in plan.durations)
        notes.append(
            f"fast: budget={plan.ceiling * 1000:g}ms, {unknown} of them with no recorded duration"
            + (
                "  [changed files unknown — every unrecorded test kept]"
                if plan.changed is None
                else "  [unrecorded tests outside your changed files estimated from their file's recorded tests]"
            )
            + ("  [.test_durations missing — nothing could be deselected]" if not plan.durations else "")
            + (
                f"; {skipped} test files not collected (none of their tests would be kept)"
                if (skipped := config.stash.get(_FAST_LANE_SKIPPED_FILES, 0))
                else ""
            )
        )

    selected = [item for item in items if item.nodeid in keep]
    deselected = [item for item in items if item.nodeid not in keep]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected

    config.stash[_LANE_REPORT] = f"lane: kept {len(selected)}, deselected {len(deselected)} — " + "; ".join(notes)


_LANE_REPORT: pytest.StashKey[str] = pytest.StashKey()


def pytest_report_header(config: pytest.Config) -> str | None:
    """Say which lane ran, so a green run can never be mistaken for a full one."""
    lane = config.getoption("--lane")
    if lane == "full":
        return None
    return f"test lane: {lane} (the full suite runs in CI in the merge queue)"


def pytest_terminal_summary(terminalreporter) -> None:  # type: ignore[no-untyped-def]
    report = terminalreporter.config.stash.get(_LANE_REPORT, None)
    if report:
        terminalreporter.write_line(report)


_STALL_LEAD_SECONDS = 10.0


_HOST_FACTS_LOGGED = False


def _ci_stall_dump_enabled() -> bool:
    return _running_in_ci() or os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"


def _cgroup_cpu_quota() -> str:
    for path in ("/sys/fs/cgroup/cpu.max", "/sys/fs/cgroup/cpu/cpu.cfs_quota_us"):
        try:
            with open(path) as fh:
                return fh.read().strip().replace("\n", " ")
        except OSError:
            continue
    return "unreadable"


def _duckdb_default_threads() -> str:
    try:
        import duckdb

        con = duckdb.connect(":memory:")
        try:
            return str(con.execute("select current_setting('threads')").fetchone()[0])
        finally:
            con.close()
    except Exception as exc:
        return f"unavailable({type(exc).__name__})"


def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("model name"):
                    return line.partition(":")[2].strip() or "unavailable"
    except OSError:
        return "unavailable"
    return "unavailable"


def _host_facts_line() -> str:
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    node = os.environ.get("NODE_NAME") or os.environ.get("KUBERNETES_NODE_NAME") or "unset"
    return (
        f"ci-host-facts worker={worker} host={socket.gethostname()} node={node} "
        f"os_cpu_count={os.cpu_count()} sched_affinity="
        f"{len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else 'n/a'} "
        f"cgroup_cpu_max={_cgroup_cpu_quota()} duckdb_threads={_duckdb_default_threads()} "
        f"python={platform.python_version()} cpu_model={_cpu_model()}"
    )


def _stall_timeout_seconds(item: pytest.Item) -> float | None:
    config = item.config
    marker = item.get_closest_marker("timeout")
    if marker is not None:
        raw = marker.args[0] if marker.args else marker.kwargs.get("timeout")
    else:
        raw = config.getoption("timeout", None)
        if raw is None:
            raw = config.getini("timeout")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _dump_all_threads(config: pytest.Config, nodeid: str, delay: float) -> None:
    capman = config.pluginmanager.get_plugin("capturemanager")
    out = sys.__stderr__
    if capman is not None:
        capman.suspend_global_capture()
    try:
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        out.write(
            f"\n=== ci-stall-dump {stamp} worker={os.environ.get('PYTEST_XDIST_WORKER', 'main')} "
            f"pid={os.getpid()} test={nodeid} still running after {delay:.0f}s ===\n"
        )
        out.flush()
        faulthandler.dump_traceback(file=out, all_threads=True)
        out.write("=== end ci-stall-dump ===\n")
        out.flush()
    finally:
        if capman is not None:
            capman.resume_global_capture()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):  # type: ignore[no-untyped-def]
    global _HOST_FACTS_LOGGED
    timer: threading.Timer | None = None
    if _ci_stall_dump_enabled():
        if not _HOST_FACTS_LOGGED:
            _HOST_FACTS_LOGGED = True
            sys.__stderr__.write(_host_facts_line() + "\n")
            sys.__stderr__.flush()
        timeout = _stall_timeout_seconds(item)
        if timeout is not None:
            delay = max(timeout - _STALL_LEAD_SECONDS, timeout / 2)
            timer = threading.Timer(delay, _dump_all_threads, args=(item.config, item.nodeid, delay))
            timer.daemon = True
            timer.start()
    try:
        return (yield)
    finally:
        if timer is not None:
            timer.cancel()


@pytest.fixture
def tmp_path(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    attempt = getattr(request.node, "execution_count", 1)
    if attempt <= 1:
        return tmp_path
    fresh = tmp_path / f"rerun-{attempt}"
    fresh.mkdir()
    return fresh
