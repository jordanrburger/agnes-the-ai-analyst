# Page Archetypes and the Data-Package Detail Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. In this repo the parallel path is `/agnes-build <this file>`.

**Goal:** Pull the `IndexPage` archetype out of the React pilot, build the `DetailPage` archetype, and put `/admin/data-packages/{package_id}` on React behind the structural parity gate. That second page is where decision gate #2 (cost per typical page) gets measured.

**Architecture:** There are three stacked slices.
- **Slice A (platform):** teaches the SPA shell and the frontend gates about routes with a path parameter, and adds the structural parity gate that ADR-FE-6 names as the blocking gate for a flip.
- **Slice B (patterns):** extracts `IndexPage` and its parts into `web/src/patterns/`, recomposes the pilot from them, and adds the archetype guard and the agent rule.
- **Slice C (the second page):** adds a typed read model for one package, builds `DetailPage`, writes the React page, and flips it.

Slices A and B are independent and can be built in parallel. C depends on both.

**Tech Stack:** FastAPI + Jinja (`app/web/`), React 19 + TypeScript + TanStack Router/Query + openapi-fetch (`web/src/`), Vitest, Playwright gates (`web/gates/`), pytest.

**Spec:** [`../specs/2026-09-23-web-frontend-contracts-and-react-design.md`](../specs/2026-09-23-web-frontend-contracts-and-react-design.md) — ADR-FE-6 (lines ~153–191), §7.3 (archetypes, ~344–388) and §11 (gates, ~483–535). Also read [`../specs/2026-09-25-web-page-archetype-inventory.md`](../specs/2026-09-25-web-page-archetype-inventory.md) §4 (what each archetype owns) and [`2026-09-23-frontend-spa-shell-and-pilot.md`](2026-09-23-frontend-spa-shell-and-pilot.md) → *Decision gate after Plan C* and *What comes after Plan C* item 0. Recipes: [`../../frontend-spa.md`](../../frontend-spa.md) and [`../../frontend-gates.md`](../../frontend-gates.md).

## Global Constraints

- Users must notice nothing. The React page shows the same records, fields, links and actions as its Jinja twin for every seeded role.
- Vendor-agnostic public repo: no customer names, hosts or tracker project names in code, docs, commits or PR text. Use `example.com` in examples.
- App-state is Postgres-first (A3). This plan adds **no** repository and **no** schema change. If a task seems to need one, stop and ask.
- Every mutating, read or HTML route declares its audit posture in `src/audit_posture.py`.
- No `dangerouslySetInnerHTML` in `web/src/patterns/`, `web/src/routes/` or any new feature folder. Task 4 adds a lint rule that enforces it.
- The SPA client sends `X-CSRF-Token` on every request (`createApiClient`). No secret goes on argv or in a URL query string.
- Every user-visible PR adds a `changelog.d/<slug>.md` fragment and never edits `CHANGELOG.md`.
- Test lanes: `source .venv/bin/activate` first. Run `--lane impacted` per task and `--lane fast` once before each push. Web checks: `pnpm --dir web check`. Gates: see Task 2 Step 6.
- **Do not merge anything and do not arm auto-merge.** PRs open ready (not draft) for review.
- The desktop client (`clients/macos/`) is out of scope.
- Initial SPA JS must stay ≤ 150 KB gzip. That is the guard carried from the pilot's decision gate, so check `pnpm --dir web build` output after Tasks 4, 6 and 7.

## Deviations from the spec (decided here, recorded in the spec by Task 4)

1. **Patterns emit the app's existing design-system class vocabulary** (`page-header`, `data-table`, `modal-card`, `section-card`, `ds-table`), not `@keboola/design` React components. ADR-FE-6 says patterns are "built only from `@keboola/design` components". Three reasons to hold off:
   - Every other page and the shared chrome render that class vocabulary.
   - The pilot imports `@keboola/design` only as CSS.
   - Swapping the markup underneath is exactly the kind of pattern-only change ADR-FE-6 wants done once, for every archetype page, in its own PR.

   Task 4 adds a one-paragraph amendment under ADR-FE-6 saying this.
2. **Recorded React PNG baselines are deferred.** The selftest keeps comparing two live renders. A committed baseline recorded on a developer's Mac never matches the Linux CI runner's font rasterisation, and recording in CI only needs an artifact-to-commit loop that does not exist yet. §11's "a page is never left with neither gate" still holds, because the structural gate (Task 3) lands in the same PR that demotes the pixel legacy mode.

## Out of scope (next plan)

- **`/admin/data-packages` index, the third page.** Its template renders two sections ("Data Packages" and "Memory Domains"), so it is not a single-query `IndexPage`. Whether that means `IndexPage` grows a multi-section slot or the page is bespoke is the next plan's opening decision.
- **Flipping the pilot `/admin/knowledge-digests`.** That is Plan C's own step. Nothing here needs it flipped, but Task 4 verifies the recomposed pilot with a local, uncommitted flip.
- **The mirror registry (Plan C Task 8).** It is not on `main` yet. When it lands, its "every flipped route with a twin is registered" test forces a `web/mirrors.json` entry for this route. If it is already on `main` when Task 8 here runs, add the entry there.

## PR structure

| PR | Branch | Tasks | Depends on |
|---|---|---|---|
| A | `claude/spa-param-routes-and-structural-gate` | 1, 2, 3 | `main` |
| B | `claude/spa-index-archetype` | 4 | `main` |
| C | `claude/spa-package-detail` | 5, 6, 7, 8 | A and B (stack on A, merge B in, or rebase once both land) |

Decision gate #2 is measured on PR C: calendar days, review rounds until clean, findings, and tests added. PR C's body says it includes the one-time cost of building `DetailPage`.

## File structure

| Path | Responsibility | Task |
|---|---|---|
| `app/web/spa.py` | Parameterized routes: `entity` key, `ENTITIES` lookups, 404 for missing ids, handler naming, `anchor_param_routes()` | 1 |
| `app/main.py` | Call `anchor_param_routes(app)` after `web_router` is included | 1 |
| `web/src/routePattern.ts` (+ test) | `templateToRouterPath`, `matchesTemplate` | 1 |
| `web/src/routes/__root.tsx` | `ServerGate` matches templates | 1 |
| `web/src/spa-routes.test.ts` | Compare manifest ↔ router through `templateToRouterPath` | 1 |
| `tests/test_spa_shell.py` | Param-route shell tests: shadowing, 404, naming | 1 |
| `web/gates/lib/manifest.ts`, `web/gates/lib/render.ts` | Seed may return the concrete path; `resolvePath()` | 2 |
| `web/gates/parity.spec.ts`, `web/gates/a11y.spec.ts` | Render the resolved path and its `/_legacy` twin | 2 |
| `web/gates/seed/data-package.ts` | Idempotent seed: one package shared with Everyone | 2 |
| `scripts/list_web_routes.py`, `tests/test_web_pages_manifest.py` | Keep seeded parameterized entries | 2 |
| `docs/frontend-gates.md` | Replace *Parameter-free routes only* with *Parameterized routes* | 2 |
| `web/gates/lib/structure.ts`, `web/gates/structure.spec.ts` | Structural parity: records as text plus the action inventory | 3 |
| `tests/test_spa_role_parity.py` | Role parity: React path vs `/_legacy` twin, five roles | 3 |
| `web/package.json`, `.github/workflows/frontend-gates.yml` | `gates:structure` script; pixel legacy mode becomes advisory | 3 |
| `web/src/patterns/*` | `PageHeader`, `StateView`, `ConfirmAction`, `IndexBody`, `IndexPage`, `index.ts`, `patterns.css`, `bespoke.json`, `archetype-guard.test.ts` | 4 |
| `web/src/routes/admin/knowledge-digests.tsx`, `web/src/features/knowledge-digests/*` | Pilot recomposed from `IndexPage` | 4 |
| `web/eslint.config.js` | `no-restricted-imports` on routes; ban `dangerouslySetInnerHTML` | 4 |
| `.claude/rules/frontend-patterns.md`, `.gitignore` | Agent rule and gitignore allowlist | 4 |
| `scripts/post-edit-quality.sh` | Point at the rule when a route file hand-builds a table/header/modal | 4 |
| `app/services/package_overview.py` | `PackageOverview` models plus `build_package_overview()`, lifted from the Jinja handler | 5 |
| `app/api/data_packages.py` | `GET /api/admin/data-packages/{pkg_id}/overview` | 5 |
| `app/web/router.py` | Jinja detail handler calls the service; `/_legacy` twin (Task 7) | 5, 7 |
| `web/src/api/errors.ts` | `ApiError` (status plus detail) and shared `unwrap` | 6 |
| `web/src/patterns/DetailPage.tsx`, `Note.tsx`, `KindGlyph.tsx` | Detail archetype and its parts | 6 |
| `web/src/features/data-package-detail/*` | Sections, delivery lines, api, types, tests | 7 |
| `web/src/routes/admin/data-packages/$package_id.tsx` | Route: data hook plus `<DetailPage>` | 7 |
| `app/web/static/css/admin_package_detail.css` | The template's inline `<style>`, extracted | 7 |
| `web/spa-routes.json`, `web/gates/pages.json`, `web/gates/a11y-allowlist.json` | Entries for the detail route | 2, 7, 8 |

