# Frontend Parity Gates (Plan B) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the "current users notice nothing" promise under CI before a single page is rewritten: a pixel-parity gate, an accessibility gate with a shrink-only allowlist, a page manifest that cannot drift from the web router, and a template-edit hook — all running against a plain `uvicorn` in `LOCAL_DEV_MODE=1`.

**Architecture:** `scripts/list_web_routes.py` enumerates every parameter-free GET HTML route of the web UI and keeps `web/gates/pages.json` (per-page tolerance, masks, skips) in step, guarded by a pytest freshness test. A small pnpm package in `web/` holds Playwright specs: `parity.spec.ts` renders each page twice under a fixed clock and viewport and diffs the two renders with pixelmatch (*selftest* mode — proves the pipeline and catches non-deterministic pages), and, once the SPA plan lands a `/_legacy<path>` mirror, diffs the React page against its Jinja twin (*legacy* mode). `a11y.spec.ts` runs axe-core WCAG 2.1 AA on every page against `web/gates/a11y-allowlist.json`, which may only shrink. A GitHub Actions workflow runs both gates on every pull request; the post-edit hook runs the design-system contract tests on every template edit.

**Tech Stack:** Python 3.13 (FastAPI route introspection, pytest), Node 22, pnpm 11.9.0, `@playwright/test` (Chromium only), `pixelmatch` + `pngjs`, `@axe-core/playwright`, TypeScript strict, GitHub Actions with SHA-pinned actions.

