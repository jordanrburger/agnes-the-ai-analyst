# Web frontend: language-agnostic contracts, then a React + TypeScript SPA

**Status:** proposed · **Date:** 2026-09-23 · **Tracking:** frontend issues in the
product tracker (`TCRD-…`); the perf items TCRD-217, TCRD-295 and TCRD-298 are
backend-owned and explicitly out of this spec's scope.

**Plans implementing this spec:**

- [`../plans/2026-09-23-frontend-contracts.md`](../plans/2026-09-23-frontend-contracts.md) — Plan A, contracts (brand JSON, typing ratchet, UI vocabulary, desktop/web gap runbook)
- [`../plans/2026-09-23-frontend-parity-gates.md`](../plans/2026-09-23-frontend-parity-gates.md) — Plan B, visual-parity + accessibility gates over the existing pages
- [`../plans/2026-09-23-frontend-spa-shell-and-pilot.md`](../plans/2026-09-23-frontend-spa-shell-and-pilot.md) — Plan C, the SPA shell, the first migrated route, the typed API client

**Evidence behind ADR-FE-6:** [`2026-09-25-web-page-archetype-inventory.md`](2026-09-25-web-page-archetype-inventory.md) — every page template sorted by kind, with what each kind rebuilds page by page

---

## 1. Problem

The web UI is a FastAPI + Jinja2 application with vanilla-JS ES modules and no
frontend toolchain at all: no `package.json`, no bundler, no TypeScript, no
linter, no JS tests. Measured on `main` at 7ab7f1c0a:

| Measure | Value |
|---|---|
| Lines under `app/web` | ~201 000 |
| `app/web/router.py` | 15 755 lines, 134 web routes |
| `/api/` routes | 703 — the liveness census is the inventory of record; the typing split (113 declare `response_model=`, 326 return a bare `dict`) was measured on the analysis snapshot, which had 699 |
| Templates | 164 files (census); the rendering split (80 pure server-rendered, 61 fetch JSON client-side) covers the 141 page templates of the analysis snapshot, i.e. excluding `_*` partials and `macros/` |
| `innerHTML` assignments | 797 |
| Duplicated helpers | `esc` ×30, `toast` ×18, `api` ×15, `escapeHtml` ×12, `openModal`/`closeModal` ×10 |
| Chat client | `chat.js`, ~12 800 lines over a WebSocket |
| Tests asserting on template internals | 75 files reference `app/web/templates` |
| HTML page weight | 99 pages, average 138 KB, max 534 KB, `Cache-Control: no-store` |

The tracker's frontend backlog (59 of 194 issues) splits into 36 that are
framework-independent (copy, empty states, layout bugs), 10 where a typed stack
would have prevented the bug (wrong field names, drifted response shapes), and
13 that are state-correctness bugs (stale panels after a mutation, duplicated
handlers). The 129 backend issues do not move whatever the frontend does.

What actually hurts the team is not the framework. It is the absence of
**contracts**: every agent-authored page re-derives the API shape from a
`-> dict` route, re-implements escaping and toasts, and re-invents empty/error
states. That is why the same bug lands ten times.

A native SwiftUI macOS client (`clients/macos/`, 19 files, CLI-backed, no
WebView) already exists and is preferred by users for chat. It consumes the same
API and has the same missing-contract problem from the other side.

## 2. Goal

Rewrite the web frontend as a React + TypeScript single-page application on the
company UI platform (`@keboola/design`, TanStack, Vite) **without any current
user losing anything**: same data, same actions, same permissions, same URLs,
same login, same keyboard paths. What users *do* see change is intentional:
pages of the same kind converge on one shared layout (ADR-FE-6), so a visual
difference is the product becoming consistent, never an accident of the port —
while every feature the frontend needs (brand, API shape, UI
vocabulary, route ownership) becomes a **language-agnostic contract** that the
web app, the native desktop client, the CLI and future MCP consumers all read.

Success criteria, all machine-checked:

