"""List the web UI's GET HTML routes and keep the gate manifest in step.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: scripts/list_web_routes.py
Deps:   fastapi (route introspection), app.main.create_app
Tested: tests/test_web_pages_manifest.py

Key responsibilities:
- ``html_page_paths(app)``: every ``APIRoute`` under an ``app.web.*`` module
  that answers GET with an ``HTMLResponse`` and has no path parameter — the
  pages a browser can open by URL alone, which is what a screenshot gate can
  visit without fixtures.
- ``undeclared_html_routes(app)``: the same routes seen from the other side — a handler that
  renders HTML while inheriting the app's JSON default is a page no gate can find, so it is
  reported as a failure rather than silently omitted.
- ``redirect_only_paths(app)``: of those, the ones whose handler only ever redirects. They
  are listed because their decorator declares HTML, but they render nothing, and each is
  skipped in the manifest for that reason. ``--write`` records the fact as ``redirectOnly``
  so the skip's premise stops being unfalsifiable prose.
- ``--write``: merge those paths into the ``gate`` record of each ``web/pages/*.json``
  fragment (settings in ``web/gates/config.json``), keeping each
  surviving page's tuning (``maxDiffRatio``, ``masks``, ``skip``, ``skipParity``, ``reason``,
  ``settleMs``, ``waitFor``, ``seed``) and dropping pages that no longer exist.
- Default mode: report drift and exit 1 so a stale manifest is a visible
  failure, never a silently un-gated page.

Design constraints:
- Filters on the endpoint's module prefix, not on router tags: the data-apps
  web router and the SPA shell router (``app/web/spa.py``, a later plan) are
  ``app.web.*`` too and must be gated the same way.
- ``/_legacy/`` mirrors are excluded — they are the *reference* side of the
  legacy comparison, not pages of their own.
- A ``DefaultPlaceholder`` wraps ``response_class`` when the route did not set
  one; unwrap via ``.value`` before the ``issubclass`` check.
- Same env bootstrap as ``scripts/generate_openapi.py`` so the app builds
  without an instance config.
"""

from __future__ import annotations

import argparse
import inspect
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.environ.setdefault("TESTING", "1")
os.environ.setdefault("JWT_SECRET_KEY", "pages-manifest-generation-key-32-chars-min!!")

DEFAULT_MAX_DIFF_RATIO = 0.001
DEFAULT_VIEWPORT = {"width": 1280, "height": 800}
DEFAULT_GLOBAL_MASKS = ["#toast-stack"]
WEB_MODULE_PREFIX = "app.web."
EXCLUDED_PREFIXES = ("/_legacy/",)


def html_page_paths(app: Any) -> list[str]:
    """Sorted paths of parameter-free GET routes rendering HTML under ``app.web.*``."""
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute

    paths: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        if "{" in route.path or route.path.startswith(EXCLUDED_PREFIXES):
            continue
        if not getattr(route.endpoint, "__module__", "").startswith(WEB_MODULE_PREFIX):
            continue
        response_class = getattr(route.response_class, "value", route.response_class)
        if isinstance(response_class, type) and issubclass(response_class, HTMLResponse):
            paths.add(route.path)
    return sorted(paths)


def html_param_page_paths(app: Any) -> list[str]:
    """Sorted paths of ``app.web.*`` GET routes rendering HTML that carry a path parameter.

    The same filter as ``html_page_paths`` with the ``"{"`` test inverted: these are the
    parameterized SPA routes (``app/web/spa.py``) a gate can only render once a seed creates the
    entity the id names. Kept only when the manifest already opts one in with a ``seed`` — see
    ``merged_manifest``.
    """
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute

    paths: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        if "{" not in route.path or route.path.startswith(EXCLUDED_PREFIXES):
            continue
        if not getattr(route.endpoint, "__module__", "").startswith(WEB_MODULE_PREFIX):
            continue
        response_class = getattr(route.response_class, "value", route.response_class)
        if isinstance(response_class, type) and issubclass(response_class, HTMLResponse):
            paths.add(route.path)
    return sorted(paths)