**Spec:** `docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md` — §11 (gates), §13 (accessibility), §6 (hosting: the `/_legacy` mirror this plan's legacy mode consumes), §16 (roadmap: Plan B precedes the SPA shell). Plan A (`docs/superpowers/plans/2026-09-23-frontend-contracts.md`) is independent of this plan; Plan C (`docs/superpowers/plans/2026-09-23-frontend-spa-shell-and-pilot.md`) depends on both.

## Global Constraints

- **Users notice nothing.** The gates compare, they never restyle. A parity finding is fixed in the page, never by raising `maxDiffRatio` without a `reason` string in `web/gates/pages.json`. `maxDiffRatio` governs only the legacy (React-vs-Jinja) comparison; the selftest tolerates **zero** unmasked pixels — two renders of one page must be identical, and a live element is masked, never tolerated.
- **Shrink-only allowlists.** Every entry in `web/gates/a11y-allowlist.json` must still match a live violation, or the gate fails and names the stale entry. A page that gains `skip` sheds its allowlist entries in the same change — a skipped page is never audited, so nothing can prove them live; they are re-recorded when the skip is lifted. A `skip` or `masks` entry in `pages.json` carries a `reason`.
- **Deterministic rendering contract:** viewport 1280×800, `deviceScaleFactor: 1`, `reducedMotion: 'reduce'`, `colorScheme: 'light'`, `locale: 'en-US'`, `timezoneId: 'UTC'`, page clock installed at `2026-01-01T12:00:00Z`, screenshots with `animations: 'disabled'`, `caret: 'hide'`.
- **Authentication is `LOCAL_DEV_MODE=1`.** The dev user is seeded as an admin at startup (`app/main.py`, `SEED_ADMIN_EMAIL` or the dev email); no cookie minting, no `gcloud`, no Docker. The server runs from `.venv/bin/uvicorn` locally and from the CI-installed `uvicorn` on PATH.
- **Vendor-agnostic repo:** no customer names, hostnames, brand hex values, or private repo links in any file this plan creates. Tracker IDs (`TCRD-…`) are allowed.
- **No new web routes, migrations, or DuckDB surface.** This plan only reads the app.
- **Exact-equality tests with directional messages:** a freshness failure names the command that fixes it.
- **Toolchain pins:** Node `22`, `pnpm@11.9.0` via corepack (`"packageManager"` in `web/package.json`), GitHub Actions pinned by commit SHA with a `# vX.Y.Z` comment: `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`, `actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97 # v7.0.0`, `astral-sh/setup-uv@37802adc94f370d6bfd71619e3f0bf239e1f3b78 # v7.6.0`, `actions/setup-node@820762786026740c76f36085b0efc47a31fe5020 # v7.0.0`, `actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.1`.
- **Hook discipline:** Python files get the house docstring header (`Project / Module / Deps / Tested / Key responsibilities / Design constraints`, see `app/web/cover_files.py`); the post-edit hook runs ruff on every Python edit and must stay green.
- **Tests run from the venv:** `source .venv/bin/activate` then `.venv/bin/pytest …`. Node commands run with `pnpm --dir web …` from the repo root, or plain `pnpm …` inside `web/`.
- **Commit after every task.** The agent tooling appends the repo's accepted `Co-Authored-By` trailer on its own; add nothing else that advertises authorship (CLAUDE.md → *Git commits & pull requests*). Do not push and do not open a pull request.

---

## File structure

| Path | Responsibility |
|---|---|
| `scripts/list_web_routes.py` | Create. Enumerates parameter-free GET HTML routes under `app.web.*`; `--write` merges them into `web/gates/pages.json`, default mode reports drift. |
| `web/gates/pages.json` | Create (generated, committed). The page manifest: viewport, global masks, one entry per page with `maxDiffRatio`, `masks`, optional `skip`, `settleMs`, `waitFor`, `seed`. |
| `tests/test_web_pages_manifest.py` | Create. Freshness test: manifest path set equals the router's page set; entry shape is valid. |
| `web/package.json`, `web/pnpm-lock.yaml`, `web/tsconfig.json`, `web/.gitignore` | Create. The frontend package (gates now; the SPA plan adds the Vite app to the same package). |
| `web/playwright.config.ts` | Create. The deterministic rendering contract (viewport, reduced motion, locale, timezone), projects, reporters, output dirs. |
| `web/gates/serve.sh` | Create. `start`/`stop`/`url` for the dev-mode `uvicorn` the gates run against; waits on `/api/health`. |
| `web/gates/lib/manifest.ts` | Create. Loads `pages.json` and (optionally) `spa-routes.json`; typed accessors. |
| `web/gates/lib/render.ts` | Create. `installClock` (once per page — Playwright installs a clock only once), `applyMasks` (parity only: hidden regions leave the accessibility tree), `preparePage` (both), `settle`, `capture` (full-page PNG buffer), `assertLanded`. |
| `web/gates/lib/compare.ts` | Create. `comparePng` with size padding and two modes — `'exact'` (every RGBA delta counts; selftest) and `'perceptual'` (pixelmatch's anti-alias filter and colour threshold; legacy); returns `diffRatio` and the diff PNG. |
| `web/gates/parity.spec.ts` | Create. Selftest mode (every page vs itself) and legacy mode (`<path>` vs `/_legacy<path>` for `spa: true` routes). |
| `web/gates/lib/allowlist.ts` | Create. Allowlist load/save, key derivation, stale-entry detection, record mode. |
| `web/gates/a11y.spec.ts` | Create. axe-core WCAG 2.1 AA per page + allowlist scope test. |
| `web/gates/a11y-allowlist.json` | Create (recorded once, then shrink-only). |
| `.github/workflows/frontend-gates.yml` | Create. Installs Python + Node toolchains, starts the server, runs both gates, uploads diffs on failure. |
| `scripts/post-edit-quality.sh` | Modify. Add a `*.html` branch under `app/web/templates/` that runs `tests/test_design_system_contract.py`. |
| `.gitignore` | Modify. Ignore `web/gates/output/`. |
| `docs/frontend-gates.md` | Create. How the gates work, how to run them, how to add a mask/skip, the allowlist ratchet. |
| `docs/README.md`, `CONTRIBUTING.md`, `changelog.d/frontend-parity-gates.md` | Modify/Create. Index line, sync-map rows, changelog fragment. |

---

### Task 1: Page manifest generator and freshness test

**Files:**
- Create: `scripts/list_web_routes.py`
- Create: `web/gates/pages.json` (generated by the script)
- Test: `tests/test_web_pages_manifest.py`

**Interfaces:**
- Consumes: `app.main.create_app()`; FastAPI `APIRoute.response_class` (an `HTMLResponse` subclass or a `DefaultPlaceholder` wrapping one), `APIRoute.endpoint.__module__`.
- Produces: `html_page_paths(app) -> list[str]` (sorted), `merged_manifest(current: dict | None, paths: list[str]) -> dict`, `drift(current: dict, paths: list[str]) -> tuple[list[str], list[str]]` (`added`, `removed`), constants `PAGES_JSON: Path`, `DEFAULT_MAX_DIFF_RATIO = 0.001`, `EXCLUDED_PREFIXES = ("/_legacy/",)`, `REDIRECT_ONLY_PATHS = frozenset({"/"})`; CLI `python scripts/list_web_routes.py [--write]`. Manifest shape consumed by Tasks 3–4: `{"viewport": {"width": 1280, "height": 800}, "globalMasks": [str], "pages": [{"path": str, "maxDiffRatio": float, "masks": [str], "skip"?: str, "reason"?: str, "settleMs"?: int, "waitFor"?: str, "legacyWaitFor"?: str, "legacySettleMs"?: int, "seed"?: str}]}`.

- [ ] **Step 1: Write the failing test**

```python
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
# 308 aliases kept for old bookmarks. They have no response_class and render
# nothing; their targets are gated under their own names.
REDIRECT_ONLY_ROUTES = ("/", "/activity-center", "/admin/usage")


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


def test_redirect_only_aliases_are_routes_but_not_pages(routes_mod, shared_app) -> None:
    declared = {getattr(route, "path", None) for route in shared_app.routes}
    pages = set(routes_mod.html_page_paths(shared_app))
    for path in REDIRECT_ONLY_ROUTES:
        assert path in declared, f"{path} no longer exists — drop it from REDIRECT_ONLY_ROUTES"
        assert path not in pages, f"{path} is a redirect-only route; screenshot its target, not the redirect"


def test_root_is_still_a_pure_redirect(shared_app) -> None:
    """``GET /`` is on REDIRECT_ONLY_PATHS because it always answers 302
    (``/login`` or the post-login page) despite ``response_class=HTMLResponse``.
    The day it renders HTML, the allowlist entry must go, or the gate would
    silently stop covering the front door."""
    from fastapi.testclient import TestClient

    response = TestClient(shared_app).get("/", follow_redirects=False)
    assert response.status_code in (302, 303, 307, 308), (
        f"GET / answered {response.status_code}; it is no longer redirect-only — remove '/' from "
        "REDIRECT_ONLY_PATHS in scripts/list_web_routes.py and from REDIRECT_ONLY_ROUTES here"
    )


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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_web_pages_manifest.py -q -p no:randomly`
Expected: FAIL — `FileNotFoundError` for `scripts/list_web_routes.py` (the fixture cannot load it).

- [ ] **Step 3: Write the generator**

```python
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
  visit without fixtures. Redirect-only compatibility routes — a
  ``@router.get`` with no ``response_class`` that returns a 308
  ``RedirectResponse`` to a renamed page (``/activity-center`` →
  ``/admin/activity``, ``/admin/usage`` → ``/admin/telemetry``) — fall out
  of that filter on purpose: they render nothing to compare, their targets
  are in the manifest under their own names, and ``assertLanded`` in
  ``web/gates/lib/render.ts`` would fail them for landing elsewhere anyway.
- ``--write``: merge those paths into ``web/gates/pages.json``, keeping each
  surviving page's tuning (``maxDiffRatio``, ``masks``, ``skip``, ``reason``,
  ``settleMs``, ``waitFor``, ``legacyWaitFor``, ``legacySettleMs``, ``seed``)
  and dropping pages that no longer exist.
- Default mode: report drift and exit 1 so a stale manifest is a visible
  failure, never a silently un-gated page.

Design constraints:
- Filters on the endpoint's module prefix, not on router tags: the data-apps
  web router and the SPA shell router (``app/web/spa.py``, a later plan) are
  ``app.web.*`` too and must be gated the same way.
- ``/_legacy/`` mirrors are excluded — they are the *reference* side of the
  legacy comparison, not pages of their own. A twin therefore NEVER has its
  own ``pages.json`` entry: the legacy test renders it from the canonical
  page's entry through ``legacyEntryOf`` (same masks and tolerance, the
  ``legacyWaitFor``/``legacySettleMs`` overrides applied). Adding one by hand
  fails ``test_manifest_matches_router`` as an entry with no route, so a test
  that wants to prove a twin is covered asserts the CANONICAL path is in the
  manifest and the ``/_legacy`` route is registered on the app — never that
  the twin is in the manifest.
- The ``HTMLResponse`` check keeps the *undeclared* redirect aliases out. A
  route declared ``response_class=HTMLResponse`` that redirects at runtime
  (a feature switch off, no session) IS listed, and the gate's
  ``assertLanded`` is what catches that case — so do not "fix" a redirecting
  page by dropping its ``response_class``.
- ``REDIRECT_ONLY_PATHS`` is the one exception to that rule: ``GET /``
  (``app/web/router.py`` ``index``) is declared ``HTMLResponse`` but *always*
  answers a 302 — ``/login`` without a session, the post-login page with one
  — so it can never land and would fail ``assertLanded`` on every run. It is
  excluded by an explicit allowlist, not by metadata sniffing, and
  ``tests/test_web_pages_manifest.py`` proves it still redirects so the entry
  cannot outlive the behaviour. Add to the allowlist only a route the test
  can prove redirect-only the same way.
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
# Declared ``HTMLResponse`` but never renders — see the module docstring.
REDIRECT_ONLY_PATHS = frozenset({"/"})
# Per-page tuning kept across ``--write`` runs (everything but ``path``).
TUNING_KEYS = ("maxDiffRatio", "masks", "skip", "reason", "settleMs", "waitFor", "legacyWaitFor", "legacySettleMs", "seed")


def html_page_paths(app: Any) -> list[str]:
    """Sorted paths of parameter-free GET routes rendering HTML under ``app.web.*``."""
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute

    paths: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        if "{" in route.path or route.path.startswith(EXCLUDED_PREFIXES) or route.path in REDIRECT_ONLY_PATHS:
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
        kept = {k: v for k, v in existing.get(path, {}).items() if k in TUNING_KEYS}
        entry = {**_default_entry(path), **kept, "path": path}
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
```

- [ ] **Step 4: Generate the manifest and inspect it**

Run:
```bash
source .venv/bin/activate && .venv/bin/python scripts/list_web_routes.py --write && .venv/bin/python -c "import json; d=json.load(open('web/gates/pages.json')); print(len(d['pages'])); print([p['path'] for p in d['pages']][:20])"
```
Expected: `wrote N pages to web/gates/pages.json` with N in the tens (the web router declares ~134 GET routes, roughly half of them parameter-free HTML). Confirm `/home`, `/login`, `/admin/knowledge-digests` are present and that no path contains `{` or starts with `/api/`. If `/api/…` paths appear, the module filter is wrong — fix the filter, do not hand-edit the JSON.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_web_pages_manifest.py -q -p no:randomly`
Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add scripts/list_web_routes.py web/gates/pages.json tests/test_web_pages_manifest.py
git commit -m "feat(web): page manifest generator for the frontend gates"
```

---

### Task 2: Frontend package, Playwright config, dev-mode server script

**Files:**
- Create: `web/package.json`, `web/pnpm-lock.yaml` (generated), `web/tsconfig.json`, `web/.gitignore`
- Create: `web/playwright.config.ts`
- Create: `web/gates/serve.sh`
- Modify: `.gitignore` (add `web/gates/output/`)

**Interfaces:**
- Consumes: `LOCAL_DEV_MODE=1` (`app/auth/dependencies.py::is_local_dev_mode`); the off-by-default page switches the web router redirects to `/` when unset — `AGNES_KNOWLEDGE_DIGESTS_ENABLED`, `AGNES_NEWS_ENABLED`, `AGNES_STUDIO_ENABLED`, `AGNES_AGENT_PROFILES_ENABLED`, `AGNES_MCP_CONNECTOR_UI_ENABLED` (all resolved through `app/instance_config.py::feature_enabled`, env var first); `GET /api/health` (`app/api/health.py`).
- Produces: `pnpm gates`, `pnpm gates:parity`, `pnpm gates:a11y`, `pnpm gates:record-a11y`, `pnpm typecheck`; `web/gates/serve.sh start|stop|url`; env `AGNES_GATES_PORT` (default `8000`; both `serve.sh` and the Playwright config read it, so one variable moves both sides) and `AGNES_GATES_BASE_URL` (overrides the whole base URL, for a server started some other way); output under `web/gates/output/` (`uvicorn.log`, `uvicorn.pid`, `data/`, `test-results/`, `report/`, `diffs/`).

- [ ] **Step 1: Create the package**

`web/package.json`:
```json
{
  "name": "@agnes/web",
  "private": true,
  "version": "0.0.0",
  "type": "module",
  "packageManager": "pnpm@11.9.0",
  "engines": { "node": ">=22" },
  "scripts": {
    "gates": "playwright test",
    "gates:parity": "playwright test parity",
    "gates:a11y": "playwright test a11y",
    "gates:record-a11y": "AGNES_A11Y_RECORD=1 playwright test a11y",
    "typecheck": "tsc --noEmit"
  },
  "devDependencies": {
    "@axe-core/playwright": "^4.10.0",
    "@playwright/test": "^1.54.0",
    "@types/node": "^22.0.0",
    "@types/pngjs": "^6.0.5",
    "pixelmatch": "^7.1.0",
    "pngjs": "^7.0.0",
    "typescript": "^5.9.0"
  }
}
```

`web/tsconfig.json`:
```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "resolveJsonModule": true,
    "esModuleInterop": true,
    "skipLibCheck": true,
    "types": ["node"],
    "noEmit": true
  },
  "include": ["gates/**/*.ts", "playwright.config.ts"]
}
```

`web/.gitignore`:
```
node_modules/
gates/output/
```

Append to the repo `.gitignore` (after the `# Node.js` block):
```
# Frontend gate run artifacts (screenshots, diffs, the dev-mode server's data dir)
web/gates/output/
```

- [ ] **Step 2: Install and resolve the lockfile**

Run:
```bash
cd web && corepack enable && corepack prepare pnpm@11.9.0 --activate && pnpm install && pnpm exec playwright install chromium && cd ..
```
Expected: `web/pnpm-lock.yaml` created; Chromium downloaded. If `corepack` is unavailable, `npm i -g pnpm@11.9.0` is the fallback — the `packageManager` field still pins the version CI uses.

- [ ] **Step 3: Write the Playwright config**

`web/playwright.config.ts`:
```ts
import { defineConfig } from '@playwright/test';

// The deterministic rendering contract every gate relies on. Change a value
// here and every baseline in gates/ changes with it — so do not.
export const GATE_CLOCK = new Date('2026-01-01T12:00:00Z');
export const BASE_URL =
  process.env.AGNES_GATES_BASE_URL ?? `http://127.0.0.1:${process.env.AGNES_GATES_PORT ?? '8000'}`;

export default defineConfig({
  testDir: './gates',
  testMatch: /.*\.spec\.ts/,
  fullyParallel: true,
  retries: 0,
  workers: process.env.CI ? 2 : 4,
  timeout: 60_000,
  outputDir: './gates/output/test-results',
  reporter: [['list'], ['html', { open: 'never', outputFolder: './gates/output/report' }]],
  use: {
    baseURL: BASE_URL,
    browserName: 'chromium',
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1,
    reducedMotion: 'reduce',
    colorScheme: 'light',
    locale: 'en-US',
    timezoneId: 'UTC',
    ignoreHTTPSErrors: false,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium' }],
});
```

- [ ] **Step 4: Write the server script**

`web/gates/serve.sh`:
```bash
#!/usr/bin/env bash
# Start / stop the dev-mode Agnes server the frontend gates run against.
#
#   web/gates/serve.sh start   # LOCAL_DEV_MODE=1 uvicorn on :8000, waits for /api/health
#   web/gates/serve.sh stop
#   web/gates/serve.sh url     # prints the base URL the gates should use
#
# LOCAL_DEV_MODE seeds the dev user as an admin at startup, so every admin page
# renders without minting a cookie. A fresh DATA_DIR per start keeps the two
# sides of a comparison in the same (empty) state. Prefers .venv/bin/uvicorn;
# falls back to the uvicorn on PATH (CI installs into the system interpreter).
#
# Every off-by-default PAGE switch is turned on: with a switch off the router
# answers its pages with a 302 to `/`, Playwright follows it, and the gate
# would audit the home page under the gated route's name. `assertLanded`
# (lib/render.ts) fails on any such redirect, so a new switch shows up here as
# a red gate naming the route — add the variable below, or `skip` the page
# with a reason (a Postgres-only page on this DuckDB-backed server, say).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$ROOT/web/gates/output"
PORT="${AGNES_GATES_PORT:-8000}"
PIDFILE="$OUT/uvicorn.pid"
LOG="$OUT/uvicorn.log"
DATA="${AGNES_GATES_DATA_DIR:-$OUT/data}"

if [ -x "$ROOT/.venv/bin/uvicorn" ]; then UVICORN="$ROOT/.venv/bin/uvicorn"; else UVICORN="uvicorn"; fi

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

case "${1:-}" in
  start)
    if running; then echo "gates server already running (pid $(cat "$PIDFILE"))"; exit 0; fi
    rm -rf "$DATA"; mkdir -p "$OUT" "$DATA"
    (
      cd "$ROOT"
      LOCAL_DEV_MODE=1 TESTING=1 \
      AGNES_KNOWLEDGE_DIGESTS_ENABLED=1 AGNES_NEWS_ENABLED=1 AGNES_STUDIO_ENABLED=1 \
      AGNES_AGENT_PROFILES_ENABLED=1 AGNES_MCP_CONNECTOR_UI_ENABLED=1 \
      JWT_SECRET_KEY="${JWT_SECRET_KEY:-$(openssl rand -hex 32)}" DATA_DIR="$DATA" \
      nohup "$UVICORN" app.main:app --host 127.0.0.1 --port "$PORT" >"$LOG" 2>&1 &
      echo $! >"$PIDFILE"
    )
    for _ in $(seq 1 90); do
      if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
        echo "gates server ready on http://127.0.0.1:$PORT"; exit 0
      fi
      sleep 1
    done
    echo "gates server did not become healthy in 90s; tail of $LOG:" >&2
    tail -40 "$LOG" >&2 || true
    exit 1 ;;
  stop)
    if running; then kill "$(cat "$PIDFILE")"; echo "stopped"; fi
    rm -f "$PIDFILE" ;;
  url)
    echo "http://127.0.0.1:$PORT" ;;
  *)
    echo "usage: $0 start|stop|url" >&2; exit 2 ;;