1. Every migrated page passes the **structural-parity** gate against its
   legacy rendering — the same records and fields, every action, the same
   answer per role (ADR-FE-6, §11) — and the accessibility gate (no axe
   violation from the WCAG 2.1 AA tag set outside the page's shrink-only
   allowlist, whatever axe's `impact` says; never more than its legacy twin).
   Its visual baseline is its own, recorded deliberately in the flip PR and
   guarded by the parity gate's `selftest` mode from then on.
2. Every API route the SPA calls has a Pydantic `response_model`; the SPA's
   client is generated from the committed OpenAPI snapshot; the count of
   untyped routes can only shrink (Plan A ratchet).
3. Brand is one JSON file validated by one JSON Schema, consumed by Python
   (legacy CSS variables), by the SPA (design-system tokens) and later by
   Swift. A customer brand never lives in this repository.
4. No Node runtime in production: the SPA is static files served by FastAPI.
5. Cookie auth, CSRF, WebSocket chat and SSE streams are unchanged.

## 3. Non-goals

- **Next.js / SSR / any Node server in production.** The backend is FastAPI and
  stays so. SSR would add a second runtime, a second auth hop and a second
  deploy surface for pages whose first paint is already a Jinja render behind
  `no-store`. See §6.
- **Flutter / Kotlin Multiplatform / one language for every head.** Web, native
  macOS and CLI stay separate thin heads over thick contracts; see §5.
- **Looking like the company brand.** The product is white-label; the default
  brand reproduces today's `paper` theme's tokens — colour, type, radius,
  spacing — exactly. Page *layout* is not a token and does converge
  (ADR-FE-6).
- **Module federation or runtime micro-frontends.** One Vite build, one
  manifest; gradual replacement happens route-by-route on the server side.
- **Backend rewrite or router split.** `app/web/router.py` shrinks by deleting
  routes as they migrate, not by refactoring what stays.
- **New product features during the migration.** Parity first.

## 4. Decision record

**ADR-FE-1 — React + TypeScript SPA on the company UI platform is the target.**
Supersedes the consistency note in
`docs/superpowers/specs/2026-05-28-cloud-claude-code-design.md:343` and the
non-goal in `2026-07-23-data-apps-wave3-ai-authoring-design.md:25`, both of
which argued against a JS toolchain *for the pages those specs shipped*, not as
a standing architecture rule. Neither is a blocker; both are noted here so the
next reader does not rediscover them.

Alternatives weighed and rejected:

| Option | Why not |
|---|---|
| Keep Jinja2 + vanilla JS, add ESLint/TS via JSDoc | Fixes tooling, not contracts. 797 `innerHTML` sites stay hand-escaped; state bugs stay. |
| Jinja2 + htmx / Alpine | Server-driven partials fit list pages but not chat (streaming, optimistic UI, 12 800 lines of client state). Two mental models forever. |
| Next.js / Remix (SSR) | Second runtime in prod; duplicates auth/CSRF; no benefit for authenticated, `no-store` pages. |
| Flutter / KMP for web + desktop | Web Flutter is canvas-rendered (a11y, text selection, SEO of docs pages suffer); the native SwiftUI client already wins on UX. Agents make per-head feature work cheap; contracts make it safe. |
| Own design system from scratch | The company already maintains one with a11y, theming and a validation CLI. Consuming it costs a `package.json`; building one costs a team. |

**ADR-FE-2 — TanStack Router (file-based) rather than React Router.**
Rationale in §8.

**ADR-FE-3 — Gradual replacement is decided server-side, not in the browser.**
A JSON list of SPA-owned paths is read by FastAPI; a path either renders the
SPA shell or the legacy template. The SPA never tries to render a path it does
not own. See §7.

**ADR-FE-4 — A migrated page is a mirror, and every mirror is registered.**
Flipping a page does not remove the old one: until its Jinja template is
deleted in Phase 6 the page has two heads, plus whatever legacy CSS and JS the
two share. That is a standing fact about the tree, not about one pull request,
so it is recorded in the tree. `web/mirrors.json` gains one entry per flipped
page naming both heads and every shared file; a post-edit hook names the twin
whenever an agent edits a file that appears in an entry; a freshness test keeps
the registry and `web/spa-routes.json` in step. Silent drift between two heads
is the failure mode this migration produces *by construction*, and the pilot
produced three of them in its first days — row-action markup that stacked
instead of sitting inline, a scroll-cue module the React mount never registered
with, and legacy `:root` tokens the design system redefined in an incompatible
format. All three were found by a person comparing the two pages in a browser,
none by a gate. See §7.

**ADR-FE-5 — New features are built on the target head, and a feature request
never reorders the migration.**
From the pilot's flip onward a brand-new page is React and has no Jinja twin,
so it costs one head rather than two. A change to a page that has not been
migrated yet stays in Jinja and does *not* pull that page's migration forward:
migration order belongs to the roadmap (§16), not to whoever files the next
feature. The one sanctioned exception is explicit and recorded — flip the page
first as its own change under the parity gate, then build the feature on the
React head. Without this rule every feature becomes an argument about which
stack it belongs in, and the migration and the product backlog take turns
blocking each other. See §7.

**ADR-FE-6 — Pages compose from a closed set of archetypes, and parity is
structural, not pixel.**
The inventory counted 105 page templates: 32 index pages, 19 detail pages and
14 form or settings pages hold 81 % of all template lines. The 32 index pages
reach for five different page shells, name their empty state 31 different
ways and carry 10 239 lines of page-local CSS; a shared table macro exists and
no page calls it. That is what agents produce when every page is built from
primitives: each new page is a fresh answer to "what does a list look like".
A pixel-parity port would carry all 31 empty states into React, and into every
page an agent later copies from.

So the React head gets one layer between the design system and the routes:
`web/src/patterns/` holds `IndexPage`, `DetailPage` and `FormPage` (settings is
`FormPage` without an entity), built only from `@keboola/design` components.
Each archetype owns the parts every page of its kind rebuilds today — header
and primary action, toolbar, table or card body, the UI-vocabulary states
(`nothing_found`, `empty`, `blocked`, `failed`) plus loading, confirm on
destructive actions, save bar — and exposes them as typed slots, not as
styling knobs. A route renders exactly one archetype at its root. A page that
needs an element the archetypes lack gets it by extending the pattern in its
own change, which then reaches every page of that kind; a page never builds it
locally. `DashboardPage` and `ContentPage` wait until two pages of their kind
migrate; the bespoke workspaces (chat, the ontology builder, the studio) are
on an explicit allowlist and still use the archetypes' parts.

This changes what parity means. The legacy page is the specification of what
the user can *do*, not of how it looks: a flip must show the same records and
fields, offer every action the legacy page offers, answer each seeded role the
same way, and have no more axe violations. The screenshot diff against
`/_legacy` stays, as a review aid in the flip PR. The React page's own baseline
is recorded deliberately in that PR, and `selftest` guards it from then on.
A change to an archetype re-records the baselines of every page built on it,
in the same change, because that is the change working as intended.

Rejected: *port first at pixel parity, unify later* — it doubles the work per
page and the "later" pass is a second migration nobody schedules; *a style
guide with no component* — the guide exists (`design-system.md`) and the
inventory is what agents built beside it; *one generic `Page` with every
option* — it moves the reinvention into props. See §7.3 and the inventory.

**Amendment (2026-09-25).** The first archetype, `IndexPage`, emits the app's
existing design-system class vocabulary (`page-header`, `data-table`,
`modal-card`) rather than `@keboola/design` React components: every other page
and the shared chrome already render that vocabulary, the pilot only imports
`@keboola/design` as CSS, and swapping the markup underneath is itself a
pattern-only change ADR-FE-6 wants done once per archetype, not deferred.

**ADR-FE-7 — A self-contained new widget may be a React island inside a
page that is still Jinja.** *Superseded (TEAG-1610): no Jinja page is left,
so the island registry (`ISLAND_ENTRIES`, `spa_island_tags`) is deleted and
every widget is a module the SPA imports. A reader-host page that needs React
builds its own Vite entry under `web/src/reader/` (decision D65).*
ADR-FE-5 keeps a change to an unmigrated page in Jinja. The exception is a
widget whose whole UI is new — nothing on the legacy page to mirror — and
that the page's own migration would otherwise have to port from vanilla JS.
Such a widget is built once, in React, as an *island*, under five rules:
(1) it is another `input` of the one Vite build and is listed in
`app/web/spa.py::ISLAND_ENTRIES` — an entry not listed there cannot be
emitted; (2) the host page talks to it through documented DOM events only,
never through globals or shared module state; (3) it mounts into an element
carrying `data-agnes-island="<name>"`, `data-agnes-spa-portal` and the
`tailwindcss-preflight` class, which is what scopes the design-system and
brand tokens to it; (4) the host page works without it — a missing bundle
emits nothing, and the host falls back to its existing behaviour when the
mount never reports `data-ready`; (5) when the host page flips, the React
page imports the island's component directly and the entry, the events and
the `ISLAND_ENTRIES` row are deleted in that flip. An island is not a mirror
(ADR-FE-4): it has no legacy twin to register.

## 5. Architecture: thin heads, thick contracts

```
                 ┌──────────────────────────────────────────────┐
                 │               CONTRACTS (this repo)          │
                 │  tests/snapshots/openapi.json  (768 paths)   │
                 │  config/schemas/brand.schema.json            │
                 │  config/schemas/ui-vocabulary.json           │
                 │  web/spa-routes.json                         │
                 │  web/mirrors.json                            │
                 │  AG-UI event names (app/api/agent_sse.py)    │
                 └───────┬───────────────┬──────────────┬───────┘
                         │               │              │
              generated  │     generated │     read at  │
              TS client  │   Swift client│     startup  │
                         ▼               ▼              ▼
                 ┌────────────┐  ┌──────────────┐  ┌──────────────┐
                 │ React SPA  │  │ SwiftUI app  │  │ FastAPI      │
                 │ (web/)     │  │ clients/macos│  │ app/web/*.py │
                 └────────────┘  └──────────────┘  └──────────────┘
```

Each contract has one owner file, one validator, and one CI guard:

| Contract | Owner | Consumers | Guard |
|---|---|---|---|
| API shape | `tests/snapshots/openapi.json` (regenerated by `make update-openapi-snapshot`) | `web/src/api/schema.d.ts` via openapi-typescript; Swift via swift-openapi-generator (Phase 6) | `tests/test_openapi_snapshot.py`; typing ratchet `tests/test_api_response_typing_ratchet.py` |
| Brand | `config/schemas/brand.schema.json` (JSON Schema 2020-12 mirroring `@keboola/brand-registry` 1.9.4 `brandSchema` + `extensions.agnes`) | `app/branding.py` → legacy `--ds-*` CSS and SPA `R G B` tokens; Swift later | `tests/test_branding.py` incl. parity of `config/brands/agnes-paper.json` with `design-tokens.css` |
| UI vocabulary | `config/schemas/ui-vocabulary.json` (state kinds `nothing_found`, `empty`, `blocked`, `failed`; AG-UI event names) | Jinja `macros/_state.html`, SPA `EmptyState`/`ErrorState` mapping, `agent_sse.py` | `tests/test_ui_vocabulary_contract.py` |
| Route ownership | `web/spa-routes.json` | `app/web/spa.py`, `web/src/routeTree.gen.ts` | `tests/test_spa_shell.py` + `web/src/spa-routes.test.ts` |
| Mirrors (which pages currently have two heads) | `web/mirrors.json` | `scripts/frontend_mirror_notice.py` (post-edit hook), `web/gates/pages.json`, `.claude/rules/frontend-mirrors.md` | `tests/test_frontend_mirrors.py` |
| Page archetypes (what a page is made of) | `web/src/patterns/` + the bespoke allowlist `web/src/patterns/bespoke.json` | every route under `web/src/routes/`, `.claude/rules/frontend-patterns.md` | `web/src/patterns/archetype-guard.test.ts` + ESLint `no-restricted-imports` in `web/src/routes/**` |

## 6. SPA hosting: FastAPI serves it, no Node in production

- Vite builds to `app/web/static/spa/` (gitignored) with a `manifest.json`.
  Assets are content-hashed under `/static/spa/assets/*`; `VersionedStaticFiles`
  treats that prefix as immutable even without `?v=`.
- `app/web/spa.py` owns one FastAPI router (`spa_router`) registered **before**
  `web_router` (the catch-all). For every entry in `web/spa-routes.json` it adds
  a GET route that runs the same auth dependency the legacy page used
  (`require_admin` / `get_current_user`), evaluates the entry's feature guard
  (redirect 302 to `/` when off, exactly as the legacy route does), and renders
  `spa_shell.html`.
- `spa_shell.html` **extends `base_ds.html`**, so the rail chrome, favicon,
  `custom_scripts`, theme attributes and `_theme.html` overrides are the same
  bytes as on legacy pages. The SPA mounts into `{% block content %}`:
  `<div id="agnes-spa">` containing
  `<div data-agnes-spa-portal class="tailwindcss-preflight"></div>` for Radix portals.
- A `<script id="agnes-bootstrap" type="application/json">` block carries what
  Jinja already knows: `user`, `csrf_token`, `instance` (`name`, `brand`,
  `brand_short`, `theme`, `nav_style`), `features` (the route guards' current
  values), `route` and `routes` (the server-owned SPA route list). The brand
  token map is **not** in the JSON: the shell emits it as CSS (`--ds-*` under
  `#agnes-spa`), so the bundle reads tokens exactly the way every Jinja page
  does — and only when an operator brand is active or the instance theme is
  `paper`. The bundled default brand is generated from the paper theme, so on
  an explicit `blue`/`navy`/`dark` the SPA inherits the theme's variables
  instead of being repainted paper. The SPA never fetches its own bootstrap.
- Missing manifest (Node not run, Python-only test lane) renders the shared
  `failed` state panel instead of a 500; Python tests never need Node.
- Dev: `LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173` switches the shell to the
  Vite dev server's module script; Vite proxies `/api`, `/auth` to `:8000`.
- Docker: a `node:22-alpine AS web` stage runs `pnpm install --frozen-lockfile
  && pnpm build`; the `app` stage `COPY --from=web`s the output. Same in
  `tests/e2e/Dockerfile.e2e`.

Why not SSR: every authenticated page is `no-store` today and renders behind a
cookie check; there is no crawler, no cold first paint to optimise, and the
bootstrap JSON gives the SPA everything a server component would. SSR buys a
Node process, a duplicated auth path and a second place to leak state.

## 7. Chrome and gradual replacement

Phase 3–5 pages are **islands inside the Jinja shell**: the rail, topbar,
hero and flash areas stay server-rendered; only `{% block content %}` is React.
Consequences:

- Navigation between an SPA route and a legacy route is a full page load, which
  is what happens today between any two pages. `<Link>` is used only between
  SPA-owned routes; legacy destinations are plain `<a href>`.
- The root route's `notFoundComponent` hard-navigates
  (`window.location.assign(pathname)`) whenever the pathname is not in the
  bootstrap `spa_routes`, so a stale in-app link can never render a blank SPA.
- Rail active-state for SPA sub-routes is driven by a `data-active-route`
  attribute the shell sets from the request path (Phase 4).
- Phase 6 replaces the Jinja chrome with the design system's `AppShell`, and
  only then may `ThemeProvider` mount at the root (see §9).

### 7.1 Mirrors and the registry (ADR-FE-4)

A flip creates a mirror and leaves it standing for the rest of the migration.
The two heads share more than the URL: the same page CSS, the same legacy JS
modules, the same `:root` token namespace, the same DOM contracts those modules
bind to. Every one of those is a place where changing one head silently changes
the other's behaviour, or fails to.

The parity gate (Plan B) compares the two *renderings* on the pilot's own
route, which catches drift only where a gate is already pointed and only for
what a screenshot can see. The registry covers the other direction — the moment
of editing, on any file in the pair:

- **`web/mirrors.json`** is the list of pages that currently have two heads.
  One entry per flipped page: canonical path, `/_legacy` path, the date of the
  flip, and `shared` — every file both heads depend on, each with a one-line
  note saying what the dependency is. An entry is *removed* in the same commit
  that deletes the page's Jinja template, which makes the file the migration's
  burn-down list as well as its warning list.
- **A post-edit hook** (`scripts/frontend_mirror_notice.py`, an arm of the
  existing `scripts/post-edit-quality.sh`) fires on an edit to any path an
  entry names and prints the twin, the note, and the command that compares the
  pair. This is the just-in-time half: it arrives when an agent touches the
  file, not at session start, and it is matched on the path rather than on a
  model's judgement of relevance.
- **`.claude/rules/frontend-mirrors.md`** carries the standing rule for the
  agent that reads project rules at session start. It stays one constant-size
  file that points at the registry — it does not grow a paragraph per migrated
  page, or it becomes the context nobody reads.
- **`tests/test_frontend_mirrors.py`** is the freshness guard: every `spa: true`
  route in `web/spa-routes.json` that still has a Jinja template has an entry,
  every path an entry names exists, and every mirrored route is in
  `web/gates/pages.json` so the parity gate actually covers the pair.

### 7.2 Building a new feature during the migration (ADR-FE-5)

The migration window is long enough that ordinary product work happens inside
it, and the cost of leaving that unstated is not a bad page — it is the weekly
argument about whether this feature should wait, and a migration whose order is
set by whoever filed the last request.

| The work | Where it is built | Its gate |
|---|---|---|
| A brand-new page | React, `spa: true`, **no `/_legacy` twin and no mirror entry** — it has no prior rendering to be at parity with | the parity gate's selftest + a11y gate + design-system contract + the page's own tests. Not the *legacy* comparison: that one diffs the React head against the Jinja one, and this page has only the one head |
| A change to an already-flipped page | Both heads, in one change | parity gate + the hook's twin notice |
| A change to a page still on Jinja | Jinja. It does **not** trigger that page's migration | the existing gates for a Jinja page |
| A feature that needs a page migrated first | flip the page as its own change, then build the feature on the React head | the flip carries the parity gate; the feature carries the new-page gates |

Two rules make this hold rather than merely describe it:

- **No new legacy contract.** New work never adds a global file under
  `app/web/static/css/` or `app/web/static/js/` that a future React head would
  have to mirror. New styling lives in the React feature or in the design
  system; new behaviour lives in the component. Every mirror defect the pilot
  hit came from exactly such a shared file.
- **New endpoints are typed from the first commit** — `response_model` plus the
  typing ratchet (Plan A) — so a new page never owes an API migration later.

This means a new React-only page, which `web/spa-routes.json` must be able to
express: `SpaRoute` carries `legacy: bool = True`, and `legacy: false` declares
a route with no Jinja twin, no `/_legacy` registration and no mirror entry.

### 7.3 Page archetypes (ADR-FE-6)

```
@keboola/design      components, tokens, a11y        (the company's)
      │
web/src/patterns/    IndexPage · DetailPage · FormPage
      │              + parts: PageHeader, StateView, ConfirmAction, SaveBar
      │
web/src/routes/      one file per route: data hooks + one archetype
```

- **What an archetype is.** A React component with typed slots for the content
  that differs between pages of its kind (columns, fields, actions, filters)
  and fixed structure for what does not. `IndexPage` takes a query, a column
  or card definition, filters, a primary action and a row link; it renders the
  header, toolbar, body, pagination and all four vocabulary states itself.
  `DetailPage` takes the entity query, header fields, actions and sections,
  whose related-record tables reuse `IndexPage`'s body. `FormPage` takes a
  schema of sections and fields bound to the API's request model and its error
  payload; it renders validation, the save bar and the leave warning.
- **The guard.** `archetype-guard.test.ts` parses every route file and fails
  unless the route component's root is an archetype, or the route is in
  `bespoke.json` with a one-line reason (reviewed like the a11y allowlist,
  and expected to stay short: three entries at the time of the inventory).
  ESLint's `no-restricted-imports` bars the design system's layout and table
  components from `web/src/routes/**`, so those reach a page only through a
  pattern; leaf components (badge, icon, link) stay importable.
- **The rule for agents.** `.claude/rules/frontend-patterns.md`, loaded for
  `web/src/**`: find the archetype first; a missing element is a pattern
  change in its own PR with its own story and test, never a local component.
  The post-edit hook names the rule when a route file grows a component the
  patterns already provide.
- **Parity at the flip.** The flip PR carries (a) a record-and-field check —
  the same seeded rows and visible fields on both heads, compared as text, not
  pixels; (b) an action inventory — the accessible names of every button, link
  and form on the legacy page, each present on the React page or listed with a
  reason; (c) the page's existing role tests (the four seeded
  roles — admin, km_admin, analyst, viewer — plus anonymous) passing against the React head; (d) axe not worse than the twin;
  (e) before/after screenshots for the reviewer, and the React page's own
  baseline recorded in `web/gates/`.