def _rendering_sources(endpoint: Any) -> list[str]:
    """The handler's own source plus that of any function it calls by name or attribute, one level deep.

    A page handler is often a thin wrapper: the ``TemplateResponse`` is built by a helper it
    delegates to, and a body-only scan would see no evidence of HTML and call the route a
    non-page — the exact silence this guard exists to break. One level is deliberate: it covers
    the wrapper shape a route actually takes, while a scan that followed every call would end up
    reading the framework. Resolution is through the endpoint's own globals, so a helper defined
    beside it is found and an unrelated name that merely looks like a call is not.

    A dotted call resolves the same way — ``pages.render(...)`` is the module-attribute spelling
    of the same one-level delegation, and a handler that uses it is no less a page than one that
    imported the helper by name. Each segment is a plain attribute read on what the previous one
    resolved to, so nothing is imported and nothing is called; anything that is not a function by
    the end is dropped, exactly as a bare name is.
    """
    try:
        sources = [inspect.getsource(endpoint)]
    except (OSError, TypeError):
        return []
    scope = getattr(endpoint, "__globals__", {})
    called = re.findall(r"\b([A-Za-z_]\w*(?:\.\w+)*)\s*\(", sources[0])
    offloaded = re.findall(
        r"\b(?:run_in_threadpool|to_thread|run_sync)\(\s*([A-Za-z_]\w*(?:\.\w+)*)\s*[,)]", sources[0]
    )
    for name in sorted(set(called) | set(offloaded)):
        head, *attrs = name.split(".")
        helper = scope.get(head)
        for attr in attrs:
            helper = getattr(helper, attr, None)
        if not inspect.isfunction(helper) or helper is endpoint:
            continue
        try:
            sources.append(inspect.getsource(helper))
        except (OSError, TypeError):
            continue
    return sources


def undeclared_html_routes(app: Any) -> list[str]:
    """Sorted paths of ``app.web.*`` GET routes that render HTML without declaring it.

    ``html_page_paths`` can only classify on the response class FastAPI RECORDS on the route,
    which is the one the decorator declared — not the one the handler returns. A page that omits
    ``response_class=HTMLResponse`` and returns a ``TemplateResponse`` inherits the app's JSON
    default, so it never reaches the manifest and ``drift`` reports everything in step: a browser
    page no gate has ever visited, added without a single red check. Reported here instead, with
    the fix being one keyword argument.

    The classification is the handler's own source, because that is where the evidence is: a route
    that builds a ``TemplateResponse`` or an ``HTMLResponse`` serves a page — directly, or through
    a helper beside it (see ``_rendering_sources``). A handler that only returns a
    ``RedirectResponse`` is an alias, not a page, and stays out of both lists — that is what every
    non-HTML web route in this app is today. A handler whose source cannot be read (a C extension,
    a lambda) is left alone rather than guessed at.
    """
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute

    renders_html = ("TemplateResponse", "HTMLResponse")
    paths: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        if "{" in route.path or route.path.startswith(EXCLUDED_PREFIXES):
            continue
        if not getattr(route.endpoint, "__module__", "").startswith(WEB_MODULE_PREFIX):
            continue
        response_class = getattr(route.response_class, "value", route.response_class)
        if isinstance(response_class, type) and issubclass(response_class, HTMLResponse):
            continue
        sources = _rendering_sources(route.endpoint)
        if any(marker in source for source in sources for marker in renders_html):
            paths.add(route.path)
    return sorted(paths)


def redirect_only_paths(app: Any) -> list[str]:
    """Sorted listed paths whose handler renders nothing and only redirects.

    The mirror image of ``undeclared_html_routes``: that one catches a page whose decorator
    hides it from the manifest, this one catches an entry the manifest lists as a page while
    the handler behind it is an alias. Both read the handler's own source, because the
    decorator's ``response_class`` is a declaration and these routes' declarations are stale by
    construction -- an alias inherits the HTML response class of the page it replaced.

    Why record it rather than merely report it: every one of these is skipped in the manifest,
    each with prose saying it never renders a page. Prose is not checkable, and nothing ages
    worse than a skip. Give one of these paths a template tomorrow and the URL does not move,
    so ``drift`` stays green and the recorded ``skip`` keeps the new page out of BOTH gates --
    an un-gated page that nobody had to argue for. Recording the classification turns that into
    a red check that names the entry.

    The marker is the construction, not the name: ``RedirectResponse(`` and
    ``TemplateResponse(`` appear where a response is BUILT, while the ``response_class=``
    HTMLResponse of the decorator -- which ``inspect.getsource`` hands over along with the
    body -- is followed by a comma or a closing paren, never by one of its own.
    """
    from fastapi.routing import APIRoute

    listed = set(html_page_paths(app))
    paths: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.path not in listed:
            continue
        if "GET" not in route.methods:
            continue
        sources = _rendering_sources(route.endpoint)
        renders = any(marker in src for src in sources for marker in ("TemplateResponse(", "HTMLResponse("))
        redirects = any("RedirectResponse(" in src for src in sources)
        if redirects and not renders:
            paths.add(route.path)
    return sorted(paths)


def _default_entry(path: str) -> dict[str, Any]:
    return {"path": path, "maxDiffRatio": DEFAULT_MAX_DIFF_RATIO, "masks": []}


