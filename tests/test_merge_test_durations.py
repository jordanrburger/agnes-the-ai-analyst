"""A broken measurement run must not be able to poison shard balance.

`.test_durations` is the only input pytest-split has for deciding what each of
the eight `test-shard` jobs gets. Every assertion here is about that input
staying honest when the weekly regeneration run is not: a test that timed out
records its 60 s ceiling, not its real cost, and `duration_based_chunks` hands
a contiguous slice to one shard, so one crashing file is enough to push that
shard minutes off every other one.
"""

from __future__ import annotations

import json

from scripts.ci.merge_test_durations import failed_nodeids, merge
from scripts.ci.merge_test_durations import main as main_cli


class TestFailedTestsDoNotRewriteTheirCost:
    def test_a_failing_test_keeps_its_previous_measurement(self):
        merged = merge(
            existing={"tests/t.py::test_a": 1.2},
            measured={"tests/t.py::test_a": 65.0},
            failed={"tests/t.py::test_a"},
            prune=True,
        )
        assert merged == {"tests/t.py::test_a": 1.2}

    def test_a_brand_new_test_that_failed_is_left_unmeasured(self):
        # No honest number exists for it, and pytest-split gives an unknown
        # test the mean — a far better guess than a timeout ceiling.
        merged = merge(
            existing={}, measured={"tests/t.py::test_new": 65.0}, failed={"tests/t.py::test_new"}, prune=True
        )
        assert merged == {}

    def test_passing_tests_are_recorded_at_this_runs_cost(self):
        merged = merge(
            existing={"tests/t.py::test_a": 9.0},
            measured={"tests/t.py::test_a": 1.5},
            failed=set(),
            prune=True,
        )
        assert merged == {"tests/t.py::test_a": 1.5}


class TestPruning:
    def test_a_test_that_no_longer_exists_is_dropped(self):
        merged = merge(
            existing={"tests/gone.py::test_x": 3.0, "tests/t.py::test_a": 1.0},
            measured={"tests/t.py::test_a": 1.0},
            failed=set(),
            prune=True,
        )
        assert merged == {"tests/t.py::test_a": 1.0}

    def test_a_truncated_run_merges_instead_of_forgetting_the_suite(self):
        merged = merge(
            existing={"tests/a.py::test_x": 3.0, "tests/b.py::test_y": 2.0},
            measured={"tests/a.py::test_x": 1.0},
            failed=set(),
            prune=False,
        )
        assert merged == {"tests/a.py::test_x": 1.0, "tests/b.py::test_y": 2.0}


class TestFailedNodeidLookup:
    def test_it_reads_pytests_own_cache_so_nodeids_need_no_reconstruction(self, tmp_path):
        cache = tmp_path / ".pytest_cache" / "v" / "cache"
        cache.mkdir(parents=True)
        (cache / "lastfailed").write_text(json.dumps({"tests/t.py::test_a[1-x]": True}))
        assert failed_nodeids(tmp_path / ".pytest_cache") == {"tests/t.py::test_a[1-x]"}

    def test_a_missing_cache_means_nothing_is_held_back(self, tmp_path):
        assert failed_nodeids(tmp_path / ".pytest_cache") == set()


class TestCli:
    def _run(self, tmp_path, measured, existing, failed, min_measured=0):
        (tmp_path / "measured.json").write_text(json.dumps(measured))
        into = tmp_path / ".test_durations"
        into.write_text(json.dumps(existing))
        cache = tmp_path / ".pytest_cache" / "v" / "cache"
        cache.mkdir(parents=True)
        (cache / "lastfailed").write_text(json.dumps(dict.fromkeys(failed, True)))
        rc = main_cli(
            [
                "--measured",
                str(tmp_path / "measured.json"),
                "--into",
                str(into),
                "--cache-dir",
                str(tmp_path / ".pytest_cache"),
                "--min-measured",
                str(min_measured),
            ]
        )
        return rc, json.loads(into.read_text())

    def test_it_writes_the_merged_file(self, tmp_path):
        rc, out = self._run(tmp_path, {"a::t": 1.0, "b::t": 60.5}, {"b::t": 0.4}, ["b::t"])
        assert rc == 0
        assert out == {"a::t": 1.0, "b::t": 0.4}

    def test_an_empty_measurement_refuses_to_rewrite_the_committed_file(self, tmp_path):
        rc, out = self._run(tmp_path, {}, {"a::t": 1.0}, [])
        assert rc == 1
        assert out == {"a::t": 1.0}

    def test_a_short_run_does_not_prune(self, tmp_path):
        _, out = self._run(tmp_path, {"a::t": 1.0}, {"a::t": 2.0, "b::t": 3.0}, [], min_measured=100)
        assert out == {"a::t": 1.0, "b::t": 3.0}


