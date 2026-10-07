"""Every template / JS / CSS file under app/web is named by something else.

The 2026-09-23 liveness census found three orphaned web files that survived
for months because nothing enforced reachability. This guard is the coarse
version of the census method: a file is "reachable" when its basename
appears in at least one OTHER file of the corpus (Python under app/, src/,
services/; templates; static JS/CSS). ``tests/`` is deliberately NOT part of
the corpus — a test that asserts a file is *absent* must not count as a
reference (that is exactly how ``metric_modal.js`` survived).

**Comments do not count either.** A basename mentioned only in a comment is
prose about a file, never a load of it, and prose outlives what it describes:
``marketplace.css`` and ``catalog_card.js`` were each kept alive by a single
passing mention in an unrelated file's comment. Every corpus file is read
with its comments stripped — exactly by ``tokenize`` for Python, by the
unambiguous block/line forms for HTML, CSS and JS (see ``_strip_comments``).

Coarse means: a false positive is possible when a filename is built at
runtime (``f"{kind}_modal.js"``). Register such a file in
``DYNAMIC_ASSET_ALLOWLIST`` with the call site that builds the name; do not
delete it and do not widen the corpus.
"""

from __future__ import annotations

import io
import re
import tokenize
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
_SPA_STYLESHEET_SITE = "app/web/spa.py links the stylesheets named by web/spa-routes.json"
DYNAMIC_ASSET_ALLOWLIST: dict[str, str] = {
    "static/css/admin_data_packages.css": _SPA_STYLESHEET_SITE,
    "static/css/admin_mcp_sources.css": _SPA_STYLESHEET_SITE,
    "static/css/admin_package_detail.css": _SPA_STYLESHEET_SITE,
    "static/css/admin_store_lint.css": _SPA_STYLESHEET_SITE,
    "static/css/knowledge_digests.css": _SPA_STYLESHEET_SITE,
    "templates/_connect/chatgpt.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-ai.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-code.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/claude-desktop.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/codex.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/cursor.html": _CONNECT_GUIDE_SITE,
    "templates/_connect/vscode-copilot.html": _CONNECT_GUIDE_SITE,
}

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# Only a line whose first non-space character opens the comment. A `//` later
# in a line is ambiguous without a full tokenizer (`'https://…'`, and this
# repo's own `/[&<>"']/g` regex literals defeat quote-tracking scanners), and
# an under-strip only keeps this guard as coarse as it already was.
_JS_LINE_COMMENT = re.compile(r"^[ \t]*//.*$", re.MULTILINE)


def _strip_python_comments(text: str) -> str:
    """Exact, via ``tokenize`` — no regex can tell a `#` in a string apart."""
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        spans = [(t.start, t.end) for t in tokens if t.type == tokenize.COMMENT]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return text  # unparseable: keep the text rather than lose references
    lines = text.splitlines(keepends=True)
    for (srow, scol), (erow, ecol) in reversed(spans):
        if srow != erow:  # a COMMENT token is single-line by construction
            continue
        line = lines[srow - 1]
        lines[srow - 1] = line[:scol] + line[ecol:]
    return "".join(lines)


def _strip_comments(path: Path, text: str) -> str:
    """``text`` with the comment forms of ``path``'s language removed."""
    suffix = path.suffix
    if suffix == ".py":
        return _strip_python_comments(text)
    if suffix == ".html":
        return _HTML_COMMENT.sub(" ", text)
    if suffix == ".css":
        return _BLOCK_COMMENT.sub(" ", text)
    if suffix == ".js":
        return _JS_LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", text))
    return text


def _files(globs: tuple[tuple[Path, str], ...]) -> list[Path]:
    out: list[Path] = []
    for root, pattern in globs:
        if not root.exists():
            continue
        out.extend(p for p in root.glob(pattern) if p.is_file() and not (SKIP_PARTS & set(p.parts)))
    return sorted(set(out))


@pytest.fixture(scope="module")
def corpus_text() -> dict[Path, str]:
    return {p: _strip_comments(p, p.read_text(encoding="utf-8", errors="replace")) for p in _files(CORPUS_GLOBS)}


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
        "Unreferenced web assets (nothing under app/, src/, services/ or app/web names them "
        "outside a comment):\n  - "
        + "\n  - ".join(offenders)
        + "\nEither delete the file, reference it, or — if its name is built at runtime — add it to "
        "DYNAMIC_ASSET_ALLOWLIST in tests/test_web_asset_reachability.py with the call site."
    )


def test_allowlist_entries_still_exist() -> None:
    stale = [rel for rel in DYNAMIC_ASSET_ALLOWLIST if not (WEB / rel).exists()]
    assert not stale, f"DYNAMIC_ASSET_ALLOWLIST names files that no longer exist: {stale}"


def test_comment_stripping_is_not_vacuous() -> None:
    """The stripper must remove comments and keep code — a broken pattern here
    would silently restore the phantom-reference hole it exists to close."""
    assert "gone.js" not in _strip_comments(Path("a.py"), "x = 1  # gone.js\n")
    assert "kept.js" in _strip_comments(Path("a.py"), 'x = "# kept.js"\n')
    assert "gone.css" not in _strip_comments(Path("a.html"), "<!-- gone.css -->\n<link href='kept.css'>")
    assert "kept.css" in _strip_comments(Path("a.html"), "<!-- gone.css -->\n<link href='kept.css'>")
    assert "gone.css" not in _strip_comments(Path("a.css"), "/* gone.css */\n@import 'kept.css';")
    assert "kept.css" in _strip_comments(Path("a.css"), "/* gone.css */\n@import 'kept.css';")
    assert "gone.js" not in _strip_comments(Path("a.js"), "  // gone.js\nload('kept.js');")
    assert "kept.js" in _strip_comments(Path("a.js"), "  // gone.js\nload('kept.js');")
    # A quote-bearing regex literal must not swallow the rest of the file.
    assert "kept.js" in _strip_comments(Path("a.js"), "s.replace(/[&<>\"']/g, e);\nload('kept.js');")