---

## Slice A — parameterized routes and the structural gate

### Task 1: SPA routes with a path parameter

Today the shell handles only literal paths. For a path with a parameter it breaks in five ways:
- Mounting `/admin/data-packages/{package_id}` ahead of `web_router` (`app/main.py` includes `spa_router` first) shadows `GET /admin/data-packages/new`.
- The handler `__name__` contains braces.
- An unknown id answers 200 where Jinja answers 404.
- `ServerGate` compares paths exactly.
- `spa-routes.test.ts` compares the template against TanStack's `$param` spelling.

**Files:**
- Modify: `app/web/spa.py`, `app/main.py`, `web/src/routes/__root.tsx`, `web/src/spa-routes.test.ts`, `web/src/server-gate.test.tsx`
- Create: `web/src/routePattern.ts`, `web/src/routePattern.test.ts`
- Test: `tests/test_spa_shell.py`

**Interfaces:**
- Produces:
  - `SpaRoute.entity: str | None`
  - `ENTITIES: dict[str, EntityLookup]`
  - `EntityLookup(exists: Callable[[str], bool], not_found: str)`
  - `anchor_param_routes(app: FastAPI) -> None`
  - TS `templateToRouterPath(template: string): string` and `matchesTemplate(template: string, pathname: string): boolean`
- The TanStack param name equals the FastAPI one: `{package_id}` ↔ `$package_id`, and the route file is `routes/admin/data-packages/$package_id.tsx`.

- [ ] **Step 1: Write the failing Python tests** in `tests/test_spa_shell.py`, reusing its `shell_app` fixture pattern. Read the fixture first; it monkeypatches the template dir and `GUARDS`.

```python
def test_param_route_requires_entity(tmp_path):
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/admin/things/{thing_id}", "spa": True}]}))
    with pytest.raises(ValueError, match="entity"):
        load_spa_routes(p)

def test_param_route_allows_one_parameter_only(tmp_path):
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/{x}/b/{y}", "spa": True, "entity": "data_package"}]}))
    with pytest.raises(ValueError, match="one path parameter"):
        load_spa_routes(p)

def test_unknown_entity_is_rejected(tmp_path):
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/{x}", "spa": True, "entity": "nope"}]}))
    with pytest.raises(ValueError, match="entity"):
        load_spa_routes(p)

def test_param_handler_name_is_an_identifier():
    route = SpaRoute(path="/admin/data-packages/{package_id}", spa=True, entity="data_package")
    (api_route,) = build_spa_router([route]).routes
    assert api_route.endpoint.__name__.isidentifier()

def test_anchor_puts_param_route_after_literal_siblings():
    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse
    web = APIRouter()
    @web.get("/admin/things/new", response_class=PlainTextResponse)
    def new():  # noqa: ANN202
        return "builder"
    @web.get("/admin/things/{thing_id}", response_class=PlainTextResponse)
    def detail(thing_id: str):  # noqa: ANN202
        return "jinja"
    route = SpaRoute(path="/admin/things/{thing_id}", spa=True, entity="always_exists")
    app = FastAPI()
    app.include_router(build_spa_router([route]))
    app.include_router(web)
    anchor_param_routes(app)
    paths = [getattr(r, "path", None) for r in app.router.routes]
    spa_at = next(i for i, r in enumerate(app.router.routes) if getattr(r, "name", "").startswith("spa:"))
    assert paths.index("/admin/things/new") < spa_at < paths.index("/admin/things/{thing_id}")
```

Add the missing-id case against `shell_app`, with the detail route forced `spa: true` and `ENTITIES` monkeypatched to `{"always_exists": EntityLookup(lambda _id: True, "x_not_found"), "never_exists": EntityLookup(lambda _id: False, "thing_not_found")}`. The shell must answer the same status and body shape the Jinja handler gives for a missing package; read `admin_package_detail` in `app/web/router.py` (~line 8512) for the exact 404 it raises and copy it.

Add one test against the real app, `seeded_app`, and no new `create_app()`. For every `APIRoute` named `spa:*` whose path has `{`, no literal GET route whose path matches that template may come after it in `app.router.routes`. This is the guard that keeps `/admin/data-packages/new` reachable forever.

- [ ] **Step 2: Run and see them fail.** `pytest tests/test_spa_shell.py -q`. Expect `ImportError`/`AttributeError` for `anchor_param_routes`, `EntityLookup` and `ENTITIES`.

- [ ] **Step 3: Implement in `app/web/spa.py`:**

```python
_PARAM_RE: Final = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

@dataclass(frozen=True)
class EntityLookup:
    """Server-side existence check for a parameterized SPA route: a missing id must answer the
    same 404 the Jinja twin gives, not a 200 shell that renders an error client-side."""
    exists: Callable[[str], bool]
    not_found: str

def _data_package_exists(package_id: str) -> bool:
    from src.repositories import data_packages_repo
    return data_packages_repo().get(package_id) is not None   # mirror the Jinja handler's lookup

# name in spa-routes.json "entity" -> lookup; a parameterized route must name one
ENTITIES: dict[str, EntityLookup] = {
    "data_package": EntityLookup(exists=_data_package_exists, not_found="data_package_not_found"),
}
```

- Add `entity: str | None = None` to `SpaRoute` and `"entity"` to `_ROUTE_KEYS`.
- In `load_spa_routes`, find the params with `_PARAM_RE.findall(path)`:
  - more than one raises `ValueError("… one path parameter per SPA route until a page needs two")`;
  - one param with no `entity`, or an `entity` not in `ENTITIES`, raises `ValueError` mentioning `entity`;
  - an `entity` on a parameter-free path also raises.
- `_make_handler`:
  - Build the name with `re.sub(r"\W", "_", "spa_" + route.path.strip("/"))`.
  - For a param route, read `request.path_params[param]`. If `ENTITIES[route.entity].exists(value)` is false, raise the same 404 as the Jinja handler (reuse its exception type and detail string `lookup.not_found`) before the guard and before rendering.
  - Keep the dependency order the pilot uses: auth first, then the guard, then the lookup.

```python
def anchor_param_routes(app: FastAPI) -> None:
    """Move every parameterized SPA route to just before the first NON-SPA route with the same
    path template. `spa_router` is included ahead of `web_router` so a flipped path beats its Jinja
    handler; for `/x/{id}` that would also beat the literal `/x/new` that `web_router` declares
    earlier. Anchoring next to the Jinja twin keeps web_router's own literal-before-param order."""
    routes = app.router.routes
    spa = [r for r in routes if getattr(r, "name", "").startswith("spa:") and "{" in getattr(r, "path", "")]
    for route in spa:
        routes.remove(route)
        twin = next((i for i, r in enumerate(routes)
                     if getattr(r, "path", None) == route.path and not getattr(r, "name", "").startswith("spa:")), None)
        routes.insert(twin if twin is not None else len(routes), route)
```

Call `anchor_param_routes(app)` in `app/main.py` directly after `app.include_router(web_router)` (~line 3619), with a one-line comment pointing at the docstring.