- **Order.** The pilot (`/admin/knowledge-digests`) lands at pixel parity as
  built, then the first pattern change extracts `IndexPage` from it and
  re-records its baseline — the pilot becomes the first archetype page rather
  than a one-off. The second migrated page is a detail page, so both
  foundational archetypes exist before the waves open.

## 8. Routing: TanStack Router

Decision: `@tanstack/react-router` with file-based routes via
`@tanstack/router-plugin/vite`, plus `@tanstack/react-query` for server state.

Why it fits the gradual replacement, despite the concern that a
"framework-style" router might fight a server-owned route table:

- Ownership is decided in Python from `web/spa-routes.json`. The client router
  only ever mounts on a path the server already chose to serve as SPA. There is
  no client-side ambiguity to resolve, so any router works; the question is
  which one gives the best type safety and the least custom glue.
- The generated `routeTree.gen.ts` is a machine-readable list of client routes.
  `web/src/spa-routes.test.ts` reads its `FileRoutesByFullPath` keys and asserts
  two directions: every generated route has an entry in `web/spa-routes.json`,
  and every `spa: true` entry has a generated route (a `spa: false` entry may
  still lack one — listed, not yet built). A route added on one side without
  the other fails CI. React Router's config-object routes can be checked the
  same way, but only after hand-maintaining a parallel list.
