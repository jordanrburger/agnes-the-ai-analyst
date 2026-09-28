"""The live-data examples an agent copies must work when copied.

The reader host appends ``agnes-artifact.js`` AFTER the author's HTML, so an
inline script that touches ``window.Agnes`` at its top level runs before the
helper exists (``ReferenceError: Agnes is not defined``) — which is exactly
what the Ask Agnes phase-1 sample dashboard did, copied from the skill's own
API-reference block. Every example must reach ``Agnes`` only from inside a
function (a ``DOMContentLoaded`` / ``agnes:data`` handler, or a function such
a handler calls).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PLUGIN = Path("src/_builtin_marketplace/plugins/artifact-publisher/skills")
DOCS = [
    PLUGIN / "artifact-live-data" / "SKILL.md",
    *sorted((PLUGIN / "artifact-publisher" / "references").glob("*.md")),
    Path("docs/artifacts.md"),
]

_FENCE = re.compile(r"```(?:js|javascript|html)\n(.*?)```", re.DOTALL)


def _top_level_agnes_lines(block: str) -> list[str]:
    """Column-0 statements (not comments) that touch the ``Agnes`` global."""
    out = []
    for line in block.splitlines():
        if not line or line[0].isspace() or line.startswith("//"):
            continue
        if re.search(r"(?<![\w.])Agnes\.", line):
            out.append(line)
    return out


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p))
def test_no_example_touches_agnes_at_the_top_level(path):
    text = path.read_text(encoding="utf-8")
    offenders = [line for block in _FENCE.findall(text) for line in _top_level_agnes_lines(block)]
    assert offenders == [], f"{path}: top-level Agnes use in an example: {offenders}"


def test_the_api_reference_block_starts_on_domcontentloaded_and_says_why():
    text = (PLUGIN / "artifact-live-data" / "SKILL.md").read_text(encoding="utf-8")
    block = next(b for b in _FENCE.findall(text) if "Agnes.live(300)" in b)
    assert 'document.addEventListener("DOMContentLoaded"' in block
    assert "agnes:data" in text
    assert "after your HTML" in text or "AFTER your own inline scripts" in text


def test_the_plugin_version_moved_with_the_fix():
    """Claude Code refreshes an installed plugin only when its version
    changes, so a content fix at an unchanged version never reaches a user."""
    import json

    manifest = json.loads(
        Path("src/_builtin_marketplace/plugins/artifact-publisher/.claude-plugin/plugin.json").read_text()
    )
    assert tuple(int(p) for p in manifest["version"].split(".")) >= (1, 2, 1)
