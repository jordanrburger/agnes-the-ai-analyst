"""Every third-party action in `.github/workflows/` is pinned to a commit SHA.

A tag (`@v7`) or branch (`@main`) is mutable: whoever controls the upstream
repository can move it, and the next run executes the new code with the
workflow's token and secrets. A full 40-hex commit SHA is not movable. The
trailing `# vX.Y.Z` comment names the release the SHA is, which is what lets
Dependabot's github-actions ecosystem keep proposing upgrades.

Local actions/reusable workflows (`./…`) and `docker://` images are exempt —
the former are this repository's own code, the latter are not git refs.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"

_PINNED_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_VERSION_COMMENT_RE = r"\s+#\s*v\d+\.\d+\.\d+\s*$"


def _is_exempt(ref: str) -> bool:
    return ref.startswith(("./", "docker://"))


def pin_violation(ref: str) -> str | None:
    """Return why ``ref`` is not an acceptable `uses:` value, or None."""
    if _is_exempt(ref):
        return None
    if not _PINNED_RE.match(ref):
        return "must be pinned to a full 40-character commit SHA (owner/repo@<sha>)"
    return None


def _uses_refs(workflow: object) -> Iterator[str]:
    """Yield every `uses:` value from a parsed workflow (job and step level)."""
    if not isinstance(workflow, dict):
        return
    jobs = workflow.get("jobs") or {}
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        if isinstance(job.get("uses"), str):
            yield job["uses"]
        for step in job.get("steps") or []:
            if isinstance(step, dict) and isinstance(step.get("uses"), str):
                yield step["uses"]


def _workflow_files() -> list[Path]:
    return sorted([*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml")])


class TestPinViolation:
    @pytest.mark.parametrize(
        "ref",
        [
            "actions/checkout@v7",
            "actions/checkout@v7.0.1",
            "actions/checkout@main",
            "actions/checkout@3d3c42e",
            "actions/checkout@3D3C42E5AAC5BA805825DA76410C181273BA90B1",
            "actions/checkout",
            "owner/repo/.github/workflows/reuse.yml@v1",
        ],
    )
    def test_rejects_mutable_or_malformed_refs(self, ref: str) -> None:
        assert pin_violation(ref) is not None

    @pytest.mark.parametrize(
        "ref",
        [
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
            "github/codeql-action/init@3d3c42e5aac5ba805825da76410c181273ba90b1",
            "owner/repo/.github/workflows/reuse.yml@3d3c42e5aac5ba805825da76410c181273ba90b1",
            "./.github/workflows/rollback.yml",
            "./.github/actions/setup",
            "docker://alpine:3.20",
        ],
    )
    def test_accepts_sha_pins_and_exempt_refs(self, ref: str) -> None:
        assert pin_violation(ref) is None

    def test_collects_job_and_step_level_uses(self) -> None:
        workflow = yaml.safe_load(
            """
            jobs:
              a:
                uses: ./.github/workflows/x.yml
              b:
                steps:
                  - run: echo
                  - uses: actions/checkout@v7
            """
        )
        assert list(_uses_refs(workflow)) == ["./.github/workflows/x.yml", "actions/checkout@v7"]


def test_workflows_exist() -> None:
    assert _workflow_files(), f"no workflows found under {WORKFLOWS_DIR}"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_third_party_actions_are_sha_pinned(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    refs = list(_uses_refs(yaml.safe_load(text)))
    problems: list[str] = []
    for ref in refs:
        reason = pin_violation(ref)
        if reason:
            problems.append(f"{ref}: {reason}")
        elif not _is_exempt(ref) and not re.search(
            rf"uses:\s*['\"]?{re.escape(ref)}['\"]?{_VERSION_COMMENT_RE}", text, re.MULTILINE
        ):
            problems.append(f"{ref}: missing trailing `# vX.Y.Z` comment naming the pinned release")
    assert not problems, (
        f"{path.name} has unpinned or unlabeled action references:\n  "
        + "\n  ".join(problems)
        + "\nResolve the tag with `gh api repos/<owner>/<repo>/git/ref/tags/<tag>` "
        "(dereference annotated tags via `git/tags/<sha>`) and write "
        "`uses: owner/repo@<40-char-sha> # vX.Y.Z`."
    )