- Search-param and path-param typing (`validateSearch` with zod) removes a
  whole class of the tracker's "wrong field name" bugs on list/filter pages.
- The company UI monorepo already uses TanStack Router in its boilerplate and
  four applications; only the oldest app is on React Router. Following the
  boilerplate means the scaffold, lint config and test setup are copied, not
  designed.
- React Router v7's "framework mode" (loaders + SSR + Vite plugin) is the part
  that would misfit here; its "library mode" is equivalent to TanStack minus
  the typing. There is no gradual-replacement advantage on either side because
  replacement is server-side (ADR-FE-3).

Rules: `createRootRoute` with a `notFoundComponent` that hard-navigates for
non-SPA paths; `basepath` stays `/`; no `loader`s that assume the server can
be asked for anything but `/api/*`; the router is created once in `main.tsx`.

## 9. Theming in the SPA and the `ThemeProvider` limitation

The design system's `ThemeProvider` has DOM side effects that break the
transition shell:

- `useColorSchemeState` writes `data-theme="light|dark"` on `<html>`. Agnes
  uses the same attribute for `paper|blue|navy|dark|auto`; the paper token block
  in `design-tokens.css` would stop matching and every legacy page area would
  lose its palette.
- `useBrandState` writes `data-brand` on `<html>`.
- `useThemeTokens` injects bare `--primary`, `--background`, `--border`,
  `--muted`, `--card`, … as inline `R G B` variables on `<html>`. Agnes's legacy
  aliases (`--primary: #0284c7`, `--background: var(--ds-bg)`, …,
  `design-tokens.css:613-625` and `:770-780`) use the same names with **hex /
  var() values**, so every legacy component reading them would receive
  `"2 132 199"` where it expects a colour.
