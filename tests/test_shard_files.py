from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.shard_files import discover, file_weights, main, pack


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


class TestCiMatricesShardByFile:
    CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"

    @pytest.mark.parametrize("job", ["test-shard", "test-pg"])
    def test_each_matrix_packs_files_instead_of_contiguous_split_chunks(self, job):
        import yaml

        steps = yaml.safe_load(self.CI.read_text())["jobs"][job]["steps"]
        body = "\n".join(step.get("run", "") for step in steps)
        pytest_lines = [line.strip() for line in body.splitlines() if line.strip().startswith("pytest ")]
        assert "scripts/ci/shard_files.py" in body
        assert pytest_lines
        for line in pytest_lines:
            assert "--shard-files" in line, line
            assert "--splits" not in line, line