- [ ] **Step 4: Write the failing TS tests** in `web/src/routePattern.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { matchesTemplate, templateToRouterPath } from './routePattern'

describe('routePattern', () => {
  it('spells a FastAPI template the TanStack way', () => {
    expect(templateToRouterPath('/admin/data-packages/{package_id}')).toBe('/admin/data-packages/$package_id')
    expect(templateToRouterPath('/admin/knowledge-digests')).toBe('/admin/knowledge-digests')
  })
  it('matches one segment per parameter, never a slash', () => {
    expect(matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/pkg_1')).toBe(true)
    expect(matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/pkg_1/edit')).toBe(false)
    expect(matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/')).toBe(false)
    expect(matchesTemplate('/admin/knowledge-digests', '/admin/knowledge-digests')).toBe(true)
  })
  it('treats regex metacharacters in a template literally', () => {
    expect(matchesTemplate('/a.b/{x}', '/aXb/1')).toBe(false)
  })
})
```

In `server-gate.test.tsx`, add a case that mounts at `/admin/data-packages/pkg_1` with `routes: [{ path: '/admin/data-packages/{package_id}', spa: true }]` and asserts the outlet renders rather than the handoff. Use the existing `mountAt` helper.

- [ ] **Step 5: Implement `web/src/routePattern.ts`:**

```ts
// The server's route list speaks FastAPI (`{package_id}`); the file router speaks TanStack
// (`$package_id`). The parameter NAME is shared on purpose, so this is a spelling change only.
const PARAM = /\{([a-z_][a-z0-9_]*)\}/g

export function templateToRouterPath(template: string): string {
  return template.replace(PARAM, (_m, name: string) => `$${name}`)
}

export function matchesTemplate(template: string, pathname: string): boolean {
  const parts = template.split(PARAM)
  // split() with one capture group alternates literal, name, literal, …
  const source = parts.map((part, i) => (i % 2 === 1 ? '[^/]+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('')
  return new RegExp(`^${source}$`).test(pathname)
}
```

- `ServerGate` becomes `bootstrap.routes.some((r) => r.spa && matchesTemplate(r.path, pathname))`.
- In `spa-routes.test.ts`, map `manifest.routes` through `templateToRouterPath` before comparing against `routesByPath` in both `unrouted` and `unserved`. Keep the existing negative cases passing.

- [ ] **Step 6: Run the tests.**
  - `pnpm --dir web test`: all pass.
  - `pytest tests/test_spa_shell.py tests/test_admin_knowledge_digests_page.py -q`: all pass.
  - `pytest tests/ connectors/ --lane impacted -n auto -q`.

- [ ] **Step 7: Commit.** `feat(web): SPA routes with one path parameter`

### Task 2: Frontend gates for parameterized routes

`docs/frontend-gates.md` → *Parameter-free routes only* names the gap and its shape: a per-route entry that carries the template, a `seed` that creates the entity, and the concrete path that seed makes reachable. Close it here, before any parameterized page flips.

**Files:**
- Modify: `web/gates/lib/manifest.ts`, `web/gates/lib/render.ts`, `web/gates/parity.spec.ts`, `web/gates/a11y.spec.ts`, `scripts/list_web_routes.py`, `tests/test_web_pages_manifest.py`, `docs/frontend-gates.md`
- Create: `web/gates/seed/data-package.ts`

**Interfaces:**
- Consumes: `matchesTemplate` (Task 1). Import it from `../../src/routePattern`; if the gates `tsconfig` does not include `src/`, add that one file to its `include`.
- Produces:
  - A seed module may `export async function seed(page): Promise<void | { path: string }>`.
  - `runSeed(...)` returns `Promise<string>`: the concrete path to render, which is `entry.path` when the seed returns nothing.
  - `pages.json` may hold an entry whose `path` is a template, and such an entry must carry `seed`.

- [ ] **Step 1: Write the failing Python test** in `tests/test_web_pages_manifest.py`:

```python
def test_seeded_param_entry_survives_regeneration():
    current = {"pages": [{"path": "/admin/data-packages/{package_id}", "seed": "data-package",
                          "maxDiffRatio": 0.001, "masks": []}]}
    merged = merged_manifest(current, ["/admin/data-packages"],
                             param_routes=["/admin/data-packages/{package_id}"])
    assert [p["path"] for p in merged["pages"]] == ["/admin/data-packages", "/admin/data-packages/{package_id}"]

def test_unseeded_param_entry_is_dropped():
    current = {"pages": [{"path": "/admin/data-packages/{package_id}", "maxDiffRatio": 0.001, "masks": []}]}
    merged = merged_manifest(current, [], param_routes=["/admin/data-packages/{package_id}"])
    assert merged["pages"] == []

def test_param_entry_for_a_dead_route_is_dropped():
    current = {"pages": [{"path": "/admin/gone/{x}", "seed": "s", "maxDiffRatio": 0.001, "masks": []}]}
    assert merged_manifest(current, [], param_routes=[])["pages"] == []
```

- [ ] **Step 2: Run it and see it fail** on the unexpected keyword `param_routes`.

- [ ] **Step 3: Implement the generator.**
  - Add `html_param_page_paths(app)`: the same filter as `html_page_paths`, but it keeps only paths with `{` and still excludes `/_legacy/`.
  - Change `merged_manifest(current, paths, redirect_only=None, param_routes=None)` so that, after the literal pages, it appends each `existing` entry whose path is in `param_routes` and that has a `seed`. Parameterized pages stay opt-in: nothing adds them automatically, because only a human can write the seed.
  - Make `drift()` and `--write` pass `param_routes=html_param_page_paths(app)`.
  - Update the module docstring's "parameter-free" sentence.

- [ ] **Step 4: Implement the gate side.**
  - `manifest.ts`: document on `PageEntry.seed` that a template `path` requires it.
  - `render.ts`: replace the `seeded` WeakSet with `const seededPath = new WeakMap<Page, string>()`, then:

```ts
export async function runSeed(page: Page, entry: PageEntry, manifest: Manifest): Promise<string> {
  const known = seededPath.get(page)
  if (known !== undefined) return known
  if (!entry.seed) {
    if (entry.path.includes('{')) throw new Error(`${entry.path} is a template and has no seed — see docs/frontend-gates.md → Parameterized routes`)
    return entry.path
  }
  await installClock(page, entry, manifest)
  const mod = (await import(`../seed/${entry.seed}.ts`)) as { seed: (page: Page) => Promise<void | { path: string }> }
  const out = await mod.seed(page)
  const path = out?.path ?? entry.path
  if (!matchesTemplate(entry.path, path)) throw new Error(`seed ${entry.seed} returned ${path}, which does not match ${entry.path}`)
  seededPath.set(page, path)
  return path
}
```

  - `parity.spec.ts` and `a11y.spec.ts`: wherever a spec renders `entry.path` or `route.path` (parity lines ~24, 81–82, 115–116; the a11y twin audit ~120–185), render `const path = await runSeed(page, entry, manifest)` and `` `/_legacy${path}` `` instead. The template stays the lookup key (`p.path === route.path`), so `spa-routes.json` and `pages.json` agree on templates.
  - The per-path a11y allowlist stays keyed by the **template**.

- [ ] **Step 5: Write `web/gates/seed/data-package.ts`.** It must be idempotent because `serve.sh` reuses `DATA_DIR` while it runs.

```ts
import type { Page } from '@playwright/test'

const SLUG = 'gates-detail-package'

/** One package, shared with Everyone, so the detail page renders its sharing and delivery panels
 *  rather than only the two warning strips. Idempotent: serve.sh keeps DATA_DIR across runs. */
export async function seed(page: Page): Promise<{ path: string }> {
  const list = await page.request.get(`/api/admin/data-packages?search=${SLUG}`)
  if (!list.ok()) throw new Error(`list packages: ${list.status()}`)
  let id = ((await list.json()) as { id: string; slug: string }[]).find((p) => p.slug === SLUG)?.id
  if (!id) {
    const made = await page.request.post('/api/admin/data-packages', {
      data: { name: 'Gates detail package', slug: SLUG, description: 'Seeded by web/gates/seed/data-package.ts' },
    })
    if (made.status() !== 201) throw new Error(`create package: ${made.status()} ${await made.text()}`)
    id = ((await made.json()) as { id: string }).id
  }
  await shareWithEveryone(page, id)
  return { path: `/admin/data-packages/${id}` }
}
```