- `ThemeScope` calls `useTheme()` and therefore requires a `ThemeProvider`
  above it; it is not a workaround. `brandThemeToTokens` / `tokensToCssVars`
  are not exported.

Therefore, in Phases 3–5:

- The SPA mounts **without** `ThemeProvider`.
- Python emits the design-system raw tokens (`--background`, `--foreground`,
  `--primary`, `--primary-foreground`, `--border`, `--input`, `--ring`,
  `--card`, `--muted`, …) as `R G B` triplets **scoped to
  `#agnes-spa, [data-agnes-spa-portal]`** from the brand JSON
  (`app/branding.py::brand_spa_tokens`). `@keboola/design`'s `theme.css`
  resolves `--color-*` from those, so every component inside the SPA root is
  branded and nothing outside it changes.
- Tailwind utilities carry the `tw:` prefix the design system ships with, so no
  class collides with legacy CSS.
- Every Radix portal (`DropdownMenuContent`, `PopoverContent`, `SelectContent`,
  `ModalContent`) receives `container={portalEl}` pointing at
  `[data-agnes-spa-portal]`, so portalled content stays inside the scoped
  tokens.
- Phase 6 may either mount `ThemeProvider` at the root once no legacy CSS
  remains, or upstream a `target`/scoped option to the design system so the
  provider writes to an element other than `<html>`. Which one is an open
  question for that phase, not for this spec.

