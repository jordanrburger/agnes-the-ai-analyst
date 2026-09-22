"""Behavioural guard for scripts/ops/prune-dev-tags.sh.

GHCR deletes a whole manifest, so a version carrying a floating alias
(`stable`, `rapid`, `daily`, `standard`, `dev`, `*-latest`) must be skipped — and so must its
CalVer git tag, because the next run rebuilds its candidate list from git
tags only: deleting the tag would leave the image unprunable once the alias
moves on. Runs the real script against a local bare remote with `gh` stubbed.

Each alias shares a GHCR version with its CalVer tag. That holds because every
writer copies manifests verbatim: `promote-daily.yml` uses
`imagetools create --prefer-index=false` (see test_promote_daily_aliases.py),
and the release and rollback pushes tag the same manifest.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path("scripts/ops/prune-dev-tags.sh").resolve()

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("jq") is None,
    reason="needs git and jq",
)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")
    for tag in ("stable-2020.01.1", "stable-2020.01.2", "stable-2020.01.3", "stable-2020.01.4"):
        _git(work, "tag", tag)
    _git(work, "push", "-q", "origin", "--tags")

    versions = [
        {"id": 101, "metadata": {"container": {"tags": ["stable-2020.01.1", "daily"]}}},
        {"id": 102, "metadata": {"container": {"tags": ["stable-2020.01.2"]}}},
        {"id": 103, "metadata": {"container": {"tags": ["stable-2020.01.3", "stable"]}}},
        {"id": 104, "metadata": {"container": {"tags": ["stable-2020.01.4", "standard"]}}},
    ]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "versions.json").write_text(json.dumps(versions))
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        f'if [ "$2" = "-X" ]; then echo "$4" >> "{tmp_path}/deleted"; exit 0; fi\n'
        f'cat "{tmp_path}/versions.json"\n'
    )
    gh.chmod(0o755)
    return work, bin_dir, tmp_path


def test_alias_protected_versions_keep_git_tag_and_image(repo: tuple[Path, Path, Path]) -> None:
    work, bin_dir, tmp_path = repo
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GH_TOKEN": "dummy",
        "GITHUB_REPOSITORY": "example-org/example-pkg",
        "KEEP_MONTHS": "0",
        "PRUNE_DRY_RUN": "0",
    }
    result = subprocess.run(["bash", str(_SCRIPT)], cwd=work, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

    remote_tags = set(_git(work, "ls-remote", "--tags", "origin").split())
    assert "refs/tags/stable-2020.01.1" in remote_tags  # carries :daily
    assert "refs/tags/stable-2020.01.3" in remote_tags  # carries :stable
    assert "refs/tags/stable-2020.01.4" in remote_tags  # carries :standard
    assert "refs/tags/stable-2020.01.2" not in remote_tags

    deleted = (tmp_path / "deleted").read_text().split()
    assert [d.rsplit("/", 1)[-1] for d in deleted] == ["102"]