Write `shareWithEveryone` against the grants API the detail page's own sharing links use, `/api/admin/grants`. Read its request model and the Everyone group lookup in `app/api/` first (`grep -rn '"/api/admin/grants' app/api`). Treat "already granted" (409 or the route's equivalent) as success. Then add the entry to `web/gates/pages.json`:

```json
{ "path": "/admin/data-packages/{package_id}", "maxDiffRatio": 0.001, "masks": [], "seed": "data-package" }
```

- [ ] **Step 6: Run the gates** (the page is still Jinja-only, so this proves the selftest and the a11y audit on the seeded concrete path):

```bash
source .venv/bin/activate && pnpm --dir web install && pnpm --dir web build
AGNES_GATES_PORT=8100 web/gates/serve.sh start
AGNES_GATES_BASE_URL=$(AGNES_GATES_PORT=8100 web/gates/serve.sh url) pnpm --dir web gates
AGNES_A11Y_RECORD=1 AGNES_GATES_BASE_URL=$(AGNES_GATES_PORT=8100 web/gates/serve.sh url) pnpm --dir web exec playwright test a11y --grep "/admin/data-packages/{package_id}"
AGNES_GATES_PORT=8100 web/gates/serve.sh stop
```

Expected results:
- The selftest passes for the new entry.
- The a11y run records the template's allowlist in `web/gates/a11y-allowlist.json`. Commit it; it only ever shrinks.
- `python scripts/list_web_routes.py` reports no drift.

- [ ] **Step 7: Rewrite the docs section.** In `docs/frontend-gates.md`, replace *Parameter-free routes only* with *Parameterized routes*:
  - the entry shape;
  - the seed contract: idempotent, returns `{ path }`, runs once per page under the fixed clock;
  - the template as lookup key, and the allowlist keyed by template;
  - the generator preserving only seeded entries.

  Update the `seed` field description in the `pages.json` section to match.

- [ ] **Step 8: Commit.** `feat(web): gate parameterized routes through a seeded concrete path`

### Task 3: Structural parity gate

ADR-FE-6 and §11 make structural parity the gate that blocks a flip. It has four parts:
- (a) records and fields as text;
- (b) the action inventory by accessible name;
- (c) the same answer for each seeded role;
- (d) axe no worse than the twin. This already exists as the twin audit in `a11y.spec.ts`.

The pixel legacy mode becomes a review aid in the same PR.

**Files:**
- Create: `web/gates/lib/structure.ts`, `web/gates/structure.spec.ts`, `tests/test_spa_role_parity.py`
- Modify: `web/gates/parity.spec.ts`, `web/package.json`, `.github/workflows/frontend-gates.yml`, `docs/frontend-gates.md`, `docs/frontend-spa.md`

**Interfaces:**
- Produces:
  - `extractStructure(page: Page, rootSelector: string, masks: string[]): Promise<Structure>`
  - `Structure = { records: string[]; actions: Action[] }`
  - `Action = { role: 'link' | 'button'; name: string; href?: string }`
  - `diffStructure(react: Structure, legacy: Structure): string[]`, which returns human-readable findings, empty when equal.

- [ ] **Step 1: Find the content root.** Both shells put the page body into the same chrome. Read `app/web/templates/spa_shell_admin.html` and the base it extends to find the element that wraps `{% block content %}` in both (the page body, excluding the rail, nav and footer). Use that selector as `CONTENT_ROOT` in `structure.ts`, with a comment naming both templates. If the two twins do not share one wrapper, stop and report; do not invent a selector per page.

- [ ] **Step 2: Write the failing unit test** for the pure diff in `web/gates/lib/structure.test.ts` (Vitest, which runs in jsdom):

```ts
import { describe, expect, it } from 'vitest'
import { diffStructure } from './structure'

describe('diffStructure', () => {
  const base = { records: ['Tables', '3 in this package'], actions: [{ role: 'link' as const, name: 'Edit details…', href: '/admin/data-packages/p/edit' }] }
  it('equal structures have no findings', () => expect(diffStructure(base, base)).toEqual([]))
  it('ignores order, not multiplicity', () => {
    expect(diffStructure({ ...base, records: ['3 in this package', 'Tables'] }, base)).toEqual([])
    expect(diffStructure({ ...base, records: ['Tables'] }, base)).toEqual(['record missing in React: "3 in this package"'])
  })
  it('names a missing or extra action with its target', () => {
    expect(diffStructure({ ...base, actions: [] }, base)).toEqual(['action missing in React: link "Edit details…" → /admin/data-packages/p/edit'])
  })
})
```

Include `web/gates/lib/*.test.ts` in the Vitest config if it is not already picked up.

- [ ] **Step 3: Implement `structure.ts`:**
  - `extractStructure` runs one `page.evaluate` over the root. It clones the root and removes `masks` plus `globalMasks` from the clone.
  - `records`: the clone's `innerText` split on newlines, whitespace collapsed, empty lines dropped.
  - `actions`: every visible `a[href]`, `button`, `[role=button]` and `input[type=submit|button]`.
    - `name`: `aria-label`, else the `aria-labelledby` text, else collapsed `textContent`, else `title`.
    - `href`: `pathname + search` for links, with the origin removed.
  - `diffStructure` compares both lists as sorted multisets and emits one finding per surplus element, in the format the tests pin.

- [ ] **Step 4: Write `structure.spec.ts`.** For each `loadSpaRoutes().filter(r => r.spa)`:
  - Find the manifest entry the way `parity.spec.ts` does, and fail with the same "run scripts/list_web_routes.py --write" message on a miss.
  - Run `const path = await runSeed(...)`.
  - Render `path` and `/_legacy${path}` with `gotoSettled`.
  - Extract both and `expect(findings, findings.join('\n')).toEqual([])`.
  - Write both structures to `output/gates/structure/<slug>.json` for the artifact upload.
  - Add `"gates:structure": "playwright test structure"` to `web/package.json`, and make `gates` include it.

- [ ] **Step 5: Demote pixel legacy mode.**
  - In `parity.spec.ts` legacy mode, keep rendering and writing the diff PNG, but record a failure as `test.info().annotations.push({ type: 'pixel-diff', description })` plus a line in `output/gates/pixel-report.md` instead of failing.
  - The selftest (render twice, exact) stays blocking.
  - Update the comment at the top of the file and `docs/frontend-gates.md` → *Flipping a page to React*: structural parity plus the a11y twin audit block a flip; the pixel diff is a review aid attached to the PR.

- [ ] **Step 6: Role parity in Python** (`tests/test_spa_role_parity.py`). This covers the role half of the structural gate, where tokens exist.
  - Read the `shell_app` fixture in `tests/test_spa_shell.py` and the role tokens in `tests/conftest.py` (~1038–1046: `admin_token`, `km_admin_token`, `analyst_token`, `viewer_token`, `seeded_app`).
  - Build a **module-scoped** app with every `web/spa-routes.json` route forced `spa: true`. That is one `create_app()` per module, not per test; `tests/test_shared_app_contract.py` allows it only when justified, so add the one-line justification its message asks for.
  - Parametrize over (route, role ∈ admin, km_admin, analyst, viewer, anonymous).
  - For a parameterized route, create the entity through the same factory the Jinja tests use (`_mk_pkg` in `tests/test_web_admin_package_detail.py`) and substitute its id.
  - GET the path and `/_legacy` + path with `follow_redirects=False`, then assert equal status codes and, for 3xx, an equal `Location` once the `/_legacy` prefix is stripped.

- [ ] **Step 7: Verify.**
  - `pnpm --dir web test`.
  - Gates as in Task 2 Step 6. With no route flipped, `structure` has nothing to run. Prove it bites with a **local-only** flip of `/admin/knowledge-digests` (`"spa": true`, not committed): it must pass on the pilot, and it must fail with a readable finding after you temporarily delete the pilot's "+ New digest" button.
  - Revert both.
  - `pytest tests/test_spa_role_parity.py -q`, then `--lane impacted`.

