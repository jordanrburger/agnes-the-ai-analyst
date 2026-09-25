"""One default workspace folder: ``~/<workspace_dir>`` (``~/Agnes``).

The universal setup prompt on /home names ``~/<workspace_dir>``; the legacy
guide, the CLI hints and the reference pages used to say
``~/Desktop/<workspace_dir>``. Two defaults on one page sent people to two
folders (spec §12, P10). This scan keeps every shipped surface on the one
default. The product name "Claude Desktop" is unaffected — the pattern needs
a path prefix before and a separator after "Desktop"."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = (
    ROOT / "app" / "web",
    ROOT / "cli",
    ROOT / "src" / "_bundled_seed",
)
SUFFIXES = {".py", ".html", ".jinja", ".tmpl", ".md"}
PATTERN = re.compile(r"(?:~|\$HOME|%USERPROFILE%|\$env:USERPROFILE|/Users/[a-z]+)[/\\]Desktop[/\\]")


def _files():
    for base in SCAN:
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in SUFFIXES:
                yield path


def test_no_desktop_workspace_default_survives():
    hits = []
    for path in _files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if PATTERN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()[:110]}")
    assert not hits, "the workspace default is ~/<workspace_dir>; change these to match:\n" + "\n".join(hits)