## 10. Typed API

- Add `response_model=` to routes as the SPA reaches them. Pydantic models live
  next to the router module (`app/api/<module>.py`) and are the single source
  of the JSON shape.
- `make update-openapi-snapshot` regenerates `tests/snapshots/openapi.json`;
  `pnpm gen:api` in `web/` regenerates `src/api/schema.d.ts` with
  `openapi-typescript`; `openapi-fetch` gives a typed client with zero runtime
  schema cost.
- `tests/test_api_response_typing_ratchet.py` reads
  `tests/snapshots/untyped_api_routes.txt` and fails when a route not listed is
  untyped **or** when a listed route became typed and was not removed (shrink
  only, both directions honest).
- Schemathesis contract tests run against the snapshot in a CI job once the
  ratchet has retired the routes the SPA uses (Phase 4+).
- Swift: `swift-openapi-generator` over the same snapshot in Phase 6; until then
  the macOS client keeps its hand-written decoders.

## 11. Gates

All gates run against one environment, identically in CI and locally: a
dev-mode `uvicorn` started by `web/gates/serve.sh` (`LOCAL_DEV_MODE=1`, a
fresh `DATA_DIR`, every off-by-default page switch on, port
`AGNES_GATES_PORT`, default `8000`). The e2e compose stack is not involved —
the gates test rendering, not deployment, and a compose build would put
Docker on the critical path of every PR.

- **Visual parity** (Playwright + pixelmatch). Two modes. `selftest` renders
  the same page twice with a fixed clock, `reducedMotion`, and masked dynamic
  regions and asserts a zero diff — proves determinism before any migration.
  `legacy` renders `/_legacy<path>` (a server-side mirror of the old handler,
  registered only for MIGRATED paths in `web/spa-routes.json` — a route
  declaring `legacy: false` has no twin, and the gate filters it out rather
  than compare it against a path nothing serves) and `<path>`, and compares
  them with the per-page `maxDiffRatio` from `web/gates/pages.json`. That
  tolerance is a reviewed number in a reviewed file, never a flag. The twin is
  rendered from the canonical page's manifest entry and never has one of its
  own — `/_legacy` is excluded from the manifest by construction.
  **Planned (ADR-FE-6), not yet built:** the `legacy` mode becomes a **review
  aid, not the flip gate** — its diff goes into the flip PR for a person to
  read — and a migrated page is then guarded by `selftest` against a recorded
  baseline of its own. Today `web/gates/parity.spec.ts` still fails a flip on
  the legacy pixel diff, and `selftest` compares two renders of the current
  head; both change in the same PR that adds the structural gate below, and
  not before it, so a page is never left with neither gate.
  **Deviation (2026-09-25):** recording a React PNG baseline is deferred —
  `selftest` keeps comparing two live renders rather than one render against a
  committed baseline, because a baseline recorded on a developer's machine
  never matches CI's Linux font rasterisation, and recording one in CI needs
  an artifact-to-commit loop that does not exist yet. "A page is never left
  with neither gate" still holds: the structural gate below lands in the
  same PR that demotes the legacy pixel diff to a review aid.