def merged_manifest(
    current: dict[str, Any] | None,
    paths: list[str],
    redirect_only: list[str] | None = None,
    param_routes: list[str] | None = None,
) -> dict[str, Any]:
    """Keep every surviving page's tuning, add new pages with defaults, drop dead ones.

    ``redirectOnly`` is the one field this writer OWNS rather than preserves: it is a
    classification of today's handler, so a stale one is worse than none. It is written where it
    holds and dropped where it no longer does, which is what lets ``redirect_drift`` treat a
    disagreement as a finding.

    A parameterized route is never added automatically — only a human can write the seed a
    template needs. After the literal pages, this appends each EXISTING entry whose path is a
    live ``param_routes`` template and that already carries a ``seed``: a template with no
    ``seed`` is dropped (nothing can render it), and a template naming a route that no longer
    exists is dropped too, the same as any other dead page.
    """
    current = current or {}
    aliases = set(redirect_only or [])
    existing = {entry["path"]: entry for entry in current.get("pages", [])}
    pages = []
    for path in paths:
        entry = dict(existing.get(path, {}))
        entry.pop("redirectOnly", None)
        entry = {**_default_entry(path), **entry, "path": path}
        if path in aliases:
            entry["redirectOnly"] = True
        pages.append(entry)
    live_param_routes = set(param_routes or [])
    for path in sorted(live_param_routes):
        entry = existing.get(path)
        if entry and entry.get("seed"):
            pages.append(dict(entry))
    return {
        "viewport": current.get("viewport", DEFAULT_VIEWPORT),
        "globalMasks": current.get("globalMasks", DEFAULT_GLOBAL_MASKS),
        "pages": pages,
    }


def drift(
    current: dict[str, Any], paths: list[str], param_routes: list[str] | None = None
) -> tuple[list[str], list[str]]:
    """(paths missing from the manifest, manifest entries with no route).

    A live, seeded parameterized entry counts toward ``want`` (so it is never reported stale) but
    never toward ``added`` — it is sourced from what the manifest already has, so it can only ever
    already be in ``have`` too. An unseeded or dead parameterized entry is not added to ``want``
    and so surfaces as stale, the same as any other dead page.
    """
    have = {entry["path"] for entry in current.get("pages", [])}
    param_set = set(param_routes or [])
    surviving_param = {
        entry["path"] for entry in current.get("pages", []) if entry["path"] in param_set and entry.get("seed")
    }
    want = set(paths) | surviving_param
    return sorted(want - have), sorted(have - want)


def redirect_drift(current: dict[str, Any], redirect_only: list[str]) -> tuple[list[str], list[str]]:
    """(entries recorded as aliases that now render, aliases the manifest has not recorded)."""
    recorded = {entry["path"] for entry in current.get("pages", []) if entry.get("redirectOnly")}
    live = set(redirect_only)
    return sorted(recorded - live), sorted(live - recorded)


def _shown(path: Path) -> str:
    """Repo-relative where that is possible — this is a message, not a lookup."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def report_undeclared(app: Any) -> int:
    """Name every app/web route that renders HTML without declaring it; 1 if there is one."""
    undeclared = undeclared_html_routes(app)
    if not undeclared:
        return 0
    print(
        f"these app/web routes render HTML without declaring it, so they are invisible to this "
        f"manifest and to the gates: {undeclared}; add response_class=HTMLResponse to each, "
        f"then run with --write",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite the gate records in web/pages/*.json")
    args = parser.parse_args(argv)

    from app.main import create_app

    app = create_app()
    paths = html_page_paths(app)
    param_routes = html_param_page_paths(app)
    aliases = redirect_only_paths(app)
    from app.web import page_registry

    current = page_registry.gate_document(page_registry.PAGES_DIR, page_registry.GATE_CONFIG)

    if args.write:
        page_registry.write_gate_document(
            merged_manifest(current, paths, aliases, param_routes),
            page_registry.PAGES_DIR,
            page_registry.GATE_CONFIG,
        )
        print(f"wrote {len(paths)} pages to {_shown(page_registry.PAGES_DIR)}")
        # An undeclared HTML route is the one page --write cannot fix: it never reaches the
        # manifest, so stopping here would report a count and a clean exit about a page no
        # gate covers — to the author who just added it, at the moment they would act on it.
        return report_undeclared(app)

    if current is None:
        print(f"{_shown(page_registry.GATE_CONFIG)} is missing; run with --write", file=sys.stderr)
        return 1
    added, removed = drift(current, paths, param_routes)
    if added or removed:
        print(f"manifest drift — missing: {added}; stale: {removed}; run with --write", file=sys.stderr)
        return 1
    now_renders, newly_alias = redirect_drift(current, aliases)
    if now_renders:
        print(
            f"these paths are recorded as redirect-only aliases but their handlers render a page "
            f"now: {now_renders}; each still carries the 'skip' that says it never renders, which "
            f"keeps the new page out of both gates — drop the skip and run with --write",
            file=sys.stderr,
        )
        return 1
    if newly_alias:
        print(
            f"these paths only redirect now, so neither gate can render them: {newly_alias}; "
            f"run with --write and give each a 'skip' saying so",
            file=sys.stderr,
        )
        return 1
    if report_undeclared(app):
        return 1
    print(f"{_shown(page_registry.PAGES_DIR)} is in step ({len(paths)} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
