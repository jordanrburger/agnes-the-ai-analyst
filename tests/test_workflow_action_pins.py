"""Every third-party action in `.github/workflows/` and `.github/actions/` is pinned to a commit SHA.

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
ACTIONS_DIR = Path(__file__).resolve().parent.parent / ".github" / "actions"

_PINNED_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_USES_LINE_RE = re.compile(
    r"^\s*(?:-\s+)?uses:\s*(?P<q>['\"]?)(?P<ref>[^\s'\"#]+)(?P=q)(?P<comment>\s+#\s*v\d+\.\d+\.\d+)?\s*(?:#.*)?$"
)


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
    runs = workflow.get("runs")
    if isinstance(runs, dict):
        for step in runs.get("steps") or []:
            if isinstance(step, dict) and isinstance(step.get("uses"), str):
                yield step["uses"]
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
    return sorted(
        [
            *WORKFLOWS_DIR.glob("*.yml"),
            *WORKFLOWS_DIR.glob("*.yaml"),
            *ACTIONS_DIR.rglob("action.yml"),
            *ACTIONS_DIR.rglob("action.yaml"),
        ]
    )


def _uses_lines(text: str) -> list[tuple[int, str, bool]]:
    """Return ``(line_no, ref, has_version_comment)`` for every `uses:` key line."""
    return [
        (line_no, match.group("ref"), match.group("comment") is not None)
        for line_no, line in enumerate(text.splitlines(), start=1)
        if (match := _USES_LINE_RE.match(line))
    ]


def pin_problems(text: str) -> list[str]:
    """Every unpinned or unlabeled `uses:` reference in one workflow's text."""
    parsed = sorted(_uses_refs(yaml.safe_load(text)))
    lines = _uses_lines(text)
    if sorted(ref for _, ref, _ in lines) != parsed:
        return [
            (
                "the `uses:` lines found in the text do not match the parsed workflow "
                f"(text: {sorted(ref for _, ref, _ in lines)}, parsed: {parsed}); "
                "write each `uses:` as a single-line block key"
            )
        ]
    problems: list[str] = []
    for line_no, ref, labeled in lines:
        reason = pin_violation(ref)
        if reason:
            problems.append(f"line {line_no}: {ref}: {reason}")
        elif not _is_exempt(ref) and not labeled:
            problems.append(f"line {line_no}: {ref}: missing trailing `# vX.Y.Z` comment naming the pinned release")
    return problems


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

    def test_collects_composite_action_steps(self) -> None:
        action = yaml.safe_load(
            """
            runs:
              using: composite
              steps:
                - uses: actions/checkout@v7
            """
        )
        assert list(_uses_refs(action)) == ["actions/checkout@v7"]


_SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"


class TestPinProblems:
    def test_every_duplicate_occurrence_needs_its_own_label(self) -> None:
        text = f"""
jobs:
  a:
    steps:
      - uses: actions/checkout@{_SHA} # v7.0.1
  b:
    steps:
      - uses: actions/checkout@{_SHA}
"""
        problems = pin_problems(text)
        assert len(problems) == 1
        assert "line 8" in problems[0]
        assert "missing trailing" in problems[0]

    def test_label_in_a_comment_or_run_block_does_not_count(self) -> None:
        text = f"""
jobs:
  a:
    steps:
      # uses: actions/checkout@{_SHA} # v7.0.1
      - run: |
          echo 'uses: actions/checkout@{_SHA} # v7.0.1'
      - uses: actions/checkout@{_SHA}
"""
        problems = pin_problems(text)
        assert len(problems) == 1
        assert "missing trailing" in problems[0]

    def test_labeled_pins_and_exempt_refs_pass(self) -> None:
        text = f"""
jobs:
  a:
    uses: ./.github/workflows/x.yml
  b:
    steps:
      - uses: 'actions/checkout@{_SHA}' # v7.0.1
      - name: container
        uses: docker://alpine:3.20
"""
        assert pin_problems(text) == []

    def test_tag_reference_is_reported(self) -> None:
        text = "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v7 # v7.0.1\n"
        problems = pin_problems(text)
        assert len(problems) == 1
        assert "40-character commit SHA" in problems[0]

    def test_uses_the_parser_cannot_see_on_a_line_fails_loudly(self) -> None:
        text = f"jobs:\n  a:\n    steps:\n      - {{uses: actions/checkout@{_SHA}}}\n"
        problems = pin_problems(text)
        assert len(problems) == 1
        assert "do not match the parsed workflow" in problems[0]


def test_workflows_exist() -> None:
    assert _workflow_files(), f"no workflows found under {WORKFLOWS_DIR}"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: str(p.relative_to(WORKFLOWS_DIR.parent)))
def test_third_party_actions_are_sha_pinned(path: Path) -> None:
    problems = pin_problems(path.read_text(encoding="utf-8"))
    assert not problems, (
        f"{path.relative_to(WORKFLOWS_DIR.parent)} has unpinned or unlabeled action references:\n  "
        + "\n  ".join(problems)
        + "\nResolve the tag with `gh api repos/<owner>/<repo>/git/ref/tags/<tag>` "
        "(dereference annotated tags via `git/tags/<sha>`) and write "
        "`uses: owner/repo@<40-char-sha> # vX.Y.Z`."
    )
