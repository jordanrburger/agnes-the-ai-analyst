"""Every template / JS / CSS file under app/web is named by something else.

The 2026-09-23 liveness census found three orphaned web files that survived
for months because nothing enforced reachability. This guard is the coarse
version of the census method: a file is "reachable" when its basename
appears in at least one OTHER file of the corpus (Python under app/, src/,
services/; templates; static JS/CSS). ``tests/`` is deliberately NOT part of
the corpus — a test that asserts a file is *absent* must not count as a
reference (that is exactly how ``metric_modal.js`` survived).

Coarse means: a false positive is possible when a filename is built at
runtime (``f"{kind}_modal.js"``). Register such a file in
``DYNAMIC_ASSET_ALLOWLIST`` with the call site that builds the name; do not
delete it and do not widen the corpus.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "app" / "web"

ASSET_GLOBS = (
    (WEB / "templates", "**/*.html"),
    (WEB / "static" / "js", "**/*.js"),
    (WEB / "static" / "css", "**/*.css"),
)
CORPUS_GLOBS = (
    (REPO_ROOT / "app", "**/*.py"),
    (REPO_ROOT / "src", "**/*.py"),
    (REPO_ROOT / "services", "**/*.py"),
    (WEB / "templates", "**/*.html"),
    (WEB / "static" / "js", "**/*.js"),
    (WEB / "static" / "css", "**/*.css"),
)
SKIP_PARTS = frozenset({"vendor", "spa"})

# relative-to-app/web path -> where the name is built dynamically
_CONNECT_GUIDE_SITE = "app/web/agent_registry.py::_guide_if_exists builds f'_connect/{agent_id}.html'"
DYNAMIC_ASSET_ALLOWLIST: dict[str, str] = {
    "templates/_connect/chatgpt.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-ai.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-code.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-desktop.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/cursor.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/vscode-copilot.html": _CONNECT_GUIDE_SITE,
}


def _files(globs: tuple[tuple[Path, str], ...]) -> list[Path]:
    out: list[Path] = []
    for root, pattern in globs:
        if not root.exists():
            continue
        out.extend(p for p in root.glob(pattern) if p.is_file() and not (SKIP_PARTS & set(p.parts)))
    return sorted(set(out))


@pytest.fixture(scope="module")
def corpus_text() -> dict[Path, str]:
    return {p: p.read_text(encoding="utf-8", errors="replace") for p in _files(CORPUS_GLOBS)}


def test_every_web_asset_is_named_somewhere(corpus_text: dict[Path, str]) -> None:
    offenders: list[str] = []
    for asset in _files(ASSET_GLOBS):
        rel = asset.relative_to(WEB).as_posix()
        if rel in DYNAMIC_ASSET_ALLOWLIST:
            continue
        name = asset.name
        if not any(name in text for other, text in corpus_text.items() if other != asset):
            offenders.append(rel)
    assert not offenders, (
        "Unreferenced web assets (nothing under app/, src/, services/ or app/web names them):\n  - "
        + "\n  - ".join(offenders)
        + "\nEither delete the file, reference it, or — if its name is built at runtime — add it to "
        "DYNAMIC_ASSET_ALLOWLIST in tests/test_web_asset_reachability.py with the call site."
    )


def test_allowlist_entries_still_exist() -> None:
    stale = [rel for rel in DYNAMIC_ASSET_ALLOWLIST if not (WEB / rel).exists()]
    assert not stale, f"DYNAMIC_ASSET_ALLOWLIST names files that no longer exist: {stale}"
