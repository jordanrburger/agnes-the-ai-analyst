from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
FROM_LINE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?", re.IGNORECASE)
COPY_FROM = re.compile(r"^\s*COPY\s+(?:--\S+\s+)*--from=(?P<image>\S+)", re.IGNORECASE)


def _tracked_dockerfiles() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return [REPO_ROOT / p for p in out if Path(p).name.startswith("Dockerfile") and not p.endswith(".dockerignore")]


def _external_image_refs(path: Path) -> list[tuple[int, str]]:
    stages: set[str] = set()
    refs: list[tuple[int, str]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        candidates = []
        from_match = FROM_LINE.match(line)
        if from_match:
            candidates.append(from_match.group("image"))
            if from_match.group("alias"):
                stages.add(from_match.group("alias").lower())
        copy_match = COPY_FROM.match(line)
        if copy_match:
            candidates.append(copy_match.group("image"))
        for image in candidates:
            if (
                image.lower() in stages
                or image.lower() == "scratch"
                or image in NAMED_BUILD_CONTEXTS
                or image.isdigit()
            ):
                continue
            refs.append((number, image))
    return refs


NAMED_BUILD_CONTEXTS = frozenset({"wheel"})
LOCAL_IMAGE_PREFIXES = ("agnes-chat-sandbox:", "e2e-agnes:")


def _is_deliberately_unpinned(image: str) -> bool:
    return image.startswith("$") or image.startswith(LOCAL_IMAGE_PREFIXES)


def test_dockerfiles_are_discovered() -> None:
    names = {p.relative_to(REPO_ROOT).as_posix() for p in _tracked_dockerfiles()}
    assert "Dockerfile" in names
    assert "tests/e2e/Dockerfile.e2e" in names
    assert "app/initial_workspace_default/docker-sandbox/Dockerfile" in names


@pytest.mark.parametrize("path", _tracked_dockerfiles(), ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_every_external_image_is_pinned_by_digest(path: Path) -> None:
    unpinned = [
        f"{path.name}:{number}: {image}"
        for number, image in _external_image_refs(path)
        if not _is_deliberately_unpinned(image) and not DIGEST.search(image)
    ]
    assert not unpinned, (
        "base images must be pinned as image:tag@sha256:<index digest> so a moved tag cannot change "
        "what the build runs: " + ", ".join(unpinned)
    )


def test_dependabot_watches_every_dockerfile_directory() -> None:
    config = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    watched: set[str] = set()
    for entry in config["updates"]:
        if entry["package-ecosystem"] == "docker":
            watched.update(entry.get("directories", []))
            if "directory" in entry:
                watched.add(entry["directory"])
    needed = set()
    for path in _tracked_dockerfiles():
        if any(
            not _is_deliberately_unpinned(i) and not i.startswith(("agnes-chat-sandbox:", "e2e-agnes:"))
            for _, i in _external_image_refs(path)
        ):
            parent = path.parent.relative_to(REPO_ROOT).as_posix()
            needed.add("/" if parent == "." else "/" + parent)
    assert needed <= watched, f"Dependabot docker block misses: {sorted(needed - watched)}"
