"""List the web UI's parameter-free GET HTML routes and keep the gate manifest in step.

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
- ``--write``: merge those paths into ``web/gates/pages.json``, keeping each
  surviving page's tuning (``maxDiffRatio``, ``masks``, ``skip``, ``reason``,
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
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.environ.setdefault("TESTING", "1")
os.environ.setdefault("JWT_SECRET_KEY", "pages-manifest-generation-key-32-chars-min!!")

PAGES_JSON = REPO_ROOT / "web" / "gates" / "pages.json"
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
    for name in sorted(set(re.findall(r"\b([A-Za-z_]\w*(?:\.\w+)*)\s*\(", sources[0]))):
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


def _default_entry(path: str) -> dict[str, Any]:
    return {"path": path, "maxDiffRatio": DEFAULT_MAX_DIFF_RATIO, "masks": []}


def merged_manifest(current: dict[str, Any] | None, paths: list[str]) -> dict[str, Any]:
    """Keep every surviving page's tuning, add new pages with defaults, drop dead ones."""
    current = current or {}
    existing = {entry["path"]: entry for entry in current.get("pages", [])}
    pages = []
    for path in paths:
        entry = dict(existing.get(path, {}))
        entry = {**_default_entry(path), **entry, "path": path}
        pages.append(entry)
    return {
        "viewport": current.get("viewport", DEFAULT_VIEWPORT),
        "globalMasks": current.get("globalMasks", DEFAULT_GLOBAL_MASKS),
        "pages": pages,
    }


def drift(current: dict[str, Any], paths: list[str]) -> tuple[list[str], list[str]]:
    """(paths missing from the manifest, manifest entries with no route)."""
    have = {entry["path"] for entry in current.get("pages", [])}
    want = set(paths)
    return sorted(want - have), sorted(have - want)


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
    parser.add_argument("--write", action="store_true", help="rewrite web/gates/pages.json")
    args = parser.parse_args(argv)

    from app.main import create_app

    app = create_app()
    paths = html_page_paths(app)
    current = json.loads(PAGES_JSON.read_text(encoding="utf-8")) if PAGES_JSON.exists() else None

    if args.write:
        PAGES_JSON.parent.mkdir(parents=True, exist_ok=True)
        PAGES_JSON.write_text(json.dumps(merged_manifest(current, paths), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {len(paths)} pages to {_shown(PAGES_JSON)}")
        # An undeclared HTML route is the one page --write cannot fix: it never reaches the
        # manifest, so stopping here would report a count and a clean exit about a page no
        # gate covers — to the author who just added it, at the moment they would act on it.
        return report_undeclared(app)

    if current is None:
        print(f"{_shown(PAGES_JSON)} is missing; run with --write", file=sys.stderr)
        return 1
    added, removed = drift(current, paths)
    if added or removed:
        print(f"manifest drift — missing: {added}; stale: {removed}; run with --write", file=sys.stderr)
        return 1
    if report_undeclared(app):
        return 1
    print(f"{_shown(PAGES_JSON)} is in step ({len(paths)} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
