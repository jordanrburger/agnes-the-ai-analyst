"""Freshness and shape of the frontend gate page manifest.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_web_pages_manifest.py
Deps:   pytest, scripts/list_web_routes.py (loaded by path), shared_app
Tested: —

Key responsibilities:
- ``web/gates/pages.json`` lists exactly the parameter-free GET HTML routes of
  the web UI: a page added or removed in ``app/web`` without re-running
  ``scripts/list_web_routes.py --write`` fails here with the fix named.
- Every entry keeps the shape the Playwright gates read.

Design constraints:
- The script is loaded by file path (it is a CLI, not a package module) — the
  same pattern ``tests/test_api_response_typing_ratchet.py`` uses.
- Uses the session-shared ``shared_app`` fixture; never builds the app per
  test (CLAUDE.md → "Writing tests: never build the app per test").
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "list_web_routes.py"
FIX = "run: .venv/bin/python scripts/list_web_routes.py --write  (then review and commit web/gates/pages.json)"


@pytest.fixture(scope="module")
def routes_mod():
    spec = importlib.util.spec_from_file_location("list_web_routes", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_manifest_exists(routes_mod) -> None:
    assert routes_mod.PAGES_JSON.exists(), f"web/gates/pages.json is missing — {FIX}"


def test_manifest_matches_router(routes_mod, shared_app) -> None:
    current = json.loads(routes_mod.PAGES_JSON.read_text(encoding="utf-8"))
    added, removed = routes_mod.drift(current, routes_mod.html_page_paths(shared_app))
    assert not added and not removed, (
        f"web/gates/pages.json is out of step with app/web — pages missing from the manifest: {added}; "
        f"manifest entries with no route: {removed}. {FIX}"
    )


def test_manifest_entries_have_gate_shape(routes_mod) -> None:
    current = json.loads(routes_mod.PAGES_JSON.read_text(encoding="utf-8"))
    assert current["viewport"] == {"width": 1280, "height": 800}
    assert isinstance(current["globalMasks"], list)
    seen: set[str] = set()
    for entry in current["pages"]:
        path = entry["path"]
        assert path.startswith("/") and "{" not in path, path
        assert path not in seen, f"duplicate manifest entry for {path}"
        seen.add(path)
        assert isinstance(entry["maxDiffRatio"], (int, float)) and 0 <= entry["maxDiffRatio"] <= 1, path
        assert isinstance(entry["masks"], list), path
        if entry["maxDiffRatio"] > routes_mod.DEFAULT_MAX_DIFF_RATIO or entry["masks"] or "skip" in entry:
            assert entry.get("reason") or entry.get("skip"), (
                f"{path}: a raised maxDiffRatio, a mask, or a skip needs a 'reason' (or a 'skip' text)"
            )


def test_excluded_prefixes_never_listed(routes_mod, shared_app) -> None:
    for path in routes_mod.html_page_paths(shared_app):
        assert not path.startswith(routes_mod.EXCLUDED_PREFIXES), path


def test_merge_keeps_tuning_and_drops_dead_pages(routes_mod) -> None:
    current = {
        "viewport": {"width": 1280, "height": 800},
        "globalMasks": ["#toast-stack"],
        "pages": [
            {"path": "/a", "maxDiffRatio": 0.02, "masks": [".clock"], "reason": "live clock"},
            {"path": "/gone", "maxDiffRatio": 0.001, "masks": []},
        ],
    }
    merged = routes_mod.merged_manifest(current, ["/a", "/b"])
    by_path = {p["path"]: p for p in merged["pages"]}
    assert set(by_path) == {"/a", "/b"}
    assert by_path["/a"]["maxDiffRatio"] == 0.02 and by_path["/a"]["masks"] == [".clock"]
    assert by_path["/b"] == {"path": "/b", "maxDiffRatio": routes_mod.DEFAULT_MAX_DIFF_RATIO, "masks": []}
    assert merged["globalMasks"] == ["#toast-stack"]
