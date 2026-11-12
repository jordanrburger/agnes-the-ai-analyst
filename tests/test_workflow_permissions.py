from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
WORKFLOW_FILES = sorted(WORKFLOWS_DIR.glob("*.y*ml"))


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_workflow_declares_top_level_permissions(path: Path) -> None:
    permissions = _load(path).get("permissions")
    assert permissions is not None, (
        f"{path.name} has no top-level `permissions:`; it inherits the repository default token"
    )


def test_release_workflow_publishes_only_from_the_build_job() -> None:
    workflow = _load(WORKFLOWS_DIR / "release.yml")
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["build-and-push"]["permissions"] == {"contents": "write", "packages": "write", "id-token": "write"}
    for name, job in jobs.items():
        if name == "build-and-push":
            continue
        granted = job.get("permissions", workflow["permissions"])
        writes = {scope for scope, level in granted.items() if level == "write"}
        if name == "rollback-on-smoke-fail":
            assert writes == {"packages", "issues", "id-token"}
        else:
            assert not writes, f"release.yml job {name} must not hold write scopes: {writes}"