- [ ] **Step 8: Docs and changelog.**
  - `docs/frontend-spa.md`, *Adding a page*: step 6 now names `gates:structure` and the role test. Add a sub-step for a parameterized route: `entity` in `spa-routes.json`, `ENTITIES` in `app/web/spa.py`, and a seed plus template entry in `pages.json`.
  - Add `changelog.d/spa-param-routes-structural-gate.md` with an `### Internal` heading: parameterized SPA routes, seeded gate entries, and the structural parity gate replacing the pixel gate as the blocking flip check.

- [ ] **Step 9: Commit and open PR A.** `feat(web): structural parity gate; pixel diff becomes a review aid`
  - Run `pytest tests/ connectors/ --lane fast -n auto -q` first.
  - Open the PR ready, bind it with `ccd_pr`, and do not merge.

---

## Slice B — the IndexPage archetype

### Task 4: Extract `IndexPage` from the pilot, add the guard and the rule

**Files:**
- Create in `web/src/patterns/`: `PageHeader.tsx`, `StateView.tsx`, `ConfirmAction.tsx`, `IndexBody.tsx`, `IndexPage.tsx`, `index.ts`, `patterns.css`, `bespoke.json`, `archetype-guard.test.ts`, `IndexPage.test.tsx`
- Create: `.claude/rules/frontend-patterns.md`
- Modify:
  - `web/src/routes/admin/knowledge-digests.tsx`
  - `web/src/features/knowledge-digests/`: `KnowledgeDigestsPage.tsx` becomes hooks plus columns, `DigestTable.tsx` becomes a column definition, and `ConfirmDeleteModal.tsx` is deleted in favour of `ConfirmAction`
  - `KnowledgeDigestsPage.test.tsx` (only where it queried pilot-only ids/classes)
  - `web/eslint.config.js`, `.gitignore`, `scripts/post-edit-quality.sh`, the spec (ADR-FE-6 amendment), `docs/frontend-spa.md`

**Interfaces (produced; Tasks 6–7 consume them):**

```ts
// web/src/patterns/PageHeader.tsx
export interface PageHeaderProps {
  eyebrow?: string
  title: string
  subtitle?: ReactNode          // JSX, never an HTML string
  back?: { href: string; label: string }
  actions?: ReactNode           // the page's primary action(s), right-aligned
}
// web/src/patterns/StateView.tsx — the UI vocabulary (tests/test_ui_vocabulary_contract.py) plus loading/not_found
export type ViewState = 'loading' | 'empty' | 'nothing_found' | 'blocked' | 'failed' | 'not_found'
export interface StateViewProps { state: ViewState; message: ReactNode; action?: ReactNode; asRow?: { colSpan: number } }
// web/src/patterns/ConfirmAction.tsx
export interface ConfirmActionProps {
  open: boolean; title: string; body?: ReactNode; confirmLabel: string; busyLabel?: string
  busy: boolean; tone?: 'danger' | 'primary'; onCancel: () => void; onConfirm: () => void
}
// web/src/patterns/IndexBody.tsx — the table body alone; DetailPage's related-record tables reuse it
export interface Column<T> { id: string; header: ReactNode; cell: (row: T) => ReactNode; className?: string }
export interface IndexBodyProps<T> {
  columns: Column<T>[]
  rows: T[] | undefined
  rowKey: (row: T) => string
  state: ViewState | 'ready'
  messages: { loading: ReactNode; empty: ReactNode; nothingFound?: ReactNode; failed?: ReactNode }
  rowActions?: (row: T) => ReactNode
  pinnedActions?: boolean
  tableClassName?: 'data-table' | 'ds-table'   // the two table vocabularies the app ships; not a free class
}
// web/src/patterns/IndexPage.tsx
export interface QueryLike<T> { data?: T; isPending: boolean; isError: boolean; error?: unknown }
export interface IndexPageProps<T> {
  header: PageHeaderProps
  intro?: ReactNode
  query: QueryLike<T[]>
  search?: { label: string; placeholder?: string; value: string; onChange: (v: string) => void; matches: (row: T, term: string) => boolean }
  primaryAction?: { label: string; onClick: () => void } | { label: string; href: string }
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
  children?: ReactNode          // dialogs (ConfirmAction, the page's edit dialog) and toasts
}
export const ARCHETYPES = ['IndexPage', 'DetailPage', 'FormPage'] as const
```

`IndexPage` derives the state itself and pages never compute it:

| Condition | State |
|---|---|
| `isPending` | `loading` |
| `isError` | `failed` |
| `data` empty | `empty` |
| `search.value` set and no row matches | `nothing_found` |
| otherwise | `ready` |

- [ ] **Step 1: Write the failing pattern tests** (`IndexPage.test.tsx`):
  - each of the five states renders its message and only its message;
  - the search filters rows through `matches`;
  - the primary action renders as a button (`onClick`) or as a link (`href`);
  - `ConfirmAction` traps nothing extra: Escape and the cancel button both call `onCancel`, and confirm is disabled while `busy`;
  - `PageHeader` renders `back` as a link above the title.

  Use `@testing-library/react` the way `KnowledgeDigestsPage.test.tsx` does.

- [ ] **Step 2: Write the failing guard** (`archetype-guard.test.ts`), using the TypeScript compiler API (`typescript` is already a dev dependency):

```ts
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { ARCHETYPES } from './IndexPage'
import bespoke from './bespoke.json'

const ROUTES = join(__dirname, '..', 'routes')

function routeFiles(dir = ROUTES): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return routeFiles(full)
    return name.endsWith('.tsx') && name !== '__root.tsx' ? [full] : []
  })
}

/** Tag of the root element each `return` of the route's `component` function yields. */
export function rootTags(source: string): string[] {
  const sf = ts.createSourceFile('route.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  let componentName: string | undefined
  const fns = new Map<string, ts.FunctionDeclaration>()
  const visit = (node: ts.Node): void => {
    if (ts.isFunctionDeclaration(node) && node.name) fns.set(node.name.text, node)
    if (ts.isPropertyAssignment(node) && node.name.getText(sf) === 'component' && ts.isIdentifier(node.initializer))
      componentName = node.initializer.text
    ts.forEachChild(node, visit)
  }
  visit(sf)
  const fn = componentName ? fns.get(componentName) : undefined
  if (!fn?.body) return []
  const tags: string[] = []
  const collect = (node: ts.Node): void => {
    if (ts.isReturnStatement(node) && node.expression) {
      let e: ts.Expression = node.expression
      while (ts.isParenthesizedExpression(e)) e = e.expression
      if (ts.isJsxElement(e)) tags.push(e.openingElement.tagName.getText(sf))
      else if (ts.isJsxSelfClosingElement(e)) tags.push(e.tagName.getText(sf))
      else tags.push('<not jsx>')
    }
    if (!ts.isFunctionLike(node) || node === fn) ts.forEachChild(node, collect)
  }
  collect(fn)
  return tags
}

describe('archetype guard', () => {
  it('every route renders exactly one archetype at its root, or is allowlisted with a reason', () => {
    const offenders = routeFiles().flatMap((file) => {
      const rel = relative(ROUTES, file)
      if (rel in bespoke.routes) return []
      const tags = rootTags(readFileSync(file, 'utf8'))
      const ok = tags.length > 0 && tags.every((t) => (ARCHETYPES as readonly string[]).includes(t))
      return ok ? [] : [`${rel}: root is ${tags.join(', ') || 'nothing'} — compose IndexPage/DetailPage/FormPage (see .claude/rules/frontend-patterns.md)`]
    })
    expect(offenders).toEqual([])
  })
  it('every bespoke entry names a file that exists and gives a reason', () => {
    for (const [rel, reason] of Object.entries(bespoke.routes)) {
      expect(statSync(join(ROUTES, rel)).isFile()).toBe(true)
      expect(String(reason).trim().length).toBeGreaterThan(10)
    }
  })
  it('rejects a route whose root is a hand-built element', () => {
    expect(rootTags(`const Route = createFileRoute('/x')({ component: X }); function X() { return <div/> }`)).toEqual(['div'])
  })
})
```

`bespoke.json` starts as `{ "routes": {} }`. The guard fails on the pilot until Step 4 recomposes it.

