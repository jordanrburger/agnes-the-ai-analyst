"""Serve React (SPA) pages from a server-owned route list.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: app/web/spa.py
Deps:   fastapi, markupsafe, app.branding, app.instance_config, app.web.router
Tested: tests/test_spa_shell.py

Key responsibilities:
- Load ``web/spa-routes.json`` and validate every entry (``SpaRoute``).
- Mount one GET handler per ``spa: true`` route that renders a Jinja *shell*
  (existing chrome + ``<div id="agnes-spa">`` + bootstrap JSON + bundle tags).
- Read Vite's ``.vite/manifest.json`` to emit hashed ``<script>``/``<link>`` tags,
  or the dev-server tags when ``AGNES_SPA_DEV_SERVER`` is set.

Design constraints:
- The route list is the single source of truth for "which paths are React".
  The bundle's file routes must match it (guarded by web/src/spa-routes.test.ts).
- The bootstrap JSON is the only server→client channel; ``<`` is escaped so a
  value can never close the ``<script>`` element.
- Every flipped page keeps its Jinja twin at ``/_legacy<path>`` (registered in
  app/web/router.py, not here) so the parity gates have a reference rendering.
- A missing bundle renders a visible ``role="alert"`` message, never a 500.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup, escape

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.branding import brand_spa_tokens_css, get_brand
from app.instance_config import get_instance_name, get_knowledge_digests_ui_enabled
from app.web.router import _build_context, _get_or_mint_web_csrf, _set_web_csrf_cookie, templates

log = logging.getLogger(__name__)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SPA_ROUTES_PATH: Final = REPO_ROOT / "web" / "spa-routes.json"
STATIC_DIR: Final = Path(__file__).resolve().parent / "static"
MANIFEST_PATH: Final = STATIC_DIR / "spa" / ".vite" / "manifest.json"
SPA_ENTRY: Final = "src/main.tsx"
SPA_PUBLIC_BASE: Final = "/static/spa/"
DEV_SERVER_ENV: Final = "AGNES_SPA_DEV_SERVER"

# name in spa-routes.json -> feature gate; a gated-off route redirects to "/"
GUARDS: dict[str, Callable[[], bool]] = {"knowledge_digests": get_knowledge_digests_ui_enabled}
CHROMES: Final = frozenset({"admin", "app"})

_MISSING_BUILD: Final = (
    '<p class="spa-missing" role="alert">The web application bundle is not built. '
    "Run <code>pnpm --dir web build</code> (or set AGNES_SPA_DEV_SERVER for the Vite dev server).</p>"
)


@dataclass(frozen=True)
class SpaRoute:
    path: str
    spa: bool
    title: str = ""
    chrome: str = "admin"
    guard: str | None = None
    admin: bool = True
    stylesheets: tuple[str, ...] = ()


def load_spa_routes(path: Path = SPA_ROUTES_PATH) -> list[SpaRoute]:
    """Parse and validate the route list; a missing file means "no SPA routes"."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    routes: list[SpaRoute] = []
    for raw in data.get("routes", []):
        route = SpaRoute(
            path=str(raw["path"]),
            spa=bool(raw.get("spa", False)),
            title=str(raw.get("title", "")),
            chrome=str(raw.get("chrome", "admin")),
            guard=raw.get("guard"),
            admin=bool(raw.get("admin", True)),
            stylesheets=tuple(str(s) for s in raw.get("stylesheets", [])),
        )
        if not route.path.startswith("/"):
            raise ValueError(f"spa-routes.json: path must start with '/': {route.path!r}")
        if route.chrome not in CHROMES:
            raise ValueError(f"spa-routes.json: unknown chrome {route.chrome!r} for {route.path}")
        if route.guard is not None and route.guard not in GUARDS:
            raise ValueError(f"spa-routes.json: unknown guard {route.guard!r} for {route.path}")
        routes.append(route)
    return routes


