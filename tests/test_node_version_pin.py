from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
NVMRC = REPO / ".nvmrc"
WEB_PACKAGE = REPO / "web" / "package.json"
WORKFLOWS = REPO / ".github" / "workflows"
DOCKERFILE = REPO / "Dockerfile"


def _pinned_version() -> str:
    return NVMRC.read_text(encoding="utf-8").strip()


def _setup_node_steps() -> list[tuple[str, dict]]:
    steps = []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for job in (workflow.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                if str(step.get("uses", "")).startswith("actions/setup-node@"):
                    steps.append((path.name, step.get("with") or {}))
    return steps


def test_nvmrc_and_dev_engines_name_the_same_node() -> None:
    runtime = json.loads(WEB_PACKAGE.read_text(encoding="utf-8"))["devEngines"]["runtime"]
    assert runtime["name"] == "node"
    assert runtime["version"] == _pinned_version(), (
        f"web/package.json devEngines.runtime.version is {runtime['version']}, .nvmrc is {_pinned_version()}. "
        "Set both to the same exact version, then run pnpm --dir web install."
    )


def test_every_setup_node_step_reads_nvmrc() -> None:
    steps = _setup_node_steps()
    assert steps
    wrong = [(name, settings) for name, settings in steps if settings.get("node-version-file") != ".nvmrc"]
    assert not wrong, f"setup-node must take node-version-file: .nvmrc, not its own version: {wrong}"


def test_docker_web_stage_runs_the_pinned_major() -> None:
    match = re.search(r"^FROM node:(\d+)-\S+ AS web$", DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, "the Dockerfile web stage no longer starts FROM node:<major>-…"
    assert match.group(1) == _pinned_version().split(".")[0], (
        f"the Dockerfile web stage is on node:{match.group(1)}, .nvmrc pins {_pinned_version()}"
    )