- [ ] **Step 3: Implement the parts.** Lift the markup from the pilot so the DOM stays what the legacy CSS expects:
  - `PageHeader` renders `section.page-header.page-header--plain > div.page-header__main`, with the eyebrow, `h1.page-header__title` and `p.page-header__subtitle`.
  - `IndexBody` renders `div.data-table-wrap > table.<tableClassName>` and calls `window.AgnesTableScrollCue?.scan()` on mount, as `DigestTable` does. Move the global's type declaration with it.
  - The in-table states render through `StateView` with `asRow`.
  - `ConfirmAction` is `ConfirmDeleteModal` generalised: `modal-backdrop is-open`, `role="dialog"`, `aria-modal`, `modal-card`, `modal-actions`.
  - `patterns.css` holds only layout the legacy stylesheets do not already provide, uses `--ds-*` tokens only, and is imported once from `index.ts`.
  - Pattern-level ids (`#kd-search`, `#kd-table`, …) go away. Tests query by role and accessible name.

- [ ] **Step 4: Recompose the pilot.**
  - The route file `web/src/routes/admin/knowledge-digests.tsx` becomes the data hooks (queries, mutations, filter state, in-flight guard) plus one `<IndexPage …>`. The edit dialog, `ConfirmAction` and `ToastStack` are its children.
  - `features/knowledge-digests/` keeps the digest-specific parts: `columns.tsx` (from `DigestTable`, including `StatusPill` and `matchesFilter`), `EditDigestModal.tsx`, `api.ts` and `types.ts`.
  - `SUBTITLE_HTML` becomes JSX that renders the same text. The existing `<slug>` quirk is deliberately left alone here; it is Plan C "What comes after" item 8.
  - Behavioural assertions in `KnowledgeDigestsPage.test.tsx` must not change. Only selectors that named a removed pilot id or class may change, to `getByRole`/`getByText`. Move the file next to the route or keep it in the feature folder; either is fine, just keep it one file.

- [ ] **Step 5: Lint rules** in `web/eslint.config.js`:
  - For files `src/routes/**/*.tsx`: `no-restricted-imports` with `patterns: [{ group: ['@keboola/design', '@keboola/design/*'], message: 'Routes compose web/src/patterns archetypes; layout and table components belong in a pattern (.claude/rules/frontend-patterns.md).' }]`. A leaf allowlist (badge, icon, link) is added the day a route first needs one, and not before.
  - For `src/routes/**`, `src/patterns/**` and `src/features/**`: `no-restricted-syntax` with `{ selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']", message: 'Render JSX; untrusted HTML goes through the server-side sanitiser, never innerHTML.' }`.

- [ ] **Step 6: The rule file.**
  - `.gitignore`: add `!.claude/rules/` to the `.claude/*` allowlist.
  - Create `.claude/rules/frontend-patterns.md` with frontmatter `paths: ["web/src/**"]` and three sections:
    - **Find the archetype first.** Which archetype fits which page kind, citing the inventory §4. A route file is data hooks plus one archetype.
    - **A missing element is a pattern change.** A missing element goes into `web/src/patterns/` in its own PR with its own story and test, never as a local component. Changing an archetype re-verifies every page built on it in the same change.
    - **Bespoke is rare.** Add to `bespoke.json` with a one-line reason; about three entries are expected in total.
  - `scripts/post-edit-quality.sh`, TS branch: when the edited file is under `web/src/routes/` and contains `<table`, `page-header`, `modal-backdrop` or `data-table-wrap`, print one line naming `.claude/rules/frontend-patterns.md`. This is advisory only and exits 0.

- [ ] **Step 7: The spec amendment.**
  - Under ADR-FE-6 in the spec, add *Amendment (2026-09-25)* with deviation 1 from the top of this plan, in three sentences.
  - Under §11, add deviation 2.
  - In `docs/frontend-spa.md` → *Adding a page*, step 4 becomes "compose the route from an archetype in `web/src/patterns/`".

- [ ] **Step 8: Verify.**
  - `pnpm --dir web check`: lint, format, typecheck, tests and build all green.
  - Note the gzip size of the SPA entry from the build output (≤ 150 KB).
  - `pytest tests/test_spa_shell.py tests/test_admin_knowledge_digests_page.py tests/test_design_system_contract.py -q`.
  - With a **local, uncommitted** `"spa": true` on the pilot, serve the gates. If PR A is merged, `pnpm --dir web gates:structure`. If not, compare React against `/_legacy/admin/knowledge-digests` by screenshot and by the a11y twin audit. The pilot must still show the same records and actions. Put the before/after screenshots in the PR body.
  - Revert the flip.

- [ ] **Step 9: Changelog, commit, PR B.**
  - `changelog.d/spa-index-archetype.md` under `### Internal`.
  - Commit: `feat(web): IndexPage archetype, archetype guard, pilot recomposed`.
  - Run the fast lane, then open the PR ready. Do not merge.

---

## Slice C — the data-package detail page

### Task 5: A typed read model for one package

The Jinja handler `admin_package_detail` (`app/web/router.py` ~8512–8700) computes the page server-side, and no API returns it. `GET /api/admin/data-packages/{pkg_id}` has no `response_model` and carries none of the sharing, delivery or table-sync data.

Lift the computation into one service that both the Jinja handler and a new typed endpoint call. The two surfaces then cannot drift, and the existing Jinja tests prove the lift is faithful.

**Files:**
- Create: `app/services/package_overview.py`, `tests/test_api_package_overview.py`
- Modify: `app/web/router.py` (the handler body), `app/api/data_packages.py`, `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- Produces:
  - `build_package_overview(package_id: str, *, came_from: str | None, preview_user: str | None, group_id: str | None) -> PackageOverview | None`
  - The route `GET /api/admin/data-packages/{pkg_id}/overview`, with `response_model=PackageOverview`, `Depends(require_admin)`, and 404 `data_package_not_found` for a missing id
  - The TS types `components['schemas']['PackageOverview']` and friends

- [ ] **Step 1: Read the handler end to end,** including `_simulate_preview_ctx`, `_access_group_ctx`, `_mode_words`, `sync_state_row_for_registry_row` and `HIDDEN_STATUSES` / `UNDELIVERABLE_STATUSES` (`app/services/stack_resolver.py`). Write down every key the template reads: `pkg`, `tables`, `source_types`, `sharing`, `delivery`, `preview_ctx`, `group_ctx`, `newest_sync`, `newest_sync_age_minutes`.

- [ ] **Step 2: Write the models.** Field names are the template's keys, so the Jinja context can be `overview.model_dump()` unchanged. Types come from what the handler computes; do not guess, copy them.

```python
class OverviewPackage(BaseModel):
    id: str; slug: str; name: str; description: str | None = None
    status: str; category: str | None = None; owner_name: str | None = None; owner_team: str | None = None
    # … every other `pkg.*` the template reads (read admin_package_detail.html)

class OverviewTable(BaseModel):
    id: str; name: str; bucket: str | None = None; source_type: str | None = None
    mode: str; last_sync: str | None = None; age_minutes: int | None = None
    status: str | None = None; missing: bool

class OverviewShare(BaseModel):
    grant_id: str; group_id: str; group_name: str
    requirement: Literal["available", "required"]; member_count: int; is_everyone: bool

class OverviewDelivery(BaseModel):
    auto_people: int; pulled: int; stale: int; optional_only: bool; cutoff_days: int
    withheld: Literal["hidden", "undeliverable"] | None = None; withheld_status: str | None = None
    nothing_to_deliver: bool

class OverviewPreview(BaseModel):   # ?from=simulate&user=…
    ...  # exactly the keys _simulate_preview_ctx returns

class OverviewGroup(BaseModel):     # ?from=group&group=…
    ...  # exactly the keys _access_group_ctx returns

class PackageOverview(BaseModel):
    package: OverviewPackage
    tables: list[OverviewTable]
    source_types: list[str]
    sharing: list[OverviewShare]
    delivery: OverviewDelivery
    preview: OverviewPreview | None = None
    group: OverviewGroup | None = None
    newest_sync: str | None = None
    newest_sync_age_minutes: int | None = None