- **Structural parity** at the flip (ADR-FE-6, §7.3) — *planned, lands with
  the `IndexPage` extraction*: the same seeded records and fields as text, an
  action inventory by accessible name, the page's role tests against the React
  head, axe not worse than the twin. Once it exists, this is the gate that
  blocks a flip.
- **Archetype guard** — *planned, same change*:
  `web/src/patterns/archetype-guard.test.ts` and the `no-restricted-imports`
  rule for `web/src/routes/**` (§7.3).
- **Accessibility** (`@axe-core/playwright`, tags `wcag2a wcag2aa wcag21a
  wcag21aa`). Every violation in that tag set fails, regardless of axe's
  `impact` — impact is recorded on each finding for triage, never used as a
  filter (Plan B, Task 4 is the authoritative policy); a shrink-only allowlist
  `web/gates/a11y-allowlist.json` records today's debt per page.
- **Design-system validation** (`@keboola/validate-ui` scoring the served URL)
  runs advisory (`continue-on-error: true`) on every route in the manifest,
  Jinja and SPA alike — the legacy scores are the baseline a migrated page is
  measured against (Plan C, *Decision gate after Plan C*) — until its score on
  migrated pages is stable, then becomes blocking for SPA routes only.
- **Route freshness**: `scripts/list_web_routes.py` regenerates
  `web/gates/pages.json`'s route list; a test fails when it is stale.
- **Python-side**: `tests/test_spa_shell.py`, `tests/test_branding.py`,
  `tests/test_ui_vocabulary_contract.py`, cache-control tests for
  `/static/spa/assets/*`.
- **Hook**: `scripts/post-edit-quality.sh` gains `*.html` (design-system
  contract test) and `*.ts|*.tsx` (eslint --fix blocking, tsc advisory)
  branches so agents get the same feedback loop they have for Python.

## 12. Security

- **XSS.** React escapes by default; `dangerouslySetInnerHTML` is lint-banned
  except in one `Markdown` component that wraps the existing sanitiser path —
  enforced by `no-restricted-syntax` in `web/eslint.config.js` (Plan C Task 4),
  with `src/components/Markdown.tsx` as the one file-level exemption.
  Each migrated page retires its share of the 797 `innerHTML` sites.
- **CSRF.** Unchanged cookie model: `access_token` cookie + `web_csrf` cookie +
  `X-CSRF-Token` header. The SPA's `openapi-fetch` client adds the header from
  the bootstrap token on every non-GET via middleware and sends
  `credentials: 'same-origin'`. **Open item:** confirm whether `/api/*` enforces
  `_web_csrf_ok` for cookie-authenticated non-GET requests today; if not, that
  is a backend finding independent of this migration and is filed as such.
- **CSP.** None today. The bootstrap JSON block is inert (`type=
  "application/json"`), but `custom_scripts` and inline `<style>` from
  `_theme.html` mean a strict CSP needs a per-request nonce. Not in scope; the
  shell is written so a nonce can be threaded through `_build_context` later.
- **Dependency surface.** `pnpm` with a committed lockfile; Renovate/Dependabot
  on `web/`; `@keboola/design` pinned to an exact version (11.9.0 at the time of
  writing) and bumped deliberately.
- **Customer brands** never enter this repository or the public brand
  registry: `config/brands/` holds only `agnes-paper.json`; an operator points
  `instance.brand_file` (or `AGNES_BRAND_FILE`) at a file outside the checkout.

## 13. Accessibility

- Design-system components ship keyboard and ARIA behaviour; the migration
  removes hand-rolled modals and menus (10 duplicated `openModal`/`closeModal`).
- axe gate per page (§11) with the shrink-only allowlist.
- `prefers-reduced-motion` honoured by the design system's motion tokens.
- Contrast: `@keboola/brand-registry`'s `checkInteractiveContrast` logic is
  mirrored in `app/branding.py` as a warning at startup when a brand fails
  AA on interactive colours (the JSON Schema cannot express it).

## 14. Branding

- One JSON document per brand, validated by `config/schemas/brand.schema.json`
  (2020-12; the vocabulary is `@keboola/brand-registry` 1.9.4's `brandSchema`:
  `id`, `name`, `theme.colors` as `"R G B"` strings, `theme.colorsDark`,
  `typography`, `radii`, `shadows`, `spacing`, `motion`, `gradient`,
  `shell: "sidebar" | "topnav"`, `logo`) plus `extensions.agnes` for values the
  legacy CSS needs and the registry does not model (`--ds-*` names that have
  no registry equivalent).
- `config/brands/agnes-paper.json` is **generated** from `design-tokens.css`
  by `scripts/brand_from_tokens.py` and a test asserts the round trip, so the
  default brand cannot drift from today's look.
- `app/branding.py` resolves the active brand (`AGNES_BRAND_FILE` env →
  `instance.brand_file` → bundled default; the environment wins over
  `instance.yaml` exactly as for every other knob in `docs/CONFIGURATION.md`,
  and Plan A Task 3 implements this order), and emits two CSS blocks:
  `brand_css_overrides()` for legacy pages (`--ds-*`; the legacy `theme:` keys
  in `instance.yaml` keep winning, so existing operators see no change) and
  `brand_spa_tokens()` for the SPA root (§9). `shell` maps to `nav_style`
  (`sidebar → rail`, `topnav → topbar`) only when neither `AGNES_NAV_STYLE` nor
  `instance.nav_style` is set.