esac
```

Run: `chmod +x web/gates/serve.sh`

- [ ] **Step 5: Verify the toolchain end to end**

Run:
```bash
source .venv/bin/activate && web/gates/serve.sh start && curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/admin/knowledge-digests && curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/home && web/gates/serve.sh stop && pnpm --dir web typecheck
```
Expected: `gates server ready …`, `200`, `200` (an admin page and the home page render for the dev user with no cookie — that is the whole authentication story), `stopped`, and `tsc` exits 0 with no output. If `/admin/knowledge-digests` answers `302`, `AGNES_KNOWLEDGE_DIGESTS_ENABLED` did not reach the process — check `web/gates/output/uvicorn.log`.

- [ ] **Step 6: Commit**

```bash
git add web/package.json web/pnpm-lock.yaml web/tsconfig.json web/.gitignore web/playwright.config.ts web/gates/serve.sh .gitignore
git commit -m "chore(web): frontend gate package, Playwright rendering contract, dev-mode server script"
```

---

### Task 3: Parity gate (selftest and legacy modes)

**Files:**
- Create: `web/gates/lib/manifest.ts`, `web/gates/lib/render.ts`, `web/gates/lib/compare.ts`
- Create: `web/gates/parity.spec.ts`
- Modify: `web/gates/pages.json` (masks / skips found by the first selftest run, each with a `reason`)

**Interfaces:**
- Consumes: `web/gates/pages.json` (Task 1 shape); `web/spa-routes.json` **if present** — `{ "routes": [ { "path": string, "spa": boolean, "legacy"?: boolean, … } ] }`; only `path`, `spa` and `legacy` are read here. The SPA plan creates the file and the `/_legacy<path>` mirror.
- Produces: `loadManifest(): Manifest`, `loadSpaRoutes(): SpaRoute[]` (empty when the file is absent), `installClock(page, entry, manifest)` (idempotent per page: Playwright installs a clock only once), `applyMasks(page, entry, manifest)` (idempotent; parity only — never before axe), `preparePage(page, entry, manifest)` (both), `settle(page, entry)`, `capture(page): Promise<Buffer>`, `assertLanded(page)`, `comparePng(a: Buffer, b: Buffer, mode: CompareMode = 'perceptual'): { diffRatio: number; diff: Buffer; width: number; height: number; sizeMismatch: boolean }` with `type CompareMode = 'exact' | 'perceptual'`, `runSeed(page, entry, manifest)` (calls `installClock` first, then the seed); optional per-page seed modules at `web/gates/seed/<name>.ts` exporting `seed(page: Page): Promise<void>` — run on a prepared page in the dev-mode session, seeding via `page.request` or `page.goto` — referenced as `"seed": "<name>"`.

- [ ] **Step 1: Write the manifest loader**

`web/gates/lib/manifest.ts`:
```ts
import { readFileSync, existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
export const WEB_DIR = resolve(HERE, '..', '..');
export const PAGES_JSON = resolve(WEB_DIR, 'gates', 'pages.json');
export const SPA_ROUTES_JSON = resolve(WEB_DIR, 'spa-routes.json');
export const OUTPUT_DIR = resolve(WEB_DIR, 'gates', 'output');

export interface PageEntry {
  path: string;
  /** Tolerance for the LEGACY comparison only. The selftest uses SELFTEST_MAX_DIFF_RATIO (0). */
  maxDiffRatio: number;
  masks: string[];
  skip?: string;
  reason?: string;
  settleMs?: number;
  waitFor?: string;
  /** Overrides for the /_legacy twin when its "filled" selector differs from the React one. */
  legacyWaitFor?: string;
  legacySettleMs?: number;
  seed?: string;
}

/** The entry to render the Jinja twin with: same tuning, legacy wait overrides applied. */
export function legacyEntryOf(entry: PageEntry): PageEntry {
  return {
    ...entry,
    waitFor: entry.legacyWaitFor ?? entry.waitFor,
    settleMs: entry.legacySettleMs ?? entry.settleMs,
  };
}

export interface Manifest {
  viewport: { width: number; height: number };
  globalMasks: string[];
  pages: PageEntry[];
}

export interface SpaRoute {
  path: string;
  spa: boolean;
  /**
   * Absent means true. `false` marks a page BUILT in React that never had a
   * Jinja rendering — there is no `/_legacy` twin to compare it against, so it
   * is gated by the selftest and a11y but not by the legacy parity test. Plan C
   * writes the field; a route list from before it simply omits it.
   */
  legacy?: boolean;
}

export function loadManifest(): Manifest {
  return JSON.parse(readFileSync(PAGES_JSON, 'utf8')) as Manifest;
}

/** Routes the SPA plan has flipped to React. Empty until web/spa-routes.json exists. */
export function loadSpaRoutes(): SpaRoute[] {
  if (!existsSync(SPA_ROUTES_JSON)) return [];
  const parsed = JSON.parse(readFileSync(SPA_ROUTES_JSON, 'utf8')) as { routes?: SpaRoute[] };
  return (parsed.routes ?? []).map((r) => ({
    path: r.path,
    spa: Boolean(r.spa),
    legacy: r.legacy !== false,
  }));
}

export function slugForPath(path: string): string {
  return path === '/' ? 'root' : path.replace(/^\//, '').replace(/[^a-zA-Z0-9]+/g, '-');
}
```

- [ ] **Step 2: Write the render helpers**

`web/gates/lib/render.ts`:
```ts
import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { GATE_CLOCK } from '../../playwright.config';
import type { Manifest, PageEntry } from './manifest';

const DEFAULT_SETTLE_MS = 300;

/** Pages already carrying the fixed clock. Playwright installs a clock into a page ONCE — a second
 *  `page.clock.install` on the same page throws — and both `selftest` and `legacy` render twice on
 *  one page, so `installClock` must be a no-op the second time. */
const clocked = new WeakSet<Page>();
/** Pages already carrying the mask stylesheet hook — tracked apart from the clock so the a11y gate
 *  can take the clock without the masks. */
const masked = new WeakSet<Page>();

/** Install the fixed clock before the FIRST navigation on a page; a no-op on every later call. */
export async function installClock(page: Page, _entry: PageEntry, _manifest: Manifest): Promise<void> {
  if (clocked.has(page)) return;
  clocked.add(page);
  await page.clock.install({ time: GATE_CLOCK });
}

/** Hide the masked regions (global + per-page selectors) on every navigation of this page.
 *  PARITY ONLY: `visibility:hidden` removes a region from the accessibility tree, so masking before
 *  axe would silently drop it from the audit — the a11y gate calls `installClock`, never this. */
export async function applyMasks(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  if (masked.has(page)) return;
  masked.add(page);
  const masks = [...manifest.globalMasks, ...entry.masks];
  if (masks.length > 0) {
    // visibility (not display) keeps the layout the masked element occupies.
    await page.addInitScript((selectors: string) => {
      document.addEventListener('DOMContentLoaded', () => {
        const style = document.createElement('style');
        style.setAttribute('data-gate-mask', '');
        style.textContent = `${selectors}{visibility:hidden !important}`;
        document.head.appendChild(style);
      });
    }, masks.join(','));
  }
}

/** The parity gate's preparation: clock + masks, both idempotent per page (both renders of a
 *  comparison share one page, and they share one `entry`, so the masks are the same too). */
export async function preparePage(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  await installClock(page, entry, manifest);
  await applyMasks(page, entry, manifest);
}

/** Fail loudly when the page under test is not the page that was requested. Playwright follows
 *  redirects silently, so without this a `/login` redirect (dev-mode auth did not take) would make
 *  every page "match" the login form, and a `/` redirect (a feature switch off, a Postgres-only page
 *  on the DuckDB dev server) would audit the HOME page under the gated route's name. A page that
 *  legitimately cannot render here carries a `skip` with a reason; nothing is audited by proxy. */
export async function assertLanded(page: Page, requested: string): Promise<void> {
  const url = new URL(page.url());
  expect(url.pathname, `${requested} redirected to the login page — is LOCAL_DEV_MODE=1 set on the server?`)
    .not.toBe('/login');
  expect(
    url.pathname,
    `${requested} redirected to ${url.pathname} — enable its feature switch in web/gates/serve.sh or give it a "skip" with a reason in pages.json`,
  ).toBe(requested);
}

/** Wait for fonts, an optional page-specific selector, then a short settle for fetch-populated tables. */
export async function settle(page: Page, entry: PageEntry): Promise<void> {
  await page.waitForLoadState('load');
  await page.evaluate(() => (document as Document & { fonts: FontFaceSet }).fonts.ready);
  if (entry.waitFor) await page.locator(entry.waitFor).first().waitFor({ state: 'visible' });
  await page.waitForTimeout(entry.settleMs ?? DEFAULT_SETTLE_MS);
}

export async function capture(page: Page): Promise<Buffer> {
  return page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css' });
}

/** Run the page's optional seed module (web/gates/seed/<name>.ts) once, before the first capture.
 *  The fixed clock is installed FIRST (idempotent, so renderOnce's later `preparePage` only adds the
 *  masks — the a11y gate, which never masks, installs the same clock and nothing more), which gives
 *  `seed(page)` a fixed, deterministic contract: it runs in the dev-mode session under the gate clock. Seed through `page.request` (API calls share the browser context's cookies) or `page.goto`
 *  (UI-driven seeding) — either way the later renderOnce sees the data. */
export async function runSeed(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  if (!entry.seed) return;
  await installClock(page, entry, manifest);
  const mod = (await import(`../seed/${entry.seed}.ts`)) as { seed: (page: Page) => Promise<void> };
  await mod.seed(page);
}

export async function renderOnce(page: Page, path: string, entry: PageEntry, manifest: Manifest): Promise<Buffer> {
  await preparePage(page, entry, manifest);
  const response = await page.goto(path, { waitUntil: 'load' });
  expect(response, `${path}: no response`).not.toBeNull();
  await assertLanded(page, path);
  expect(response!.status(), `${path}: unexpected status`).toBeLessThan(400);
  await settle(page, entry);
  return capture(page);
}
```

- [ ] **Step 3: Write the comparer**

`web/gates/lib/compare.ts`:
```ts
import pixelmatch from 'pixelmatch';
import { PNG } from 'pngjs';

export interface CompareResult {
  diffRatio: number;
  diff: Buffer;
  width: number;
  height: number;
  sizeMismatch: boolean;
}

/**
 * `'exact'` counts every pixel whose RGBA differs at all (`threshold: 0`, anti-aliased
 * pixels included) — the selftest's mode, because two renders of one page must be
 * byte-identical and pixelmatch's perceptual filters would otherwise hide a one-pixel
 * text-edge change behind a diffRatio of 0. `'perceptual'` keeps pixelmatch's defaults
 * (`threshold: 0.1`, anti-aliasing ignored) for the React-vs-Jinja comparison, where
 * sub-pixel rendering noise between two different DOMs is tolerated by `maxDiffRatio`.
 */
export type CompareMode = 'exact' | 'perceptual';

const PIXELMATCH_OPTIONS: Record<CompareMode, { threshold: number; includeAA: boolean }> = {
  exact: { threshold: 0, includeAA: true },
  perceptual: { threshold: 0.1, includeAA: false },
};

const PAD = { r: 255, g: 0, b: 255, a: 255 }; // magenta: "this side had no pixels here"

function padTo(src: PNG, width: number, height: number): PNG {
  if (src.width === width && src.height === height) return src;
  const out = new PNG({ width, height });
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const o = (y * width + x) * 4;
      if (x < src.width && y < src.height) {
        const i = (y * src.width + x) * 4;
        out.data[o] = src.data[i]!;
        out.data[o + 1] = src.data[i + 1]!;
        out.data[o + 2] = src.data[i + 2]!;
        out.data[o + 3] = src.data[i + 3]!;
      } else {
        out.data[o] = PAD.r; out.data[o + 1] = PAD.g; out.data[o + 2] = PAD.b; out.data[o + 3] = PAD.a;
      }
    }
  }
  return out;
}

