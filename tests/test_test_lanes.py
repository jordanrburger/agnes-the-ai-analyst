"""Guards for the local test lanes (`pytest --lane fast|impacted`).

The lanes exist so the pre-push gate is a minute instead of half an hour, with
the full suite running in CI on the push. Two properties have to hold or the
gate is worse than useless:

1. **It must not silently shrink.** A test with no recorded duration — i.e. the
   one you just wrote — has to survive the fast lane.
2. **It must actually be fast.** The lane is derived from `.test_durations`,
   which is regenerated on CI hardware (`.github/workflows/update-test-durations.yml`);
   a regeneration that shifts the absolute scale would quietly turn the fast
   lane into the slow one. The budget assertion below is the ratchet that makes
   that fail loudly instead.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import conftest as root_conftest
from conftest import (
    DEFAULT_LANE_BUDGET_MS,
    FastLanePlan,
    load_recorded_durations,
    partition_fast_lane,
)
from scripts.dev.impacted_tests import (
    ALWAYS_RUN,
    MAX_FILES_PER_TOKEN,
    MERGE_MAGNETS,
    REPO_WIDE_GATES,
    SELECTION_RULES,
    SMOKE_TESTS,
    guards_selects,
    guards_tests,
    impacted_rules,
    is_test_path,
    rule_tests,
    search_tokens,
    select_for_paths,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# The fast lane's whole promise. Recorded seconds, not wall clock: the suite
# runs under `-n auto`, so this is the serial cost the lane is allowed to have.
# ~220 s today across ~11 900 tests; the headroom is for growth, and blowing
# past it means the threshold needs retuning, not raising.
FAST_LANE_RECORDED_BUDGET_SECONDS = 400.0

# The lane is worth having only while it covers a real share of the suite. If a
# durations regeneration shifted the scale the other way, the lane would go
# green having run almost nothing.
FAST_LANE_MIN_SHARE = 0.30

SMOKE_LANE_RECORDED_BUDGET_SECONDS = 400.0

GUARDS_LANE_RECORDED_BUDGET_SECONDS = 300.0


class TestFastLanePartition:
    def test_a_test_with_no_recorded_duration_is_kept(self):
        """The test you just wrote has no entry — and is the one you most need."""
        kept, dropped = partition_fast_lane(["tests/test_new.py::test_just_written"], durations={}, budget_ms=250)
        assert kept == ["tests/test_new.py::test_just_written"]
        assert dropped == []

    def test_a_slow_recorded_test_is_deselected(self):
        kept, dropped = partition_fast_lane(
            ["tests/test_slow.py::test_builds_a_database"],
            durations={"tests/test_slow.py::test_builds_a_database": 0.9},
            budget_ms=250,
        )
        assert kept == []
        assert dropped == ["tests/test_slow.py::test_builds_a_database"]

    def test_the_budget_is_the_boundary(self):
        durations = {"a::t": 0.249, "b::t": 0.250, "c::t": 0.251}
        kept, _ = partition_fast_lane(list(durations), durations, budget_ms=250)
        assert kept == ["a::t"]

    def test_a_missing_durations_file_keeps_everything(self, tmp_path):
        """A gate that cannot read its input must run more, never less."""
        assert load_recorded_durations(tmp_path / "absent.json") == {}
        kept, dropped = partition_fast_lane(["a::t", "b::t"], {}, budget_ms=250)
        assert kept == ["a::t", "b::t"] and dropped == []

    def test_a_malformed_durations_file_keeps_everything(self, tmp_path):
        broken = tmp_path / ".test_durations"
        broken.write_text("{not json")
        assert load_recorded_durations(broken) == {}

    def test_a_durations_file_that_is_not_a_mapping_keeps_everything(self, tmp_path):
        listy = tmp_path / ".test_durations"
        listy.write_text(json.dumps(["a::t"]))
        assert load_recorded_durations(listy) == {}


_UNRECORDED_DURATIONS = {
    "tests/db_pg/test_slow.py::test_a": 2.0,
    "tests/db_pg/test_slow.py::test_b": 1.5,
    "tests/db_pg/test_other.py::test_a": 1.8,
    "tests/test_quick.py::test_a": 0.01,
    "tests/test_quick.py::test_b": 0.02,
}


class TestFastLaneUnrecordedTests:
    DURATIONS = _UNRECORDED_DURATIONS

    def _split(self, nodeids, changed):
        return partition_fast_lane(nodeids, self.DURATIONS, budget_ms=200, changed=frozenset(changed))

    def test_an_unrecorded_test_in_a_file_you_changed_is_kept(self):
        kept, _ = self._split(["tests/db_pg/test_slow.py::test_new"], ["tests/db_pg/test_slow.py"])
        assert kept == ["tests/db_pg/test_slow.py::test_new"]

    def test_an_unrecorded_test_elsewhere_follows_its_files_recorded_tests(self):
        kept, dropped = self._split(
            ["tests/db_pg/test_slow.py::test_new", "tests/test_quick.py::test_new"], ["src/unrelated.py"]
        )
        assert kept == ["tests/test_quick.py::test_new"]
        assert dropped == ["tests/db_pg/test_slow.py::test_new"]

    def test_an_unrecorded_file_follows_its_directory(self):
        kept, dropped = self._split(["tests/db_pg/test_brand_new.py::test_x", "tests/test_brand_new.py::test_x"], [])
        assert dropped == ["tests/db_pg/test_brand_new.py::test_x"]
        assert kept == ["tests/test_brand_new.py::test_x"]

    def test_an_unrecorded_file_in_a_new_directory_is_kept(self):
        kept, _ = self._split(["tests/newarea/test_x.py::test_x"], [])
        assert kept == ["tests/newarea/test_x.py::test_x"]

    def test_unknown_changed_files_keep_every_unrecorded_test(self):
        kept, _ = partition_fast_lane(["tests/db_pg/test_slow.py::test_new"], self.DURATIONS, budget_ms=200)
        assert kept == ["tests/db_pg/test_slow.py::test_new"]

    @pytest.mark.parametrize(
        ("path", "changed", "dropped"),
        [
            ("tests/db_pg/test_slow.py", [], True),
            ("tests/db_pg/test_slow.py", ["tests/db_pg/test_slow.py"], False),
            ("tests/test_quick.py", [], False),
            ("tests/db_pg/test_brand_new.py", [], True),
            ("tests/newarea/test_x.py", [], False),
        ],
    )
    def test_a_file_skipped_at_collection_has_no_test_the_lane_would_keep(self, path, changed, dropped):
        plan = FastLanePlan(self.DURATIONS, 0.2, frozenset(changed))
        assert plan.drops_whole_file(path) is dropped
        if dropped:
            candidates = [n for n in self.DURATIONS if n.startswith(path)] + [f"{path}::test_unrecorded"]
            assert not any(plan.keeps(n) for n in candidates)

    def test_the_fast_lane_never_imports_a_file_it_would_empty(self, tmp_path, monkeypatch):
        (tmp_path / "tests" / "db_pg").mkdir(parents=True)
        for rel in ("tests/db_pg/test_slow.py", "tests/test_quick.py"):
            (tmp_path / rel).write_text("")
        monkeypatch.setattr(root_conftest, "load_recorded_durations", lambda: self.DURATIONS)
        monkeypatch.setattr(root_conftest, "_changed_files", lambda config: frozenset())
        config = _LaneConfig("fast", tmp_path)
        config.options["--lane-budget-ms"] = 200.0
        assert root_conftest.pytest_ignore_collect(tmp_path / "tests" / "db_pg" / "test_slow.py", config) is True
        assert root_conftest.pytest_ignore_collect(tmp_path / "tests" / "test_quick.py", config) is None
        assert config.stash[root_conftest._FAST_LANE_SKIPPED_FILES] == 1

    def test_a_base_that_does_not_resolve_leaves_the_changed_files_unknown(self, tmp_path):
        config = _LaneConfig("fast", tmp_path)
        config.options["--lane-base"] = "refs/heads/no-such-base-for-the-fast-lane"
        assert root_conftest._changed_files(config) is None

    def test_a_base_that_resolves_reports_the_changed_files(self, tmp_path):
        config = _LaneConfig("fast", tmp_path)
        config.options["--lane-base"] = "HEAD"
        assert isinstance(root_conftest._changed_files(config), frozenset)


class TestFastLaneStaysFast:
    """Ratchets against the committed `.test_durations`."""

    @pytest.fixture(scope="class")
    def durations(self) -> dict[str, float]:
        recorded = load_recorded_durations(REPO_ROOT / ".test_durations")
        if not recorded:
            pytest.skip(".test_durations not present in this checkout")
        return recorded

    def test_the_lane_fits_its_recorded_budget(self, durations):
        kept, _ = partition_fast_lane(list(durations), durations, DEFAULT_LANE_BUDGET_MS)
        cost = sum(durations[nodeid] for nodeid in kept)
        assert cost < FAST_LANE_RECORDED_BUDGET_SECONDS, (
            f"the fast lane now costs {cost:.0f}s of recorded time "
            f"(budget {FAST_LANE_RECORDED_BUDGET_SECONDS:.0f}s). Either "
            "`.test_durations` was regenerated on a slower scale — retune "
            "DEFAULT_LANE_BUDGET_MS in conftest.py — or a batch of slow tests "
            "landed under the threshold. Do not just raise this number: the "
            "lane is only a pre-push gate while it stays about a minute."
        )

    def test_the_lane_still_covers_a_meaningful_share_of_the_suite(self, durations):
        kept, _ = partition_fast_lane(list(durations), durations, DEFAULT_LANE_BUDGET_MS)
        share = len(kept) / len(durations)
        assert share > FAST_LANE_MIN_SHARE, (
            f"the fast lane now selects only {share:.0%} of recorded tests. A gate "
            "that runs almost nothing is worse than no gate — it reads as green."
        )


class TestSmokeLane:
    def test_the_smoke_set_fits_its_recorded_budget(self):
        smoke = {*ALWAYS_RUN, *REPO_WIDE_GATES, *SMOKE_TESTS}
        durations = load_recorded_durations(REPO_ROOT / ".test_durations")
        cost = sum(seconds for nodeid, seconds in durations.items() if nodeid.split("::")[0] in smoke)
        assert cost < SMOKE_LANE_RECORDED_BUDGET_SECONDS

    def test_the_smoke_lane_collects_only_the_smoke_files(self, tmp_path, monkeypatch):
        (tmp_path / "tests").mkdir()
        for name in ("test_smoke.py", "test_other.py"):
            (tmp_path / "tests" / name).write_text("")
        monkeypatch.setattr(root_conftest, "_smoke_files", lambda config: ["tests/test_smoke.py"])
        config = _LaneConfig("smoke", tmp_path)
        assert root_conftest.pytest_ignore_collect(tmp_path / "tests" / "test_other.py", config) is True
        assert root_conftest.pytest_ignore_collect(tmp_path / "tests" / "test_smoke.py", config) is None


class TestGuardsLane:
    def test_every_entry_names_a_test_that_exists(self):
        entries = (REPO_ROOT / "scripts" / "dev" / "guards_lane.txt").read_text(encoding="utf-8").split()
        missing = [entry for entry in entries if not (REPO_ROOT / entry.split("::", 1)[0]).is_file()]
        assert not missing
        assert guards_tests(REPO_ROOT) == entries

    def test_the_guards_lane_fits_its_recorded_budget(self):
        entries = guards_tests(REPO_ROOT)
        durations = load_recorded_durations(REPO_ROOT / ".test_durations")
        cost = sum(seconds for nodeid, seconds in durations.items() if guards_selects(entries, nodeid))
        assert cost < GUARDS_LANE_RECORDED_BUDGET_SECONDS

    def test_a_node_id_entry_selects_only_its_own_tests(self):
        entries = ["tests/test_a.py", "tests/test_b.py::TestKept"]
        assert guards_selects(entries, "tests/test_a.py::test_x[1]")
        assert guards_selects(entries, "tests/test_b.py::TestKept::test_y")
        assert not guards_selects(entries, "tests/test_b.py::TestKeptNot::test_y")
        assert not guards_selects(entries, "tests/test_b.py::TestOther::test_y")


class TestImpactedSelection:
    def test_a_changed_test_file_selects_itself(self):
        paths, _ = select_for_paths(REPO_ROOT, ["tests/test_test_lanes.py"])
        assert "tests/test_test_lanes.py" in paths

    def test_a_changed_test_file_that_no_longer_exists_is_dropped(self):
        """A deleted test file is in the diff but must not reach pytest."""
        paths, _ = select_for_paths(REPO_ROOT, ["tests/test_deleted_long_ago.py"])
        assert paths == []

    def test_a_merge_magnet_refuses_to_guess(self):
        for magnet in ("src/db.py", "tests/conftest.py", "app/main.py"):
            assert magnet in MERGE_MAGNETS
            paths, reason = select_for_paths(REPO_ROOT, [magnet])
            assert paths == [], f"{magnet} should not produce a name-based selection"
            assert "merge magnet" in reason

    def test_no_changed_files_selects_nothing(self):
        paths, reason = select_for_paths(REPO_ROOT, [])
        assert paths == []
        assert "no changed files" in reason

    def test_a_source_module_finds_the_tests_that_name_it(self):
        paths, _ = select_for_paths(REPO_ROOT, ["scripts/dev/impacted_tests.py"])
        assert "tests/test_test_lanes.py" in paths

    def test_a_change_to_a_desktop_cli_producer_selects_the_desktop_contract_test(self):
        for producer in ("cli/commands/notifications.py", "app/api/chat_channels.py"):
            paths, reason = select_for_paths(REPO_ROOT, [producer])
            assert "tests/db_pg/test_desktop_cli_goldens.py" in paths, reason

    def test_only_rules_marked_impacted_select_and_a_repo_without_rules_selects_none(self, tmp_path):
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_contract.py").write_text("")
        (tmp_path / "tests" / "test_surface.py").write_text("")
        assert impacted_rules(tmp_path) == []
        rules = [
            {"name": "contract", "impacted": True, "paths": ["cli/commands/*.py"], "tests": ["tests/test_contract.py"]},
            {"name": "surface", "paths": ["cli/commands/*.py"], "tests": ["tests/test_surface.py"]},
        ]
        (tmp_path / SELECTION_RULES).parent.mkdir(parents=True)
        (tmp_path / SELECTION_RULES).write_text(json.dumps({"rules": rules}))
        assert rule_tests(tmp_path, "cli/commands/a.py", impacted_rules(tmp_path)) == {"tests/test_contract.py"}
        assert rule_tests(tmp_path, "src/a.py", impacted_rules(tmp_path)) == set()

    def test_tokens_cover_both_the_dotted_module_and_the_file_path(self):
        tokens = search_tokens("src/remote_engines.py")
        assert "src/remote_engines.py" in tokens
        assert "src.remote_engines" in tokens
        assert "src import remote_engines" in tokens

    def test_a_non_python_file_is_searched_by_its_basename(self):
        tokens = search_tokens("app/web/templates/base_ds.html")
        assert "base_ds.html" in tokens

    def test_test_path_recognition(self):
        assert is_test_path("tests/test_foo.py")
        assert is_test_path("connectors/jira/tests/test_bar.py")
        assert is_test_path("tests/foo_test.py")
        assert not is_test_path("tests/conftest.py")
        assert not is_test_path("src/db.py")


class TestImpactedSelectionIsNotVacuous:
    """The selector has to be usable end to end, not just importable."""

    def test_the_script_runs_and_reports_a_reason(self, capsys, monkeypatch):
        import runpy

        script = REPO_ROOT / "scripts" / "dev" / "impacted_tests.py"
        monkeypatch.setattr("sys.argv", [str(script), "--json", "--base", "HEAD", "--repo", str(REPO_ROOT)])
        with pytest.raises(SystemExit) as exit_info:
            runpy.run_path(str(script), run_name="__main__")
        out, err = capsys.readouterr()
        assert exit_info.value.code in (0, 1), err
        payload = json.loads(out)
        assert set(payload) == {"paths", "reason"}
        assert payload["reason"]

    def test_a_broad_match_set_degrades_instead_of_widening(self):
        """`MAX_FILES_PER_TOKEN` keeps one generic path from dragging in the suite."""
        assert MAX_FILES_PER_TOKEN > 0
        paths, reason = select_for_paths(REPO_ROOT, ["CHANGELOG.md"])
        # CHANGELOG.md is named by many tests and identifies none of them; the
        # selection must stay small or say it cannot target.
        assert paths == [] or len(paths) <= MAX_FILES_PER_TOKEN, reason


class _LaneConfig:
    def __init__(self, lane: str, root: Path):
        self.options = {"--lane": lane, "--shard-files": None, "--lane-base": "origin/main"}
        self.stash = pytest.Stash()
        self.rootpath = root

    def getoption(self, name: str):
        return self.options[name]


class TestImpactedLaneSkipsUnselectedFilesAtCollection:
    @pytest.fixture
    def tree(self, tmp_path):
        for name in ("test_selected.py", "test_other.py", "helper.py"):
            (tmp_path / "tests").mkdir(exist_ok=True)
            (tmp_path / "tests" / name).write_text("")
        return tmp_path

    def test_an_unselected_test_file_is_never_imported(self, tree, monkeypatch):
        monkeypatch.setattr(root_conftest, "_impacted_files", lambda config: (["tests/test_selected.py"], "1 file"))
        config = _LaneConfig("impacted", tree)
        assert root_conftest.pytest_ignore_collect(tree / "tests" / "test_other.py", config) is True
        assert root_conftest.pytest_ignore_collect(tree / "tests" / "test_selected.py", config) is None
        assert root_conftest.pytest_ignore_collect(tree / "tests" / "helper.py", config) is None

    def test_a_selection_too_broad_to_target_collects_everything(self, tree, monkeypatch):
        monkeypatch.setattr(root_conftest, "_impacted_files", lambda config: (None, "too broad"))
        monkeypatch.setattr(root_conftest, "load_recorded_durations", dict)
        config = _LaneConfig("impacted", tree)
        config.options["--lane-budget-ms"] = 200.0
        assert root_conftest.pytest_ignore_collect(tree / "tests" / "test_other.py", config) is None

    @pytest.mark.parametrize("lane", ["fast", "full"])
    def test_other_lanes_collect_everything(self, tree, monkeypatch, lane):
        monkeypatch.setattr(root_conftest, "_impacted_files", lambda config: pytest.fail("selector consulted"))
        monkeypatch.setattr(root_conftest, "load_recorded_durations", dict)
        config = _LaneConfig(lane, tree)
        config.options["--lane-budget-ms"] = 200.0
        assert root_conftest.pytest_ignore_collect(tree / "tests" / "test_other.py", config) is None

    def test_collection_and_deselection_share_one_selection(self, tree, monkeypatch):
        calls = []

        def select(config):
            calls.append(config)
            return ["tests/test_selected.py"], "1 file"

        monkeypatch.setattr(root_conftest, "_select_impacted_files", select)
        config = _LaneConfig("impacted", tree)
        root_conftest.pytest_ignore_collect(tree / "tests" / "test_other.py", config)
        root_conftest.pytest_ignore_collect(tree / "tests" / "test_selected.py", config)
        assert root_conftest._impacted_files(config) == (["tests/test_selected.py"], "1 file")
        assert len(calls) == 1


class _InvocationConfig(_LaneConfig):
    def __init__(
        self, lane: str, root: Path, args: list[str], *, broad_local: bool = False, collect_only: bool = False
    ):
        super().__init__(lane, root)
        self.options["--broad-local"] = broad_local
        self.options["collectonly"] = collect_only
        self.options["keyword"] = ""
        self.args = args
        self.invocation_params = pytest.Config.InvocationParams(args=args, plugins=None, dir=root)


class TestBroadLocalRunIsRefused:
    @pytest.fixture(autouse=True)
    def _outside_ci(self, monkeypatch):
        monkeypatch.delenv("CI", raising=False)

    @pytest.fixture
    def root(self, tmp_path):
        for name in ("tests", "connectors", "tests/db_pg"):
            (tmp_path / name).mkdir(parents=True, exist_ok=True)
        return tmp_path

    @pytest.mark.parametrize(
        "args",
        [["tests/", "connectors/"], ["tests"], ["."], ["connectors"]],
    )
    def test_the_whole_suite_is_refused(self, root, args):
        with pytest.raises(pytest.UsageError, match="--lane impacted"):
            root_conftest.pytest_configure(_InvocationConfig("full", root, args))

    def test_the_fast_lane_is_refused(self, root):
        with pytest.raises(pytest.UsageError, match="--lane fast"):
            root_conftest.pytest_configure(_InvocationConfig("fast", root, ["tests/", "connectors/"]))

    def test_an_impacted_lane_that_would_degrade_is_refused(self, root, monkeypatch):
        monkeypatch.setattr(root_conftest, "_impacted_files", lambda config: (None, "src/db.py is a merge magnet"))
        with pytest.raises(pytest.UsageError, match="merge magnet"):
            root_conftest.pytest_configure(_InvocationConfig("impacted", root, ["tests/", "connectors/"]))

    @pytest.mark.parametrize(
        "lane,args,impacted,options",
        [
            pytest.param("smoke", ["tests/", "connectors/"], None, {}, id="smoke-lane"),
            pytest.param("guards", ["tests/", "connectors/"], None, {}, id="guards-lane"),
            pytest.param(
                "impacted", ["tests/", "connectors/"], (["tests/test_x.py"], "1 file"), {}, id="impacted-that-targets"
            ),
            pytest.param("full", ["tests/test_x.py"], None, {}, id="targeted-file"),
            pytest.param("full", ["tests/db_pg"], None, {}, id="targeted-directory"),
            pytest.param("full", ["tests/test_x.py::test_y"], None, {}, id="targeted-node"),
            pytest.param("fast", ["tests/"], None, {"keyword": "slack"}, id="keyword-filter-fast"),
            pytest.param("full", ["tests/"], None, {"keyword": "slack"}, id="keyword-filter-full"),
            pytest.param(
                "fast", ["tests/test_x.py", "tests/db_pg"], (None, "too broad"), {}, id="fast-lane-over-named-files"
            ),
            pytest.param(
                "impacted",
                ["tests/test_x.py", "tests/db_pg"],
                (None, "too broad"),
                {},
                id="impacted-lane-over-named-files",
            ),
            pytest.param(
                "fast",
                ["tests/", "connectors/"],
                (None, "too broad"),
                {"--shard-files": "shard.txt"},
                id="fast-lane-over-shard-list",
            ),
            pytest.param(
                "impacted",
                ["tests/", "connectors/"],
                (None, "too broad"),
                {"--shard-files": "shard.txt"},
                id="impacted-lane-over-shard-list",
            ),
            pytest.param(
                "full", ["tests/", "connectors/"], None, {"--shard-files": "shard.txt"}, id="full-run-over-shard-list"
            ),
        ],
    )
    def test_a_run_that_is_not_broad_is_allowed(self, root, monkeypatch, lane, args, impacted, options):
        if impacted is not None:
            monkeypatch.setattr(root_conftest, "_impacted_files", lambda config: impacted)
        config = _InvocationConfig(lane, root, args)
        config.options.update(options)
        assert root_conftest._broad_local_run(config) is None
        assert root_conftest.pytest_configure(config) is None

    @pytest.mark.parametrize("bypass", ["broad-local-flag", "collect-only", "ci"])
    def test_an_explicit_bypass_lets_a_broad_run_through(self, root, monkeypatch, bypass):
        config = _InvocationConfig(
            "fast",
            root,
            ["tests/"],
            broad_local=bypass == "broad-local-flag",
            collect_only=bypass == "collect-only",
        )
        if bypass == "ci":
            monkeypatch.setenv("CI", "true")
        assert root_conftest._broad_local_run(config) is not None
        assert root_conftest.pytest_configure(config) is None


_AGENT_INSTRUCTION_FILES = [
    REPO_ROOT / "CLAUDE.md",
    REPO_ROOT / "README.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "REVIEW.md",
    *sorted((REPO_ROOT / ".claude").rglob("*.md")),
    *sorted((REPO_ROOT / ".agents").rglob("*.md")),
    *sorted((REPO_ROOT / ".codex").rglob("*.toml")),
]


def test_no_instruction_runs_the_fast_lane_without_the_broad_flag():
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in _AGENT_INSTRUCTION_FILES
        if path.is_file()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if "--lane fast" in line and "--broad-local" not in line
    ]
    assert not offenders, (
        "The fast lane is not a local gate: CI runs the impacted lane on the PR and the full suite in the "
        "merge queue. Point these lines at `--lane impacted`, or add `--broad-local` where a broad run is "
        "the deliberate exception: " + ", ".join(offenders)
    )