- Logo: `logo.light` / `logo.dark` URLs (served from `/static` or an operator
  path under `DATA_DIR`), falling back to today's `instance_brand` text.
- Layout (menu position) is `shell`; density/radius come from `radii` and
  `spacing`.

## 15. Desktop client

- Stays native SwiftUI. Reads brand JSON (Phase 6) and the generated OpenAPI
  client; until then unchanged.
- The "desktop gives better answers than web" report has a measurable
  candidate cause: the web plain-chat path posts no `agent_slug`
  (`app/web/static/js/chat.js:113`), while the desktop CLI path passes
  `--agent <slug>`. Plan A adds a runbook: send the same prompt through both,
  join `llm_calls` rows by `turn_id`, compare `purpose`, `agent_id`,
  `input_tokens`, `output_tokens`, `cost_usd`. Fixing the gap is a one-line
  backend/JS change once measured, and the AIKit chat in Phase 5 inherits the
  fix by construction.

## 16. Roadmap (agent-paced, calendar days)

| Phase | Days | Deliverable | Plan |
|---|---|---|---|
| 1 Contracts | 1 | brand schema + default brand + `app/branding.py`; typing ratchet; UI vocabulary; desktop/web gap runbook | A |
| 2 Gates | 1 | `web/` gates package; parity `selftest`; axe; CI workflow; hook `.html` branch | B |
| 3 SPA shell + pilot | 1–2 | `web/` app scaffold; `spa.py`; `spa_shell.html`; `/admin/knowledge-digests` in React with typed client; `/_legacy` mirror; parity `legacy` mode; Docker + CI `web` job | C |
| 4 Admin slices | 3–5 | First `IndexPage` (extracted from the pilot) and `DetailPage` (with the second page); then remaining `/admin/*` pages route-by-route (each: `response_model`s → regenerate → page **composed from an archetype** → structural parity → flip `spa: true` → **register the mirror** → later delete template + `/_legacy` mirror); rail active-state sync | per-slice plans |
| 5 Chat | 3–5 | Chat on AIKit over AG-UI SSE (the WebSocket path stays available until parity); highest risk | dedicated plan |
| 6 Everything else + chrome | 5–8 | Remaining routes; React `AppShell` chrome; `ThemeProvider` decision; Swift generated client + brand JSON; delete `/_legacy`, template-asserting tests, Jinja chrome | dedicated plans |

The mirror registry and the new-feature rule (§7.1, §7.2) ship at the end of
Phase 3, with the pilot that first creates a mirror — before Phase 4 opens, not
alongside it. A registry introduced after a dozen pages have been flipped is
archaeology; introduced with the first mirror it is a single appended entry per
slice.

Phases 1 and 2 are independent and can run in parallel. Phase 3 needs both.
Phase 4 slices are independent of each other and parallelisable across
worktrees (one slice per agent), which is where the "rewrite overnight"
throughput comes from — the per-slice recipe is mechanical once Phase 3 exists.

## 17. Hidden costs, stated

- 80 templates have **no API behind them** (pure server render). Each needs a
  `response_model`'d endpoint before it can move — that is backend work hidden
  inside "frontend rewrite".
- 75 test files assert on template internals; each migrated page either
  re-points its tests at the API or deletes them with the template.
- Dual stack for the duration of Phases 3–6: two ways to render a page, two
  places a bug can hide, and a shared legacy CSS/JS layer under both. `/_legacy`
  mirrors and `pages.json`'s `spa` flag make the state explicit and reviewable;
  `web/mirrors.json` plus its post-edit hook (§7.1) make it arrive at the moment
  an agent edits one side of a pair. This is the dominant recurring cost of the
  migration window, not the per-page rewrite.
- Users will see pages change during the migration. ADR-FE-6 makes those
  changes deliberate, but deliberate is not invisible: each wave's flips go
  into the in-product "What's new" and the changelog fragment names them.
- An archetype change touches every page built on it at once. That is the
  point, and it is also the largest blast radius in the frontend; such a change
  re-records every affected baseline in the same PR, and its reviewer looks at
  each one.
- Pixel tolerance is a number someone reviews; a too-loose tolerance hides
  regressions, a too-tight one blocks on antialiasing. It lives per page in a
  reviewed file.
- Node in the Docker build (not runtime) adds ~1 min to image builds and a
  second lockfile to keep current.
- `ThemeProvider` cannot be used until Phase 6 (§9); component defaults that
  assume it (colour-scheme toggle, brand switch) are not available in islands.
- The desktop client stays hand-written until Phase 6.

## 18. Open questions

1. Does `/api/*` enforce CSRF for cookie-authenticated non-GET today? (Backend
   finding either way; affects nothing in Plans A–C.)
2. CSP nonce threading for `custom_scripts` + `_theme.html` — Phase 6 or a
   separate hardening effort?
3. Rail active-state sync for SPA sub-routes (Phase 4): attribute on the shell
   vs. a small script reading `location.pathname`.
4. Phase 6 theming: mount `ThemeProvider` at the root, or upstream a scoped
   `target` option to `@keboola/design`?
5. Desktop/web quality gap: the `agent_slug` hypothesis needs the Plan A
   measurement before anyone changes behaviour.
6. Chat transport in Phase 5: keep WebSocket (`chat.js`'s protocol) behind
   AIKit, or move the web client to the same AG-UI SSE the CLI already uses?
   Preference: SSE, one protocol for every head; decision after Phase 4 data.