/** Pixel diff of two PNG buffers. Different sizes are padded so the delta is visible, never hidden. */
export function comparePng(a: Buffer, b: Buffer, mode: CompareMode = 'perceptual'): CompareResult {
  const pa = PNG.sync.read(a);
  const pb = PNG.sync.read(b);
  const width = Math.max(pa.width, pb.width);
  const height = Math.max(pa.height, pb.height);
  const sizeMismatch = pa.width !== pb.width || pa.height !== pb.height;
  const A = padTo(pa, width, height);
  const B = padTo(pb, width, height);
  const diff = new PNG({ width, height });
  const differing = pixelmatch(A.data, B.data, diff.data, width, height, PIXELMATCH_OPTIONS[mode]);
  return { diffRatio: differing / (width * height), diff: PNG.sync.write(diff), width, height, sizeMismatch };
}
```

- [ ] **Step 4: Write the parity spec**

`web/gates/parity.spec.ts`:
```ts
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from '@playwright/test';
import { PNG } from 'pngjs';
import { loadManifest, loadSpaRoutes, slugForPath, OUTPUT_DIR } from './lib/manifest';
import { legacyEntryOf, renderOnce, runSeed } from './lib/render';
import { comparePng } from './lib/compare';

const manifest = loadManifest();
const DIFFS = resolve(OUTPUT_DIR, 'diffs');
mkdirSync(DIFFS, { recursive: true });