class TestTwoMeasurementPasses:
    """The regeneration mirrors ci.yml: one pass without `tests/db_pg`, one with only it."""

    def test_both_passes_land_in_one_file_and_prune_against_their_union(self, tmp_path):
        (tmp_path / "main.json").write_text(json.dumps({"tests/a.py::t": 1.0}))
        (tmp_path / "pg.json").write_text(json.dumps({"tests/db_pg/b.py::t": 2.0}))
        into = tmp_path / ".test_durations"
        into.write_text(json.dumps({"tests/gone.py::t": 9.0, "tests/db_pg/b.py::t": 5.0}))
        rc = main_cli(
            [
                "--measured",
                str(tmp_path / "main.json"),
                "--measured",
                str(tmp_path / "pg.json"),
                "--into",
                str(into),
                "--min-measured",
                "1",
            ]
        )
        assert rc == 0
        assert json.loads(into.read_text()) == {"tests/a.py::t": 1.0, "tests/db_pg/b.py::t": 2.0}

    def test_a_failure_in_either_pass_is_held_back(self, tmp_path):
        (tmp_path / "main.json").write_text(json.dumps({"tests/a.py::t": 1.0}))
        (tmp_path / "pg.json").write_text(json.dumps({"tests/db_pg/b.py::t": 61.0}))
        into = tmp_path / ".test_durations"
        into.write_text(json.dumps({"tests/db_pg/b.py::t": 0.7}))
        caches = []
        for name, failed in (("cache-main", []), ("cache-pg", ["tests/db_pg/b.py::t"])):
            d = tmp_path / name / "v" / "cache"
            d.mkdir(parents=True)
            (d / "lastfailed").write_text(json.dumps(dict.fromkeys(failed, True)))
            caches += ["--cache-dir", str(tmp_path / name)]
        main_cli(
            [
                "--measured",
                str(tmp_path / "main.json"),
                "--measured",
                str(tmp_path / "pg.json"),
                "--into",
                str(into),
                "--min-measured",
                "1",
                *caches,
            ]
        )
        assert json.loads(into.read_text()) == {"tests/a.py::t": 1.0, "tests/db_pg/b.py::t": 0.7}


class TestACollectionErrorIsNotAnAbsence:
    """A module that failed to import contributes no nodeids — that is not a deletion."""

    def test_its_tests_keep_their_timings_instead_of_being_pruned(self):
        merged = merge(
            existing={"tests/broken.py::test_a": 3.0, "tests/gone.py::test_x": 9.0},
            measured={"tests/ok.py::test_b": 1.0},
            # pytest records a collection error under the bare file path.
            failed={"tests/broken.py"},
            prune=True,
        )
        assert merged == {"tests/ok.py::test_b": 1.0, "tests/broken.py::test_a": 3.0}


class TestEachPassCarriesItsOwnFloor:
    """Both pytest commands run under `|| true`, so either can die on its own."""

    def _run(self, tmp_path, main, pg, existing, floors):
        (tmp_path / "main.json").write_text(json.dumps(main))
        (tmp_path / "pg.json").write_text(json.dumps(pg))
        into = tmp_path / ".test_durations"
        into.write_text(json.dumps(existing))
        argv = [
            "--measured",
            str(tmp_path / "main.json"),
            "--measured",
            str(tmp_path / "pg.json"),
            "--into",
            str(into),
        ]
        for floor in floors:
            argv += ["--min-measured", str(floor)]
        rc = main_cli(argv)
        return rc, json.loads(into.read_text())

    def test_a_healthy_pass_cannot_hide_a_truncated_one(self, tmp_path):
        # The union clears any single floor; only a per-pass check sees that the
        # Postgres pass crashed after one test.
        rc, out = self._run(
            tmp_path,
            main={f"tests/a.py::t{i}": 1.0 for i in range(30)},
            pg={"tests/db_pg/a.py::t": 1.0},
            existing={"tests/db_pg/b.py::t": 7.0},
            floors=[25, 5],
        )
        assert rc == 0
        assert out["tests/db_pg/b.py::t"] == 7.0, "a truncated pass must not prune the suite it failed to measure"

    def test_both_passes_healthy_still_prunes(self, tmp_path):
        _, out = self._run(
            tmp_path,
            main={f"tests/a.py::t{i}": 1.0 for i in range(30)},
            pg={f"tests/db_pg/a.py::t{i}": 1.0 for i in range(10)},
            existing={"tests/gone.py::t": 7.0},
            floors=[25, 5],
        )
        assert "tests/gone.py::t" not in out

    def test_one_floor_applies_to_every_pass(self, tmp_path):
        _, out = self._run(
            tmp_path,
            main={f"tests/a.py::t{i}": 1.0 for i in range(30)},
            pg={"tests/db_pg/a.py::t": 1.0},
            existing={"tests/gone.py::t": 7.0},
            floors=[5],
        )
        assert out["tests/gone.py::t"] == 7.0

    def test_a_floor_count_that_matches_neither_is_refused(self, tmp_path):
        rc, out = self._run(
            tmp_path,
            main={"tests/a.py::t": 1.0},
            pg={"tests/db_pg/a.py::t": 1.0},
            existing={"tests/gone.py::t": 7.0},
            floors=[1, 1, 1],
        )
        assert rc == 1
        assert out == {"tests/gone.py::t": 7.0}


class TestAFailedConftestTakesItsSubtreeWithIt:
    """pytest names only the conftest in `lastfailed`; nothing below it collects."""

    def test_the_whole_directory_keeps_its_timings(self):
        merged = merge(
            existing={
                "tests/db_pg/test_users.py::test_a": 4.0,
                "tests/db_pg/nested/test_x.py::test_b": 5.0,
                "tests/other.py::test_c": 6.0,
            },
            measured={"tests/ok.py::test_d": 1.0},
            failed={"tests/db_pg/conftest.py"},
            prune=True,
        )
        assert merged == {
            "tests/ok.py::test_d": 1.0,
            "tests/db_pg/test_users.py::test_a": 4.0,
            "tests/db_pg/nested/test_x.py::test_b": 5.0,
        }
        assert "tests/other.py::test_c" not in merged

    def test_a_sibling_directory_with_a_similar_prefix_is_not_protected(self):
        merged = merge(
            existing={"tests/db_pg_extra/test_x.py::t": 3.0},
            measured={"tests/ok.py::t": 1.0},
            failed={"tests/db_pg/conftest.py"},
            prune=True,
        )
        assert merged == {"tests/ok.py::t": 1.0}
