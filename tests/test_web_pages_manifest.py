"""Freshness and shape of the frontend gate page manifest.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_web_pages_manifest.py
Deps:   pytest, scripts/list_web_routes.py (loaded by path), shared_app
Tested: —

Key responsibilities:
- the ``gate`` records in ``web/pages/*.json`` list exactly the GET HTML routes of the web UI: a
  page added or removed in ``app/web`` without re-running
  ``scripts/list_web_routes.py --write`` fails here with the fix named. A
  parameterized route (one with a ``{param}`` segment) is the one opt-in
  exception — it survives only when its manifest entry already carries a
  ``seed`` (see ``merged_manifest``/``drift`` in ``scripts/list_web_routes.py``).
- Every entry keeps the shape the Playwright gates read.

Design constraints:
- The script is loaded by file path (it is a CLI, not a package module) — the
  same pattern ``tests/test_api_response_typing_ratchet.py`` uses.
- Uses the session-shared ``shared_app`` fixture; never builds the app per
  test (CLAUDE.md → "Writing tests: never build the app per test").
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from starlette.concurrency import run_in_threadpool

from app.web import page_registry

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "list_web_routes.py"
FIX = "run: .venv/bin/python scripts/list_web_routes.py --write  (then review and commit web/pages/)"


def _isolated_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    pages_dir, config = tmp_path / "pages", tmp_path / "config.json"
    monkeypatch.setattr(page_registry, "PAGES_DIR", pages_dir)
    monkeypatch.setattr(page_registry, "GATE_CONFIG", config)
    return pages_dir, config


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
    assert page_registry.GATE_CONFIG.exists(), f"web/gates/config.json is missing — {FIX}"


def test_manifest_matches_router(routes_mod, shared_app) -> None:
    current = page_registry.gate_document()
    added, removed = routes_mod.drift(
        current,
        routes_mod.html_page_paths(shared_app),
        param_routes=routes_mod.html_param_page_paths(shared_app),
    )
    assert not added and not removed, (
        f"the gate records in web/pages are out of step with app/web — pages missing from the manifest: {added}; "
        f"manifest entries with no route: {removed}. {FIX}"
    )


def test_manifest_entries_have_gate_shape(routes_mod) -> None:
    current = page_registry.gate_document()
    assert current["viewport"] == {"width": 1280, "height": 800}
    assert isinstance(current["globalMasks"], list)
    seen: set[str] = set()
    for entry in current["pages"]:
        path = entry["path"]
        assert path.startswith("/"), path
        # A template path is opt-in and only ever survives regeneration carrying a 'seed' (see
        # merged_manifest) — a brace with no seed is not something a human could have written on
        # purpose, since nothing in the generator would keep it.
        if "{" in path:
            assert entry.get("seed"), f"{path}: a templated manifest entry needs a 'seed'"
        assert path not in seen, f"duplicate manifest entry for {path}"
        seen.add(path)
        assert isinstance(entry["maxDiffRatio"], (int, float)) and 0 <= entry["maxDiffRatio"] <= 1, path
        assert isinstance(entry["masks"], list), path
        if entry["maxDiffRatio"] > routes_mod.DEFAULT_MAX_DIFF_RATIO or entry["masks"] or "skip" in entry:
            assert entry.get("reason") or entry.get("skip"), (
                f"{path}: a raised maxDiffRatio, a mask, or a skip needs a 'reason' (or a 'skip' text)"
            )
        if "skipParity" in entry:
            # `skipParity` IS its prose: it waives only the pixel comparison, so the page stays
            # in the axe audit and the manifest must say why the CAPTURE cannot be trusted. A
            # page that cannot render at all carries `skip` instead; carrying both says nothing
            # about which one the reader should believe.
            assert isinstance(entry["skipParity"], str) and entry["skipParity"].strip(), path
            assert "skip" not in entry, (
                f"{path}: 'skip' and 'skipParity' together — a page that never renders needs only the 'skip'"
            )


def test_merge_keeps_a_parity_only_waiver(routes_mod) -> None:
    """``skipParity`` survives a regeneration, like every other hand-written field.

    It is preserved today because ``merged_manifest`` copies the whole entry, so this reads as a
    tautology — which is the point: the one field the writer OWNS (``redirectOnly``) is popped by
    name, and the next field to need that treatment would be added the same way. A waiver silently
    dropped by ``--write`` would put the page back in the parity gate as a red check nobody asked
    for, and the obvious repair is to re-add the waiver rather than to notice the writer ate it.
    """
    current = {
        "viewport": {"width": 1280, "height": 800},
        "globalMasks": [],
        "pages": [{"path": "/tall", "maxDiffRatio": 0.001, "masks": [], "skipParity": "too tall"}],
    }
    merged = routes_mod.merged_manifest(current, ["/tall"])
    assert merged["pages"][0]["skipParity"] == "too tall"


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


def test_seeded_param_entry_survives_regeneration(routes_mod) -> None:
    current = {
        "pages": [
            {
                "path": "/admin/data-packages/{package_id}",
                "seed": "data-package",
                "maxDiffRatio": 0.001,
                "masks": [],
            }
        ]
    }
    merged = routes_mod.merged_manifest(
        current,
        ["/admin/data-packages"],
        param_routes=["/admin/data-packages/{package_id}"],
    )
    assert [p["path"] for p in merged["pages"]] == [
        "/admin/data-packages",
        "/admin/data-packages/{package_id}",
    ]


def test_unseeded_param_entry_is_dropped(routes_mod) -> None:
    current = {"pages": [{"path": "/admin/data-packages/{package_id}", "maxDiffRatio": 0.001, "masks": []}]}
    merged = routes_mod.merged_manifest(current, [], param_routes=["/admin/data-packages/{package_id}"])
    assert merged["pages"] == []


def test_param_entry_for_a_dead_route_is_dropped(routes_mod) -> None:
    current = {"pages": [{"path": "/admin/gone/{x}", "seed": "s", "maxDiffRatio": 0.001, "masks": []}]}
    assert routes_mod.merged_manifest(current, [], param_routes=[])["pages"] == []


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
        f"web/pages and no gate covers them: {undeclared}. Add "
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
    one page ``--write`` cannot fix: it never reaches ``web/pages``, so the command would print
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

    pages_dir, config = _isolated_registry(tmp_path, monkeypatch)
    monkeypatch.setattr(app.main, "create_app", lambda: stub)

    code = routes_mod.main(["--write"])

    captured = capsys.readouterr()
    assert config.exists(), "--write must still write the manifest it can generate"
    assert page_registry.gate_document(pages_dir, config)["pages"] == [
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


# ------------------------------------------------- redirect-only aliases (a skip that can age)


def _alias_app(dashboard_renders: bool):
    """An app whose ``/dashboard`` is either an alias or, the day someone changes it, a page."""
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, RedirectResponse

    app = FastAPI()

    def dashboard_alias():
        return RedirectResponse(url="/library", status_code=302)

    def dashboard_page():
        return templates.TemplateResponse("dashboard.html", {})  # noqa: F821

    def library():
        return HTMLResponse("<p>library</p>")

    dashboard = dashboard_page if dashboard_renders else dashboard_alias
    for fn in (dashboard, library):
        fn.__module__ = "app.web.router"
    # Both declare HTML: an alias inherits the response class of the page it replaced, which is
    # why the decorator cannot be the evidence here.
    app.get("/dashboard", response_class=HTMLResponse)(dashboard)
    app.get("/library", response_class=HTMLResponse)(library)
    return app


def test_redirect_only_paths_reads_the_handler_not_the_declaration(routes_mod) -> None:
    assert routes_mod.redirect_only_paths(_alias_app(dashboard_renders=False)) == ["/dashboard"]
    assert routes_mod.redirect_only_paths(_alias_app(dashboard_renders=True)) == []


def test_redirect_only_paths_follows_a_renderer_handed_to_the_threadpool(routes_mod) -> None:
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, RedirectResponse

    app = FastAPI()

    async def dashboard(legacy: bool = False):
        if legacy:
            return RedirectResponse(url="/library", status_code=302)
        return await run_in_threadpool(_render_page, "dashboard.html")

    dashboard.__module__ = "app.web.router"
    app.get("/dashboard", response_class=HTMLResponse)(dashboard)

    assert routes_mod.redirect_only_paths(app) == []


def test_every_recorded_alias_is_still_an_alias(routes_mod, shared_app) -> None:
    """The real manifest's ``redirectOnly`` entries against the real app."""
    current = page_registry.gate_document()
    now_renders, newly_alias = routes_mod.redirect_drift(current, routes_mod.redirect_only_paths(shared_app))
    assert not now_renders, (
        f"these paths are recorded as redirect-only but render a page now, while keeping the "
        f"'skip' that holds them out of both gates: {now_renders}. {FIX}"
    )
    assert not newly_alias, f"these paths only redirect now and are not recorded: {newly_alias}. {FIX}"