function saveTriplet(slug: string, a: Buffer, b: Buffer, diff: Buffer): string {
  writeFileSync(resolve(DIFFS, `${slug}.a.png`), a);
  writeFileSync(resolve(DIFFS, `${slug}.b.png`), b);
  writeFileSync(resolve(DIFFS, `${slug}.diff.png`), diff);
  return resolve(DIFFS, `${slug}.diff.png`);
}

test.describe('parity: compare pipeline', () => {
  test('a deliberately altered render is reported as different', async ({ page }) => {
    const entry = manifest.pages.find((p) => !p.skip);
    test.skip(!entry, 'no un-skipped page in pages.json');
    const a = await renderOnce(page, entry!.path, entry!, manifest);
    await page.addStyleTag({ content: 'body::after{content:"";position:fixed;inset:0 auto auto 0;width:200px;height:200px;background:#000}' });
    const b = await page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css' });
    const result = comparePng(a, b);
    expect(result.diffRatio).toBeGreaterThan(0.005);
  });

  test('exact mode counts a one-pixel colour change that perceptual mode filters', () => {
    // A 4×4 opaque grey square; one pixel nudged by a delta below pixelmatch's 0.1 threshold.
    const make = (nudge: number): Buffer => {
      const png = new PNG({ width: 4, height: 4 });
      png.data.fill(128);
      for (let i = 3; i < png.data.length; i += 4) png.data[i] = 255;
      png.data[0] = 128 + nudge;
      return PNG.sync.write(png);
    };
    const a = make(0);
    const b = make(2);
    expect(comparePng(a, b, 'perceptual').diffRatio).toBe(0);
    expect(comparePng(a, b, 'exact').diffRatio).toBe(1 / 16);
    expect(comparePng(a, a, 'exact').diffRatio).toBe(0);
  });
});

/**
 * The selftest never reads `maxDiffRatio`: 0.001 of a 1280×800 capture is ~1,024
 * pixels, enough for a timestamp to slip through and make the legacy comparison
 * flaky later. Two renders of one page are identical or a live element is masked.
 * It also compares in `'exact'` mode — a zero limit on pixelmatch's perceptual count
 * would still let a one-pixel text-edge change through as ratio 0.
 */
const SELFTEST_MAX_DIFF_RATIO = 0;

test.describe('parity: selftest (each page against itself)', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path} renders deterministically`, async ({ page }) => {
      test.skip(Boolean(entry.skip), entry.skip);
      await runSeed(page, entry, manifest);
      const first = await renderOnce(page, entry.path, entry, manifest);
      const second = await renderOnce(page, entry.path, entry, manifest);
      const result = comparePng(first, second, 'exact');
      const slug = `selftest-${slugForPath(entry.path)}`;
      if (result.diffRatio > SELFTEST_MAX_DIFF_RATIO || result.sizeMismatch) {
        const where = saveTriplet(slug, first, second, result.diff);
        expect(result.sizeMismatch, `${entry.path}: page size differs between two renders — see ${where}`).toBe(false);
        expect(result.diffRatio, `${entry.path}: two renders differ (ratio ${result.diffRatio.toFixed(5)} > ${SELFTEST_MAX_DIFF_RATIO}) — see ${where}; add a 'masks' entry with a 'reason' for the live element; maxDiffRatio applies only to the legacy comparison`).toBeLessThanOrEqual(SELFTEST_MAX_DIFF_RATIO);
      }
    });
  }
});

test.describe('parity: legacy (React page against its Jinja mirror)', () => {
  // `legacy: false` is a page built in React with no Jinja twin: there is no
  // /_legacy route to request, so including it here would fail the gate on a
  // 404 rather than on a difference. Its selftest and a11y runs are unaffected.
  const pairs = loadSpaRoutes().filter((r) => r.spa && r.legacy !== false);
  test.skip(pairs.length === 0, 'no migrated spa:true route in web/spa-routes.json yet — nothing has been flipped from a Jinja page');
  for (const route of pairs) {
    const entry = manifest.pages.find((p) => p.path === route.path);
    test(`${route.path} matches /_legacy${route.path}`, async ({ page }) => {
      expect(entry, `${route.path} is spa:true but not in web/gates/pages.json — run scripts/list_web_routes.py --write`).toBeDefined();
      test.skip(Boolean(entry!.skip), entry!.skip);
      await runSeed(page, entry!, manifest);
      const react = await renderOnce(page, route.path, entry!, manifest);
      const legacy = await renderOnce(page, `/_legacy${route.path}`, legacyEntryOf(entry!), manifest);
      const result = comparePng(react, legacy);
      const slug = `legacy-${slugForPath(route.path)}`;
      const where = saveTriplet(slug, react, legacy, result.diff);
      expect(result.sizeMismatch, `${route.path}: React and Jinja pages differ in size — see ${where}`).toBe(false);
      expect(result.diffRatio, `${route.path}: React render differs from the Jinja page (ratio ${result.diffRatio.toFixed(5)} > ${entry!.maxDiffRatio}) — see ${where}`).toBeLessThanOrEqual(entry!.maxDiffRatio);
    });
  }
});
```

- [ ] **Step 5: Typecheck, then run the selftest against the dev-mode server**

Run:
```bash
source .venv/bin/activate && pnpm --dir web typecheck && web/gates/serve.sh start && (cd web && pnpm gates:parity; echo "exit=$?") ; web/gates/serve.sh stop
```
Expected on the first run: the compare-pipeline tests pass; most selftests pass with ratio 0; a handful fail (the selftest compares in `'exact'` mode and tolerates no unmasked pixel — `maxDiffRatio` is not consulted). For each failure open `web/gates/output/diffs/selftest-<slug>.diff.png` and classify:

| What differs | Fix in `web/gates/pages.json` |
|---|---|
| A relative timestamp, a live counter, a randomly ordered list | `"masks": ["<selector>"], "reason": "<what it is>"` — the narrowest selector that covers it |
| A table that is filled by `fetch` after load and was not there yet | `"waitFor": "<selector of the filled state>"` or `"settleMs": 1000`, with `"reason"` |
| The legacy parity test times out waiting for `waitFor`, or the Jinja twin is captured half-loaded | the React page and its Jinja twin fill different selectors: add `"legacyWaitFor": "<selector on the Jinja page>"` (and `"legacySettleMs"` if needed) — `legacyEntryOf` applies them to the `/_legacy` render only; a `waitFor` that exists in both twins needs no override |
| A page that redirects (`assertLanded` names the target, usually `/`) | a feature switch is off: add its `AGNES_*_ENABLED=1` to `web/gates/serve.sh`; or the page cannot render on this server (Postgres-only, needs an external service): `"skip": "<why, and what would unblock it>"`. Never let the gate audit the redirect target under this route's name |
| A page that cannot render without data or an external service in dev mode | `"skip": "<why, and what would unblock it>"` |
| A legacy alias such as `/activity-center` or `/admin/usage` is not in the manifest | expected — a redirect-only route (no `response_class`, 308 to the renamed page) is not a page; its target is gated under its own name. Never add the alias by hand |

`maxDiffRatio` cannot make a selftest pass — the selftest's tolerance is a fixed `SELFTEST_MAX_DIFF_RATIO = 0` and the field is read only by the legacy comparison. Two renders of the same page are supposed to be identical; a residual difference is a live element, and the mask names it.

Re-run until green. Then run the manifest test again — it enforces that each mask/skip carries a reason:
```bash
.venv/bin/pytest tests/test_web_pages_manifest.py -q -p no:randomly
```

- [ ] **Step 6: Commit**

```bash
git add web/gates/lib/manifest.ts web/gates/lib/render.ts web/gates/lib/compare.ts web/gates/parity.spec.ts web/gates/pages.json
git commit -m "feat(web): pixel parity gate — selftest mode now, legacy mode once a route flips to React"
```

---

### Task 4: Accessibility gate with a shrink-only allowlist

**Files:**
- Create: `web/gates/lib/allowlist.ts`
- Create: `web/gates/a11y.spec.ts`
- Create: `web/gates/a11y-allowlist.json` (recorded by the first run)

**Interfaces:**
- Consumes: `loadManifest`, `installClock` (never `preparePage` — its masks would hide regions from axe), `settle`, `assertLanded` (Task 3); axe results (`@axe-core/playwright` `AxeBuilder`).
- Produces: `A11Y_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']`, `loadAllowlist(): Allowlist`, `saveAllowlist(list)`, `violationKeys(results): ViolationKey[]` (`{ id, target, help }`), `keyOf(v): string` (`"<id>::<target>"`); file shape `{ "pages": { "<path>": [ { "id": string, "target": string, "reason": string } ] } }`; env `AGNES_A11Y_RECORD=1` rewrites the allowlist from the current findings instead of asserting.

