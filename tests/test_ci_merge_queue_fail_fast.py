from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ci() -> dict:
    return _load("ci.yml")


def _run_text(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


@pytest.mark.parametrize("job", ["test-shard", "test-pg"])
def test_shards_do_not_wait_for_the_queue_guards(ci: dict, job: str) -> None:
    assert ci["jobs"][job]["needs"] == "decide"


def test_queue_guards_eject_the_whole_run_on_failure(ci: dict) -> None:
    guards = ci["jobs"]["queue-guards"]
    assert guards["needs"] == "decide"
    assert guards["permissions"]["actions"] == "write"
    assert "gh run cancel" in guards["steps"][-1]["run"]
    assert "failure()" in guards["steps"][-1]["if"]


def test_the_required_rollup_fails_when_a_new_job_fails(ci: dict) -> None:
    assert {"queue-guards", "web-static", "web-unit"} <= set(ci["jobs"]["test"]["needs"])


@pytest.mark.parametrize("job", ["test-shard", "test-pg"])
def test_only_merge_queue_entries_stop_at_the_first_failure(ci: dict, job: str) -> None:
    text = _run_text(ci["jobs"][job])
    assert "--maxfail=1" in text
    assert '[ "$EVENT" = merge_group ]' in text


def test_formal_models_does_not_run_in_the_merge_queue() -> None:
    assert "merge_group" not in (_load("formal-models.yml").get(True) or {})


def test_a_failed_decide_does_not_skip_the_frontend_gates() -> None:
    condition = _load("frontend-gates.yml")["jobs"]["frontend-gates"]["if"]
    assert "always()" in condition and "needs.decide.result != 'success'" in condition


def _gates_decision(tmp_path: Path, change: dict[str, str | None], rename: tuple[str, str] | None = None) -> str:
    def git(*args: str) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True, env=env).stdout.strip()

    git("init", "-q")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "page.tsx").write_text("export const page = 1\n" * 20)
    (tmp_path / "README.md").write_text("x\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    if rename:
        git("mv", *rename)
    for path, content in change.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(content or "")
    git("add", "-A")
    git("commit", "-qm", "head")
    step = next(s for s in _load("frontend-gates.yml")["jobs"]["decide"]["steps"] if s.get("id") == "paths")
    output = tmp_path / "out"
    env = {**os.environ, "EVENT": "merge_group", "MQ_BASE": base, "MQ_HEAD": git("rev-parse", "HEAD"), "GITHUB_OUTPUT": str(output)}
    subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, check=True, env=env, capture_output=True)
    return output.read_text().strip()


@pytest.mark.parametrize(
    ("change", "rename", "expected"),
    [
        pytest.param({"README.md": "y\n"}, None, "run=false", id="docs-only-skips"),
        pytest.param({"web/page.tsx": "export const page = 2\n"}, None, "run=true", id="web-change-runs"),
        pytest.param({"src/engine.py": "x = 1\n"}, None, "run=true", id="backend-change-runs"),
        pytest.param({"uv.lock": "x\n"}, None, "run=true", id="dependency-change-runs"),
        pytest.param({}, ("web/page.tsx", "page.tsx"), "run=true", id="rename-out-of-web-runs"),
    ],
)
def test_frontend_gates_run_when_what_the_server_serves_changes(tmp_path: Path, change, rename, expected) -> None:
    assert _gates_decision(tmp_path, change, rename) == expected
