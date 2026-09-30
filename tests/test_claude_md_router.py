from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ROUTER = REPO_ROOT / "CLAUDE.md"
POINTER_FILES = (ROUTER, REPO_ROOT / "AGENTS.md", REPO_ROOT / "REVIEW.md")

MAX_LINES = 220
MAX_BYTES = 20_000

_LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_REF_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
_FENCE = re.compile(r"^(```|~~~)")
_BACKTICKED_PATH = re.compile(r"`([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-*]+)+/?)`")
_HISTORY = ("docs/superpowers/", "docs/archive/", "dev_docs/", "node_modules/")


def _slug(heading: str) -> str:
    text = re.sub(r"`", "", heading.strip().lower())
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if not m:
            continue
        slug = _slug(m.group(1))
        count = seen.get(slug, 0)
        anchors.add(slug if count == 0 else f"{slug}-{count}")
        seen[slug] = count + 1
    return anchors


def _links(path: Path) -> list[str]:
    links: list[str] = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
            continue
        if not in_fence:
            links.extend(_LINK.findall(line))
            links.extend(_REF_DEF.findall(line))
    return links


def _broken(source: Path, target: str) -> str | None:
    if re.match(r"^[a-z]+:", target):
        return None
    file_part, _, anchor = target.partition("#")
    resolved = (source.parent / file_part).resolve() if file_part else source
    if not resolved.exists():
        return f"{target}: no such file"
    if anchor and resolved.suffix == ".md" and anchor not in _anchors(resolved):
        return f"{target}: no heading with anchor #{anchor} in {resolved.relative_to(REPO_ROOT)}"
    return None


def test_router_stays_small() -> None:
    text = ROUTER.read_text(encoding="utf-8")
    lines = text.count("\n") + 1
    size = len(text.encode("utf-8"))
    assert lines <= MAX_LINES and size <= MAX_BYTES, (
        f"CLAUDE.md is {lines} lines / {size} bytes (cap {MAX_LINES} / {MAX_BYTES}). "
        "Move the new content into the area document it belongs to and link it."
    )


@pytest.mark.parametrize("source", POINTER_FILES, ids=lambda p: p.name)
def test_every_link_resolves(source: Path) -> None:
    problems = [p for t in _links(source) if (p := _broken(source, t))]
    assert not problems, f"{source.name} has dead links:\n  " + "\n  ".join(problems)


def test_every_backticked_path_in_the_router_exists() -> None:
    missing = []
    for raw in _BACKTICKED_PATH.findall(ROUTER.read_text(encoding="utf-8")):
        if "<" in raw or raw.startswith(("http", "/")):
            continue
        pattern = raw.rstrip("/")
        if "*" in pattern:
            found = next(REPO_ROOT.glob(pattern), None) is not None
        else:
            found = (REPO_ROOT / pattern).exists()
        if not found:
            missing.append(raw)
    assert not missing, f"CLAUDE.md names paths that do not exist: {sorted(set(missing))}"


def _tracked_markdown() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", "*.md"], cwd=REPO_ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_links_into_claude_md_from_live_docs_resolve() -> None:
    anchors = _anchors(ROUTER)
    dead = []
    for rel in _tracked_markdown():
        if rel.startswith(_HISTORY) or rel == "CHANGELOG.md":
            continue
        path = REPO_ROOT / rel
        if not path.is_file():
            continue
        for target in _links(path):
            file_part, _, anchor = target.partition("#")
            if not anchor or not file_part.endswith("CLAUDE.md") or re.match(r"^[a-z]+:", target):
                continue
            if (path.parent / file_part).resolve() == ROUTER.resolve() and anchor not in anchors:
                dead.append(f"{rel} -> {target}")
    assert not dead, "Links to CLAUDE.md headings that no longer exist:\n  " + "\n  ".join(dead)


def test_link_parser_handles_titles_and_reference_definitions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text('[a](x.md "t")\n[b]: y.md#z\n```\n[c](ignored.md)\n```\n', encoding="utf-8")
    assert _links(doc) == ["x.md", "y.md#z"]


def test_slug_matches_github_rules() -> None:
    assert _slug("Landing a PR — the merge queue is the gate, not the review badge") == (
        "landing-a-pr--the-merge-queue-is-the-gate-not-the-review-badge"
    )
    assert _slug("Dependencies — `uv.lock` is what ships") == "dependencies--uvlock-is-what-ships"
    assert _slug("extract.duckdb Contract") == "extractduckdb-contract"


def test_the_phrases_code_comments_cite_are_still_in_the_router() -> None:
    text = ROUTER.read_text(encoding="utf-8")
    assert "Dual-backend discipline" in text