- [ ] **Step 1: Write the allowlist helpers**

`web/gates/lib/allowlist.ts`:
```ts
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { AxeResults } from 'axe-core';
import { WEB_DIR } from './manifest';

export const ALLOWLIST_JSON = resolve(WEB_DIR, 'gates', 'a11y-allowlist.json');
export const A11Y_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
export const RECORD = process.env.AGNES_A11Y_RECORD === '1';

export interface AllowEntry { id: string; target: string; reason: string }
export interface Allowlist { pages: Record<string, AllowEntry[]> }
export interface ViolationKey { id: string; target: string; help: string; impact: string }

export function loadAllowlist(): Allowlist {
  if (!existsSync(ALLOWLIST_JSON)) return { pages: {} };
  return JSON.parse(readFileSync(ALLOWLIST_JSON, 'utf8')) as Allowlist;
}

export function saveAllowlist(list: Allowlist): void {
  const sorted: Allowlist = { pages: {} };
  for (const path of Object.keys(list.pages).sort()) {
    const entries = list.pages[path] ?? [];
    if (entries.length === 0) continue;
    sorted.pages[path] = [...entries].sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
  }
  writeFileSync(ALLOWLIST_JSON, JSON.stringify(sorted, null, 2) + '\n');
}

export function keyOf(v: { id: string; target: string }): string {
  return `${v.id}::${v.target}`;
}

/** One key per (rule, node) so an allowlist entry pins a single element, not a whole rule. */
export function violationKeys(results: AxeResults): ViolationKey[] {
  const keys: ViolationKey[] = [];
  for (const v of results.violations) {
    for (const node of v.nodes) {
      const target = node.target.map((t) => (Array.isArray(t) ? t.join(' >>> ') : String(t))).join(' ');
      keys.push({ id: v.id, target, help: v.help, impact: v.impact ?? 'unknown' });
    }
  }
  return keys.sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
}

export const RECORDED_REASON =
  'baseline: recorded before the gate existed — fix the finding or replace this text with the real reason when touching the page';
```

- [ ] **Step 2: Write the a11y spec**

`web/gates/a11y.spec.ts`:
```ts
import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { loadManifest } from './lib/manifest';
import { installClock, settle, assertLanded, runSeed } from './lib/render';
import {
  A11Y_TAGS, RECORD, RECORDED_REASON, keyOf, loadAllowlist, saveAllowlist, violationKeys,
} from './lib/allowlist';

const manifest = loadManifest();
const allowlist = loadAllowlist();
const recorded: Record<string, { id: string; target: string; reason: string }[]> = {};

test.describe.configure({ mode: RECORD ? 'serial' : 'parallel' });

test.describe('a11y: WCAG 2.1 AA per page', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path}`, async ({ page }) => {
      test.skip(Boolean(entry.skip), entry.skip);
      await runSeed(page, entry, manifest);
      // Clock only — never `preparePage`: its masks set `visibility:hidden`, which removes the masked
      // regions from the accessibility tree and would silently exclude them from the axe audit.
      await installClock(page, entry, manifest);
      await page.goto(entry.path, { waitUntil: 'load' });
      await assertLanded(page, entry.path);
      await settle(page, entry);

      const results = await new AxeBuilder({ page }).withTags(A11Y_TAGS).analyze();
      const found = violationKeys(results);
      const allowed = allowlist.pages[entry.path] ?? [];

      if (RECORD) {
        recorded[entry.path] = found.map((v) => ({
          id: v.id,
          target: v.target,
          reason: allowed.find((a) => keyOf(a) === keyOf(v))?.reason ?? RECORDED_REASON,
        }));
        return;
      }

      const allowedKeys = new Set(allowed.map(keyOf));
      const foundKeys = new Set(found.map(keyOf));
      const unexpected = found.filter((v) => !allowedKeys.has(keyOf(v)));
      const stale = allowed.filter((a) => !foundKeys.has(keyOf(a)));

      expect(unexpected.map((v) => `${v.impact} ${v.id} @ ${v.target}: ${v.help}`),
        `${entry.path}: new accessibility violations — fix them; the allowlist only shrinks`).toEqual([]);
      expect(stale.map(keyOf),
        `${entry.path}: allowlist entries that no longer fire — remove them from web/gates/a11y-allowlist.json`).toEqual([]);
    });
  }
});

test('a11y: allowlist only names audited pages in the manifest', () => {
  const known = new Map(manifest.pages.map((p) => [p.path, p]));
  const orphans = Object.keys(allowlist.pages).filter((p) => !known.has(p));
  expect(orphans, 'allowlist pages with no manifest entry — remove them').toEqual([]);
  // A skipped page never reaches the per-page test above, so its entries are never checked
  // against a live violation and would outlive the fix. Drop them with the skip; re-record
  // (`AGNES_A11Y_RECORD=1`) when the skip is lifted.
  const skipped = Object.keys(allowlist.pages).filter((p) => Boolean(known.get(p)?.skip));
  expect(skipped, 'allowlist pages whose manifest entry is skipped — remove them until the skip is lifted').toEqual([]);
});

test.afterAll(() => {
  if (!RECORD) return;
  saveAllowlist({ pages: { ...allowlist.pages, ...recorded } });
  // eslint-disable-next-line no-console
  console.log(`recorded a11y baseline for ${Object.keys(recorded).length} pages → web/gates/a11y-allowlist.json`);
});
```

- [ ] **Step 3: Typecheck**

Run: `pnpm --dir web typecheck`
Expected: exit 0. If `axe-core` types are not found, add `"axe-core": "^4.10.0"` to `devDependencies` (it is a dependency of `@axe-core/playwright`, but the type import needs it resolvable) and `pnpm install` again.

- [ ] **Step 4: Record the baseline, review it, then run the gate for real**

Run:
```bash
source .venv/bin/activate && web/gates/serve.sh start && (cd web && pnpm gates:record-a11y); (cd web && pnpm gates:a11y; echo "exit=$?"); web/gates/serve.sh stop
```
Expected: the record run writes `web/gates/a11y-allowlist.json` and passes; the second run passes with zero unexpected and zero stale entries. Then open the allowlist and read it once:
- Count entries per rule: `node -e "const a=require('./web/gates/a11y-allowlist.json');const c={};for(const es of Object.values(a.pages))for(const e of es)c[e.id]=(c[e.id]??0)+1;console.log(c)"`.
- The default (paper) primary colour on white sits at roughly 4.10:1, so `color-contrast` findings on primary buttons and links are expected on almost every page — that is Plan A's brand-contrast concern (`check_brand_contrast`), not this plan's. Leave them recorded.
- Any finding that is a one-line template fix (a missing `alt`, a form control without a label, a duplicate `id`) — **fix it now** in the template, re-record, and the entry disappears. The recorded baseline is the ratchet's starting point, not a backlog.

- [ ] **Step 5: Commit**

```bash
git add web/gates/lib/allowlist.ts web/gates/a11y.spec.ts web/gates/a11y-allowlist.json
git commit -m "feat(web): accessibility gate (axe WCAG 2.1 AA) with a shrink-only allowlist"
```
(If Step 4 fixed templates, add those under `app/web/templates/` to the same commit.)

---

### Task 5: CI workflow

**Files:**
- Create: `.github/workflows/frontend-gates.yml`

**Interfaces:**
- Consumes: `scripts/ci/install-from-lock.sh dev server extraction` (the same install `ci.yml`'s `test-shard` uses — it puts `uvicorn` on PATH), `web/gates/serve.sh`, `pnpm gates`.
- Produces: a `frontend-gates` check on pull requests and `main`; artifact `frontend-gates-output` (diffs, report, `uvicorn.log`) on failure.

- [ ] **Step 1: Write the workflow**

```yaml
name: Frontend gates

# Pixel parity + accessibility gates for the web UI (web/gates/). They run
# against a plain dev-mode uvicorn (LOCAL_DEV_MODE=1 seeds an admin), so no
# Docker, no secrets. Not yet in the required-checks set: a repository admin
# adds "frontend-gates" to the ruleset once it has been green for a few days.
on:
  pull_request:
    branches: [main, integration]
  push:
    branches: [main]
  workflow_dispatch:

