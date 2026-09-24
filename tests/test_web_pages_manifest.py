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


def _render_page(name: str):
    """A module-level renderer the stub route below delegates to — never called, only read."""
    return templates.TemplateResponse(name, {})  # noqa: F821


class _PagesModule:
    """Stands in for a module a handler reaches a renderer through (``pages.render(...)``)."""

    render = staticmethod(_render_page)


_pages = _PagesModule()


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


def test_no_page_renders_html_without_declaring_it(routes_mod, shared_app) -> None:
    """A page FastAPI records as JSON is invisible to the manifest AND to the drift check.

    ``html_page_paths`` classifies on the DECLARED response class, which is the only thing
    ``APIRoute`` knows: a handler that returns a ``TemplateResponse`` while inheriting the app's
    JSON default serves a browser page that neither gate ever visits, and the drift check above
    reports everything in step. That is the one way to add an un-gated page without a red test,
    so it gets its own.
    """
    undeclared = routes_mod.undeclared_html_routes(shared_app)
    assert not undeclared, (
        f"these app/web GET routes render HTML but do not declare it, so they never reach "
        f"web/gates/pages.json and no gate covers them: {undeclared}. Add "
        f"`response_class=HTMLResponse` to the route decorator, then {FIX}"
    )


def test_undeclared_html_routes_ignores_redirect_only_routes(routes_mod, shared_app) -> None:
    """The redirect aliases are not pages and must not be reported as missing ones."""
    assert routes_mod.undeclared_html_routes(shared_app) == []
    paths = set(routes_mod.html_page_paths(shared_app))
    assert "/ask" not in paths and "/admin/usage" not in paths


def test_undeclared_html_routes_catches_a_page_that_forgets_the_response_class(routes_mod) -> None:
    """The real app has no such route today — which is exactly why the guard needs its own case.

    Built here rather than asserted against ``shared_app``: a guard that only ever sees zero
    would pass just as well if it were broken.
    """
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, RedirectResponse

    app = FastAPI()

    def reports():  # renders HTML, declares nothing — the bug this guard exists for
        return templates.TemplateResponse("reports.html", {})  # noqa: F821

    def alias():  # an alias, not a page
        return RedirectResponse(url="/library", status_code=308)

    def proper():
        return HTMLResponse("<p>hi</p>")

    for fn in (reports, alias, proper):
        fn.__module__ = "app.web.router"
    app.get("/reports")(reports)
    app.get("/artefacts")(alias)
    app.get("/proper", response_class=HTMLResponse)(proper)

    assert routes_mod.undeclared_html_routes(app) == ["/reports"]
    assert routes_mod.html_page_paths(app) == ["/proper"]


def test_write_still_reports_a_page_that_renders_html_without_declaring_it(
    routes_mod, monkeypatch, tmp_path, capsys
) -> None:
    """Regenerating the manifest is exactly when an invisible page has to be named.

    ``--write`` is what an author runs after adding a page, and an undeclared HTML route is the
    one page ``--write`` cannot fix: it never reaches ``pages.json``, so the command would print
    a count and exit 0 about a page no gate covers, and the author would hear about it only from
    a later pytest run — or from a reviewer.
    """
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    import app.main

    stub = FastAPI()

    def reports():  # renders HTML, declares nothing
        return templates.TemplateResponse("reports.html", {})  # noqa: F821

    def proper():
        return HTMLResponse("<p>hi</p>")

    for fn in (reports, proper):
        fn.__module__ = "app.web.router"
    stub.get("/reports")(reports)
    stub.get("/proper", response_class=HTMLResponse)(proper)

    manifest = tmp_path / "pages.json"
    monkeypatch.setattr(app.main, "create_app", lambda: stub)
    monkeypatch.setattr(routes_mod, "PAGES_JSON", manifest)

    code = routes_mod.main(["--write"])

    captured = capsys.readouterr()
    assert manifest.exists(), "--write must still write the manifest it can generate"
    assert json.loads(manifest.read_text())["pages"] == [
        {"path": "/proper", "maxDiffRatio": routes_mod.DEFAULT_MAX_DIFF_RATIO, "masks": []}
    ]
    assert "/reports" in captured.err, captured.err + captured.out
    assert code == 1, "an undeclared HTML page is a red result in --write mode too"


def test_undeclared_html_routes_sees_a_page_that_renders_through_a_helper(routes_mod) -> None:
    """The evidence is not always in the handler's own body.

    A page handler is frequently a thin wrapper around a shared renderer, and a scan of the body
    alone sees no ``TemplateResponse`` there — so the route would be classified as a non-page and
    ship with no gate covering it, which is the one outcome this guard exists to prevent.
    """
    from fastapi import FastAPI

    app = FastAPI()

    def dashboard():
        return _render_page("dashboard.html")

    dashboard.__module__ = "app.web.router"
    app.get("/dashboard")(dashboard)

    assert routes_mod.undeclared_html_routes(app) == ["/dashboard"]


def test_undeclared_html_routes_sees_a_page_that_renders_through_a_module_attribute(
    routes_mod,
) -> None:
    """The same delegation, spelled through a module rather than an imported name.

    ``pages.render(...)`` and ``render(...)`` are the same one-level hand-off to a shared
    renderer; a scan that followed only the bare name would call the first route a non-page and
    leave it with no gate — the very gap the helper case above exists to close.
    """
    from fastapi import FastAPI

    app = FastAPI()

    def dashboard():
        return _pages.render("dashboard.html")

    dashboard.__module__ = "app.web.router"
    app.get("/dashboard")(dashboard)

    assert routes_mod.undeclared_html_routes(app) == ["/dashboard"]
