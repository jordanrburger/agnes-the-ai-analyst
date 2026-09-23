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
import json
import os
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite web/gates/pages.json")
    args = parser.parse_args(argv)

    from app.main import create_app

    paths = html_page_paths(create_app())
    current = json.loads(PAGES_JSON.read_text(encoding="utf-8")) if PAGES_JSON.exists() else None

    if args.write:
        PAGES_JSON.parent.mkdir(parents=True, exist_ok=True)
        PAGES_JSON.write_text(json.dumps(merged_manifest(current, paths), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {len(paths)} pages to {PAGES_JSON.relative_to(REPO_ROOT)}")
        return 0

    if current is None:
        print(f"{PAGES_JSON.relative_to(REPO_ROOT)} is missing; run with --write", file=sys.stderr)
        return 1
    added, removed = drift(current, paths)
    if added or removed:
        print(f"manifest drift — missing: {added}; stale: {removed}; run with --write", file=sys.stderr)
        return 1
    print(f"{PAGES_JSON.relative_to(REPO_ROOT)} is in step ({len(paths)} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