concurrency:
  group: frontend-gates-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  frontend-gates:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    defaults:
      run:
        shell: bash
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

      - uses: actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97 # v7.0.0
        with:
          python-version: "3.13"

      - name: Install uv
        uses: astral-sh/setup-uv@37802adc94f370d6bfd71619e3f0bf239e1f3b78 # v7.6.0
        with:
          enable-cache: true

      - name: Install Python dependencies
        run: scripts/ci/install-from-lock.sh dev server extraction

      - uses: actions/setup-node@820762786026740c76f36085b0efc47a31fe5020 # v7.0.0
        with:
          node-version: "22"

      - name: Enable pnpm
        run: corepack enable && corepack prepare pnpm@11.9.0 --activate

      - name: Install web dependencies
        working-directory: web
        run: pnpm install --frozen-lockfile

      - name: Install Chromium
        working-directory: web
        run: pnpm exec playwright install --with-deps chromium

      - name: Page manifest is in step with the web router
        run: python scripts/list_web_routes.py

      - name: Typecheck gates
        working-directory: web
        run: pnpm typecheck

      - name: Start Agnes (dev mode)
        run: web/gates/serve.sh start

      - name: Run gates
        working-directory: web
        env:
          CI: "1"
        run: pnpm gates

      - name: Stop Agnes
        if: always()
        run: web/gates/serve.sh stop

      - name: Upload diffs and logs
        if: failure()
        uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.1
        with:
          name: frontend-gates-output
          path: |
            web/gates/output/diffs
            web/gates/output/report
            web/gates/output/test-results
            web/gates/output/uvicorn.log
          if-no-files-found: ignore
          retention-days: 7