def test_the_app_really_has_aliases_to_classify(routes_mod, shared_app) -> None:
    """Discrimination: the guard above would pass just as well on a classifier that found none."""
    aliases = routes_mod.redirect_only_paths(shared_app)
    assert len(aliases) > 5, aliases
    current = page_registry.gate_document()
    unskipped = [e["path"] for e in current["pages"] if e.get("redirectOnly") and not e.get("skip")]
    assert not unskipped, f"a path that only redirects cannot be gated — give it a 'skip': {unskipped}"


def test_a_converted_alias_is_a_red_check_rather_than_a_quiet_skip(routes_mod, monkeypatch, tmp_path, capsys) -> None:
    """The finding this flag exists for: the alias grows a template and the URL does not move.

    Drift compares URLs, so it stays green; the entry keeps the ``skip`` that says the path never
    renders; and a brand-new page is held out of the parity gate and the a11y gate with nothing
    red anywhere. The classification is what makes the stale skip visible.
    """
    import app.main

    pages_dir, config = _isolated_registry(tmp_path, monkeypatch)
    monkeypatch.setattr(app.main, "create_app", lambda: _alias_app(dashboard_renders=False))
    assert routes_mod.main(["--write"]) == 0
    recorded = {p["path"]: p for p in page_registry.gate_document(pages_dir, config)["pages"]}
    assert recorded["/dashboard"]["redirectOnly"] is True
    assert "redirectOnly" not in recorded["/library"]

    # A human adds the skip the alias needs, then someone gives the path a template.
    recorded["/dashboard"]["skip"] = "Never renders a page: 302 alias for /library."
    page_registry.write_gate_document(
        {**page_registry.gate_document(pages_dir, config), "pages": list(recorded.values())}, pages_dir, config
    )
    monkeypatch.setattr(app.main, "create_app", lambda: _alias_app(dashboard_renders=True))

    assert routes_mod.main([]) == 1
    assert "/dashboard" in capsys.readouterr().err

    # --write clears the flag; the author is told to drop the skip, and the page joins the gates.
    assert routes_mod.main(["--write"]) == 0
    after = {p["path"]: p for p in page_registry.gate_document(pages_dir, config)["pages"]}
    assert "redirectOnly" not in after["/dashboard"]
    assert after["/dashboard"]["skip"], "--write owns the classification, never the human's prose"
