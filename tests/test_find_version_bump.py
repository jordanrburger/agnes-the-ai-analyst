from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.ci.find_version_bump import main


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, version: str, message: str, extra: str = "") -> str:
    (repo / "pyproject.toml").write_text(f'[project]\nname = "agnes-the-ai-analyst"\nversion = "{version}"\n')
    if extra:
        (repo / "notes.txt").write_text(extra)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    return tmp_path


def _run(repo: Path, before: str, head: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, str]]:
    code = main(["--repo", str(repo), "--before", before, "--head", head])
    out = capsys.readouterr().out
    return code, dict(line.split("=", 1) for line in out.splitlines())


def test_a_push_carrying_only_the_cut_tags_it(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _commit(repo, "1.3.0", "base")
    cut = _commit(repo, "1.4.0", "release: 1.4.0")
    assert _run(repo, before, cut, capsys) == (0, {"run": "true", "tag": "v1.4.0", "target": cut})


def test_a_batched_push_tags_the_cut_not_the_head(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _commit(repo, "1.3.0", "base")
    cut = _commit(repo, "1.4.0", "release: 1.4.0")
    head = _commit(repo, "1.4.0", "an unrelated pull request", extra="later")
    assert _run(repo, before, head, capsys) == (0, {"run": "true", "tag": "v1.4.0", "target": cut})


def test_a_push_that_keeps_the_version_tags_nothing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _commit(repo, "1.4.0", "base")
    head = _commit(repo, "1.4.0", "a dependency bump", extra="deps")
    assert _run(repo, before, head, capsys) == (0, {"run": "false"})


def test_an_unknown_before_falls_back_to_the_head_commit_alone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _commit(repo, "1.3.0", "base")
    cut = _commit(repo, "1.4.0", "release: 1.4.0")
    head = _commit(repo, "1.4.0", "an unrelated pull request", extra="later")
    assert _run(repo, "0" * 40, cut, capsys) == (0, {"run": "true", "tag": "v1.4.0", "target": cut})
    assert _run(repo, "0" * 40, head, capsys) == (0, {"run": "false"})


def test_two_version_moves_in_one_push_are_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _commit(repo, "1.3.0", "base")
    _commit(repo, "1.4.0", "release: 1.4.0")
    head = _commit(repo, "1.4.1", "release: 1.4.1")
    assert main(["--repo", str(repo), "--before", before, "--head", head]) == 1
    assert "more than once" in capsys.readouterr().err
