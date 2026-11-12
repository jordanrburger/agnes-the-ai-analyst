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
    assert tuple(int(p) for p in manifest["version"].split(".")) >= (1, 2, 2)


def test_the_load_handler_only_reads_never_refreshes():
    """`Agnes.refresh()` runs a warehouse query per call and counts against
    the author's daily refresh cap — an example that calls it unconditionally
    from DOMContentLoaded runs one on every page load, for every reader, which
    is exactly what a copied example must not teach. Only `Agnes.data` /
    `Agnes.onData` may run directly in the load handler; `Agnes.refresh()`
    belongs behind an explicit user action (a button click)."""
    text = (PLUGIN / "artifact-live-data" / "SKILL.md").read_text(encoding="utf-8")
    block = next(b for b in _FENCE.findall(text) if "Agnes.live(300)" in b)
    load_handler = block[block.index('document.addEventListener("DOMContentLoaded"') : block.rindex("});")]
    # The refresh call exists, but only inside a nested click handler.
    assert "await Agnes.refresh()" in load_handler
    click_handler = load_handler[load_handler.index('.addEventListener("click"') :]
    assert "await Agnes.refresh()" in click_handler
    outside_click = load_handler[: load_handler.index('.addEventListener("click"')]
    assert "await Agnes.refresh()" not in outside_click
    # And the doc says why.
    assert "daily refresh cap" in text or "warehouse quer" in text


_JSON_FENCE = re.compile(r"```json\n(.*?)```", re.DOTALL)


class _OpenFetchGate:
    def require_enabled(self) -> None:
        return None

    def admit(self, manifest) -> None:
        return None


def _fetch_bundles(path: Path) -> list[dict]:
    import json

    blocks = [
        json.loads(block) for block in _JSON_FENCE.findall(path.read_text(encoding="utf-8")) if '"fetches"' in block
    ]
    return [block for block in blocks if isinstance(block, dict)]


@pytest.mark.parametrize(
    "path", [PLUGIN / "artifact-live-data" / "SKILL.md", Path("docs/artifacts.md")], ids=lambda p: str(p)
)
def test_every_fetch_bundle_example_validates_and_resolves(path):
    from datetime import date

    from src.artifacts.mcp_fetch_admission import first_page_arguments
    from src.artifacts.queries import validate_manifest

    bundles = _fetch_bundles(path)
    assert bundles, f"{path}: no fetch bundle example"
    for bundle in bundles:
        manifest = validate_manifest(bundle, remote_allowed=True, catalog=[], fetch_gate=_OpenFetchGate())
        assert manifest.fetches and all(q.over_fetches for q in manifest.queries)
        for fetch in manifest.fetches:
            arguments = first_page_arguments(fetch, date(2026, 11, 11))
            assert "$relative_date" not in json_text(arguments) and "$concat" not in json_text(arguments)
        github = next((f for f in manifest.fetches if f.tool == "search_pull_requests"), None)
        if github is not None:
            resolved = first_page_arguments(github, date(2026, 11, 11))
            assert resolved["query"].endswith("merged:>=2026-10-12") and resolved["page"] == 1
            assert github.missing_rows_are_empty is True


def json_text(value) -> str:
    import json

    return json.dumps(value)
