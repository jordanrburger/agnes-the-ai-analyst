from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

import pytest

from scripts.ci.shard_files import (
    assign_chunks,
    chunk_of,
    discover,
    file_node_weights,
    file_weights,
    id_weights,
    main,
    pack,
    parse_entry,
    restrict,
    select_units,
    split_units,
    weights_for,
)


def _touch(root: Path, *relative: str) -> None:
    for rel in relative:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")


class TestDiscovery:
    def test_it_finds_both_pytest_file_patterns_and_nothing_else(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_a.py", "tests/sub/b_test.py", "tests/helpers.py", "tests/conftest.py")
        assert discover(["tests"], []) == ["tests/sub/b_test.py", "tests/test_a.py"]

    def test_an_ignored_directory_and_pytest_norecursedirs_are_skipped(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _touch(
            tmp_path,
            "tests/test_kept.py",
            "tests/db_pg/test_pg.py",
            "tests/node_modules/pkg/test_vendored.py",
            "tests/.hidden/test_dot.py",
        )
        assert discover(["tests"], ["tests/db_pg"]) == ["tests/test_kept.py"]

    def test_a_base_directory_yields_paths_relative_to_it(self, tmp_path):
        _touch(tmp_path, "tests/test_a.py", "tests/db_pg/test_pg.py")
        assert discover(["tests"], ["tests/db_pg"], tmp_path) == ["tests/test_a.py"]


class TestPacking:
    def test_every_file_lands_in_exactly_one_shard(self):
        weights = {f"tests/test_{i}.py": float(i % 7 + 1) for i in range(50)}
        shards = pack(weights, 8)
        flat = [f for shard in shards for f in shard]
        assert sorted(flat) == sorted(weights) and len(flat) == len(set(flat))

    def test_the_heaviest_files_are_spread_before_the_light_ones_fill_in(self):
        weights = {
            "tests/test_big1.py": 10.0,
            "tests/test_big2.py": 10.0,
            "tests/test_s1.py": 1.0,
            "tests/test_s2.py": 1.0,
        }
        shards = pack(weights, 2)
        assert sorted(sum(weights[f] for f in shard) for shard in shards) == [11.0, 11.0]

    def test_the_same_input_always_gives_the_same_shards(self):
        weights = {f"tests/test_{i}.py": 1.0 for i in range(20)}
        assert pack(weights, 4) == pack(dict(reversed(weights.items())), 4)

    def test_an_unmeasured_file_weighs_the_median_measured_file(self):
        durations = {
            "tests/test_a.py::t1": 1.0,
            "tests/test_a.py::t2": 1.0,
            "tests/test_b.py::t": 4.0,
            "tests/test_c.py::t": 9.0,
        }
        weights = file_weights(
            ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_new.py"], durations
        )
        assert weights == {
            "tests/test_a.py": 2.0,
            "tests/test_b.py": 4.0,
            "tests/test_c.py": 9.0,
            "tests/test_new.py": 4.0,
        }


class TestRestriction:
    def test_weights_keep_the_whole_suite_median_for_a_restricted_subset(self, tmp_path):
        _touch(tmp_path, "tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_new.py")
        durations = {"tests/test_a.py::t": 1.0, "tests/test_b.py::t": 5.0, "tests/test_c.py::t": 9.0}
        weights = restrict(weights_for(["tests"], [], durations, tmp_path), ["tests/test_a.py", "tests/test_new.py"])
        assert weights == {"tests/test_a.py": 1.0, "tests/test_new.py": 5.0}

    def test_a_listed_path_outside_the_suite_is_dropped(self):
        assert restrict({"tests/test_a.py": 1.0}, ["tests/test_a.py", "app/tests/test_x.py"]) == {
            "tests/test_a.py": 1.0
        }


class TestCli:
    def test_it_prints_one_shards_paths_one_per_line(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_a.py", "tests/test_b.py")
        (tmp_path / "durations.json").write_text(json.dumps({"tests/test_a.py::t": 5.0, "tests/test_b.py::t": 1.0}))
        outputs = []
        for group in (1, 2):
            assert main(["--splits", "2", "--group", str(group), "--durations", "durations.json", "tests"]) == 0
            outputs.append(capsys.readouterr().out)
        assert sorted(outputs) == ["tests/test_a.py\n", "tests/test_b.py\n"]

    def test_unreadable_durations_still_pack_every_file(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_a.py", "tests/test_b.py")
        (tmp_path / "durations.json").write_text("not json")
        assert main(["--splits", "1", "--group", "1", "--durations", "durations.json", "tests"]) == 0
        assert capsys.readouterr().out == "tests/test_a.py\ntests/test_b.py\n"

    def test_only_restricts_the_shards_to_the_listed_files(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_a.py", "tests/test_b.py", "tests/test_c.py")
        (tmp_path / "durations.json").write_text(json.dumps({"tests/test_a.py::t": 5.0, "tests/test_b.py::t": 1.0}))
        (tmp_path / "only.txt").write_text("tests/test_a.py\ntests/test_c.py\n")
        outputs = []
        for group in (1, 2):
            argv = ["--splits", "2", "--group", str(group), "--durations", "durations.json", "--only", "only.txt"]
            assert main([*argv, "tests"]) == 0
            outputs.append(capsys.readouterr().out)
        assert sorted(outputs) == ["tests/test_a.py\n", "tests/test_c.py\n"]

    def test_a_group_outside_the_split_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "durations.json").write_text("{}")
        with pytest.raises(SystemExit):
            main(["--splits", "8", "--group", "9", "--durations", "durations.json", "tests"])


class TestShardFilesOption:
    """``--shard-files`` (root ``conftest.py``) filters what pytest collects from directory arguments."""

    ROOT = Path(__file__).resolve().parent.parent

    def _collect(self, tmp_path, listing: str, *args: str):
        import subprocess
        import sys

        shard_list = tmp_path / "shard.txt"
        shard_list.write_text(listing)
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:cacheprovider",
                "-p",
                "no:randomly",
                "--shard-files",
                str(shard_list),
                *args,
            ],
            cwd=self.ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_only_the_listed_files_are_collected_from_a_directory(self, tmp_path):
        result = self._collect(tmp_path, "tests/test_shard_files.py\n", "tests/", "--ignore=tests/db_pg")
        files = {line.split("::", 1)[0] for line in result.stdout.splitlines() if "::" in line}
        assert result.returncode == 0, result.stdout + result.stderr
        assert files == {"tests/test_shard_files.py"}

    def test_an_empty_list_is_a_usage_error_not_an_empty_run(self, tmp_path):
        result = self._collect(tmp_path, "\n", "tests/test_shard_files.py")
        assert result.returncode == 4, result.stdout + result.stderr
        assert "lists no test files" in result.stdout + result.stderr


def _heavy_durations() -> dict[str, float]:
    durations = {f"tests/test_heavy.py::t{i}": 10.0 for i in range(20)}
    durations.update({f"tests/test_small{i}.py::t": 5.0 for i in range(20)})
    return durations


def _heavy_weights(durations: dict[str, float]) -> dict[str, float]:
    return file_weights(sorted({k.split("::")[0] for k in durations}), durations)


class TestSplitting:
    def test_a_chunk_line_round_trips_and_a_malformed_one_is_refused(self):
        assert parse_entry("tests/test_a.py#2/4") == ("tests/test_a.py", 1, 4)
        assert parse_entry("tests/test_a.py") is None
        for bad in ("tests/test_a.py#5/4", "tests/test_a.py#0/4"):
            with pytest.raises(ValueError):
                parse_entry(bad)

    def test_every_collected_test_runs_in_exactly_one_shard_even_when_durations_miss_it(self):
        durations = _heavy_durations()
        collected = [f"tests/test_heavy.py::t{i}" for i in range(20)]
        collected += [f"tests/test_heavy.py::new{i}[case-{i}]" for i in range(60)]
        durations.pop("tests/test_heavy.py::t3")
        shards = pack(split_units(_heavy_weights(durations), durations, 4), 4)
        entries = [parse_entry(entry) for shard in shards for entry in shard if parse_entry(entry)]
        assert entries, "the heavy file must be split for this test to mean anything"
        chunks = entries[0][2]
        assignment = assign_chunks(file_node_weights("tests/test_heavy.py", durations), chunks)
        runs: dict[str, int] = {node: 0 for node in collected}
        for shard in shards:
            held = {parse_entry(entry)[1] for entry in shard if parse_entry(entry)}
            for node in collected:
                runs[node] += chunk_of(node, assignment, chunks) in held
        assert set(runs.values()) == {1}

    def test_the_cli_lists_every_chunk_once_and_every_light_file_whole(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_heavy.py", *(f"tests/test_small{i}.py" for i in range(20)))
        (tmp_path / "durations.json").write_text(json.dumps(_heavy_durations()))
        lines = []
        for group in range(1, 5):
            assert main(["--splits", "4", "--group", str(group), "--durations", "durations.json", "tests"]) == 0
            lines += capsys.readouterr().out.split()
        chunk_entries = [line for line in lines if "#" in line]
        n = parse_entry(chunk_entries[0])[2]
        assert sorted(parse_entry(e)[1] for e in chunk_entries) == list(range(n))
        assert sorted(line for line in lines if "#" not in line) == sorted(f"tests/test_small{i}.py" for i in range(20))


class TestShardChunksInPytest:
    ROOT = Path(__file__).resolve().parent.parent

    def _collect(self, tmp_path, listing: str, *options: str) -> set[str]:
        import subprocess
        import sys

        shard_list = tmp_path / "shard.txt"
        shard_list.write_text(listing)
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
        command += ["-p", "no:randomly", "--shard-files", str(shard_list), *options, "tests/", "--ignore=tests/db_pg"]
        result = subprocess.run(command, cwd=self.ROOT, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        return {line for line in result.stdout.splitlines() if "::" in line}

    def test_the_chunks_of_a_file_partition_its_tests_and_a_shard_runs_the_union_of_its_chunks(self, tmp_path):
        whole = self._collect(tmp_path, "tests/test_shard_files.py\n")
        parts = [self._collect(tmp_path, f"tests/test_shard_files.py#{k}/3\n") for k in (1, 2, 3)]
        assert whole and set().union(*parts) == whole
        assert sum(len(part) for part in parts) == len(whole)
        both = self._collect(tmp_path, "tests/test_shard_files.py#1/3\ntests/test_shard_files.py#3/3\n")
        assert both == parts[0] | parts[2]

    def test_a_chunk_owns_the_tests_the_given_durations_file_assigns_it(self, tmp_path):
        nodes = [
            f"tests/test_shard_files.py::TestShardChunksInPytest::{name}"
            for name in (
                "test_a_chunk_owns_the_tests_the_given_durations_file_assigns_it",
                "test_the_chunks_of_a_file_partition_its_tests_and_a_shard_runs_the_union_of_its_chunks",
                "test_an_id_no_longer_collected_runs_its_whole_file_and_leaves_other_files_narrowed",
            )
        ]
        weights = dict(zip(nodes, (300.0, 200.0, 100.0), strict=True))
        assignment = assign_chunks(weights, 3)
        assert assignment != {node: chunk_of(node, {}, 3) for node in nodes}
        packed_with = tmp_path / "weights.json"
        packed_with.write_text(json.dumps(weights))
        first = self._collect(tmp_path, "tests/test_shard_files.py#1/3\n", "--shard-durations", str(packed_with))
        assert {node for node in nodes if node in first} == {node for node in nodes if assignment[node] == 0}

    def test_an_id_no_longer_collected_runs_its_whole_file_and_leaves_other_files_narrowed(self, tmp_path):
        whole = self._collect(tmp_path, "tests/test_shard_files.py\n")
        narrowed = self._collect(tmp_path, "tests/test_shard_files.py::TestSplitting\n")
        assert narrowed and narrowed < whole
        mixed = self._collect(
            tmp_path,
            "tests/test_shard_files.py::TestSplitting\n"
            "tests/test_shard_files.py::test_renamed_away\n"
            "tests/test_test_lanes.py::TestFastLanePartition\n",
        )
        lanes = {node for node in mixed if node.startswith("tests/test_test_lanes.py::")}
        assert mixed - lanes == whole
        assert lanes and all(node.startswith("tests/test_test_lanes.py::TestFastLanePartition::") for node in lanes)


class TestTestIds:
    DURATIONS: ClassVar[dict[str, float]] = {
        "tests/test_a.py::test_one[x]": 2.0,
        "tests/test_a.py::test_one[y]": 3.0,
        "tests/test_a.py::test_two": 4.0,
        "tests/test_b.py::test_only": 10.0,
    }

    def test_an_id_weighs_the_sum_of_its_parametrizations(self):
        assert id_weights(["tests/test_a.py::test_one"], self.DURATIONS) == {"tests/test_a.py::test_one": 5.0}

    def test_an_unrecorded_id_weighs_its_files_median_then_the_overall_median(self):
        weights = id_weights(["tests/test_a.py::test_new", "tests/test_c.py::test_new"], self.DURATIONS)
        assert weights == {"tests/test_a.py::test_new": 3.0, "tests/test_c.py::test_new": 3.5}

    def test_an_id_under_a_selected_file_or_outside_the_suite_is_dropped(self):
        weights = {"tests/test_a.py": 9.0, "tests/test_b.py": 10.0}
        units = select_units(
            weights,
            [
                "tests/test_a.py",
                "tests/test_a.py::test_two",
                "tests/test_b.py::test_only",
                "tests/db_pg/test_p.py::test_x",
            ],
            self.DURATIONS,
        )
        assert units == {"tests/test_a.py": 9.0, "tests/test_b.py::test_only": 10.0}

    def test_the_ids_of_one_file_spread_over_shards_and_all_land_somewhere(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        _touch(tmp_path, "tests/test_a.py", "tests/test_b.py")
        Path(".test_durations").write_text(json.dumps(self.DURATIONS))
        Path("only.txt").write_text("tests/test_a.py::test_one tests/test_a.py::test_two tests/test_b.py\n")
        listed = []
        for group in (1, 2):
            main(["--splits", "2", "--group", str(group), "--only", "only.txt", "tests"])
            listed.append(capsys.readouterr().out.split())
        assert sorted(listed[0] + listed[1]) == [
            "tests/test_a.py::test_one",
            "tests/test_a.py::test_two",
            "tests/test_b.py",
        ]
        assert all(len(shard) >= 1 for shard in listed)