```

The `...` bodies above are the one place this plan cannot copy the fields for you. Fill them from the two helpers' return dicts and leave no `dict[str, Any]`.

- [ ] **Step 3: Write the failing tests** (`tests/test_api_package_overview.py`), on the `seeded_app` fixture with the `_mk_pkg` helper pattern from `tests/test_web_admin_package_detail.py`:
  - 404 with `data_package_not_found` for `pkg_does_not_exist`.
  - 401/403 for the analyst and anonymous callers, whichever the router's `require_admin` gives elsewhere in `tests/test_api_data_packages*.py`.
  - A package with one registered table plus one grant returns `tables[0].name`, `sharing[0].group_name` and a `delivery` block.
  - The context branches: `?from=simulate&user=<seeded analyst email>` fills `preview`, `?from=group&group=<id>` fills `group`, and no query param leaves both `None`.
  - **Parity:** for the same fixture package, the Jinja page's rendered `#apd-count` text equals `len(overview.tables)`, and each `sharing[].group_name` appears in the HTML.

- [ ] **Step 4: Implement.**
  - Move the handler body into `build_package_overview`. The helpers move with it if nothing else in `router.py` uses them; otherwise the service imports them.
  - The handler becomes: build → 404 if `None` → render with `**overview.model_dump()` mapped onto the template's existing names.
  - Add the route to `app/api/data_packages.py`, declared **before** `GET "/{pkg_id}"` if the router would otherwise shadow it (FastAPI matches in order; `/{pkg_id}/overview` has two segments, so it should not, but check with a test).
  - Posture: copy the sibling `GET /api/admin/data-packages/{pkg_id}` entry's posture for `GET /api/admin/data-packages/{pkg_id}/overview`.
  - Triple surface: add a REST-only reason next to the other `_…_REASON` constants: "admin-only read model for the /admin/data-packages/{id} web page — the same data the grandfathered GET /api/admin/data-packages/{pkg_id} plus /api/admin/grants expose to CLI/MCP". Register it the way `_ADOPTION_REASON` is registered.
  - Regenerate the API types: `make update-openapi-snapshot && pnpm --dir web gen:api`. Commit both.

- [ ] **Step 5: Run the tests.**
  - `pytest tests/test_api_package_overview.py tests/test_web_admin_package_detail.py tests/test_web_admin_analyst_seam.py tests/test_admin_delivery_next_step.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_response_typing_ratchet.py -q`, all green without touching the Jinja tests.
  - Then `--lane impacted`.

- [ ] **Step 6: Commit.** `feat(api): typed overview for one data package; the admin page renders from it`

### Task 6: The `DetailPage` archetype

Per the inventory §4, a detail page has:
- a header with the entity's identity, status and actions (a destructive one behind a confirm);
- sections;
- related-record tables that are small index bodies without a page header;
- the four states plus "not found".

The legacy detail page also has notes (warning strips) above its sections and a right-hand column of facts. Those are slots.

**Files:**
- Create: `web/src/api/errors.ts` (+ test), `web/src/patterns/DetailPage.tsx`, `Note.tsx`, `KindGlyph.tsx`, `DetailPage.test.tsx`
- Modify: `web/src/patterns/index.ts`, `web/src/patterns/IndexPage.tsx` (the `ARCHETYPES` const moves to `index.ts`), `web/src/features/knowledge-digests/api.ts` (uses the shared `unwrap`), `web/src/patterns/patterns.css`

**Interfaces:**

```ts
// web/src/api/errors.ts
export class ApiError extends Error { constructor(message: string, readonly status: number) { super(message) } }
export async function unwrap<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T>  // throws ApiError
export function errorDetail(error: unknown, response?: Response): string                                    // moved from the pilot
// web/src/patterns/Note.tsx — a warning/info strip with an optional link action
export interface NoteProps { tone: 'warn' | 'info'; id?: string; children: ReactNode; action?: { label: string; href: string } }
// web/src/patterns/DetailPage.tsx
export interface DetailSection { id: string; title: string; meta?: ReactNode; actions?: ReactNode; body: ReactNode; footer?: ReactNode }
export interface DetailPageProps<T> {
  query: QueryLike<T>
  header: (entity: T) => PageHeaderProps
  notes?: (entity: T) => ReactNode          // zero or more <Note>
  sections: (entity: T) => DetailSection[]  // main column
  aside?: (entity: T) => DetailSection[]    // facts column
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode                       // shown when query.error is ApiError with status 404
  children?: ReactNode
}
```

- [ ] **Step 1: Write the failing tests:**
  - `errors.test.ts`: `unwrap` resolves data; it throws an `ApiError` carrying the status and the server's `detail`.
  - `DetailPage.test.tsx`:
    - loading shows only the loading message;
    - an `ApiError(404)` shows `notFound`;
    - another error shows `failed`;
    - data renders the header, then the notes, then the sections in order, with the aside present only when given;
    - each section renders its title, meta, actions and footer;
    - a section body can be an `IndexBody` (the related-table case).

- [ ] **Step 2: Implement.** Lift the markup from `admin_package_detail.html`: the `.apd-cols` two-column layout becomes a generic `detail-page__cols` / `detail-page__main` / `detail-page__aside` in `patterns.css`, with the same breakpoints the `.apd-*` rules use and `--ds-*` tokens only. Sections render as the app's `section-card` markup (`css/section_card.css`). Also:
  - `KindGlyph` ports the SVG that `app/web/static/js/kind_glyph.js` returns for `group` (and only the kinds a page uses) into JSX, so no page needs `innerHTML`.
  - Point the pilot's `api.ts` at the shared `unwrap`.

- [ ] **Step 3: Run the checks.** `pnpm --dir web check` is green and the SPA entry is still ≤ 150 KB gzip.

- [ ] **Step 4: Commit.** `feat(web): DetailPage archetype`

### Task 7: The React data-package detail page, not yet flipped

**Files:**
- Create:
  - `web/src/routes/admin/data-packages/$package_id.tsx`
  - `web/src/features/data-package-detail/`: `api.ts`, `types.ts`, `sections.tsx` (tables, sharing, glance facts, "appears as"), `notes.tsx`, `delivery.ts`, `delivery.test.ts`, `DataPackageDetail.test.tsx`
  - `app/web/static/css/admin_package_detail.css`
- Modify: `app/web/templates/admin_package_detail.html` (inline `<style>` out, `<link>` in), `app/web/router.py` (stack the `/_legacy` decorator), `src/audit_posture.py`, `web/spa-routes.json`, `web/src/routeTree.gen.ts` (regenerated by the build)

**Interfaces:**
- Consumes:
  - `DetailPage`, `IndexBody`, `Note`, `KindGlyph` (Task 6)
  - `PackageOverview` types (Task 5)
  - `ENTITIES["data_package"]` (Task 1)
- Produces: the `web/spa-routes.json` entry below, still `spa: false`:

```json
{ "path": "/admin/data-packages/{package_id}", "spa": false, "title": "Data package", "chrome": "admin",
  "entity": "data_package", "admin": true,
  "stylesheets": ["css/section_card.css", "css/admin_package_detail.css"] }
```

- [ ] **Step 1: Extract the CSS.**
  - Move lines ~81–160 of `admin_package_detail.html` (the `.apd-*` rules) verbatim into `app/web/static/css/admin_package_detail.css`, and link it from the template's `head_extra`.
  - Run `pytest tests/test_design_system_contract.py tests/test_web_asset_reachability.py tests/test_web_admin_package_detail.py -q`. Fix any raw `#hex` or `var(--primary)` that the contract now sees.
  - Commit this separately (`refactor(web): package detail styles into their own stylesheet`); it is the reviewable no-op.

- [ ] **Step 2: Add the twin.**
  - Stack `@router.get(f"{LEGACY_MIRROR_PREFIX}/admin/data-packages/{{package_id}}", response_class=HTMLResponse, include_in_schema=False)` above the canonical decorator, the way the pilot does (`app/web/router.py` ~11486).
  - Posture: `"GET /_legacy/admin/data-packages/{package_id}": "exempt:ui_support"`.
  - Test: `/_legacy/...` renders the same page for admin and 404s for a missing id. Add it to `tests/test_web_admin_package_detail.py`.

