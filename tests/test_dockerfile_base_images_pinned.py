from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
FROM_INSTRUCTION = re.compile(r"^FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?", re.IGNORECASE)
COPY_FROM_INSTRUCTION = re.compile(r"^COPY\s+(?:--\S+\s+)*--from=(?P<image>\S+)", re.IGNORECASE)

UNPINNED_BY_DESIGN = {
    ("Dockerfile.demo", "${BASE}"),
    ("tests/e2e/demo/Dockerfile.demo", "${DEMO_BASE_IMAGE}"),
    ("tests/e2e/demo/Dockerfile.demo", "wheel"),
    ("tests/e2e/demo/Dockerfile.sandbox-coding", "agnes-chat-sandbox:latest"),
    ("app/initial_workspace_default/docker-sandbox/Dockerfile.scout", "${BASE_IMAGE}"),
}


def _tracked_dockerfiles() -> list[str]:
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return [
        p
        for p in tracked
        if (Path(p).name.startswith("Dockerfile") or p.endswith(".Dockerfile")) and not p.endswith(".dockerignore")
    ]


def _instructions(text: str) -> list[tuple[int, str]]:
    joined: list[tuple[int, str]] = []
    pending, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        if not pending and raw.lstrip().startswith("#"):
            continue
        if not pending:
            start = number
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        pending += stripped
        if pending.strip():
            joined.append((start, " ".join(pending.split())))
        pending = ""
    if pending.strip():
        joined.append((start, " ".join(pending.split())))
    return joined


def _unpinned_references(relative_path: str) -> list[str]:
    stages: set[str] = set()
    problems: list[str] = []
    text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
    for number, instruction in _instructions(text):
        references = []
        from_match = FROM_INSTRUCTION.match(instruction)
        if from_match:
            references.append(from_match.group("image"))
        copy_match = COPY_FROM_INSTRUCTION.match(instruction)
        if copy_match:
            references.append(copy_match.group("image"))
        for image in references:
            known_stage = image.lower() in stages
            exempt = (relative_path, image) in UNPINNED_BY_DESIGN
            if not (known_stage or exempt or DIGEST.search(image) or image.lower() == "scratch"):
                problems.append(f"{relative_path}:{number}: {image}")
        if from_match and from_match.group("alias"):
            stages.add(from_match.group("alias").lower())
    return problems


def test_dockerfiles_are_discovered() -> None:
    names = set(_tracked_dockerfiles())
    assert "Dockerfile" in names
    assert "tests/e2e/Dockerfile.e2e" in names
    assert "app/initial_workspace_default/docker-sandbox/Dockerfile" in names


@pytest.mark.parametrize("relative_path", _tracked_dockerfiles())
def test_every_external_image_is_pinned_by_digest(relative_path: str) -> None:
    problems = _unpinned_references(relative_path)
    assert not problems, (
        "base images must be pinned as image:tag@sha256:<64 hex> so a moved tag cannot change "
        "what the build runs: " + ", ".join(problems)
    )


def test_unpinned_by_design_entries_still_exist() -> None:
    present = set()
    for relative_path in {p for p, _ in UNPINNED_BY_DESIGN}:
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        for _, instruction in _instructions(text):
            for pattern in (FROM_INSTRUCTION, COPY_FROM_INSTRUCTION):
                match = pattern.match(instruction)
                if match:
                    present.add((relative_path, match.group("image")))
    assert UNPINNED_BY_DESIGN <= present


def test_guard_rejects_unpinned_shapes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    (tmp_path / "Dockerfile").write_text(
        "FROM alpine AS alpine\n"
        "FROM busybox:1 AS tool\n"
        "COPY \\\n  --from=alpine:latest /bin/x /x\n"
        "FROM wheel\n"
        "FROM ${NEW_BASE}\n"
        "FROM alpine:3@sha256:" + "a" * 64 + " AS ok\n"
        "COPY --from=ok /x /y\n",
        encoding="utf-8",
    )
    problems = _unpinned_references("Dockerfile")
    assert [p.split(": ", 1)[1] for p in problems] == [
        "alpine",
        "busybox:1",
        "alpine:latest",
        "wheel",
        "${NEW_BASE}",
    ]


def test_dependabot_watches_every_dockerfile_directory() -> None:
    config = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    watched: set[str] = set()
    for entry in config["updates"]:
        if entry["package-ecosystem"] == "docker":
            watched.update(entry.get("directories", []))
            if "directory" in entry:
                watched.add(entry["directory"])
    needed = set()
    for relative_path in _tracked_dockerfiles():
        has_pinned_image = any(
            DIGEST.search(match.group("image"))
            for _, instruction in _instructions((REPO_ROOT / relative_path).read_text(encoding="utf-8"))
            for pattern in (FROM_INSTRUCTION, COPY_FROM_INSTRUCTION)
            if (match := pattern.match(instruction))
        )
        if has_pinned_image:
            parent = Path(relative_path).parent.as_posix()
            needed.add("/" if parent == "." else "/" + parent)
    assert needed <= watched, f"Dependabot docker block misses: {sorted(needed - watched)}"