def read_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def asset_tags(manifest: dict[str, Any] | None, dev_server: str | None = None) -> Markup:
    """``<link>``/``<script>`` tags for the bundle — dev server, built manifest, or a visible warning."""
    if dev_server:
        base = str(escape(dev_server.rstrip("/"))) + SPA_PUBLIC_BASE
        # The React refresh preamble must run before @vite/client (Vite's own rule).
        return Markup(
            '<script type="module">'
            f"import RefreshRuntime from '{base}@react-refresh';"
            "RefreshRuntime.injectIntoGlobalHook(window);"
            "window.$RefreshReg$ = () => {};"
            "window.$RefreshSig$ = () => (type) => type;"
            "window.__vite_plugin_react_preamble_installed__ = true;"
            "</script>"
            f'<script type="module" src="{base}@vite/client"></script>'
            f'<script type="module" src="{base}{SPA_ENTRY}"></script>'
        )
    entry = (manifest or {}).get(SPA_ENTRY)
    if not entry:
        log.warning("SPA bundle missing: no %s in %s", SPA_ENTRY, MANIFEST_PATH)
        return Markup(_MISSING_BUILD)
    tags = [f'<link rel="stylesheet" href="{SPA_PUBLIC_BASE}{escape(css)}">' for css in entry.get("css", [])]
    tags.append(f'<script type="module" src="{SPA_PUBLIC_BASE}{escape(entry["file"])}"></script>')
    return Markup("".join(tags))


def build_bootstrap(user: dict, csrf_token: str, route: SpaRoute, routes: list[SpaRoute]) -> dict[str, Any]:
    uid = user.get("id")
    return {
        "user": {
            "id": str(uid) if uid is not None else None,
            "email": user.get("email"),
            "name": user.get("name") or user.get("email"),
            "is_admin": bool(user.get("is_admin", False)),
        },
        "csrf_token": csrf_token,
        "instance": {"name": get_instance_name()},
        "route": route.path,
        "routes": [{"path": r.path, "spa": r.spa} for r in routes],
    }


def bootstrap_json(data: dict[str, Any]) -> Markup:
    """JSON safe to inline in a ``<script type="application/json">`` element."""
    return Markup(json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))


def render_shell(request: Request, user: dict, route: SpaRoute, routes: list[SpaRoute]) -> Response:
    token = _get_or_mint_web_csrf(request)
    ctx = _build_context(request, user=user)
    ctx.update(
        spa_title=route.title or route.path,
        spa_stylesheets=list(route.stylesheets),
        spa_bootstrap_json=bootstrap_json(build_bootstrap(user, token, route, routes)),
        spa_asset_tags=asset_tags(read_manifest(), os.environ.get(DEV_SERVER_ENV) or None),
        spa_tokens_css=Markup(brand_spa_tokens_css(get_brand())),
    )
    template = "spa_shell_admin.html" if route.chrome == "admin" else "spa_shell.html"
    response = templates.TemplateResponse(request, template, ctx)
    _set_web_csrf_cookie(response, request, token)
    return response


def _make_handler(route: SpaRoute, routes: list[SpaRoute]) -> Callable[..., Any]:
    dependency = require_admin if route.admin else get_current_user

    async def handler(request: Request, user: dict = Depends(dependency)) -> Response:
        if route.guard and not GUARDS[route.guard]():
            return RedirectResponse("/", status_code=302)
        return render_shell(request, user, route, routes)

    handler.__name__ = "spa_" + route.path.strip("/").replace("/", "_").replace("-", "_")
    return handler


def build_spa_router(routes: list[SpaRoute]) -> APIRouter:
    router = APIRouter(tags=["web-spa"])
    for route in routes:
        if not route.spa:
            continue
        router.add_api_route(
            route.path,
            _make_handler(route, routes),
            methods=["GET"],
            response_class=HTMLResponse,
            include_in_schema=False,
            name=f"spa:{route.path}",
        )
    return router


spa_router = build_spa_router(load_spa_routes())