- [ ] **Step 3: Pure logic first.**
  - `delivery.ts` ports the six branches of the template's inline script (lines ~401–543) to `deliveryLines(d: OverviewDelivery): { text: string; href?: string }[]`, copying every string exactly, including the one that links to `/admin/sync`.
  - `delivery.test.ts` pins one case per branch with the legacy strings.
  - `notes.tsx` renders `<Note>`s for:
    - the preview context: "Re-check X →";
    - the group context;
    - "This package carries no tables" with "+ Add tables";
    - "Shared with nobody" with "+ Share with a group".

  Each note keeps the legacy id (`apd-preview-note`, `apd-group-note`, `apd-unshared-note`) so deep links and the Jinja tests' selectors keep meaning something.

- [ ] **Step 4: Write the failing page test** (`DataPackageDetail.test.tsx`), with the fetch-stub harness from the pilot test (`vi.stubGlobal('fetch', …)`, handler map by `METHOD pathname`, `createApiClient('csrf-test', 'http://localhost')`). One `it` each:
  - loading;
  - a 404 shows "not found";
  - a 500 shows "failed";
  - the title and the "No description yet — …" fallback;
  - the back link in all three forms: "← Packages", "Back to preview: X" (`?from=simulate&user=`) and "Back to {group}";
  - a table row showing mode, "never" and "no longer in the table registry";
  - the empty-tables state;
  - share rows with the group glyph and member count;
  - the "Edit access" link;
  - the footer link to `/admin/access`;
  - each "Reaches" variant: "Nobody — draft", "Nobody yet — coming soon", "N automatically";
  - Owner shown only when set;
  - "Edit details…" → `/admin/data-packages/{id}/edit` and "Open analyst page →" → `/catalog/p/{slug}?from=admin`;
  - `document.title` becomes `{name} — Data — {instance}` (read the instance name from `Route.useRouteContext().bootstrap.instance.name`).

  The page is read-only, as the legacy one is: every verb is a link, so there are no mutations and no confirm.

- [ ] **Step 5: Implement.**
  - `api.ts`: `overviewApi(api).get(packageId, search)` calls `api.GET('/api/admin/data-packages/{pkg_id}/overview', { params: { path: { pkg_id }, query: { from, user, group } } })` through `unwrap`.
  - Forward only the three known query params, taken from the route's validated search. Declare `validateSearch` with zod on the route: `from?: 'simulate' | 'group'`, `user?: string`, `group?: string`.
  - The route file holds `useQuery({ queryKey: ['package-overview', package_id, search], … })` plus one `<DetailPage …>`, whose `header`, `notes`, `sections` and `aside` come from the feature folder.
  - Tables use `IndexBody` with `tableClassName="ds-table"`, matching the legacy `table#apd-tables.ds-table`.
  - Every link must be a plain `<a href>`: the targets are Jinja pages and must load from the server.

- [ ] **Step 6: Run the checks.**
  - `pnpm --dir web check`: the guard passes because the root is `DetailPage`; confirm the bundle size.
  - `pytest tests/test_spa_shell.py -q`: `test_real_route_list_is_valid` accepts the new entry.
  - `--lane impacted`.

- [ ] **Step 7: Commit.** `feat(web): React data-package detail page (not yet served)`

### Task 8: Verify, flip, measure, and open PR C

- [ ] **Step 1: Run the gates with the route flipped locally.** Set `"spa": true` and `pnpm --dir web build`, then start `serve.sh` as in Task 2 Step 6 and run `pnpm --dir web gates`. All of these must hold:
  - `structure`: zero findings for `/admin/data-packages/{package_id}` against its `/_legacy` twin on the seeded package.
  - The a11y twin audit is no worse than legacy. Re-record the allowlist only if it shrinks.
  - The selftest is exact.
  - The pixel diff is attached to the PR as a review aid.

  If `structure` reports a difference, fix the React page; the twin is the reference. The only exceptions are an archetype-level difference the spec allows (layout, never content) or an agreed legacy defect named in the PR body.

- [ ] **Step 2: Flip in the repo.**
  - Commit `"spa": true`.
  - Re-point every test that asserts server-rendered HTML of `/admin/data-packages/{id}` to `/_legacy/admin/data-packages/{id}`: `tests/test_web_admin_package_detail.py`, `tests/test_web_admin_analyst_seam.py` (~169, 223, 235, 409, 434), `tests/test_admin_delivery_next_step.py`, and any hit of `grep -rln "admin/data-packages/" tests/ | xargs grep -ln "pkg_\|package_id"`.
  - Tests of auth or 404 behaviour keep the canonical path, because the shell now answers those.
  - Add shell tests to `tests/test_spa_shell.py`: the canonical path serves the shell for an existing id, answers 404 for a missing one, `/admin/data-packages/new` still serves the builder, and `/admin/data-packages/{id}/edit` still serves Jinja.
  - Check `tests/db_pg/test_endpoints_smoke.py` (~3672) still passes.
  - If `web/mirrors.json` exists on `main` by now, add the entry per Plan C Task 8.

- [ ] **Step 3: Test the lanes.** `pytest tests/test_spa_role_parity.py -q` covers the five roles on the new route. Then `--lane impacted`, then `--lane fast`, then `pnpm --dir web check`.

- [ ] **Step 4: Changelog and docs.**
  - `changelog.d/spa-data-package-detail.md`:
    - under `### Changed`: "The admin data-package page (`/admin/data-packages/{id}`) is now rendered by the web app's React layer; it shows the same information and links. The server-rendered page remains at `/_legacy/admin/data-packages/{id}`."
    - under `### Internal`: the overview endpoint and `DetailPage`.
  - `docs/frontend-spa.md`: under *Pilot scorecard*, create a section if none exists, with a **Decision gate #2** row for this page:
    - calendar days and PR count from the Task 5 branch to this flip;
    - review rounds until clean, and findings from `/agnes-review` and from the PR's automated review (filled in once the reviews are in);
    - tests added (Vitest `it` count plus pytest count);
    - the axe count for React vs. legacy;
    - the SPA entry gzip size.

  Say plainly that the number includes building `DetailPage` once.

- [ ] **Step 5: Review and PR C.**
  - Run `/agnes-review`.
  - Open PR C ready, with the before/after screenshots, the structural-gate output and the gate #2 numbers in the body, and bind it with `ccd_pr`.
  - Do not merge and do not arm auto-merge.
  - Address review findings on the ready PR, and update the scorecard's review-rounds figure when the reviews settle.

---

## Self-review

- **Spec coverage.**
  - ADR-FE-6 / §7.3: the archetypes, the parts, `bespoke.json`, the guard and the lint rules (Task 4, with `DetailPage` in Task 6), the rule text (Task 4 Step 6), and the post-edit hook notice (Task 4 Step 6).
  - §11: the structural gate, whose four parts are Task 3 Steps 3–6 plus the existing a11y twin audit; the pixel mode demoted in the same PR (Task 3 Step 5).
  - Plan C item 0: IndexPage (Task 4), the parameterized-route gate hole closed before the flip in the same slice (Tasks 1–2 in PR A), the detail page (Tasks 5–8), and gate #2 measured (Task 8 Step 4).
  - Deviations are recorded in the spec (Task 4 Step 7).
- **Known unknowns handed to the executor with a precise place to read:**
  - the Jinja 404 shape (router.py ~8512);
  - the grants API request model (`/api/admin/grants`);
  - the preview/group ctx keys (`_simulate_preview_ctx`, `_access_group_ctx`);
  - the shared content-root selector (the two shell templates);
  - the exact posture value (the sibling entry).

  Each has an explicit "read X, copy it, do not guess" instruction. Anything that does not resolve that way is a stop-and-ask.
- **Type consistency.**
  - `QueryLike`, `PageHeaderProps`, `IndexBody`/`Column`, `ViewState`, `ApiError`/`unwrap`, `DetailPage`/`DetailSection`/`Note` and `PackageOverview` are used under one name throughout.
  - `ARCHETYPES` moves from `IndexPage.tsx` to `patterns/index.ts` in Task 6, and the guard's import follows it.
  - The param name `package_id` is identical in `spa-routes.json`, `ENTITIES`, the route file `$package_id.tsx` and the pages.json template.
