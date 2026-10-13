from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.shard_files import (
    assign_chunks,
    chunk_count,
    chunk_of,
    discover,
    file_node_weights,
    file_weights,
    main,
    pack,
    parse_entry,
    restrict,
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


class TestSplitting:
    def test_a_file_under_the_fraction_of_a_shard_is_not_split(self):
        assert chunk_count(10.0, 100.0, 0.25) == 1
        assert chunk_count(25.0, 100.0, 0.25) == 1

    def test_a_heavy_file_is_cut_so_no_chunk_exceeds_the_fraction(self):
        assert chunk_count(200.0, 100.0, 0.25) == 8

    def test_chunks_balance_the_measured_tests(self):
        weights = {f"f::t{i}": float(i + 1) for i in range(10)}
        assignment = assign_chunks(weights, 2)
        loads = [sum(w for n, w in weights.items() if assignment[n] == c) for c in (0, 1)]
        assert abs(loads[0] - loads[1]) <= 1.0

    def test_split_units_cover_the_files_weight_and_leave_light_files_whole(self):
        durations = _heavy_durations()
        weights = file_weights(sorted({k.split("::")[0] for k in durations}), durations)
        units = split_units(weights, durations, 3)
        assert "tests/test_small0.py" in units and "tests/test_heavy.py" not in units
        chunks = {u: w for u, w in units.items() if u.startswith("tests/test_heavy.py#")}
        assert len(chunks) > 1 and sum(chunks.values()) == pytest.approx(200.0)
        assert sum(units.values()) == pytest.approx(sum(weights.values()))

    def test_packing_the_units_levels_the_shards_a_whole_file_could_not(self):
        durations = _heavy_durations()
        weights = file_weights(sorted({k.split("::")[0] for k in durations}), durations)
        whole = max(sum(weights[f] for f in shard) for shard in pack(weights, 4))
        split = pack(split_units(weights, durations, 4), 4)
        units = split_units(weights, durations, 4)
        assert max(sum(units[u] for u in shard) for shard in split) < whole

    def test_entries_round_trip_and_whole_files_are_not_entries(self):
        assert parse_entry("tests/test_a.py#2/4") == ("tests/test_a.py", 1, 4)
        assert parse_entry("tests/test_a.py") is None
        with pytest.raises(ValueError):
            parse_entry("tests/test_a.py#5/4")

    def test_every_collected_test_runs_in_exactly_one_shard_even_when_durations_miss_it(self):
        durations = _heavy_durations()
        collected = [f"tests/test_heavy.py::t{i}" for i in range(20)]
        collected += [f"tests/test_heavy.py::new{i}[case-{i}]" for i in range(60)]
        durations.pop("tests/test_heavy.py::t3")
        weights = file_weights(sorted({k.split("::")[0] for k in durations}), durations)
        units = split_units(weights, durations, 4)
        chunks = {parse_entry(u)[1:] for u in units if parse_entry(u)}
        n = next(iter(chunks))[1]
        assignment = assign_chunks(file_node_weights("tests/test_heavy.py", durations), n)
        shard_of_chunk = {}
        for index, shard in enumerate(pack(units, 4)):
            for entry in shard:
                if parse_entry(entry):
                    shard_of_chunk[parse_entry(entry)[1]] = index
        assert sorted(shard_of_chunk) == list(range(n))  # every chunk is on some shard
        placed: dict[str, list[int]] = {node: [] for node in collected}
        for node in collected:
            placed[node].append(shard_of_chunk[chunk_of(node, assignment, n)])
        assert all(len(shards) == 1 for shards in placed.values())

    def test_the_cli_lists_chunk_entries_that_cover_every_chunk_once(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        durations = _heavy_durations()
        _touch(tmp_path, "tests/test_heavy.py", *(f"tests/test_small{i}.py" for i in range(20)))
        (tmp_path / "durations.json").write_text(json.dumps(durations))
        lines = []
        for group in range(1, 5):
            assert main(["--splits", "4", "--group", str(group), "--durations", "durations.json", "tests"]) == 0
            lines += capsys.readouterr().out.split()
        chunk_entries = [line for line in lines if "#" in line]
        n = parse_entry(chunk_entries[0])[2]
        assert sorted(parse_entry(e)[1] for e in chunk_entries) == list(range(n))
        assert sorted(line for line in lines if "#" not in line) == sorted(f"tests/test_small{i}.py" for i in range(20))


class TestShardChunksInPytest:
    """The root conftest keeps, per chunk entry, exactly the tests `chunk_of` assigns to it."""

    ROOT = Path(__file__).resolve().parent.parent

    def _collect(self, tmp_path, listing: str) -> set[str]:
        import subprocess
        import sys

        shard_list = tmp_path / "shard.txt"
        shard_list.write_text(listing)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:randomly",
             "--shard-files", str(shard_list), "tests/", "--ignore=tests/db_pg"],
            cwd=self.ROOT, capture_output=True, text=True, check=False,
        )  # fmt: skip
        assert result.returncode == 0, result.stdout + result.stderr
        return {line for line in result.stdout.splitlines() if "::" in line}

    def test_the_chunks_of_a_file_partition_its_tests(self, tmp_path):
        whole = self._collect(tmp_path, "tests/test_shard_files.py\n")
        parts = [self._collect(tmp_path, f"tests/test_shard_files.py#{k}/3\n") for k in (1, 2, 3)]
        assert whole and set().union(*parts) == whole
        assert sum(len(part) for part in parts) == len(whole)

    def test_a_shard_holding_two_chunks_runs_their_union(self, tmp_path):
        both = self._collect(tmp_path, "tests/test_shard_files.py#1/3\ntests/test_shard_files.py#3/3\n")
        one = self._collect(tmp_path, "tests/test_shard_files.py#1/3\n")
        three = self._collect(tmp_path, "tests/test_shard_files.py#3/3\n")
        assert both == one | three