```

- [ ] **Step 2: Validate the YAML and the pins locally**

Run:
```bash
source .venv/bin/activate && .venv/bin/python -c "import yaml,sys; d=yaml.safe_load(open('.github/workflows/frontend-gates.yml')); print(sorted(d['jobs']))" && grep -o "uses: [^ ]*" .github/workflows/frontend-gates.yml | sort -u && grep -c "@[0-9a-f]\{40\}" .github/workflows/frontend-gates.yml
```
Expected: `['frontend-gates']`; five distinct `uses:` lines; `5` (every action is pinned by a 40-hex SHA). Cross-check each SHA against the same action's line in `.github/workflows/ci.yml` or `e2e-nightly.yml` — they must be identical.

- [ ] **Step 3: Commit**

```bash
git add .github/workflows/frontend-gates.yml
git commit -m "ci: frontend-gates workflow (parity + a11y against a dev-mode server)"
```

---

### Task 6: Template edits run the design-system contract in the post-edit hook

**Files:**
- Modify: `scripts/post-edit-quality.sh:22-25` (the `case` on the file extension) and the tail of the script

**Interfaces:**
- Consumes: `tests/test_design_system_contract.py` (57 tests scanning `app/web/templates/**/*.html` and `app/web/static/css/*.css`).
- Produces: a blocking (exit 2) hook branch for `app/web/templates/**/*.html` and `app/web/static/css/*.css` edits; Python behaviour unchanged.

- [ ] **Step 1: Extend the dispatcher**

Replace lines 22–25 of `scripts/post-edit-quality.sh`:
```bash
case "$FILE_PATH" in
    *.py) ;;
    *) exit 0 ;;
esac
```
with:
```bash
KIND=""
case "$FILE_PATH" in
    *.py) KIND=py ;;
    */app/web/templates/*.html|app/web/templates/*.html) KIND=ui ;;
    */app/web/static/css/*.css|app/web/static/css/*.css) KIND=ui ;;
    *) exit 0 ;;
esac
```

Then, immediately after the `cd "${REPO_ROOT:-$(dirname "$FILE_PATH")}"` line, insert the UI branch (it runs and exits before the ruff/mypy section, which stays Python-only):
```bash
# Template / design-system CSS edits: run the design-system contract guards
# (tests/test_design_system_contract.py — raw #hex, bare :root{}, var(--primary),
# .container:has() opt-outs, legacy base.html). Blocking like ruff: exit 2
# surfaces the failing assertion to the editor. Skipped when no pytest is found.
if [ "$KIND" = "ui" ]; then
    if [ -x ".venv/bin/pytest" ]; then PYTEST=(.venv/bin/pytest)
    elif command -v pytest >/dev/null 2>&1; then PYTEST=(pytest)
    else echo "post-edit: pytest not found; skipping design-system contract" >&2; exit 0; fi
    # `timeout` is GNU coreutils — absent on a stock macOS (`gtimeout` via
    # Homebrew). Use whichever exists; run unbounded when neither does.
    TIMEOUT=(); for t in timeout gtimeout; do command -v "$t" >/dev/null 2>&1 && { TIMEOUT=("$t" 180); break; }; done
    if ! OUT="$("${TIMEOUT[@]}" "${PYTEST[@]}" tests/test_design_system_contract.py -q -x -p no:cacheprovider -p no:randomly 2>&1)"; then
        echo "post-edit: design-system contract failed after editing $FILE_PATH" >&2
        printf '%s\n' "$OUT" | tail -25 >&2
        exit 2
    fi
    exit 0
fi
```

Also update the header comment (lines 2–3) to read: `# Post-edit quality gate: ruff fix/format (blocking) + mypy (advisory) on the` → `# Post-edit quality gate: ruff fix/format (blocking) + mypy (advisory) on the single Python file just edited; the design-system contract tests on a template or design-system CSS edit.` Keep the manual-debug example and add a second one: `#   echo '{"tool_input":{"file_path":"app/web/templates/home.html"}}' | scripts/post-edit-quality.sh`.

Note: `timeout` is GNU coreutils; on macOS it is available as `gtimeout` from coreutils or absent. Write the call as `${TIMEOUT[@]}` with `TIMEOUT=(timeout 180)` when `command -v timeout` succeeds, `TIMEOUT=(gtimeout 180)` when `gtimeout` exists, else `TIMEOUT=()`.

- [ ] **Step 2: Verify the hook by hand**

Run:
```bash
source .venv/bin/activate && echo '{"tool_input":{"file_path":"app/web/templates/home.html"}}' | scripts/post-edit-quality.sh; echo "exit=$?"; echo '{"tool_input":{"file_path":"scripts/list_web_routes.py"}}' | scripts/post-edit-quality.sh; echo "exit=$?"; echo '{"tool_input":{"file_path":"docs/README.md"}}' | scripts/post-edit-quality.sh; echo "exit=$?"
```
Expected: `exit=0` three times (contract green on the untouched template; ruff clean on the new script; non-matching path exits early). Then prove the failure path: `printf '%s\n' '<div style="color:#ff0000"></div>' >> app/web/templates/home.html`, re-run the first line, expect `exit=2` with the contract assertion in the output, then `git checkout -- app/web/templates/home.html`.

- [ ] **Step 3: Commit**

```bash
git add scripts/post-edit-quality.sh
git commit -m "chore(hooks): run the design-system contract tests on template and DS CSS edits"
```

---

### Task 7: Documentation, sync-map rows, changelog

**Files:**
- Create: `docs/frontend-gates.md`
- Modify: `docs/README.md` (the "For developers" list), `CONTRIBUTING.md` (sync-map table)
- Create: `changelog.d/frontend-parity-gates.md`

**Interfaces:**
- Consumes: everything above.
- Produces: the operator/developer reference the SPA plan links to.

- [ ] **Step 1: Write the reference**

`docs/frontend-gates.md`:
```markdown
# Frontend gates

The web UI is being rewritten page by page (see
`docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`).
The promise to current users is that they notice nothing. These gates are
how that promise is checked on every pull request, against a plain
`uvicorn` in `LOCAL_DEV_MODE=1` — no Docker, no credentials.

Everything lives in `web/gates/`; the package is `web/` (pnpm, Node 22).

## What runs

| Gate | File | What it proves |
|---|---|---|
| Page manifest | `scripts/list_web_routes.py`, `tests/test_web_pages_manifest.py` | `web/gates/pages.json` lists every parameter-free GET HTML route under `app/web`. A new page is gated the day it lands or the test fails. |
| Parity — selftest | `web/gates/parity.spec.ts` | Every page renders identically twice under the fixed clock/viewport — `'exact'` compare mode, zero unmasked pixels, `maxDiffRatio` is not consulted. Catches non-deterministic pages *before* they make the legacy comparison flaky. |
| Parity — legacy | `web/gates/parity.spec.ts` | For every route marked `spa: true` in `web/spa-routes.json` that was migrated from a Jinja page (`legacy` not `false`), the React page and its Jinja twin at `/_legacy<path>` differ by at most `maxDiffRatio`. Skipped until the first route flips. |
| Accessibility | `web/gates/a11y.spec.ts` | axe-core, tags `wcag2a wcag2aa wcag21a wcag21aa`, on every page. Findings not in `web/gates/a11y-allowlist.json` fail; allowlist entries that no longer fire fail too. |
| Design-system contract | `scripts/post-edit-quality.sh` → `tests/test_design_system_contract.py` | Runs on every template or design-system CSS edit made through the agent tooling. |

## Running locally

```bash
source .venv/bin/activate
pnpm --dir web install
pnpm --dir web exec playwright install chromium   # once
web/gates/serve.sh start                            # dev-mode server on :8000
pnpm --dir web gates                                # both gates
pnpm --dir web gates:parity                         # or one of them
web/gates/serve.sh stop
```

Failures write `web/gates/output/diffs/<mode>-<page>.{a,b,diff}.png` and an
HTML report under `web/gates/output/report/` (`pnpm --dir web exec playwright
show-report gates/output/report`). CI uploads the same files as the
`frontend-gates-output` artifact.

## The rendering contract

Viewport 1280×800, device scale 1, reduced motion, light colour scheme,
`en-US`, UTC, page clock installed at `2026-01-01T12:00:00Z`, screenshots
with animations disabled and the caret hidden. It is defined once, in
`web/playwright.config.ts`. Changing it invalidates every tolerance in
`pages.json`, so do not.

## `web/gates/pages.json`

Generated by `scripts/list_web_routes.py --write`; tuning fields survive
regeneration, dead pages are dropped.

| Field | Meaning |
|---|---|
| `maxDiffRatio` | Fraction of differing pixels tolerated by the *legacy* comparison only (default `0.001`, perceptual compare: pixelmatch `threshold: 0.1`, anti-aliasing ignored). Raising it needs a `reason`. The selftest ignores it, compares in `'exact'` mode and tolerates zero unmasked pixels — two renders of one page are supposed to be identical. |
| `masks` | CSS selectors hidden (`visibility:hidden`, layout kept) before the screenshot: a live clock, a relative timestamp, a random order. Needs a `reason`. |
| `skip` | The page is not gated; the text says why and what would unblock it. |
| `settleMs`, `waitFor` | Extra wait after `load` for fetch-populated content (default 300 ms). |
| `legacySettleMs`, `legacyWaitFor` | The same two, applied only when the `/_legacy` twin is rendered in the legacy parity test — for a Jinja page whose "filled" selector is not the React one. Fall back to `settleMs` / `waitFor`. |
| `seed` | Name of a module in `web/gates/seed/` whose `seed(page)` puts data behind the page before the first capture. `runSeed` prepares the page first, so the seed runs in the dev-mode session on a deterministic page — use `page.request` for API seeding or `page.goto` for UI-driven seeding. |
| `globalMasks` | Applied to every page (`#toast-stack` by default). |

## The accessibility allowlist only shrinks

`web/gates/a11y-allowlist.json` was recorded once, when the gate was
introduced. From then on:

- a **new** finding fails the gate — fix the page;
- an allowlist entry whose finding **disappeared** fails the gate — delete
  the entry;
- an entry for a page that **no longer exists** fails the gate — delete it.

To re-record after fixing a batch of findings: `pnpm --dir web
gates:record-a11y` against a running server, then read the diff of the
allowlist before committing. Every entry carries a `reason`; the recorded
baseline text is a placeholder that is replaced or removed when the page is
next touched.

The default brand's primary colour sits at roughly 4.10:1 on white, so
`color-contrast` findings on primary controls appear on most pages. They are
a brand decision (see `docs/branding.md` once Plan A lands), not a page bug.

## Adding a page

1. Add the route under `app/web` (Jinja or SPA shell).
2. `.venv/bin/python scripts/list_web_routes.py --write` and commit the manifest.
3. Run the gates. A selftest failure means the page is non-deterministic: mask
   the live element. An accessibility failure means fix the template — the
   allowlist does not grow.

## Flipping a page to React (the SPA plan)

Mark the route `spa: true` in `web/spa-routes.json`. The legacy mode then
compares it to `/_legacy<path>`. The per-page `maxDiffRatio` is measured on
the first green run and committed with a `reason` naming what differs
(sub-pixel table rounding, say). It is never raised afterwards.

Then register the mirror: an entry in `web/mirrors.json` naming both heads and
every CSS/JS file the two share (SPA plan, Task 8). The gate proves the two
renderings match *today*; the registry is what tells the next agent — the one
editing one of those shared files a month from now — that a second head exists.
Both ends come off together in Phase 6, when the Jinja template is deleted.

A page that was BUILT in React has no twin: `"legacy": false` in
`web/spa-routes.json`, no `/_legacy` route registered for it, and no mirror
entry. The legacy parity test filters those routes out, so it is gated by the
selftest, a11y and its own tests — just not against a prior rendering that
never existed. (No page has a `/_legacy` entry in `pages.json`; the twin is
rendered from the canonical entry.)
```

- [ ] **Step 2: Index line, sync-map rows, changelog**

Append to the "For developers" list in `docs/README.md` (after the `local-development.md` line):
```markdown
- [`frontend-gates.md`](frontend-gates.md) — the frontend parity and accessibility gates (`web/gates/`): the rendering contract, `pages.json`, the shrink-only a11y allowlist, running them locally
```

Append to the sync-map table in `CONTRIBUTING.md` (after its last row):
```markdown
| Parameter-free GET HTML route added/removed under `app/web/` | `web/gates/pages.json` (`.venv/bin/python scripts/list_web_routes.py --write`) — a new page is gated or the manifest test fails | BLOCKING | `tests/test_web_pages_manifest.py` |
| Template or design-system CSS change under `app/web/templates/`, `app/web/static/css/` | the parity selftest stays green (mask a live element, never widen `maxDiffRatio`), the a11y allowlist `web/gates/a11y-allowlist.json` only shrinks | BLOCKING | `frontend-gates` workflow (`web/gates/parity.spec.ts`, `web/gates/a11y.spec.ts`) + `tests/test_design_system_contract.py` via the post-edit hook |
```

`changelog.d/frontend-parity-gates.md`:
```markdown
### Internal
- Frontend gates under `web/gates/`: a pixel-parity gate (Playwright + pixelmatch; every page against itself now, React pages against their `/_legacy` Jinja twin once a route flips), an accessibility gate (axe-core WCAG 2.1 AA with a shrink-only allowlist), a page manifest kept in step with the web router by `scripts/list_web_routes.py`, the `frontend-gates` workflow, and a post-edit hook branch that runs the design-system contract tests on template edits. Reference: `docs/frontend-gates.md`.
```

- [ ] **Step 3: Verify the docs plumbing**

Run:
```bash
source .venv/bin/activate && .venv/bin/python scripts/verify_syncmap.py && .venv/bin/pytest tests/test_changelog_integrity.py tests/test_web_pages_manifest.py -q -p no:randomly && grep -c "frontend-gates" docs/README.md CONTRIBUTING.md
```
Expected: verify_syncmap exits 0; tests pass; `docs/README.md:1`, `CONTRIBUTING.md:2` (or higher).

- [ ] **Step 4: Commit**

```bash
git add docs/frontend-gates.md docs/README.md CONTRIBUTING.md changelog.d/frontend-parity-gates.md
git commit -m "docs: frontend gates reference, sync-map rows, changelog fragment"
```

---

## Self-review

**Spec coverage (§11, §13, §6):**
- §11 "Playwright + pixelmatch, selftest and legacy modes, per-page `maxDiffRatio`, masks" → Task 3. "`/_legacy<path>` mirrors only for `web/spa-routes.json` paths" → consumed in Task 3 (`loadSpaRoutes`), created by Plan C. "`@axe-core/playwright` + shrink-only allowlist" → Task 4. "`scripts/list_web_routes.py` freshness" → Task 1. "hook branches" → Task 6 (`*.html`; the `*.ts|*.tsx` branch belongs to Plan C, which brings eslint/tsc into `web/`). "`@keboola/validate-ui` advisory" → deliberately **not** in this plan. The validator scores any served URL, Jinja included, so it does not need the SPA build; the job's value is the React-vs-legacy comparison, which exists only once Plan C serves the pilot. It lands with Plan C (*Decision gate after Plan C* #3, then the after-C item 6 CI job over every route in `web/gates/pages.json`). The spec's mention of `docker-compose.e2e.yml` is superseded: no such file exists; the gates run on a plain dev-mode uvicorn, which is cheaper and needs no secrets.
- §13 accessibility: WCAG 2.1 AA tag set, per-page enforcement, the paper-primary contrast caveat → Task 4 + docs.
- §6 hosting: nothing to build here; the gates only read `/_legacy` when it exists.

**Placeholder scan:** no "TBD"/"similar to Task N". The one intentionally generated text (`RECORDED_REASON`) is data in the allowlist with an explicit removal rule, not a plan step. `maxDiffRatio` values for flipped routes are measured in Plan C, stated as such.

**Type consistency:** `PageEntry` fields (`path`, `maxDiffRatio`, `masks`, `skip`, `reason`, `settleMs`, `waitFor`, `legacyWaitFor`, `legacySettleMs`, `seed`) match the Python `TUNING_KEYS` that `merged_manifest` preserves and the shape test in Task 1; `REDIRECT_ONLY_PATHS` (`scripts/list_web_routes.py`) and `REDIRECT_ONLY_ROUTES` (the test) agree on `/`; `loadSpaRoutes` reads `{routes:[{path,spa,legacy?}]}` — Plan C must write exactly that, and its `legacy` field must default to true when absent on both sides. `keyOf` is `"<id>::<target>"` in both `allowlist.ts` and the spec. `serve.sh start|stop|url` is used verbatim in Task 5 and the docs. Action SHAs match the Global Constraints list.

**Known limits stated, not hidden:** the workflow is not a required check until an admin adds it; Chromium only (WebKit/Firefox parity is not a goal — users' browsers see the same DOM and CSS either way, and the diff of interest is React-vs-Jinja, not browser-vs-browser); the selftest cannot see differences that only appear with data, which is what the `seed` hook is for.
