from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
FROM_INSTRUCTION = re.compile(r"^FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?", re.IGNORECASE)
COPY_FROM_INSTRUCTION = re.compile(r"^COPY\s+(?:--\S+\s+)*--from=(?P<image>\S+)", re.IGNORECASE)
ARG_DEFAULT = re.compile(r"^ARG\s+(?P<name>[A-Za-z_]\w*)=(?P<value>\S+)$", re.IGNORECASE)
ARG_REFERENCE = re.compile(r"\$\{(?P<braced>[A-Za-z_]\w*)\}|\$(?P<bare>[A-Za-z_]\w*)")
HEREDOC_WORD = re.compile(r"""\d*<<(?P<strip>-?)(?P<quote>["']?)(?P<name>[A-Za-z_][\w.-]*)(?P=quote)""")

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


def _after_heredocs(instruction: str, lines: list[str], position: int) -> int:
    if instruction.split(" ", 1)[0].upper() not in {"RUN", "COPY", "ADD"}:
        return position
    for word in shlex.split(instruction, posix=False):
        heredoc = HEREDOC_WORD.fullmatch(word)
        if not heredoc:
            continue
        for index in range(position, len(lines)):
            line = lines[index].lstrip("\t") if heredoc.group("strip") else lines[index]
            if line == heredoc.group("name"):
                position = index + 1
                break
    return position


def _instructions(text: str) -> list[tuple[int, str]]:
    joined: list[tuple[int, str]] = []
    pending, start = "", 0
    lines = text.splitlines()
    position = 0
    while position < len(lines):
        raw = lines[position]
        position += 1
        if not pending and raw.lstrip().startswith("#"):
            continue
        if not pending:
            start = position
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        pending += stripped
        if pending.strip():
            joined.append((start, " ".join(pending.split())))
            position = _after_heredocs(joined[-1][1], lines, position)
        pending = ""
    if pending.strip():
        joined.append((start, " ".join(pending.split())))
    return joined


def _image_references(text: str) -> list[tuple[int, str, str]]:
    defaults: dict[str, str] = {}
    references: list[tuple[int, str, str]] = []
    before_first_from = True
    for number, instruction in _instructions(text):
        arg_match = ARG_DEFAULT.fullmatch(instruction)
        if before_first_from and arg_match:
            defaults[arg_match.group("name")] = ARG_REFERENCE.sub(
                lambda match: defaults.get(match.group("braced") or match.group("bare"), match.group()),
                arg_match.group("value"),
            )
        from_match = FROM_INSTRUCTION.match(instruction)
        if from_match:
            before_first_from = False
            raw = from_match.group("image")
            resolved = ARG_REFERENCE.sub(
                lambda match: defaults.get(match.group("braced") or match.group("bare"), match.group()), raw
            )
            references.append((number, raw, resolved))
        copy_match = COPY_FROM_INSTRUCTION.match(instruction)
        if copy_match:
            raw = copy_match.group("image")
            references.append((number, raw, raw))
    return references


def _unpinned_references(relative_path: str) -> list[str]:
    stages: set[str] = set()
    problems: list[str] = []
    text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
    references = {number: (raw, resolved) for number, raw, resolved in _image_references(text)}
    for number, instruction in _instructions(text):
        if number in references:
            raw, image = references[number]
            known_stage = image.lower() in stages
            exempt = (relative_path, raw) in UNPINNED_BY_DESIGN
            if not (known_stage or exempt or DIGEST.search(image) or image.lower() == "scratch"):
                problems.append(f"{relative_path}:{number}: {image}")
        from_match = FROM_INSTRUCTION.match(instruction)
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
        "ARG PINNED=private.example/alpine:3@sha256:" + "a" * 64 + "\n"
        "ARG UNPINNED=private.example/alpine:3\n"
        "FROM ${PINNED} AS pinned\n"
        "FROM $PINNED AS pinned_bare\n"
        "FROM ${UNPINNED}\n"
        "FROM alpine AS alpine\n"
        "FROM busybox:1 AS tool\n"
        "COPY \\\n  --from=alpine:latest /bin/x /x\n"
        "FROM wheel\n"
        "FROM ${NEW_BASE}\n"
        "FROM alpine:3@sha256:" + "a" * 64 + " AS ok\n"
        "RUN <<SETUP-SCRIPT\nFROM heredoc-body\nSETUP-SCRIPT\n"
        "COPY --from=ok /x /y\n"
        "FROM after-heredoc\n",
        encoding="utf-8",
    )
    problems = _unpinned_references("Dockerfile")
    assert [p.split(": ", 1)[1] for p in problems] == [
        "private.example/alpine:3",
        "alpine",
        "busybox:1",
        "alpine:latest",
        "wheel",
        "${NEW_BASE}",
        "after-heredoc",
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
            DIGEST.search(resolved)
            for _, _, resolved in _image_references((REPO_ROOT / relative_path).read_text(encoding="utf-8"))
        )
        if has_pinned_image:
            parent = Path(relative_path).parent.as_posix()
            needed.add("/" if parent == "." else "/" + parent)
    assert needed <= watched, f"Dependabot docker block misses: {sorted(needed - watched)}"
