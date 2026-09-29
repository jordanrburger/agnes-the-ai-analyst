# Web Frontend — SPA Shell and Knowledge-Digests Pilot (Plan C) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Serve the first Agnes admin page (`/admin/knowledge-digests`) from a React + TypeScript bundle behind a server-owned route list, so that current users lose nothing and every later page flip is a repeat of the same, gated recipe.

**Architecture:** FastAPI stays the only server. A new `app/web/spa.py` reads `web/spa-routes.json`, mounts one GET handler per `spa: true` route and renders a Jinja *shell* (`spa_shell_admin.html` / `spa_shell.html`) that keeps the existing chrome, embeds a JSON bootstrap (`user`, `csrf_token`, `instance` — name, brand, theme, nav style —, `features`, `route`, `routes`) and loads the Vite-built bundle from `/static/spa/`. The bundle (TanStack Router file routes + TanStack Query + `openapi-fetch` typed against the committed OpenAPI snapshot) renders the page body 1:1 with the legacy Jinja markup. The legacy Jinja page keeps serving at `/_legacy<path>` forever, which is what Plan B's parity gates compare against.

**Tech Stack:** Python 3.13 / FastAPI / Jinja2 (server, shell); Node ≥ 22 + pnpm 11.9.0 (build only); Vite 8, React 19, TypeScript ^5.9, TanStack Router + Query, `openapi-typescript` + `openapi-fetch`, zod, Vitest + Testing Library, ESLint 10 + Prettier 3; `@keboola/design` 11.9.0 compiled stylesheet (scoped, no ThemeProvider).

**Spec:** [`docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`](../specs/2026-09-23-web-frontend-contracts-and-react-design.md)

**Companion documents:**
- Plan A — [`2026-09-23-frontend-contracts.md`](2026-09-23-frontend-contracts.md) (branding module, `app/branding.py`, `brand_spa_tokens_css`)
- Plan B — [`2026-09-23-frontend-parity-gates.md`](2026-09-23-frontend-parity-gates.md) (Playwright parity + a11y gates under `web/gates/`, `web/spa-routes.json` consumer)
- Liveness census — [`../specs/2026-09-23-web-frontend-liveness-census.md`](../specs/2026-09-23-web-frontend-liveness-census.md) (what is dead, what is live, why not big-bang)

## Global Constraints

- **Ordering.** Plan A and Plan B are merged first. This plan imports `app.branding` (Plan A) and extends the `web/` workspace Plan B created (`package.json`, `tsconfig.json`, `gates/`).
- **Toolchain.** TypeScript `^5.9.0`; pnpm `11.9.0` via corepack; Node `>= 22` for development, CI and the Docker *build* stage only. **No Node in the runtime image.**
- **Vendor-agnostic.** No customer names, brand colours, hostnames or private repo references. Use `example.com`, `<install-dir>`, `#<team-channel>`. Tracker IDs (`TCRD-…`) are fine.
- **Users lose nothing.** Every feature, action, record, permission, URL and keyboard path of the legacy page survives the flip. The goal of the rewrite is not a pixel-identical copy: pages of one kind converge on a shared archetype (ADR-FE-6), so a visual difference that comes from the archetype is the product becoming consistent. *This pilot* is the exception by design — it reproduces the legacy markup 1:1 (same element ids, classes, copy, focus order, toast timings, empty states) because it is the reference `IndexPage` is extracted from next; for it, a visual or a11y diff against the twin is a defect in the SPA, not a reason to relax the gate.
- **Design system.** The compiled `@keboola/design` stylesheet is imported only to prove it does not bleed into the legacy chrome; `.tailwindcss-preflight` goes **only** on the Radix portal div; no `ThemeProvider` is mounted. Brand tokens reach the SPA through `brand_spa_tokens_css(get_brand())` scoped to `#agnes-spa, [data-agnes-spa-portal]` — emitted only when an operator brand is active or the instance theme is `paper`; the bundled default is generated from paper and must not repaint an explicit `blue`/`navy`/`dark`.
- **Generated vs built.** The Vite bundle (`app/web/static/spa/`) is never committed (built in CI and in the image). The generated TypeScript files `web/src/api/schema.d.ts` and `web/src/routeTree.gen.ts` **are** committed and guarded by a CI drift check.
- **`/_legacy<path>` is permanent.** Every flipped page keeps its Jinja twin reachable there for the parity gates and for rollback (`spa: false` in the route list restores the old page without a deploy of the bundle).
- **Security posture tightened, never relaxed.** No CSP change (`app/middleware/security_headers.py` has no `script-src`). The bootstrap JSON escapes `<` as `<`. Cookie-authenticated mutations on `/api/**` are already refused on positive cross-origin evidence by `app/middleware/csrf_origin.py` (`CsrfOriginMiddleware`, `Sec-Fetch-Site` / `Origin`); the SPA adds the double-submit layer on top: it sends `X-CSRF-Token` from the bootstrap on every same-origin mutating call — never on GET, never to another origin — with `credentials: 'same-origin'`, and Task 2 makes the digest API **validate** that header against the `web_csrf` cookie for cookie-authenticated callers (`require_web_csrf`), so the header is a check, not decoration. Every new GET route declares its audit posture in `src/audit_posture.py`.
- **Desktop client is out of scope.** `clients/macos/` is not touched by Plans A–C — this is web only, by owner decision. Census §4 stays as a factual record.
- **Repo conventions.** ruff line length 120; run pytest from an activated `.venv`; tests use `shared_app` / `seeded_app`, never `create_app()` per test; every user-visible change ships a `changelog.d/<slug>.md` fragment.
- **Value per task and a stop rule.** Every task ends with something a user or a developer can see (fewer dead files + a guard, typed responses, a brandable shell, a flipped page with gates). If a task's parity fixes exceed about one day of agent work, stop, write down why in the task's PR, and reassess before continuing.

---

## Decisions and why

**Gradual shell + pilot, not a big-bang rewrite.** The census found ~76 % of HTML routes render live UI, 9 of 269 static web files are dead, 0 API routers are unwired and only ~3 % of API routes look suspicious (census §5). There is no half-dead application to skip; a rewrite would have to reproduce ~120 live pages with no JS tests to lean on. The shell makes each flip cheap and reversible; the gates make it safe. **Wave-size elasticity:** once the shell and the gates exist, a wave can be as large as the parity gates can judge overnight — the gates are the judge, not the calendar.

**TanStack Router with a server-owned route list.** The server decides which paths are React (`web/spa-routes.json`); the bundle only renders those. A path the server does not list falls through to Jinja, so mixed Jinja/React navigation is full page loads, never a client-side guess. TanStack file routes give typed params and code splitting without a framework server.

**`/_legacy<path>` mirror, permanent.** Parity gates need the reference rendering after the flip. Keeping it costs one stacked decorator per page.

**Compiled design-system stylesheet, no ThemeProvider, scoped brand tokens.** The legacy chrome must not change. The compiled stylesheet is class-scoped, its preflight is confined to `.tailwindcss-preflight` (portal div only), and brand tokens are injected as CSS custom properties on the SPA root and portal only.

**Typed API responses first, generated TS types second.** `openapi-typescript` turns the committed OpenAPI snapshot into `schema.d.ts`; a route without a `response_model` becomes `unknown`. Typing the four knowledge-digest routes is a backend improvement the CLI and MCP surfaces benefit from as well.

**Prune the 9 dead files and add a reachability guard.** Deleting is cheap, keeps the census honest, and the guard stops the next orphan at PR time.

**Generated files committed, drift-guarded.** Reviewers see the types change with the API; CI proves the committed files match the generator output.

**Value per wave, stop rule.** Task 1 → smaller surface + a guard. Task 2 → typed responses everyone can consume. Task 3 → a brandable shell and a permanent legacy mirror. Task 4 → a toolchain with lint/format/typecheck/unit tests in CI. Task 5–6 → the first React page under gates. Task 7 → the recipe written down so the next page is a repeat. No task exists only to burn tokens; if one starts to, stop (see Global Constraints).

**Desktop parked.** Owner decision: web first. Nothing here depends on or changes `clients/macos/`.

---

## Team communication

Every change below alters how other team members develop. Post a short update to `#<team-channel>` **after** the corresponding PR merges. These are **drafts** — nothing is posted automatically; posting needs an explicit go-ahead per message (manually, or via the Slack connector once approved).

**1. Plan A + Plan B landed (before this plan starts)**
> Frontend groundwork merged: `app/branding.py` owns instance branding (logo, tokens) and `web/` now holds Playwright parity + a11y gates. Nothing changes for day-to-day Python work. If you want to run the gates locally: `pnpm --dir web install` then `pnpm --dir web gates` against a running app. Node ≥ 22 is optional until the SPA plan lands.

**2. After Task 1 (prune + reachability guard)**
> Removed 9 dead web files (6 `_connect/*.html` templates, `filter-state.js`, `metric_modal.js`, `metric_modal.css`) per the liveness census. New guard `tests/test_web_asset_reachability.py`: a template/JS/CSS file under `app/web/` that nothing references by name now fails CI. If you build a filename dynamically, add it to `DYNAMIC_ASSET_ALLOWLIST` with the call site.

**3. After Task 2 (typed digest responses)**
> `/api/admin/knowledge-digests*` now has Pydantic response models. Wire format unchanged. If you add or change a response model anywhere, run `make update-openapi-snapshot` in the same PR — the snapshot is what the frontend types are generated from.

**4. After Task 3 (SPA shell)**
> New `app/web/spa.py` + `web/spa-routes.json`. A route listed with `spa: true` is served by the React shell; everything else stays Jinja. Every flipped page keeps its Jinja twin at `/_legacy<path>` (permanent, for parity gates). Adding a route = JSON entry + audit posture entries for the path **and** `/_legacy<path>`. Nothing is flipped yet.

**5. After Task 4 (web toolchain)**
> If you touch `web/`: install Node ≥ 22, `corepack enable`, `pnpm --dir web install`, and run `pnpm --dir web check` (lint + format + typecheck + unit tests + build) before pushing. New blocking CI job `web`. `web/src/api/schema.d.ts` and `web/src/routeTree.gen.ts` are generated **and committed**; CI fails if they drift — regenerate with `pnpm --dir web gen:api` / `pnpm --dir web build`. Prettier + ESLint apply to `web/` only.

**6. After Task 6 (pilot flipped)**
> `/admin/knowledge-digests` is now React. Same look, same behaviour; parity + a11y gates pass. Legacy page: `/_legacy/admin/knowledge-digests`. Dev loop: `pnpm --dir web dev` in one terminal and `LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload` in another — the shell then loads from Vite with HMR. Docker builds the bundle in a `node:22-alpine` stage; the runtime image has no Node.

**7. After Task 7 (hook + docs + guidelines)**
> The post-edit hook now runs `eslint --fix`, `prettier --write` and `tsc --noEmit` when you edit `web/**/*.ts(x)` (skips with a hint if `web/node_modules` is missing). New: `docs/frontend-spa.md` (how to flip a page), three sync-map rows in `CONTRIBUTING.md`, a `### Frontend toolchain (web/)` subsection, and SPA paragraphs in `CLAUDE.md` + the `agnes-conventions` web-page / design-system references.

---

## Decision gate after Plan C

Plan C ends with a measurement, not with a broader commitment. The pilot exists to answer "is React + the platform toolchain cheaper and better than the Jinja page it replaced?" with numbers, and the waves in *What comes after Plan C* open only when this gate says go. Bounds are written down **before** Task 3 starts — a bound chosen after the numbers are known is not a gate. The suggested defaults below are the starting point; the team confirms or changes them in the PR that lands Task 3 and records the agreed values in the scorecard.

| # | Number | How it is measured | Recorded in | Suggested bound |
|---|---|---|---|---|
| 1 | Cost to the first route | Calendar days and PRs from the Task 3 branch to the Task 6 flip, plus review rounds until each PR is clean | `docs/frontend-spa.md` → *Pilot scorecard* (Task 7 creates the file) | Informational; it is the baseline for #2 |
| 2 | Cost per typical page | Same units, measured on the **second** migrated page (the first page of *What comes after Plan C* item 1), when shell, client and gates already exist | Same scorecard | ≤ 1 agent-day including review, or the wave stops |
| 3 | Quality: React vs. legacy | `@keboola/validate-ui` score (0–100, per axis: runtime health, a11y, visual brand) and the axe violation count (Plan B's WCAG 2.1 AA tag set, no impact filter) for `/admin/knowledge-digests` vs. `/_legacy/admin/knowledge-digests`, both rendered from the same `web/gates/serve.sh` instance. A one-off run for the gate; item 6 below makes it a CI job | Same scorecard, one column per twin | React ≥ legacy on every axis; a11y count not higher |
| 4 | Agentic throughput | Per PR: review rounds until clean, findings from `/agnes-review` and from the PR's automated review, tests added. Compared with the median of the last 20 merged PRs that touched `app/web/` (`gh api`) | Same scorecard | Rounds and findings per PR not above the Jinja median; tests per page > 0 (the Jinja pages ship 0) |

Two evaluations, not one:

- **After the pilot** (Task 6 flipped, Task 7 merged): #1, #3 and #4 are known. A fail on #3 or #4 stops here. The pilot route stays live only if #3 is at least a draw; otherwise `web/spa-routes.json` drops the entry (the `/_legacy` twin was the canonical page all along) and the shell stays in the tree for a later attempt. Plan A, Plan B and Tasks 1–2 keep their value either way.
- **After the second page**: #2 is known. Only then do the broad waves in *What comes after Plan C* item 1 open. A fail on #2 means the pipeline is not cheap enough yet — fix the pipeline (client generation, gate recording, the route recipe), do not push more pages through it.

**Measured on the pilot (2026-09-25),** before Task 6's flip landed, on a local merge of the Task 3–5 branches with the route flipped, both twins served by one `web/gates/serve.sh` instance with six seeded digests:

| | React `/admin/knowledge-digests` | Legacy `/_legacy/admin/knowledge-digests` |
|---|---|---|
| axe, WCAG 2.1 AA tag set | 20 (`color-contrast` 19, `link-in-text-block` 1) | the same 20 — inherited from the shared chrome and tokens |
| Console errors | 0 | 0 |
| DOM nodes | 830 | 831 |
| Table visible, localhost | 164 ms | 158 ms |
| Table visible, throttled (150 ms RTT, 1.6 Mbps, 4× CPU), cold cache | 4 009 ms | 1 981 ms |
| Same, warm cache | 513 ms | 483 ms |
| Extra transfer | +128 KB gzip JS, +40 KB gzip CSS (immutable-cached) | — |

`@keboola/validate-ui` scored both twins 0 on runtime health for the same false positive — the phrase `something went wrong` in inline JS shared by every page (`app/web/templates/_app_scripts.html`) reads as an error overlay — so #3's `validate-ui` column is not usable until the tool is fixed; the axe column is. Reading: a draw on quality, a draw once cached, and a cold-load cost that is the price of the bundle rather than of the page. The team read that as go (ADR-FE-6). Proposed in place of a one-off number, two guards carried into every later flip: **initial JS ≤ 150 KB gzip** for the SPA entry, and **warm load within 100 ms of the legacy twin** on the throttled profile. The cold-load gap is tracked, not gated, until route-level code splitting exists.

Since ADR-FE-6, #3 is read against the structural-parity gate (spec §11), not the pixel one: a migrated page may look different from its twin when the difference comes from its archetype.

**Measured on the second page (2026-09-29),** from `gh api` data on the merged PRs; the per-PR table, the counting rule and the baseline are in `docs/frontend-spa.md` → *Pilot scorecard*. #2: agent time is estimated from commit timestamps, which include waiting on Devin and CI. It is an upper bound on time from each chain's first commit, not on total agent time: planning and any work before that commit are not in it. `/admin/data-packages/{package_id}` (#2940, #2938, #2942) took ≤ 10 h over two working days, four calendar days with a weekend. `/admin/data-packages` (#3011, #3013, #3019, #3025) took about 5.5 h inside 15 h of wall-clock time; it spans 2 calendar days only because it crossed midnight. #4: the median of the last 20 merged non-SPA PRs touching `app/web/` is 2 review rounds and 5.5 findings per PR. The index page's flip (#3025, 1 / 2) and its two smaller prerequisites are below it; the PRs that build a shared piece (#2942 `DetailPage` 4 / 11, #2940 parameter routes 3 / 12, #3011 facets 3 / 11) are above it. **Proposed reading, for the team to confirm:** go on #2, because from the first commit on a page that reuses an archetype fits well inside one agent-day and the detail page's extra hours were one-off pipeline work. Go on #4 with a condition: re-read it on the next page that adds no new pattern, and count that PR above 2 rounds or 5.5 findings as a fail. #3 is still incomplete. `@keboola/validate-ui`'s runtime-health false positive is a tool bug, not an Agnes one: its overlay check matches the raw HTML including `<script>` bodies (`packages/validate-ui/src/axes/runtime-health.ts` in `keboola/ui`) instead of the rendered text it already captures. With that check fixed locally, both `/admin/data-packages` twins score 100 on runtime health and the same 10 on accessibility, so #3 reads as a draw once the fix ships upstream. The archetypes do not yet render `@keboola/design` React components, which is also being done separately.

The named alternative when the gate says no is not "Jinja as-is". It is the same Vite + TypeScript + Vitest toolchain from Task 4 without React, driving the existing templates: typed, tested, linted vanilla modules. Everything Plan C builds outside the React components — shell, route list, typed client, CI job, immutable assets — carries over to that path unchanged.

---

## What comes after Plan C

Ordered by value; each item is a wave under the same gates. Nothing here touches the desktop client.

0. **Archetypes first (spec ADR-FE-6, §7.3).** Extract `IndexPage` from the pilot into `web/src/patterns/`, add the archetype guard and `.claude/rules/frontend-patterns.md`, and re-record the pilot's baseline. Then the **second page is a detail page** — `/admin/data-packages/{package_id}`: medium size, already backed by `GET /api/admin/data-packages/{id}`, and its index sibling `/admin/data-packages` is the natural third page. It builds `DetailPage` and is where decision-gate #2 is measured. Its slice first closes the hole `docs/frontend-gates.md` → *Parameter-free routes only* describes: a path with `{package_id}` never enters `web/gates/pages.json`, and the `legacy` mode requires a manifest entry for every flipped route, so without one neither parity nor axe can run on it. The fix is the per-route shape that section names — an entry carrying the route template, a `seed` module that creates one package, and the concrete path that seed makes reachable — and it lands before the page flips, in the same slice. The waves below open only once both archetypes exist. Page-by-kind mapping for choosing waves: [`../specs/2026-09-25-web-page-archetype-inventory.md`](../specs/2026-09-25-web-page-archetype-inventory.md).
1. **More admin pages in generous, gated waves.** Pick by churn and complaints (TCRD issues), not alphabetically. Each flip = file route composed from an archetype + JSON entry + posture + page test + structural parity + the page's own baseline + **mirror entry** (recipe in `docs/frontend-spa.md`). Task 8 is a precondition for this wave, not a parallel nicety: the registry and the new-feature rule exist so that a dozen flips do not have to be reconstructed afterwards, and so that ordinary product work during the wave has a stated home (spec §7.2).
2. **Gated / feature-flagged pages last** — they have the fewest users and the least parity evidence.
3. **~22 suspicious API routes + stale fetch literals** → deprecate-or-wire follow-ups per census §3 (not re-listed here).
4. **Telemetry for behavioural deadness** (`usage_turns`, `llm_calls`, `audit_log`, proxy log) before pruning anything the census marked *live but unused*.
5. **`@keboola/brand-registry`** the day a design-system *component* (not just the stylesheet) mounts in the SPA.
6. **`validate-ui` advisory job on every route in `web/gates/pages.json`, Jinja and SPA alike** (handed over from Plan B). One job, one served instance (`web/gates/serve.sh`), one score per route per run. The legacy scores are the baseline the decision gate's #3 reads, and the per-route history shows whether a migrated page moved. Advisory (`continue-on-error: true`) until the SPA scores are stable, then blocking for SPA routes only, as the spec says.
7. **Response models for `/api/collections` and the other `{}`-typed routes** the SPA consumes; each removes a client-side cast.
8. **Fix the `<slug>` subtitle quirk** (the hero subtitle's `<slug>` is swallowed as a tag) in the legacy page and the SPA together, under the parity gate — or in `PageHeader` once, for every archetype page.

**Wave 1 shortlist (2026-09-29).** Ranked by how little has to be added before the flip (missing `response_model`s, read off the live `APIRoute`s, and missing API fields), then by inline JS weight. Churn and complaints (item 1) still reorder it; this is the default when nothing else decides.

| # | Path | Archetype | API already typed | Inline JS | Before it can flip |
|---|---|---|---|---|---|
| 1 | `/admin/tokens` | `IndexPage` (status facet, owner search, `?user=` deep link) | `GET /auth/admin/tokens`; `DELETE …/{id}` is a 204 | ~520 lines | Confirm `/auth/*` routes land in the generated client; revoke goes through `ConfirmAction` |
| 2 | `/admin/mcp-sources` | `IndexPage` | no — `GET /api/admin/mcp-sources` | ~200 lines | One `response_model` |
| 3 | `/admin/store/lint` | `IndexPage`, sections per entity | no — all three routes return `Dict[str, Any]`, generated as `{ [key: string]: unknown }` | ~80 lines (`admin_store_lint.js`) | Three `response_model`s; grouping moves client-side; parent `/admin/store` is flag-gated, check inbound links |
| 4 | `/admin/marketplaces` | `IndexPage` (repos, expandable plugins) | list/create/patch; `/sync`, `/sync-all` untyped | ~680 lines | `plugin_delivery` is server-computed into the template; needs an API field first |
| 5 | `/admin/users` | `IndexPage` (search, group facet) | yes; reset/set-password untyped | ~1 090 lines | Last of the wave: heaviest and most used |
| 6 | `/admin/users/{id}` | `DetailPage` | yes; `/activity` untyped | ~760 lines + `table_policy.js` | Record is server-rendered today |

`/admin/knowledge-digests` needs only its flip (the React page exists), but it is flag-gated and falls under item 2, so it is not a wave-1 measurement. The missing **`FormPage`** archetype is built on the knowledge-digest create/edit form — `EditDigestModal.tsx` already exists and `POST`/`PUT /api/admin/knowledge-digests` are typed — with the marketplace register/edit form as the second, non-gated consumer that proves it. Left out on purpose: `/admin/agents` (no list API), `/admin/data-packages/new|edit` (builder shell + `package_drawer.js`, untyped writes), and the large dashboards (`/admin/tables`, `/admin/server-config`, `/admin/corporate-memory`).

---

## File structure

| Path | Responsibility | Task |
|---|---|---|
| `tests/test_web_asset_reachability.py` | Guard: every template/JS/CSS under `app/web/` is named somewhere | 1 |
| `app/api/knowledge_digests.py` | `response_model` on the four digest routes; `require_web_csrf` on the three mutating ones | 2 |
| `app/auth/csrf.py` | Create. `require_web_csrf` — double-submit `X-CSRF-Token` check for cookie-authenticated JSON mutations | 2 |
| `app/web/templates/admin_knowledge_digests.html` | Send `X-CSRF-Token` from the three legacy `fetch` mutations | 2 |
| `app/web/router.py` | `admin_knowledge_digests_page` mints and sets the `web_csrf` cookie (Task 2); `/_legacy` decorator (Task 3) | 2, 3 |
| `tests/test_api_knowledge_digests_openapi.py` | OpenAPI `$ref` assertions for the digest routes | 2 |
| `app/web/spa.py` | Route list loader, manifest reader, bootstrap, shell renderer, `spa_router` | 3 |
| `app/web/templates/spa_shell_admin.html`, `spa_shell.html` | Jinja shells (admin chrome / plain chrome) | 3 |
| `web/spa-routes.json` | Server-owned route list | 3 |
| `tests/test_spa_shell.py` | Unit + TestClient tests for `app/web/spa.py` | 3 |
| `web/package.json`, `vite.config.ts`, `eslint.config.js`, `tsconfig.json`, `.prettierrc` | Toolchain | 4 |
| `web/src/{main.tsx,router.ts,bootstrap.ts,query.ts,styles.css,test-setup.ts}` | App entry, router, bootstrap parsing, query-client defaults | 4 |
| `web/src/routes/__root.tsx` | Root route + `LegacyHandoff` | 4 |
| `web/src/api/client.ts`, `web/src/api/schema.d.ts` (generated) | Typed API client | 4 |
| `app/web/cover_files.py` | Immutable cache for `spa/assets/*` | 4 |
| `web/src/routes/admin/knowledge-digests.tsx` | File route for the pilot | 5 |
| `web/src/features/knowledge-digests/*` | Pilot page, table, modals, tests | 5 |
| `web/src/components/Toaster.tsx` | Toast stack (legacy timings) | 5 |
| `app/web/static/css/knowledge_digests.css` | Page CSS extracted from the legacy template | 5 |
| `.github/workflows/ci.yml`, `frontend-gates.yml`, `Dockerfile`, `.dockerignore`, `.gitignore` | CI + image | 4, 6 |
| `scripts/post-edit-quality.sh` | TS/TSX hook arm | 7 |
| `docs/frontend-spa.md`, `CONTRIBUTING.md`, `CLAUDE.md`, skill references | Recipe + guidelines | 7, 8 |
| `web/mirrors.json` | Registry: which pages currently have two heads, and the files they share | 8 |
| `scripts/frontend_mirror_notice.py` | Post-edit hook arm — names the twin when either head is edited | 8 |
| `tests/test_frontend_mirrors.py` | Guard: the registry stays in step with `spa-routes.json` and the gate manifest | 8 |
| `.claude/rules/frontend-mirrors.md` | Session-start rule: mirrors exist, the registry is where they are listed | 8 |

---

### Task 1: Prune the 9 dead web files and add a reachability guard

**Files:**
- Delete: `app/web/templates/_connect/chatgpt.html`, `_connect/claude-ai.html`, `_connect/claude-code.html`, `_connect/claude-desktop.html`, `_connect/cursor.html`, `_connect/vscode-copilot.html`, `app/web/static/js/filter-state.js`, `app/web/static/js/metric_modal.js`, `app/web/static/css/metric_modal.css`
- Modify: `tests/test_catalog_semantics_page.py` (three lines near :230–232), `tests/test_design_system_contract.py` (`_RAW_HEX_BG_ALLOWLIST_FILES`, :1218–1229)
- Create: `tests/test_web_asset_reachability.py`, `changelog.d/frontend-prune-dead-assets.md`

**Interfaces:**
- Produces: `DYNAMIC_ASSET_ALLOWLIST: dict[str, str]` in the new test module — the only place a dynamically built asset name is registered from now on.

Why these nine: census §2 — none of them is named by any template, JS, CSS, Python or Markdown source outside `tests/`, `CHANGELOG.md` and archived docs. `CHANGELOG.md` is frozen and stays as it is. The two tests that name `metric_modal.*` do so only to assert the file is **not** used, which is exactly how an orphan survives a "does anything reference it" audit — so `tests/` is deliberately excluded from the reachability corpus.

- [ ] **Step 1: Remove the two test references, by content (not line number)**

```bash
python3 - <<'PY'
from pathlib import Path
p = Path("tests/test_catalog_semantics_page.py")
lines = p.read_text().splitlines(keepends=True)
drop = (
    "# No modal JS/CSS reused",
    'assert "metric_modal.css" not in body',
    'assert "metric_modal.js" not in body',
)
kept = [l for l in lines if not any(d in l for d in drop)]
assert len(lines) - len(kept) == 3, f"expected 3 removed lines, removed {len(lines) - len(kept)}"
p.write_text("".join(kept))

p = Path("tests/test_design_system_contract.py")
text = p.read_text()
start = text.index("_RAW_HEX_BG_ALLOWLIST_FILES: dict[str, str] = {")
end = text.index("}\n", start) + 2
assert '"css/metric_modal.css"' in text[start:end], "allowlist block does not hold the metric_modal entry"
text = text[:start] + "_RAW_HEX_BG_ALLOWLIST_FILES: dict[str, str] = {}\n" + text[end:]
p.write_text(text)
PY
```

The contract test at `tests/test_design_system_contract.py:1299–1302` fails on a stale allowlist entry, so the entry **must** go with the file; an empty dict is the correct end state.

- [ ] **Step 2: Delete the files**

```bash
git rm -q app/web/templates/_connect/chatgpt.html app/web/templates/_connect/claude-ai.html \
  app/web/templates/_connect/claude-code.html app/web/templates/_connect/claude-desktop.html \
  app/web/templates/_connect/cursor.html app/web/templates/_connect/vscode-copilot.html \
  app/web/static/js/filter-state.js app/web/static/js/metric_modal.js app/web/static/css/metric_modal.css
```

- [ ] **Step 3: Write the reachability guard**

`tests/test_web_asset_reachability.py`:

```python
"""Every template / JS / CSS file under app/web is named by something else.

The 2026-09-23 liveness census found nine orphaned web files that survived
for months because nothing enforced reachability. This guard is the coarse
version of the census method: a file is "reachable" when its basename
appears in at least one OTHER file of the corpus (Python under app/, src/,
services/; templates; static JS/CSS). ``tests/`` is deliberately NOT part of
the corpus — a test that asserts a file is *absent* must not count as a
reference (that is exactly how ``metric_modal.js`` survived).

This is a one-way ratchet against NEW orphans, never proof that a file is
used: a basename match is necessary for a reference, not sufficient — two
dead files that name each other pass, and so does a name inside a string
that is never rendered. Deleting a file stays a census decision (grep every
reference, check the served URL), not something a green run licenses.
Comment syntax is stripped before matching, so a file mentioned only in a
comment ("replaced foo.js") does not count as referenced.

Coarse means: a false positive is possible when a filename is built at
runtime (``f"{kind}_modal.js"``). Register such a file in
``DYNAMIC_ASSET_ALLOWLIST`` with the call site that builds the name; do not
delete it and do not widen the corpus.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "app" / "web"

ASSET_GLOBS = (
    (WEB / "templates", "**/*.html"),
    (WEB / "static" / "js", "**/*.js"),
    (WEB / "static" / "css", "**/*.css"),
)
CORPUS_GLOBS = (
    (REPO_ROOT / "app", "**/*.py"),
    (REPO_ROOT / "src", "**/*.py"),
    (REPO_ROOT / "services", "**/*.py"),
    (WEB / "templates", "**/*.html"),
    (WEB / "static" / "js", "**/*.js"),
    (WEB / "static" / "css", "**/*.css"),
)
SKIP_PARTS = frozenset({"vendor", "spa"})

# relative-to-app/web path -> where the name is built dynamically
DYNAMIC_ASSET_ALLOWLIST: dict[str, str] = {}


def _files(globs: tuple[tuple[Path, str], ...]) -> list[Path]:
    out: list[Path] = []
    for root, pattern in globs:
        if not root.exists():
            continue
        out.extend(p for p in root.glob(pattern) if p.is_file() and not (SKIP_PARTS & set(p.parts)))
    return sorted(set(out))


# Per language, the comment syntax to drop before matching. Line-start ``//``
# and ``#`` only, so ``https://`` URLs and CSS ``#id`` selectors survive. The
# ``.js`` line-comment branch uses ``[^\n]*`` rather than ``.*``: ``re.DOTALL``
# is needed for the block-comment branch, and under it ``.*`` would run from
# the first ``//`` to the end of the file and erase every reference after it.
_COMMENT_PATTERNS: dict[str, re.Pattern[str]] = {
    ".py": re.compile(r"(?m:^[ \t]*#.*$)"),
    ".js": re.compile(r"/\*.*?\*/|(?m:^[ \t]*//[^\n]*$)", re.DOTALL),
    ".css": re.compile(r"/\*.*?\*/", re.DOTALL),
    ".html": re.compile(r"<!--.*?-->|\{#.*?#\}", re.DOTALL),
}


def _strip_comments(path: Path, text: str) -> str:
    pattern = _COMMENT_PATTERNS.get(path.suffix)
    return pattern.sub("", text) if pattern else text


@pytest.fixture(scope="module")
def corpus_text() -> dict[Path, str]:
    return {p: _strip_comments(p, p.read_text(encoding="utf-8", errors="replace")) for p in _files(CORPUS_GLOBS)}


def test_every_web_asset_is_named_somewhere(corpus_text: dict[Path, str]) -> None:
    offenders: list[str] = []
    for asset in _files(ASSET_GLOBS):
        rel = asset.relative_to(WEB).as_posix()
        if rel in DYNAMIC_ASSET_ALLOWLIST:
            continue
        name = asset.name
        if not any(name in text for other, text in corpus_text.items() if other != asset):
            offenders.append(rel)
    assert not offenders, (
        "Unreferenced web assets (nothing under app/, src/, services/ or app/web names them):\n  - "
        + "\n  - ".join(offenders)
        + "\nEither delete the file, reference it, or — if its name is built at runtime — add it to "
        "DYNAMIC_ASSET_ALLOWLIST in tests/test_web_asset_reachability.py with the call site."
    )


def test_allowlist_entries_still_exist() -> None:
    stale = [rel for rel in DYNAMIC_ASSET_ALLOWLIST if not (WEB / rel).exists()]
    assert not stale, f"DYNAMIC_ASSET_ALLOWLIST names files that no longer exist: {stale}"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.py", "# metric_modal.js used to live here\nx = 1\n"),
        ("a.js", "// import './metric_modal.js'\n/* metric_modal.js */\nconst a = 1;\n"),
        ("a.css", "/* was metric_modal.css */\n.a { color: red; }\n"),
        ("a.html", "<!-- metric_modal.js -->{# metric_modal.js #}<div></div>\n"),
    ],
)
def test_a_name_that_appears_only_in_a_comment_is_not_a_reference(name: str, text: str) -> None:
    assert "metric_modal" not in _strip_comments(Path(name), text)


def test_comment_stripping_keeps_urls_and_css_ids() -> None:
    assert "x.js" in _strip_comments(Path("a.js"), "fetch('https://example.com/x.js')\n")
    assert "#metric-modal" in _strip_comments(Path("a.css"), "#metric-modal { display: none; }\n")


def test_a_js_line_comment_strips_only_its_own_line() -> None:
    # ``re.DOTALL`` is on for the block-comment branch; the line-comment branch
    # must still stop at the newline, or one ``//`` hides the rest of the file.
    kept = _strip_comments(Path("a.js"), "// setup\nimport './live.js';\n/* x */\nfetch('/static/js/other.js');\n")
    assert "live.js" in kept
    assert "other.js" in kept
```

- [ ] **Step 4: Run the guard and the two edited tests**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_web_asset_reachability.py tests/test_catalog_semantics_page.py tests/test_design_system_contract.py -q --tb=short
```

Expected: PASS. If the guard flags a file the census did not, that file's name is built dynamically (the census used the same basename method) — add it to `DYNAMIC_ASSET_ALLOWLIST` with the call site; **do not delete it**. The reverse does not hold either: a green guard is not a liveness proof and licenses no deletion beyond the nine census files.

- [ ] **Step 5: Changelog fragment**

`changelog.d/frontend-prune-dead-assets.md`:

```markdown
### Removed
- Nine orphaned web files (`_connect/*.html` setup snippets, `filter-state.js`, `metric_modal.js`, `metric_modal.css`) that nothing referenced. A new guard (`tests/test_web_asset_reachability.py`) fails CI on the next unreferenced template / JS / CSS file.
```

- [ ] **Step 6: Commit**

```bash
git add -A tests/test_web_asset_reachability.py tests/test_catalog_semantics_page.py tests/test_design_system_contract.py changelog.d/frontend-prune-dead-assets.md
git commit -m "chore(web): prune nine orphaned web assets and guard reachability"
```

---

### Task 2: Typed responses for `/api/admin/knowledge-digests`

**Files:**
- Modify: `app/api/knowledge_digests.py` (imports :24–37; routes :202, :212, :244, :257, :297; `_audit` :142–:156 rerouted through `log_safe`)
- Modify: `app/web/router.py` (`admin_knowledge_digests_page` :12618–:12630 mints the `web_csrf` cookie), `app/web/templates/admin_knowledge_digests.html` (`fetch` calls :368, :376, :403 send `X-CSRF-Token`)
- Modify: `tests/snapshots/openapi.json` (via `make update-openapi-snapshot`)
- Create: `app/auth/csrf.py`, `tests/test_auth_csrf.py`
- Create: `tests/test_api_knowledge_digests_openapi.py`

**Interfaces:**
- Consumes (router.py): `_web_csrf_ok(request, supplied) -> bool` :8300 (timing-safe compare of a supplied token against the `web_csrf` cookie), `_WEB_CSRF_COOKIE`.
- Produces: Pydantic models `KnowledgeDigestDetail`, `KnowledgeDigestPreview`, `KnowledgeDigestList`, `KnowledgeDigestRef`; OpenAPI components with those names. Task 4's `pnpm gen:api` turns them into `components['schemas']['KnowledgeDigestList']` etc. in `web/src/api/schema.d.ts`. `app.auth.csrf.require_web_csrf(request) -> None` — a FastAPI dependency for the three mutating digest routes (POST :212, PUT :257, DELETE :297); Task 5's React page and the legacy Jinja page both satisfy it.
- Wire format is **unchanged** — the models describe what `_serialize` / `_serialize_preview` already return. The one behavioural change is the 403 below, which no legitimate caller can hit: a non-empty `Authorization: Bearer <token>` is exempt (any other `Authorization` value — `Basic …`, an empty `Bearer ` — falls through to the `access_token` cookie in `get_current_user` :346–:353, so it is a cookie session and stays under the check), and every browser caller either sends the header (SPA, Task 4 `csrfMiddleware`) or gets it added to the legacy page in Step 2b.

- [ ] **Step 1: Add the models**

In `app/api/knowledge_digests.py`, change the typing import, add a datetime import, and add `Field` to the existing pydantic import (`from pydantic import BaseModel, field_validator` at :33):

```python
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field, field_validator
```

Below `UpdateKnowledgeDigestRequest` (after :100's class), add:

```python
class KnowledgeDigestDetail(BaseModel):
    """One digest as ``_serialize`` returns it (full ``output_md``)."""

    id: str
    slug: str
    title: str
    instructions: str
    source_corpus_ids: List[str] = Field(default_factory=list)
    output_md: Optional[str] = None
    source_fingerprint: Optional[str] = None
    generated_at: Optional[str] = None
    model: Optional[str] = None
    status: str = "pending"
    status_reason: Optional[str] = None
    created_by: Optional[str] = None
    # Returned raw by _serialize — may be a datetime or an ISO string depending
    # on the backend. Pydantic serializes both as ISO text on the wire.
    created_at: Optional[Union[datetime, str]] = None
    updated_at: Optional[Union[datetime, str]] = None


class KnowledgeDigestPreview(KnowledgeDigestDetail):
    """List-row shape: ``output_md`` truncated to ``_PREVIEW_CHARS``, plus its full length."""

    output_chars: int = 0


class KnowledgeDigestList(BaseModel):
    items: List[KnowledgeDigestPreview]


class KnowledgeDigestRef(BaseModel):
    """PUT fallback when the row cannot be re-read after the update."""

    id: str
```

- [ ] **Step 2: Attach them to the routes**

```python
@router.get("", response_model=KnowledgeDigestList)            # was @router.get("")
@router.post("", status_code=201, response_model=KnowledgeDigestDetail)
@router.get("/{digest_id}", response_model=KnowledgeDigestDetail)
@router.put("/{digest_id}", response_model=Union[KnowledgeDigestDetail, KnowledgeDigestRef])
```

Leave `@router.delete("/{digest_id}", status_code=204)` as is. Do **not** change `_serialize` — if a validation error appears on a field type, widen the field on the model; the wire format must not move.

- [ ] **Step 2b: Validate `X-CSRF-Token` on the mutating digest routes**

The SPA client (Task 4 `csrfMiddleware`) sends `X-CSRF-Token`, but nothing on the API has ever read it: the digest routes are cookie-authenticated (`require_admin` accepts the `access_token` cookie) and protected only by `CsrfOriginMiddleware`'s origin evidence. That gate is deliberately fail-open for a request with neither `Sec-Fetch-Site` nor `Origin`, so the double-submit token is the layer that closes it — the header must be *checked*. Create `app/auth/csrf.py`:

```python
"""Double-submit CSRF dependency for cookie-authenticated JSON mutations.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: app/auth/csrf.py
Deps:   fastapi, app.web.router (_web_csrf_ok, _WEB_CSRF_COOKIE)
Tested: tests/test_auth_csrf.py

Key responsibilities:
- ``require_web_csrf``: for a request authenticated by the session cookie,
  require an ``X-CSRF-Token`` header equal to the ``web_csrf`` cookie
  (timing-safe, via the web router's ``_web_csrf_ok``); 403
  ``csrf_token_invalid`` otherwise.

Design constraints:
- Bearer / PAT callers are exempt — but only a NON-EMPTY ``Authorization:
  Bearer <token>`` counts. ``app/auth/dependencies.py::get_current_user``
  (:346–:353) authenticates from the ``access_token`` cookie whenever the
  header is absent, is not ``Bearer``, or is ``Bearer`` with nothing after
  it, so every one of those is still a cookie session and stays under the
  check. Explicit bearer auth is not a CSRF target, and the CLI, MCP and
  agent API never hold the cookie.
- Complements, never replaces, ``CsrfOriginMiddleware``: origin evidence is
  checked first (middleware), the token second (this dependency). A request
  with no origin evidence at all passes the middleware and is stopped here.
- Only ever attached to state-changing routes; a GET must never mutate, so it
  has nothing to protect.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

CSRF_HEADER = "X-CSRF-Token"


def _bearer_credential(request: Request) -> bool:
    """True only for ``Authorization: Bearer <non-empty>``.

    This is the exact shape ``get_current_user`` :346–:348 authenticates from;
    ``Basic …`` or a bare ``Bearer `` fall through to the ``access_token``
    cookie there (:351–:353), so for CSRF purposes they are cookie sessions.
    """
    auth = request.headers.get("authorization", "")
    return auth.startswith("Bearer ") and bool(auth.removeprefix("Bearer "))


def require_web_csrf(request: Request) -> None:
    """FastAPI dependency: enforce the double-submit token for cookie sessions."""
    if _bearer_credential(request):
        # An invalid bearer is still refused — by require_admin with 401, not here.
        return
    from app.web.router import _WEB_CSRF_COOKIE, _web_csrf_ok

    if _WEB_CSRF_COOKIE not in request.cookies:
        # No session-cookie CSRF token was ever minted for this client — the
        # request cannot be a same-origin page's fetch. Refuse like a mismatch.
        raise HTTPException(status_code=403, detail={"error": "csrf_token_invalid"})
    if not _web_csrf_ok(request, request.headers.get(CSRF_HEADER, "")):
        raise HTTPException(status_code=403, detail={"error": "csrf_token_invalid"})
```

Attach it to the three mutating routes in `app/api/knowledge_digests.py` (the GETs are untouched):

```python
from app.auth.csrf import require_web_csrf
```

```python
@router.post("", status_code=201, response_model=KnowledgeDigestDetail, dependencies=[Depends(require_web_csrf)])
```

```python
@router.put("/{digest_id}", response_model=KnowledgeDigestDetail | KnowledgeDigestRef, dependencies=[Depends(require_web_csrf)])
```

```python
@router.delete("/{digest_id}", status_code=204, dependencies=[Depends(require_web_csrf)])
```

The legacy Jinja page (`app/web/templates/admin_knowledge_digests.html`, the `fetch` calls at :368, :376 and :403) must keep working — it is the `/_legacy` twin the parity gates compare against and the rollback target. `_build_context` only *reads* an existing `web_csrf` cookie (router.py :489–:491); it does not mint one, so a first visit would render an empty token. Mint it in the page handler (`admin_knowledge_digests_page`, router.py :12618–:12630) exactly as `semantic_layer_detail` does at :5885–:5888 — this is the same handler Task 3 stacks the `/_legacy` decorator on, so the twin is covered too:

```python
    ctx = _build_context(request, user=user)
    csrf_token = _get_or_mint_web_csrf(request)
    ctx["csrf_token"] = csrf_token
    response = templates.TemplateResponse(request, "admin_knowledge_digests.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response
```

Then add the header to the three mutating `fetch` calls in the template:

```js
headers: { "Content-Type": "application/json", "X-CSRF-Token": {{ csrf_token | tojson }} },
```

and on the DELETE, which has no body:

```js
headers: { "X-CSRF-Token": {{ csrf_token | tojson }} },
```

Then write `tests/test_auth_csrf.py`:

```python
"""require_web_csrf: cookie sessions need a matching X-CSRF-Token; only a non-empty Bearer credential is exempt."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

PREFIX = "/api/admin/knowledge-digests"
BODY = {"slug": "csrf-probe", "title": "t", "instructions": "i", "source_corpus_ids": []}


@pytest.fixture
def cookie_client(monkeypatch, seeded_app) -> tuple[TestClient, str]:
    """The seeded TestClient logged in through the cookie path, plus the minted web_csrf token."""
    monkeypatch.setenv("AGNES_KNOWLEDGE_DIGESTS_ENABLED", "1")
    client: TestClient = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    page = client.get("/admin/knowledge-digests")
    assert page.status_code == 200, page.text
    token = client.cookies.get("web_csrf")
    assert token, "the admin page did not mint a web_csrf cookie"
    return client, token


def test_cookie_session_without_header_is_refused(cookie_client) -> None:
    client, _ = cookie_client
    r = client.post(PREFIX, json=BODY)
    assert r.status_code == 403
    assert r.json()["detail"] == {"error": "csrf_token_invalid"}


def test_cookie_session_with_wrong_header_is_refused(cookie_client) -> None:
    client, _ = cookie_client
    r = client.post(PREFIX, json=BODY, headers={"X-CSRF-Token": "not-the-cookie"})
    assert r.status_code == 403


def test_cookie_session_with_matching_header_passes(cookie_client) -> None:
    client, token = cookie_client
    r = client.post(PREFIX, json=BODY, headers={"X-CSRF-Token": token})
    assert r.status_code == 201, r.text
    r = client.delete(f"{PREFIX}/{r.json()['id']}", headers={"X-CSRF-Token": token})
    assert r.status_code == 204


def test_get_routes_do_not_require_the_token(cookie_client) -> None:
    client, _ = cookie_client
    assert client.get(PREFIX).status_code == 200


def test_bearer_caller_is_exempt(seeded_app) -> None:
    client: TestClient = seeded_app["client"]
    r = client.post(PREFIX, json=BODY, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("authorization", ["Basic Zm9vOmJhcg==", "Bearer ", "Bearer"])
def test_non_bearer_authorization_does_not_exempt_a_cookie_session(cookie_client, authorization) -> None:
    # get_current_user :346–:353 ignores these and authenticates from the access_token
    # cookie, so the request IS a cookie session and the token check must still run.
    client, _ = cookie_client
    r = client.post(PREFIX, json=BODY, headers={"Authorization": authorization})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == {"error": "csrf_token_invalid"}
```

`seeded_app` is a dict — `seeded_app["client"]` and `seeded_app["admin_token"]`, the shape `tests/test_admin_knowledge_digests_page.py` already uses. A JWT is accepted both as `Authorization: Bearer` and as the `access_token` cookie (`app/auth/dependencies.py::get_current_user` :346–:352), which is what lets one token drive both halves of the test. `TestClient` sends no `Origin`/`Sec-Fetch-Site`, so `CsrfOriginMiddleware` passes these requests and the 403s come from `require_web_csrf` alone — exactly the header-less hole the dependency exists for.

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_auth_csrf.py tests/test_api_knowledge_digests.py tests/test_admin_knowledge_digests_page.py -q --tb=short`
Expected: PASS. If `tests/test_api_knowledge_digests.py` sets the cookie without a header, switch those requests to `Authorization: Bearer` — the CLI path is the one they exercise.

- [ ] **Step 2c: Route `_audit` through `log_safe`**

`app/api/knowledge_digests.py` :142–:156 open-codes the `try: audit_repo().log(…) except Exception: logger.warning(…)` that `src/audit_helpers.py::log_safe` (:35–:49) exists to replace — CLAUDE.md: "new audit writes go through `log_safe`". The file is open anyway for the models and the CSRF dependency, so fold it in:

```python
from src.audit_helpers import log_safe


def _audit(
    actor_id: str,
    action: str,
    resource: str,
    params: Optional[Dict[str, Any]] = None,
    params_before: Optional[Dict[str, Any]] = None,
) -> None:
    log_safe(user_id=actor_id, action=action, resource=resource, params=params, params_before=params_before)
```

Signature and the three call sites (:235, :287, :309) stay as they are. `log_safe` calls the same `audit_repo().log(**kwargs)`, so the audit-row assertions in `tests/test_api_knowledge_digests.py` keep passing; the one visible difference is that a failed write now logs at `exception` level with the action name, like every other audit write. Drop `audit_repo` from the `src.repositories` import at :38 — `grep -n audit_repo app/api/knowledge_digests.py` must show no other use.

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_api_knowledge_digests.py tests/test_audit_catalog.py tests/test_audit_route_posture.py -q --tb=short`
Expected: PASS.

- [ ] **Step 3: Write the OpenAPI assertion test**

`tests/test_api_knowledge_digests_openapi.py`:

```python
"""The knowledge-digest routes publish named response schemas.

The SPA (web/) generates its TypeScript types from tests/snapshots/openapi.json,
so a route that loses its ``response_model`` silently degrades to ``unknown``
on the client. This pins the four schema names the client imports.
"""

from __future__ import annotations

PREFIX = "/api/admin/knowledge-digests"


def _ref(schema: dict) -> str:
    return schema.get("$ref", "")


def test_digest_routes_publish_named_schemas(shared_app) -> None:
    spec = shared_app.openapi()
    paths = spec["paths"]
    list_get = paths[PREFIX]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert _ref(list_get).endswith("/KnowledgeDigestList")

    create = paths[PREFIX]["post"]["responses"]["201"]["content"]["application/json"]["schema"]
    assert _ref(create).endswith("/KnowledgeDigestDetail")

    one = paths[PREFIX + "/{digest_id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert _ref(one).endswith("/KnowledgeDigestDetail")

    put = paths[PREFIX + "/{digest_id}"]["put"]["responses"]["200"]["content"]["application/json"]["schema"]
    refs = {_ref(s).rsplit("/", 1)[-1] for s in put.get("anyOf", [])}
    assert refs == {"KnowledgeDigestDetail", "KnowledgeDigestRef"}

    preview = spec["components"]["schemas"]["KnowledgeDigestPreview"]
    assert "output_chars" in preview["properties"]
```

- [ ] **Step 4: Regenerate the snapshot and run the tests**

```bash
source .venv/bin/activate
make update-openapi-snapshot
.venv/bin/pytest tests/test_api_knowledge_digests.py tests/test_api_knowledge_digests_openapi.py tests/test_openapi_snapshot.py -q --tb=short
```

Expected: PASS; `git diff --stat tests/snapshots/openapi.json` shows only the four digest paths and four new component schemas.

- [ ] **Step 5: Commit**

```bash
git add app/api/knowledge_digests.py app/auth/csrf.py app/web/router.py app/web/templates/admin_knowledge_digests.html \
  tests/test_auth_csrf.py tests/test_api_knowledge_digests_openapi.py tests/snapshots/openapi.json
git commit -m "feat(api): typed response models and CSRF token check for knowledge digests" \
  -m "Route the digest audit writes through log_safe instead of the open-coded try/except."
```

---

### Task 3: SPA shell — `app/web/spa.py`, shell templates, route list, wiring

**Files:**
- Create: `app/web/spa.py`, `app/web/templates/spa_shell_admin.html`, `app/web/templates/spa_shell.html`, `web/spa-routes.json`, `tests/test_spa_shell.py`
- Modify: `app/web/router.py` (stack a second decorator on the handler at :12612), `app/main.py` (import after :803, include before the comment at :3523), `src/audit_posture.py` (next to :1507), `tests/test_admin_knowledge_digests_page.py` (add a legacy-mirror test class)

**Interfaces:**
- Consumes (Plan A): `from app.branding import brand_spa_tokens_css, get_brand, is_operator_brand_active` — `brand_spa_tokens_css(brand) -> str` returns `""` when the brand carries no tokens. The shell emits it only when `is_operator_brand_active()` or the instance theme is `paper`: the bundled default brand is generated from the paper theme, so emitting it on an explicit `blue`/`navy`/`dark` would repaint the SPA paper while the chrome keeps its theme — the same rule Plan A applies to `brand_css_overrides()`.
- Consumes (router.py): `_build_context(request, user=None, conn=_CONN_UNSET, **extra) -> dict` :948, `_get_or_mint_web_csrf(request) -> str` :8263, `_set_web_csrf_cookie(response, request, token) -> None` :8274, `templates` :152.
- Produces: `SpaRoute`, `load_spa_routes`, `read_manifest`, `bundle_available`, `dev_server_origin`, `asset_tags`, `spa_tokens_css`, `build_bootstrap`, `bootstrap_json`, `render_shell`, `build_spa_router`, `spa_router`, env var `AGNES_SPA_DEV_SERVER`. Bootstrap JSON shape (Task 4's zod schema mirrors it exactly):
  `{"user": {"id": str|null, "email": str|null, "name": str|null, "is_admin": bool}, "csrf_token": str, "instance": {"name": str, "brand": str, "brand_short": str, "theme": str, "nav_style": "rail"|"topbar"}, "features": {<guard name>: bool, ...}, "route": str, "routes": [{"path": str, "spa": bool}, ...]}`.
  This is the spec's bootstrap list (`user`, `instance_name`, `instance_brand`, `instance_brand_short`, `instance_theme`, `nav_style`, `csrf_token`, feature flags, `spa_routes`) with the instance fields grouped under `instance` and the guards under `features`; the brand token map is delivered as CSS (`spa_tokens_css`), not as JSON — the spec is amended to say so.

- [ ] **Step 1: Write `app/web/spa.py`**

```python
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
- ``AGNES_SPA_DEV_SERVER`` is accepted only as a bare http(s) origin
  (``dev_server_origin``). It is written into an inline ``<script>`` as a JSON
  string literal (HTML entities do not decode inside ``<script>``, so HTML
  escaping would protect nothing there) and into ``src`` attributes
  HTML-escaped; a value with a quote, a path, a query, userinfo or a
  non-http scheme is refused with a warning and the shell serves the built
  bundle instead.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup, escape

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.branding import brand_spa_tokens_css, get_brand, is_operator_brand_active
from app.instance_config import (
    get_instance_brand,
    get_instance_brand_short,
    get_instance_name,
    get_instance_theme,
    get_knowledge_digests_ui_enabled,
    get_nav_style,
)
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

def bundle_available(manifest: dict | None) -> bool:
    """True when the Vite manifest lists the SPA entry, i.e. the bundle has been built."""
    return bool((manifest or {}).get(SPA_ENTRY))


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


_DEV_ORIGIN_NETLOC: Final = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?$")


def dev_server_origin(value: str) -> str | None:
    """``scheme://host[:port]`` when ``value`` is exactly that, else ``None``.

    Accepted: ``http``/``https``, a hostname or bracketed IPv6 literal, an optional port,
    an optional trailing slash. Refused: any path, query, fragment, userinfo, or a
    character outside that alphabet — the origin is interpolated into the SPA shell
    and this is the whole allow-list.
    """
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not _DEV_ORIGIN_NETLOC.match(parts.netloc):
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def asset_tags(manifest: dict[str, Any] | None, dev_server: str | None = None) -> Markup:
    """``<link>``/``<script>`` tags for the bundle — dev server, built manifest, or a visible warning."""
    if dev_server:
        origin = dev_server_origin(dev_server)
        if origin is None:
            log.warning("%s is not a plain http(s) origin; ignoring it and serving the built bundle", DEV_SERVER_ENV)
        else:
            base = origin + SPA_PUBLIC_BASE
            # The React refresh preamble must run before @vite/client (Vite's own rule). The URL is a
            # JS string literal, so it is emitted with json.dumps — HTML entities are NOT decoded
            # inside <script>, so escape() would neither protect nor round-trip it there. The
            # attribute values below are HTML-escaped, as attribute values should be.
            return Markup(
                '<script type="module">'
                f"import RefreshRuntime from {json.dumps(base + '@react-refresh')};"
                "RefreshRuntime.injectIntoGlobalHook(window);"
                "window.$RefreshReg$ = () => {};"
                "window.$RefreshSig$ = () => (type) => type;"
                "window.__vite_plugin_react_preamble_installed__ = true;"
                "</script>"
                f'<script type="module" src="{escape(base)}@vite/client"></script>'
                f'<script type="module" src="{escape(base)}{SPA_ENTRY}"></script>'
            )
    entry = (manifest or {}).get(SPA_ENTRY)
    if not entry:
        # No tags at all. render_shell sets ``spa_build_missing`` and the shell renders the shared
        # ``failed`` state panel (macros/_state.html) — the spec's answer to a missing bundle: a
        # visible, styled failure in the page's own chrome, never a 500 and never a bespoke <p>.
        log.warning("SPA bundle missing: no %s in %s", SPA_ENTRY, MANIFEST_PATH)
        return Markup("")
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
        # What Jinja already knows about the instance (spec §"React shell"): the
        # brand token MAP is deliberately not here — the shell emits it as CSS
        # (``spa_tokens_css``) so the bundle reads ``--ds-*`` like every Jinja page.
        "instance": {
            "name": get_instance_name(),
            "brand": get_instance_brand(),
            "brand_short": get_instance_brand_short(),
            "theme": get_instance_theme(),
            "nav_style": get_nav_style(),
        },
        # Feature flags = the route guards' current values, so a page can hide a
        # gated entry point without a second request.
        "features": {name: bool(guard()) for name, guard in GUARDS.items()},
        "route": route.path,
        "routes": [{"path": r.path, "spa": r.spa} for r in routes],
    }


def bootstrap_json(data: dict[str, Any]) -> Markup:
    """JSON safe to inline in a ``<script type="application/json">`` element."""
    return Markup(json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))


def spa_tokens_css() -> str:
    """The brand's scoped SPA tokens, or ``""`` so the SPA inherits the active theme.

    Same rule as ``app.branding.brand_css_overrides()``: the bundled default brand is
    generated from the *paper* theme, so emitting it under ``#agnes-spa`` on an instance
    running ``blue``/``navy``/``dark`` would repaint the SPA paper while the chrome around
    it keeps its theme. An operator brand IS the instance's palette and is always emitted.
    """
    if is_operator_brand_active() or get_instance_theme() == "paper":
        return brand_spa_tokens_css(get_brand())
    return ""


def render_shell(request: Request, user: dict, route: SpaRoute, routes: list[SpaRoute]) -> Response:
    token = _get_or_mint_web_csrf(request)
    ctx = _build_context(request, user=user)
    manifest = read_manifest()
    dev_server = os.environ.get(DEV_SERVER_ENV) or None
    ctx.update(
        spa_title=route.title or route.path,
        spa_stylesheets=list(route.stylesheets),
        spa_bootstrap_json=bootstrap_json(build_bootstrap(user, token, route, routes)),
        spa_asset_tags=asset_tags(manifest, dev_server),
        # The VALIDATED origin: an invalid AGNES_SPA_DEV_SERVER is ignored by asset_tags, so it
        # must not count as a dev server here either — the page would be a blank mount with no tags
        # and no failure panel.
        spa_build_missing=(dev_server is None or dev_server_origin(dev_server) is None) and not bundle_available(manifest),
        spa_tokens_css=Markup(spa_tokens_css()),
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
```

- [ ] **Step 2: Write the two shell templates**

`app/web/templates/spa_shell_admin.html`:

```jinja
{% extends "base_admin.html" %}
{% import "macros/_state.html" as state %}
{% block title %}{{ spa_title }} — {{ config.INSTANCE_NAME }}{% endblock %}

{% block head_extra %}
{% for sheet in spa_stylesheets %}<link rel="stylesheet" href="{{ static_url(sheet) }}">
{% endfor %}{% if spa_tokens_css %}<style id="agnes-spa-tokens">{{ spa_tokens_css }}</style>{% endif %}
{% endblock %}

{% block admin_content %}
{% if spa_build_missing %}{{ state.panel('failed', 'The web application bundle is not built',
    body='Run pnpm --dir web build, or set AGNES_SPA_DEV_SERVER to the Vite dev server.',
    id='agnes-spa-missing') }}{% endif %}
<div id="agnes-spa"></div>
<div data-agnes-spa-portal class="tailwindcss-preflight"></div>
<script id="agnes-bootstrap" type="application/json">{{ spa_bootstrap_json }}</script>
{{ spa_asset_tags }}
{% endblock %}
```

`app/web/templates/spa_shell.html`:

```jinja
{% extends "base_ds.html" %}
{% import "macros/_state.html" as state %}
{% block title %}{{ spa_title }} — {{ config.INSTANCE_NAME }}{% endblock %}

{% block head_extra %}
{% for sheet in spa_stylesheets %}<link rel="stylesheet" href="{{ static_url(sheet) }}">
{% endfor %}{% if spa_tokens_css %}<style id="agnes-spa-tokens">{{ spa_tokens_css }}</style>{% endif %}
{% endblock %}

{% block content %}
{% if spa_build_missing %}{{ state.panel('failed', 'The web application bundle is not built',
    body='Run pnpm --dir web build, or set AGNES_SPA_DEV_SERVER to the Vite dev server.',
    id='agnes-spa-missing') }}{% endif %}
<div id="agnes-spa"></div>
<div data-agnes-spa-portal class="tailwindcss-preflight"></div>
<script id="agnes-bootstrap" type="application/json">{{ spa_bootstrap_json }}</script>
{{ spa_asset_tags }}
{% endblock %}
```

`static_url` is a Jinja global (`templates.env.globals["static_url"]`, router.py :312), so it is available here without any context plumbing. `base_admin.html` does not define `title` or `head_extra` itself — both resolve to `base_ds.html` (:72, :135).

- [ ] **Step 3: Write the route list (pilot still `spa: false`)**

`web/spa-routes.json`:

```json
{
  "routes": [
    {
      "path": "/admin/knowledge-digests",
      "spa": false,
      "title": "Knowledge digests",
      "chrome": "admin",
      "guard": "knowledge_digests",
      "admin": true,
      "stylesheets": ["css/icon_btn.css"]
    }
  ]
}
```

Plan B's `web/gates/lib/manifest.ts` reads only `path` and `spa`; the extra fields are ignored there.

- [ ] **Step 4: Register the legacy mirror in `app/web/router.py`**

At :12612 the handler is decorated `@router.get("/admin/knowledge-digests", response_class=HTMLResponse)`. Stack a second decorator **above** it so the same handler also serves the mirror:

```python
@router.get("/_legacy/admin/knowledge-digests", response_class=HTMLResponse, include_in_schema=False)
@router.get("/admin/knowledge-digests", response_class=HTMLResponse)
async def admin_knowledge_digests_page(
```

Keep the original decorator: `tests/test_web_admin_nav.py` scans router.py for `@router.get("/admin…")` literals and would otherwise lose the nav target. When the SPA router is included before `web_router` (next step), its `/admin/knowledge-digests` wins at runtime for a `spa: true` route; with `spa: false` the SPA router has no such route and this handler keeps serving both paths.

- [ ] **Step 5: Include the SPA router in `app/main.py`**

After :803 (`from app.web.router import apps_web_router as data_apps_web_router`):

```python
from app.web.spa import spa_router
```

Immediately before the comment `# Web UI router (must be last — has catch-all routes)` (:3523):

```python
app.include_router(spa_router)  # React shell pages — must precede web_router so a spa:true path wins
```

- [ ] **Step 6: Audit posture**

In `src/audit_posture.py`, next to `"GET /admin/knowledge-digests": "exempt:ui_support",` (:1507) add:

```python
    "GET /_legacy/admin/knowledge-digests": "exempt:ui_support",
```

The SPA route shares method + path with the legacy one, so the existing key covers it once flipped.

- [ ] **Step 7: Tests — `tests/test_spa_shell.py`**

```python
"""app/web/spa.py — route list, asset tags, bootstrap, shell rendering."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

from app.web import spa

ADMIN_USER = {"id": 7, "email": "admin@example.com", "name": "Ada", "is_admin": True}
PLAIN_USER = {"id": 8, "email": "user@example.com", "name": None, "is_admin": False}

ROUTES = (
    spa.SpaRoute(path="/admin/widgets", spa=True, title="Widgets", stylesheets=("css/icon_btn.css",)),
    spa.SpaRoute(path="/admin/gated", spa=True, title="Gated", guard="always_off"),
    spa.SpaRoute(path="/me", spa=True, title="Me", chrome="app", admin=False),
    spa.SpaRoute(path="/admin/still-jinja", spa=False, title="Jinja"),
)


# ---------------------------------------------------------------- pure functions


def test_load_spa_routes_missing_file_is_empty(tmp_path: Path) -> None:
    assert spa.load_spa_routes(tmp_path / "nope.json") == []


def test_load_spa_routes_parses_and_defaults(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [{"path": "/x", "spa": True}]}))
    (route,) = spa.load_spa_routes(p)
    assert route == spa.SpaRoute(path="/x", spa=True)


@pytest.mark.parametrize(
    "entry, needle",
    [
        ({"path": "x", "spa": True}, "must start with"),
        ({"path": "/x", "spa": True, "chrome": "sidebar"}, "unknown chrome"),
        ({"path": "/x", "spa": True, "guard": "nope"}, "unknown guard"),
    ],
)
def test_load_spa_routes_rejects_bad_entries(tmp_path: Path, entry: dict, needle: str) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [entry]}))
    with pytest.raises(ValueError, match=needle):
        spa.load_spa_routes(p)


def test_asset_tags_from_manifest() -> None:
    manifest = {"src/main.tsx": {"file": "assets/main-abc.js", "css": ["assets/main-def.css"]}}
    html = str(spa.asset_tags(manifest))
    assert html == (
        '<link rel="stylesheet" href="/static/spa/assets/main-def.css">'
        '<script type="module" src="/static/spa/assets/main-abc.js"></script>'
    )


def test_asset_tags_dev_server_has_preamble_before_client() -> None:
    html = str(spa.asset_tags(None, dev_server="http://localhost:5173/"))
    assert html.index("@react-refresh") < html.index("@vite/client") < html.index("src/main.tsx")
    assert "http://localhost:5173/static/spa/@vite/client" in html
    assert 'from "http://localhost:5173/static/spa/@react-refresh";' in html  # a JSON string literal, not '…'


@pytest.mark.parametrize(
    "value, expected",
    [
        ("http://localhost:5173", "http://localhost:5173"),
        ("https://dev.example.com:8443/", "https://dev.example.com:8443"),
        ("http://[::1]:5173", "http://[::1]:5173"),
        ("localhost:5173", None),  # no scheme
        ("ftp://localhost:5173", None),
        ("javascript:alert(1)", None),
        ("http://localhost:5173/static?x=1", None),  # path/query: the shell owns the path
        ("http://user:pw@localhost:5173", None),  # userinfo
        ("http://localhost:5173'; alert(1); '", None),  # the quote that would end a naive literal
        ("http://a<b:5173", None),
    ],
)
def test_dev_server_origin(value: str, expected: str | None) -> None:
    assert spa.dev_server_origin(value) == expected


@pytest.mark.parametrize("bad", ["http://localhost:5173'; alert(1); '", "http://localhost:5173/x?y", "javascript:alert(1)"])
def test_asset_tags_refuses_non_origin_dev_server(bad: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.web.spa"):
        html = str(spa.asset_tags(None, dev_server=bad))
    assert html == ""  # fell through to the (missing) manifest: no tags, nothing interpolated; the shell shows the failed panel
    assert "alert(1)" not in html and "/x?y" not in html
    assert "AGNES_SPA_DEV_SERVER is not a plain http(s) origin" in caplog.text


def test_missing_bundle_emits_no_tags_and_is_flagged() -> None:
    assert spa.bundle_available(None) is False
    assert spa.bundle_available({"src/main.tsx": {"file": "assets/m.js", "css": []}}) is True
    assert str(spa.asset_tags(None)) == ""  # the shell renders the shared `failed` state panel instead


def test_spa_tokens_follow_the_active_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_brand", lambda: object())
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: "#agnes-spa{--x:1}")
    monkeypatch.setattr(spa, "is_operator_brand_active", lambda: False)
    monkeypatch.setattr(spa, "get_instance_theme", lambda: "paper")
    assert spa.spa_tokens_css() == "#agnes-spa{--x:1}"  # the bundled default IS paper
    for theme in ("blue", "navy", "dark", "auto"):
        monkeypatch.setattr(spa, "get_instance_theme", lambda theme=theme: theme)
        assert spa.spa_tokens_css() == "", theme  # never repaint an explicit theme with paper triplets
    monkeypatch.setattr(spa, "is_operator_brand_active", lambda: True)
    assert spa.spa_tokens_css() == "#agnes-spa{--x:1}"  # an operator brand is the palette, whatever the theme


def test_bootstrap_json_escapes_script_close() -> None:
    out = str(spa.bootstrap_json({"x": "</script><b>"}))
    assert "</script>" not in out and "\\u003c" in out


def test_build_bootstrap_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_instance_name", lambda: "Example Analyst")
    monkeypatch.setattr(spa, "get_instance_brand", lambda: "Example Analyst")
    monkeypatch.setattr(spa, "get_instance_brand_short", lambda: "Example")
    monkeypatch.setattr(spa, "get_instance_theme", lambda: "paper")
    monkeypatch.setattr(spa, "get_nav_style", lambda: "topbar")
    monkeypatch.setattr(spa, "GUARDS", {"knowledge_digests": lambda: True, "always_off": lambda: False})
    data = spa.build_bootstrap(PLAIN_USER, "tok", ROUTES[2], list(ROUTES))
    assert data == {
        "user": {"id": "8", "email": "user@example.com", "name": "user@example.com", "is_admin": False},
        "csrf_token": "tok",
        "instance": {
            "name": "Example Analyst",
            "brand": "Example Analyst",
            "brand_short": "Example",
            "theme": "paper",
            "nav_style": "topbar",
        },
        "features": {"knowledge_digests": True, "always_off": False},
        "route": "/me",
        "routes": [
            {"path": "/admin/widgets", "spa": True},
            {"path": "/admin/gated", "spa": True},
            {"path": "/me", "spa": True},
            {"path": "/admin/still-jinja", "spa": False},
        ],
    }


# ---------------------------------------------------------------- shell rendering


@pytest.fixture
def shell_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    tdir = tmp_path / "templates"
    tdir.mkdir()
    (tdir / "spa_shell_admin.html").write_text(
        "ADMIN|{{ spa_title }}|{% if spa_build_missing %}MISSING|{% endif %}"
        "{{ spa_bootstrap_json }}|{{ spa_asset_tags }}|{{ spa_tokens_css }}|"
        "{% for s in spa_stylesheets %}{{ s }};{% endfor %}"
    )
    (tdir / "spa_shell.html").write_text("APP|{{ spa_title }}|{{ spa_bootstrap_json }}|{{ spa_asset_tags }}")
    monkeypatch.setattr(spa, "templates", Jinja2Templates(directory=str(tdir)))
    monkeypatch.setattr(spa, "_build_context", lambda request, user=None, **extra: {"user": user})
    monkeypatch.setattr(spa, "read_manifest", lambda path=None: {"src/main.tsx": {"file": "assets/m.js", "css": []}})
    monkeypatch.setattr(spa, "get_brand", lambda: object())
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: "#agnes-spa{--x:1}")
    monkeypatch.setattr(spa, "is_operator_brand_active", lambda: False)
    monkeypatch.setattr(spa, "get_instance_name", lambda: "Example")
    monkeypatch.setattr(spa, "get_instance_brand", lambda: "Example")
    monkeypatch.setattr(spa, "get_instance_brand_short", lambda: "Example")
    monkeypatch.setattr(spa, "get_instance_theme", lambda: "paper")
    monkeypatch.setattr(spa, "get_nav_style", lambda: "rail")
    monkeypatch.setitem(spa.GUARDS, "always_off", lambda: False)
    monkeypatch.delenv(spa.DEV_SERVER_ENV, raising=False)

    app = FastAPI()
    app.include_router(spa.build_spa_router(list(ROUTES)))
    app.dependency_overrides[spa.require_admin] = lambda: ADMIN_USER
    app.dependency_overrides[spa.get_current_user] = lambda: PLAIN_USER
    return TestClient(app)


def test_spa_true_route_renders_admin_shell(shell_app: TestClient) -> None:
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    body = r.text
    assert body.startswith("ADMIN|Widgets|")
    assert '"route":"/admin/widgets"' in body
    assert '"is_admin":true' in body
    assert '<script type="module" src="/static/spa/assets/m.js"></script>' in body
    assert "#agnes-spa{--x:1}" in body
    assert body.endswith("css/icon_btn.css;")
    assert "web_csrf=" in r.headers.get("set-cookie", "")


def test_app_chrome_uses_plain_shell_and_plain_user(shell_app: TestClient) -> None:
    r = shell_app.get("/me")
    assert r.status_code == 200
    assert r.text.startswith("APP|Me|")
    assert '"name":"user@example.com"' in r.text


@pytest.mark.parametrize("dev_server", [None, "javascript:alert(1)", "localhost:5173"])
def test_missing_bundle_flags_the_shell_for_the_failed_panel(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch, dev_server: str | None
) -> None:
    """No manifest and no VALID dev server: the shell must show the failed panel, never a blank mount."""
    monkeypatch.setattr(spa, "read_manifest", lambda path=None: None)
    if dev_server is not None:
        monkeypatch.setenv(spa.DEV_SERVER_ENV, dev_server)  # rejected by dev_server_origin, so it must not count
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200  # never a 500: the Python lane has no Node
    assert "MISSING|" in r.text and 'src="/static/spa/' not in r.text


def test_gated_off_route_redirects_home(shell_app: TestClient) -> None:
    r = shell_app.get("/admin/gated", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"


def test_spa_false_route_is_not_mounted(shell_app: TestClient) -> None:
    assert shell_app.get("/admin/still-jinja").status_code == 404


def test_dev_server_env_switches_tags(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(spa.DEV_SERVER_ENV, "http://localhost:5173")
    r = shell_app.get("/admin/widgets")
    assert "http://localhost:5173/static/spa/@vite/client" in r.text


def test_real_route_list_is_valid() -> None:
    routes = spa.load_spa_routes()
    assert any(r.path == "/admin/knowledge-digests" for r in routes)
```

- [ ] **Step 8: Legacy-mirror test in `tests/test_admin_knowledge_digests_page.py`**

Append:

```python
class TestKnowledgeDigestsLegacyMirror:
    def test_legacy_path_serves_the_same_page(self, seeded_app):
        c = seeded_app["client"]
        a = c.get("/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]))
        b = c.get("/_legacy/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]))
        assert a.status_code == b.status_code == 200
        assert 'id="kd-table"' in b.text

    def test_legacy_path_requires_admin(self, seeded_app):
        r = seeded_app["client"].get("/_legacy/admin/knowledge-digests", follow_redirects=False)
        assert r.status_code in (302, 401, 403)
```

- [ ] **Step 9: Run**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_spa_shell.py tests/test_admin_knowledge_digests_page.py tests/test_audit_read_posture.py tests/test_web_admin_nav.py tests/test_html_cache_control.py tests/test_openapi_snapshot.py tests/test_design_system_contract.py -q --tb=short
```

Expected: PASS. The two shells extend existing bases and contain no inline `<style>`, no raw hex and no `esc(` script, so the design-system contract and `tests/test_admin_attribute_escaping.py` are unaffected. `test_every_admin_table_ending_in_verbs_pins_that_column` globs `admin_*.html` only; `spa_shell*.html` falls outside it.

- [ ] **Step 10: Commit**

```bash
git add app/web/spa.py app/web/templates/spa_shell_admin.html app/web/templates/spa_shell.html web/spa-routes.json \
  tests/test_spa_shell.py tests/test_admin_knowledge_digests_page.py app/web/router.py app/main.py src/audit_posture.py
git commit -m "feat(web): SPA shell router with server-owned route list and /_legacy mirror"
```

---

### Task 4: Web toolchain — Vite, React, TanStack Router, typed API client, lint/format/test

**Files:**
- Modify (merge with Plan B's versions): `web/package.json`, `web/tsconfig.json`, `web/.gitignore`
- Create: `web/vite.config.ts`, `web/eslint.config.js`, `web/.prettierrc`, `web/.prettierignore`, `web/src/main.tsx`, `web/src/bootstrap.ts`, `web/src/query.ts`, `web/src/router.ts`, `web/src/routes/__root.tsx`, `web/src/api/client.ts`, `web/src/styles.css`, `web/src/test-setup.ts`, `web/src/spa-routes.test.ts`
- Generated and committed: `web/src/api/schema.d.ts`, `web/src/routeTree.gen.ts`
- Modify: `.gitignore` (after the `# Node.js` block :114–122), `.dockerignore`, `tests/test_design_system_contract.py` (:1278 and `_css_sources()` :1098–1104), `app/web/cover_files.py`, `tests/test_html_cache_control.py`, `.claude/launch.json`

**Interfaces:**
- Consumes (Task 3): bootstrap JSON shape; `/static/spa/` public base; `.vite/manifest.json` with entry `src/main.tsx`.
- Produces: `readBootstrap(doc?) -> Bootstrap`, `csrfMiddleware(csrfToken, origin) -> Middleware` (header on same-origin mutating requests only), `createApiClient(csrfToken, baseUrl = '') -> ApiClient`, `createAppRouter(bootstrap, api)`, `RouterContext { bootstrap: Bootstrap; api: ApiClient }`, scripts `dev`, `build`, `lint`, `format`, `format:write`, `test`, `gen:api`, `check` (Plan B's `gates*` and `typecheck` stay).

- [ ] **Step 1: `web/package.json` (merge — keep Plan B's keys, add these)**

```json
{
  "name": "@agnes/web",
  "private": true,
  "version": "0.0.0",
  "type": "module",
  "packageManager": "pnpm@11.9.0",
  "engines": { "node": ">=22" },
  "scripts": {
    "dev": "vite",
    "build": "vite build",
    "lint": "eslint . --max-warnings=0",
    "format": "prettier --check .",
    "format:write": "prettier --write .",
    "typecheck": "tsc --noEmit",
    "test": "vitest run",
    "gen:api": "openapi-typescript ../tests/snapshots/openapi.json -o src/api/schema.d.ts",
    "check": "pnpm lint && pnpm format && pnpm typecheck && pnpm test && pnpm build",
    "gates": "playwright test",
    "gates:parity": "playwright test parity",
    "gates:a11y": "playwright test a11y",
    "gates:record-a11y": "AGNES_A11Y_RECORD=1 playwright test a11y"
  },
  "dependencies": {
    "@keboola/design": "11.9.0",
    "@tanstack/react-query": "5.103.2",
    "@tanstack/react-router": "1.170.38",
    "openapi-fetch": "0.17.0",
    "react": "19.3.0",
    "react-dom": "19.3.0",
    "zod": "4.6.5"
  },
  "devDependencies": {
    "@axe-core/playwright": "^4.10.0",
    "@eslint/js": "10.0.1",
    "@playwright/test": "^1.54.0",
    "@tanstack/router-plugin": "1.168.40",
    "@testing-library/jest-dom": "7.0.1",
    "@testing-library/react": "16.3.3",
    "@testing-library/user-event": "14.6.7",
    "@types/node": "^22.0.0",
    "@types/pngjs": "^6.0.5",
    "@types/react": "19.3.0",
    "@types/react-dom": "19.3.0",
    "@vitejs/plugin-react": "6.1.1",
    "eslint": "10.11.0",
    "eslint-plugin-react-hooks": "7.1.1",
    "globals": "17.12.0",
    "jsdom": "30.1.1",
    "openapi-typescript": "7.13.0",
    "pixelmatch": "^7.1.0",
    "pngjs": "^7.0.0",
    "prettier": "^3.9.9",
    "typescript": "^5.9.0",
    "typescript-eslint": "8.70.1",
    "vite": "8.3.0",
    "vitest": "5.0.1"
  }
}
```

Runtime deps are pinned exactly (the bundle ships to customers); dev tooling shared with Plan B keeps its caret ranges. Versions are the npm `latest` of 2026-09-23; `pnpm install` writes `web/pnpm-lock.yaml`, which is committed.

- [ ] **Step 2: `web/vite.config.ts`**

```ts
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { tanstackRouter } from '@tanstack/router-plugin/vite'

// `base` matches SPA_PUBLIC_BASE in app/web/spa.py. It applies in dev too, so the
// dev-server URLs the shell emits are `<dev>/static/spa/@vite/client` etc.
export default defineConfig({
  plugins: [
    tanstackRouter({
      target: 'react',
      autoCodeSplitting: true,
      routesDirectory: './src/routes',
      generatedRouteTree: './src/routeTree.gen.ts',
    }),
    react(),
  ],
  base: '/static/spa/',
  build: {
    manifest: true,
    outDir: '../app/web/static/spa',
    emptyOutDir: true,
    rollupOptions: { input: 'src/main.tsx' },
  },
  server: { port: 5173, strictPort: true, origin: 'http://localhost:5173' },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
```

- [ ] **Step 3: `web/eslint.config.js`, `web/.prettierrc`, `web/.prettierignore`**

```js
// web/eslint.config.js
import { defineConfig } from 'eslint/config'
import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import reactHooks from 'eslint-plugin-react-hooks'
import globals from 'globals'

export default defineConfig([
  { ignores: ['node_modules/', 'gates/output/', 'src/routeTree.gen.ts', 'src/api/schema.d.ts'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'error',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
      // Spec §12: raw HTML only inside the one Markdown component that wraps the sanitiser.
      'no-restricted-syntax': [
        'error',
        {
          selector: 'JSXAttribute[name.name="dangerouslySetInnerHTML"]',
          message: 'Raw HTML is allowed only in src/components/Markdown.tsx (spec §12).',
        },
      ],
    },
  },
  {
    // The single exemption. The file does not exist yet — the first migrated page that renders
    // Markdown creates it; until then the rule simply has nothing to exempt.
    files: ['src/components/Markdown.tsx'],
    rules: { 'no-restricted-syntax': 'off' },
  },
])
```

```json
{ "semi": false, "singleQuote": true, "printWidth": 100, "trailingComma": "all" }
```

`.prettierignore`: `node_modules/`, `gates/output/`, `src/routeTree.gen.ts`, `src/api/schema.d.ts`, `pnpm-lock.yaml`.

- [ ] **Step 4: `web/tsconfig.json` (merge with Plan B's)**

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "jsx": "react-jsx",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "isolatedModules": true,
    "resolveJsonModule": true,
    "esModuleInterop": true,
    "skipLibCheck": true,
    "types": ["node", "vite/client"],
    "noEmit": true
  },
  "include": ["src/**/*.ts", "src/**/*.tsx", "gates/**/*.ts", "playwright.config.ts", "vite.config.ts"]
}
```

`web/.gitignore` keeps Plan B's two lines (`node_modules/`, `gates/output/`).

- [ ] **Step 5: `web/src/bootstrap.ts`**

```ts
import { z } from 'zod'

export const BootstrapSchema = z.object({
  user: z.object({
    id: z.string().nullable(),
    email: z.string().nullable(),
    name: z.string().nullable(),
    is_admin: z.boolean(),
  }),
  csrf_token: z.string(),
  instance: z.object({
    name: z.string(),
    brand: z.string(),
    brand_short: z.string(),
    theme: z.string(),
    nav_style: z.enum(['rail', 'topbar']),
  }),
  features: z.record(z.string(), z.boolean()),
  route: z.string(),
  routes: z.array(z.object({ path: z.string(), spa: z.boolean() })),
})

export type Bootstrap = z.infer<typeof BootstrapSchema>

export class BootstrapMissingError extends Error {
  constructor() {
    super('#agnes-bootstrap is missing — this page was not rendered by the SPA shell')
  }
}

export function parseBootstrap(text: string): Bootstrap {
  return BootstrapSchema.parse(JSON.parse(text))
}

export function readBootstrap(doc: Document = document): Bootstrap {
  const el = doc.getElementById('agnes-bootstrap')
  if (!el?.textContent) throw new BootstrapMissingError()
  return parseBootstrap(el.textContent)
}
```

- [ ] **Step 6: `web/src/api/client.ts`**

```ts
import createClient, { type Middleware } from 'openapi-fetch'
import type { paths } from './schema'

const MUTATING = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

/**
 * Attach `X-CSRF-Token` to same-origin mutating requests only. A GET carries no
 * token (nothing to protect), and a request to any other origin never carries
 * it — the token must not leak to a third party even if a base URL is misconfigured.
 */
export function csrfMiddleware(csrfToken: string, origin: string): Middleware {
  return {
    onRequest({ request }) {
      if (!MUTATING.has(request.method.toUpperCase())) return undefined
      if (new URL(request.url).origin !== origin) return undefined
      request.headers.set('X-CSRF-Token', csrfToken)
      return request
    },
  }
}

// baseUrl is '' in the browser (same origin). Node's Request rejects relative
// URLs, so vitest passes 'http://localhost'.
export function createApiClient(csrfToken: string, baseUrl = '') {
  const origin = baseUrl ? new URL(baseUrl).origin : window.location.origin
  const client = createClient<paths>({
    baseUrl,
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  })
  client.use(csrfMiddleware(csrfToken, origin))
  return client
}

export type ApiClient = ReturnType<typeof createApiClient>
```

```ts
// web/src/api/client.test.ts
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'

const seen: Request[] = []
vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
  seen.push(new Request(input, init))
  return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
})
afterEach(() => seen.splice(0))

describe('createApiClient CSRF header', () => {
  it('sends the token on a same-origin mutating request', async () => {
    const api = createApiClient('tok', 'http://localhost')
    await api.POST('/api/admin/knowledge-digests', { body: { slug: 's', title: 't', instructions: 'i', source_corpus_ids: [] } })
    expect(seen[0]?.headers.get('X-CSRF-Token')).toBe('tok')
  })

  it('never sends the token on GET', async () => {
    const api = createApiClient('tok', 'http://localhost')
    await api.GET('/api/admin/knowledge-digests')
    expect(seen[0]?.headers.get('X-CSRF-Token')).toBeNull()
  })

  it('never sends the token to another origin', async () => {
    const api = createApiClient('tok', 'http://localhost')
    // A hand-built absolute URL would bypass baseUrl; the middleware still checks the origin.
    await api.POST('https://evil.example.com/api/admin/knowledge-digests' as never, { body: {} as never })
    expect(seen[0]?.headers.get('X-CSRF-Token')).toBeNull()
  })
})
```

The header rides only on same-origin `POST`/`PUT`/`PATCH`/`DELETE`; `credentials: 'same-origin'` is the spec's setting (the cookie model is same-origin by construction, so `'include'` would only widen exposure).

- [ ] **Step 7: `web/src/router.ts` and `web/src/routes/__root.tsx`**

```ts
// web/src/router.ts
import { createRouter } from '@tanstack/react-router'
import type { ApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { routeTree } from './routeTree.gen'

export interface RouterContext {
  bootstrap: Bootstrap
  api: ApiClient
}

export function createAppRouter(bootstrap: Bootstrap, api: ApiClient) {
  return createRouter({ routeTree, context: { bootstrap, api }, defaultPreload: false })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
```

```tsx
// web/src/routes/__root.tsx
import { createRootRouteWithContext, Outlet, useLocation } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { RouterContext } from '../router'

export const Route = createRootRouteWithContext<RouterContext>()({
  component: () => <Outlet />,
  notFoundComponent: LegacyHandoff,
})

// A path the bundle has no screen for. If the server does NOT list it as a SPA
// route we are on a client-side transition into Jinja territory: hand the
// browser over with a full navigation (the server renders it). If the server
// DOES list it, the route list and the file routes disagree — say so; never
// reload, that would loop.
function LegacyHandoff() {
  const { bootstrap } = Route.useRouteContext()
  const { pathname } = useLocation()
  const isServerSpaRoute = bootstrap.routes.some((r) => r.spa && r.path === pathname)
  useEffect(() => {
    if (!isServerSpaRoute) window.location.assign(pathname + window.location.search)
  }, [isServerSpaRoute, pathname])
  if (!isServerSpaRoute) return null
  return (
    <p className="spa-missing" role="alert">
      This page is listed as an application route but the bundle has no screen for it. Add a file
      route under web/src/routes/ (web/spa-routes.json and the file routes must match).
    </p>
  )
}
```

- [ ] **Step 8: `web/src/query.ts`, `web/src/main.tsx`, `web/src/styles.css`, `web/src/test-setup.ts`**

```ts
// web/src/query.ts
import { QueryClient } from '@tanstack/react-query'

/** The ONE place query defaults live. The legacy pages call each endpoint once
 *  and render the failure straight away; TanStack's default (three retries with
 *  back-off) would send duplicate traffic and delay the error text, so retries
 *  are off for queries and mutations alike. Component tests build their client
 *  from this same factory, so a request-count assertion there guards production. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 5_000 }, mutations: { retry: false } },
  })
}
```

```tsx
// web/src/main.tsx
import { QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from './api/client'
import { readBootstrap } from './bootstrap'
import { createQueryClient } from './query'
import { createAppRouter } from './router'
import './styles.css'

const bootstrap = readBootstrap()
const api = createApiClient(bootstrap.csrf_token)
const queryClient = createQueryClient()
const router = createAppRouter(bootstrap, api)

const mount = document.getElementById('agnes-spa')
if (!mount) throw new Error('#agnes-spa mount point missing')
createRoot(mount).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
)
```

```css
/* web/src/styles.css
   The compiled design-system stylesheet. Its preflight (CSS reset) is confined
   to `.tailwindcss-preflight`, which the shell puts ONLY on the Radix portal
   div — the legacy chrome around #agnes-spa must keep its own base styles.
   Brand tokens for the SPA come from <style id="agnes-spa-tokens"> emitted by
   the shell (app/branding.py::brand_spa_tokens_css), scoped to #agnes-spa. */
@import '@keboola/design/styles/compiled';

.spa-missing {
  padding: 1rem;
  color: var(--ds-danger, var(--ds-text));
}
```

```ts
// web/src/test-setup.ts
import '@testing-library/jest-dom/vitest'
```

- [ ] **Step 9: `web/src/spa-routes.test.ts` — the route list is well-formed and owns the file routes**

```ts
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import manifest from '../spa-routes.json'

/** Full paths of the generated file routes: the keys of `FileRoutesByFullPath` in routeTree.gen.ts.
 *  Read as text rather than imported — importing the generated module would pull every route
 *  component (and its CSS) into this unit test, and the interface is the plugin's stable output. */
function generatedRoutePaths(): string[] {
  const src = readFileSync(fileURLToPath(new URL('./routeTree.gen.ts', import.meta.url)), 'utf8')
  const block = src.match(/interface FileRoutesByFullPath \{([\s\S]*?)\n\}/)
  expect(block, 'routeTree.gen.ts has no FileRoutesByFullPath block — run pnpm --dir web build').not.toBeNull()
  return [...block![1]!.matchAll(/^\s+'(\/[^']*)':/gm)].map((m) => m[1]!)
}

describe('web/spa-routes.json', () => {
  it('every path starts with / and is unique', () => {
    const paths = manifest.routes.map((r) => r.path)
    for (const p of paths) expect(p.startsWith('/')).toBe(true)
    expect(new Set(paths).size).toBe(paths.length)
  })

  // Route ownership (spec §5): the server-owned list and the generated client routes agree.
  // A `spa: false` entry MAY lack a file route (the page is listed but not yet built — Task 4 and
  // Task 5 both pass through that state); the other two directions are errors.
  it('every generated file route has an entry in spa-routes.json', () => {
    const listed = new Set(manifest.routes.map((r) => r.path))
    const orphans = generatedRoutePaths().filter((p) => !listed.has(p))
    expect(orphans, 'file route(s) under web/src/routes/ with no web/spa-routes.json entry').toEqual([])
  })

  it('every spa:true entry has a generated file route', () => {
    const generated = new Set(generatedRoutePaths())
    const unbuilt = manifest.routes.filter((r) => r.spa && !generated.has(r.path)).map((r) => r.path)
    expect(unbuilt, 'spa:true path(s) the bundle cannot render — add the file route before flipping').toEqual([])
  })
})
```

- [ ] **Step 10: Repository-level edits**

Root `.gitignore`, after the `# Node.js` block (:114–122):

```gitignore
# Vite build output — built in CI and in the Docker image, never committed
app/web/static/spa/
```

`.dockerignore` — append three lines so a stale local build never rides `COPY . .`:

```
web/node_modules/
web/gates/output/
app/web/static/spa/
```

`tests/test_design_system_contract.py` — the built bundle's CSS is not a page stylesheet. In the loop at :1278 change `if "vendor" in path.parts:` to `if "vendor" in path.parts or "spa" in path.parts:` and add the same skip inside `_css_sources()` (:1098–1104) before a `.css` file is read. Nothing else in that file changes.

`app/web/cover_files.py` — Vite hashes every filename under `spa/assets/`, so those are immutable without `?v=`:

```python
STATIC_VERSIONED_CACHE_CONTROL: Final = "public, max-age=31536000, immutable"
STATIC_UNVERSIONED_CACHE_CONTROL: Final = "no-cache"
SPA_IMMUTABLE_PREFIX: Final = "spa/assets/"


def _has_version_param(query_string: bytes) -> bool:
    """True if the raw ASGI query string carries a ``v`` param (any value)."""
    return "v" in parse_qs(query_string.decode("latin-1"))


def _is_immutable(path: str, query_string: bytes) -> bool:
    """Vite's ``spa/assets/*`` files carry a content hash in the name; everything else needs ``?v=``."""
    return path.startswith(SPA_IMMUTABLE_PREFIX) or _has_version_param(query_string)
```

and in `VersionedStaticFiles.get_response` replace `versioned = _has_version_param(scope.get("query_string", b""))` with `versioned = _is_immutable(path, scope.get("query_string", b""))`. Add one sentence to the module docstring (:14–15) and the class docstring: "Files under ``spa/assets/`` are content-hashed by Vite and immutable without ``?v=``."

`tests/test_html_cache_control.py` — append:

```python
def test_spa_assets_are_immutable_without_version_param(tmp_path):
    from fastapi import FastAPI

    from app.web.cover_files import (
        STATIC_UNVERSIONED_CACHE_CONTROL,
        STATIC_VERSIONED_CACHE_CONTROL,
        VersionedStaticFiles,
    )

    (tmp_path / "spa" / "assets").mkdir(parents=True)
    (tmp_path / "spa" / "assets" / "main-abc123.js").write_text("// hashed")
    (tmp_path / "plain.js").write_text("// unhashed")
    app = FastAPI()
    app.mount("/static", VersionedStaticFiles(directory=str(tmp_path)), name="static")
    c = TestClient(app)
    assert c.get("/static/spa/assets/main-abc123.js").headers["cache-control"] == STATIC_VERSIONED_CACHE_CONTROL
    assert c.get("/static/plain.js").headers["cache-control"] == STATIC_UNVERSIONED_CACHE_CONTROL
```

`.claude/launch.json` — add next to `agnes-dev`:

```json
{ "name": "agnes-web-dev", "runtimeExecutable": "pnpm", "runtimeArgs": ["--dir", "web", "dev"], "port": 5173 }
```

- [ ] **Step 11: First run — order matters**

```bash
corepack enable && corepack prepare pnpm@11.9.0 --activate
pnpm --dir web install                 # writes web/pnpm-lock.yaml
pnpm --dir web build                   # router plugin writes src/routeTree.gen.ts; bundle lands in app/web/static/spa/
pnpm --dir web gen:api                 # writes src/api/schema.d.ts from tests/snapshots/openapi.json (Task 2 made the digest models typed)
pnpm --dir web format:write            # one pass over Plan B's files too — prettier is new here
pnpm --dir web check                   # lint + format + typecheck + test + build
source .venv/bin/activate
.venv/bin/pytest tests/test_html_cache_control.py tests/test_design_system_contract.py tests/test_web_asset_reachability.py -q --tb=short
```

Expected: `check` green; `app/web/static/spa/.vite/manifest.json` exists and is ignored by git; the reachability guard from Task 1 skips `spa/` (its `SKIP_PARTS`). Smoke the shell: `LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload` plus `pnpm --dir web dev` — with the pilot still `spa: false` no page uses it yet; Task 6 flips.

- [ ] **Step 12: Commit**

```bash
git add web/ .gitignore .dockerignore .claude/launch.json app/web/cover_files.py \
  tests/test_html_cache_control.py tests/test_design_system_contract.py
git commit -m "build(web): Vite + React + TanStack Router toolchain with typed API client"
```

Both generated files (`web/src/api/schema.d.ts`, `web/src/routeTree.gen.ts`) are committed; Task 6's CI job fails if either drifts from what a fresh build produces.

---

### Task 5: Pilot — Knowledge digests page in React, 1:1 with the Jinja page

**Files:**
- Create: `web/src/routes/admin/knowledge-digests.tsx`, `web/src/features/knowledge-digests/types.ts`, `web/src/features/knowledge-digests/api.ts`, `web/src/features/knowledge-digests/KnowledgeDigestsPage.tsx`, `web/src/features/knowledge-digests/DigestTable.tsx`, `web/src/features/knowledge-digests/EditDigestModal.tsx`, `web/src/features/knowledge-digests/ConfirmDeleteModal.tsx`, `web/src/features/knowledge-digests/KnowledgeDigestsPage.test.tsx`, `web/src/components/Toaster.tsx`, `app/web/static/css/knowledge_digests.css`
- Modify: `app/web/templates/admin_knowledge_digests.html` (:7–99: extract the inline `<style>` into the new CSS file), `web/spa-routes.json` (add the stylesheet)

**Interfaces:**
- Consumes (Task 2 → Task 4 `schema.d.ts`): `components['schemas']['KnowledgeDigestPreview']`, `['KnowledgeDigestDetail']`, `['KnowledgeDigestList']`, `['CreateKnowledgeDigestRequest']`, `['UpdateKnowledgeDigestRequest']`; `paths['/api/admin/knowledge-digests']`, `paths['/api/admin/knowledge-digests/{digest_id}']`, `paths['/api/collections']` (untyped `{items}` → cast client-side).
- Consumes (Task 4): `Route.useRouteContext().api`, `createApiClient`.
- Produces: the pilot screen; `web/spa-routes.json` entry gains `"css/knowledge_digests.css"`; the legacy template links the same file.

**Parity rule for this task:** every class name, element id, copy string, order of validation toasts, request body and success/error toast in `app/web/templates/admin_knowledge_digests.html` is reproduced exactly. Where the legacy page has a quirk (the subtitle's `<slug>` renders as raw HTML because it is `| safe`), the React page keeps the quirk and says so in a comment. Plan B's parity gate compares the two renderings.

- [ ] **Step 1: Extract the legacy page's CSS (Python, content-anchored)**

```python
from pathlib import Path

p = Path("app/web/templates/admin_knowledge_digests.html")
lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
assert lines[7].strip() == "<style>", lines[7]
assert lines[97].strip() == "</style>", lines[97]
block = lines[8:97]
assert not any("{{" in ln or "{%" in ln for ln in block), "template syntax inside the style block"
out = Path("app/web/static/css/knowledge_digests.css")
out.write_text(
    "/* Knowledge digests admin page — extracted verbatim from\n"
    "   app/web/templates/admin_knowledge_digests.html so the React twin\n"
    "   (web/src/features/knowledge-digests/) shares one stylesheet. */\n" + "".join(block),
    encoding="utf-8",
)
lines[7:98] = ['<link rel="stylesheet" href="{{ static_url(\'css/knowledge_digests.css\') }}">\n']
p.write_text("".join(lines), encoding="utf-8")
```

Then run `.venv/bin/pytest tests/test_design_system_contract.py tests/test_admin_knowledge_digests_page.py tests/test_web_asset_reachability.py -q --tb=short`. `_css_sources()` already read this template's inline `<style>`, so the raw-hex detector sees the same declarations from the new file; if `:848` nonetheless flags a line, add the documented allowlist entry, or — only for a `var(--surface, #fff)`-style fallback — replace the fallback with `var(--ds-surface)`. Never change a rendered colour. The reachability guard passes because the template now names the file.

In `web/spa-routes.json` set `"stylesheets": ["css/icon_btn.css", "css/knowledge_digests.css"]`.

- [ ] **Step 2: `types.ts` and `api.ts`**

```ts
// web/src/features/knowledge-digests/types.ts
import type { components } from '../../api/schema'

export type DigestPreview = components['schemas']['KnowledgeDigestPreview']
export type DigestDetail = components['schemas']['KnowledgeDigestDetail']
export type CreateDigestRequest = components['schemas']['CreateKnowledgeDigestRequest']
export type UpdateDigestRequest = components['schemas']['UpdateKnowledgeDigestRequest']

export interface Collection {
  id: string
  name?: string | null
  slug?: string | null
}

export interface DigestFormValues {
  title: string
  slug: string
  instructions: string
  source_corpus_ids: string[]
}
```

```ts
// web/src/features/knowledge-digests/api.ts
import type { ApiClient } from '../../api/client'
import type { Collection, CreateDigestRequest, DigestPreview, UpdateDigestRequest } from './types'

// The legacy page has TWO error texts and the toasts must keep both:
//   reads  (loadDigests :434–:446, loadCollections :423–:432) → `throw new Error("HTTP " + r.status)`
//          → "Failed to load: HTTP 500" — the body's {detail} is never parsed;
//   writes (save :387–:388, delete :412–:413) → `(await r.json()).detail || r.statusText`
//          → "Save failed: <detail>".
// `policy` picks which one, so a read cannot start showing the server's detail text.
export type ErrorPolicy = 'status' | 'detail'

export function errorDetail(error: unknown, response: Response, policy: ErrorPolicy): string {
  if (policy === 'status') return `HTTP ${response.status}`
  if (error && typeof error === 'object' && 'detail' in error) {
    const d = (error as { detail: unknown }).detail
    if (typeof d === 'string' && d) return d
    if (d !== null && d !== undefined && typeof d !== 'string') return JSON.stringify(d)
  }
  return response.statusText
}

async function unwrap<T>(
  p: Promise<{ data?: T; error?: unknown; response: Response }>,
  policy: ErrorPolicy = 'detail',
): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) throw new Error(errorDetail(error, response, policy))
  return data as T
}

export function digestsApi(api: ApiClient) {
  return {
    list: async (): Promise<DigestPreview[]> => {
      const body = await unwrap(api.GET('/api/admin/knowledge-digests'), 'status')
      return body.items
    },
    create: (body: CreateDigestRequest) =>
      unwrap(api.POST('/api/admin/knowledge-digests', { body })),
    update: (digest_id: string, body: UpdateDigestRequest) =>
      unwrap(api.PUT('/api/admin/knowledge-digests/{digest_id}', { params: { path: { digest_id } }, body })),
    remove: (digest_id: string) =>
      unwrap(api.DELETE('/api/admin/knowledge-digests/{digest_id}', { params: { path: { digest_id } } })),
    collections: async (): Promise<Collection[]> => {
      // /api/collections has no response model yet; the legacy page reads .items the same way.
      const body = (await unwrap(api.GET('/api/collections'), 'status')) as { items?: Collection[] } | undefined
      return body?.items ?? []
    },
  }
}
```

If `schema.d.ts` types the POST/PUT bodies with more optional fields than the legacy page sent (`slug, title, instructions, source_corpus_ids` on create; `title, instructions, source_corpus_ids` on update), send only those four/three — never add a field the legacy page did not send.

- [ ] **Step 3: `Toaster.tsx` — the legacy toast timing (rAF → `show`, 3500 ms → hide, 250 ms → remove)**

```tsx
// web/src/components/Toaster.tsx
import { useCallback, useEffect, useRef, useState } from 'react'

export type ToastKind = 'success' | 'error' | ''
interface Toast {
  id: number
  kind: ToastKind
  text: string
  show: boolean
}

export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([])
  const seq = useRef(0)
  const timers = useRef<number[]>([])
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), [])

  const toast = useCallback((text: string, kind: ToastKind = '') => {
    const id = ++seq.current
    setToasts((ts) => [...ts, { id, kind, text, show: false }])
    requestAnimationFrame(() => setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: true } : t))))
    timers.current.push(
      window.setTimeout(() => {
        setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, show: false } : t)))
        timers.current.push(window.setTimeout(() => setToasts((ts) => ts.filter((t) => t.id !== id)), 250))
      }, 3500),
    )
  }, [])

  return { toasts, toast }
}

export function ToastStack({ toasts }: { toasts: Toast[] }) {
  return (
    <div className="toast-stack" id="toast-stack" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={['toast', t.kind, t.show ? 'show' : ''].filter(Boolean).join(' ')}>
          {t.text}
        </div>
      ))}
    </div>
  )
}
```

- [ ] **Step 4: `DigestTable.tsx`**

```tsx
// web/src/features/knowledge-digests/DigestTable.tsx
import type { DigestPreview } from './types'

const MUTED = { color: 'var(--ds-text-muted)' } as const

export function matchesFilter(d: DigestPreview, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return d.slug.toLowerCase().includes(q) || d.title.toLowerCase().includes(q)
}

export function StatusPill({ status, reason }: { status: string; reason?: string | null }) {
  const label = status ? status.charAt(0).toUpperCase() + status.slice(1) : ''
  return (
    <span className={'status-pill status-' + status} title={reason ?? undefined}>
      {label}
    </span>
  )
}

interface Props {
  digests: DigestPreview[]
  filter: string
  loading: boolean
  loadingText: string
  onEdit: (d: DigestPreview) => void
  onDelete: (d: DigestPreview) => void
}

export function DigestTable({ digests, filter, loading, loadingText, onEdit, onDelete }: Props) {
  const rows = digests.filter((d) => matchesFilter(d, filter))
  const showEmpty = !loading && digests.length === 0
  const showNoMatch = digests.length > 0 && rows.length === 0
  return (
    <>
      <div className="data-table-wrap">
        <table className="data-table data-table--pinned-actions" id="kd-table">
          <thead>
            <tr>
              <th>Title</th>
              <th>Slug</th>
              <th title="Number of source collections feeding this digest">Sources</th>
              <th>Status</th>
              <th>Generated</th>
              <th>Model</th>
              <th className="num">Actions</th>
            </tr>
          </thead>
          <tbody id="kd-tbody">
            {showNoMatch && (
              <tr>
                <td colSpan={7} className="kd-loading">
                  No matches for "{filter}"
                </td>
              </tr>
            )}
            {rows.map((d) => (
              <tr key={d.id}>
                <td>
                  <span className="kd-title">{d.title}</span>
                </td>
                <td>
                  <span className="kd-slug">{d.slug}</span>
                </td>
                <td>
                  {d.source_corpus_ids.length > 0 ? (
                    <span className="kd-sources-count">{d.source_corpus_ids.length}</span>
                  ) : (
                    <span style={MUTED}>0</span>
                  )}
                </td>
                <td>
                  <StatusPill status={d.status} reason={d.status_reason} />
                </td>
                <td>{d.generated_at ? d.generated_at : <span style={MUTED}>never</span>}</td>
                <td>{d.model ? d.model : <span style={MUTED}>—</span>}</td>
                <td>
                  <div className="row-actions">
                    <button className="icon-btn primary" data-act="edit" data-id={d.id} onClick={() => onEdit(d)}>
                      Edit
                    </button>
                    <button
                      className="icon-btn danger"
                      data-act="delete"
                      data-id={d.id}
                      data-title={d.title}
                      onClick={() => onDelete(d)}
                    >
                      Delete
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      {loading && (
        <div id="kd-loading" className="kd-loading">
          {loadingText}
        </div>
      )}
      {showEmpty && (
        <div id="kd-empty" className="kd-empty">
          <div className="big">No maintained digests yet</div>
          <div>
            Click <strong>New digest</strong> to define your first one.
          </div>
        </div>
      )}
      </div>
    </>
  )
}
```

If `schema.d.ts` names the generated-at / model / reason fields differently (they come from Task 2's `KnowledgeDigestDetail` optional fields), use the generated names — the legacy JS reads `d.generated_at`, `d.model`, `d.status_reason`; Task 2 must have kept those names because it widened the model around `_serialize` rather than renaming.

- [ ] **Step 5: `EditDigestModal.tsx` and `ConfirmDeleteModal.tsx`**

```tsx
// web/src/features/knowledge-digests/EditDigestModal.tsx
import { useEffect, useRef, useState } from 'react'
import type { Collection, DigestDetail, DigestFormValues } from './types'

const CREATE_SUB =
  'Define a digest — standing instructions plus the source collections it draws from. The scheduler regenerates it whenever a source changes.'
const EDIT_SUB = "Slug is immutable — it's already the filename on every analyst laptop."

interface Props {
  open: boolean
  editing: DigestDetail | null
  collections: Collection[]
  /** True while the save request is in flight — disables the button like the legacy `btn.disabled = true`. */
  pending: boolean
  onClose: () => void
  onSave: (values: DigestFormValues) => void
}

export function EditDigestModal({ open, editing, collections, pending, onClose, onSave }: Props) {
  const [values, setValues] = useState<DigestFormValues>({ title: '', slug: '', instructions: '', source_corpus_ids: [] })
  const titleRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setValues({
      title: editing?.title ?? '',
      slug: editing?.slug ?? '',
      instructions: editing?.instructions ?? '',
      source_corpus_ids: editing?.source_corpus_ids ?? [],
    })
    titleRef.current?.focus()
  }, [open, editing])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      id="edit-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="edit-modal-title"
      onClick={(e) => {
        // Legacy: a click on the backdrop itself (not the card) closes the modal.
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="modal-card">
        <h3 id="edit-modal-title">{editing ? 'Edit digest' : 'New digest'}</h3>
        <p className="sub" id="edit-modal-sub">
          {editing ? EDIT_SUB : CREATE_SUB}
        </p>
        <label htmlFor="kd-title">Title</label>
        <input id="kd-title" ref={titleRef} type="text" placeholder="e.g. Architecture overview" required autoComplete="off"
          value={values.title} onChange={(e) => setValues({ ...values, title: e.target.value })} />
        <label htmlFor="kd-slug">Slug</label>
        <input id="kd-slug" type="text" placeholder="e.g. architecture-overview" disabled={!!editing} autoComplete="off"
          value={values.slug} onChange={(e) => setValues({ ...values, slug: e.target.value })} />
        <div className="help">
          Lowercase letters, digits, <code>-</code>/<code>_</code>. Becomes <code>.claude/rules/ka_&lt;slug&gt;.md</code> on
          every analyst laptop — immutable after creation.
        </div>
        <label htmlFor="kd-instructions">Standing instructions</label>
        <textarea id="kd-instructions" placeholder="What should this digest maintain and how?" autoComplete="off"
          value={values.instructions} onChange={(e) => setValues({ ...values, instructions: e.target.value })} />
        <label htmlFor="kd-sources">Source collections</label>
        <select id="kd-sources" multiple value={values.source_corpus_ids}
          onChange={(e) => setValues({ ...values, source_corpus_ids: Array.from(e.target.selectedOptions, (o) => o.value) })}>
          {collections.map((c) => (
            <option key={c.id} value={c.id}>{c.name || c.slug || c.id}</option>
          ))}
        </select>
        <div className="help">Hold Cmd/Ctrl to select multiple. The digest regenerates when any selected collection's content changes.</div>
        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" data-close-modal="edit-modal" onClick={onClose}>Cancel</button>
          <button type="button" className="btn btn-primary" id="confirm-save-btn" disabled={pending} onClick={() => onSave(values)}>Save</button>
        </div>
      </div>
    </div>
  )
}
```

The heading strings `New digest` / `Edit digest`, the two `.sub` sentences, every label, placeholder and help text above are copied verbatim from the legacy template and its JS (`#edit-modal-title` is assigned at template :316 and :343); the parity gate catches any drift.

```tsx
// web/src/features/knowledge-digests/ConfirmDeleteModal.tsx
import { useEffect } from 'react'

interface Props {
  open: boolean
  title: string
  /** True while the delete request is in flight — disables the button like the legacy `btn.disabled = true`. */
  pending: boolean
  onClose: () => void
  onConfirm: () => void
}

export function ConfirmDeleteModal({ open, title, pending, onClose, onConfirm }: Props) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])
  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      id="confirm-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="modal-card">
        <h3 id="confirm-title">Delete digest?</h3>
        <p className="sub" id="confirm-text">{`Remove "${title}"? Any resource grants for it will also be removed.`}</p>
        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" data-close-modal="confirm-modal" onClick={onClose}>Cancel</button>
          <button type="button" className="btn btn-danger" id="confirm-ok-btn" disabled={pending} onClick={onConfirm}>Delete</button>
        </div>
      </div>
    </div>
  )
}
```

Legacy DOM notes the JSX above honours: the modal wrappers are `div.modal-backdrop` (open state = `is-open`, the class the legacy `openModal()` toggles); `#kd-loading` and `#kd-empty` live INSIDE `.data-table-wrap`; the legacy page hides `#kd-empty` with `style="display:none"` while React simply does not render it — the parity gate compares visible DOM, so both are equivalent. Behaviour parity the modals keep as well: a click on the backdrop itself (`e.target === e.currentTarget`, the legacy `.modal-backdrop` listener) closes the modal, and `#confirm-save-btn` / `#confirm-ok-btn` are `disabled` while their request is in flight (`pending`, from the mutation's `isPending`), so a double click cannot fire two saves or two deletes — the legacy JS sets `btn.disabled = true` before the `await` for the same reason.

- [ ] **Step 6: `KnowledgeDigestsPage.tsx` — state, queries, mutations, legacy copy**

```tsx
// web/src/features/knowledge-digests/KnowledgeDigestsPage.tsx
import { createElement, useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ToastStack, useToasts } from '../../components/Toaster'
import { digestsApi } from './api'
import { ConfirmDeleteModal } from './ConfirmDeleteModal'
import { DigestTable } from './DigestTable'
import { EditDigestModal } from './EditDigestModal'
import type { DigestDetail, DigestFormValues, DigestPreview } from './types'

// Legacy quirk kept on purpose: the Jinja page renders this subtitle through
// `| safe`, so the browser parses the literal `<slug>` as an unknown element
// that swallows ".md on agnes pull." as its child. Plan B's parity gate
// compares rendered DOM, so the React twin builds the SAME tree — a text node
// ending in "ka_" plus a `<slug>` element — with `createElement('slug', …)`
// rather than a raw HTML string: spec §12 bans `dangerouslySetInnerHTML`
// outside `Markdown.tsx` and Task 4's `no-restricted-syntax` rule enforces
// it. React DEV logs one "tag <slug> is unrecognized" warning for it; that is
// the quirk showing, not a bug in the twin. (TCRD follow-up: fix both twins
// in one change once the page is flipped.)
const SUBTITLE_TEXT =
  'Admin-defined digest documents the scheduler regenerates with an LLM whenever their source collections change. Delivered to analysts as .claude/rules/ka_'

const QUERY_KEY = ['knowledge-digests'] as const

export function KnowledgeDigestsPage({ api }: { api: ApiClient }) {
  const client = useMemo(() => digestsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [filter, setFilter] = useState('')
  const [editOpen, setEditOpen] = useState(false)
  const [editing, setEditing] = useState<DigestDetail | null>(null)
  const [deleting, setDeleting] = useState<DigestPreview | null>(null)

  const digests = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })
  const collections = useQuery({ queryKey: ['collections'], queryFn: client.collections })

  useEffect(() => {
    if (collections.error) toast('Failed to load collections: ' + collections.error.message, 'error')
  }, [collections.error, toast])
  useEffect(() => {
    if (digests.error) toast('Failed to load digests: ' + digests.error.message, 'error')
  }, [digests.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const save = useMutation({
    mutationFn: (values: DigestFormValues) =>
      editing
        ? client.update(editing.id, {
            title: values.title,
            instructions: values.instructions,
            source_corpus_ids: values.source_corpus_ids,
          })
        : client.create({
            slug: values.slug,
            title: values.title,
            instructions: values.instructions,
            source_corpus_ids: values.source_corpus_ids,
          }),
    onSuccess: () => {
      toast(editing ? 'Digest updated' : 'Digest created', 'success')
      setEditOpen(false)
      void invalidate()
    },
    onError: (e: Error) => toast('Save failed: ' + e.message, 'error'),
  })

  const remove = useMutation({
    mutationFn: (id: string) => client.remove(id),
    onSuccess: () => {
      toast('Digest deleted', 'success')
      setDeleting(null)
      void invalidate()
    },
    onError: (e: Error) => toast('Delete failed: ' + e.message, 'error'),
  })

  // Same order as the legacy `saveDigest()`: title → instructions → (create only) slug.
  const onSave = (raw: DigestFormValues) => {
    if (save.isPending) return // the button is disabled too; this guards Enter-key and programmatic calls
    const values = { ...raw, title: raw.title.trim(), slug: raw.slug.trim(), instructions: raw.instructions.trim() }
    if (!values.title) return toast('Title is required', 'error')
    if (!values.instructions) return toast('Instructions are required', 'error')
    if (!editing && !values.slug) return toast('Slug is required', 'error')
    save.mutate(values)
  }

  const openCreate = () => {
    setEditing(null)
    setEditOpen(true)
  }
  // Same as the legacy edit handler (admin_knowledge_digests.html :339–:352):
  // the form fills from the row already loaded — no detail GET, so Edit opens
  // instantly and has no failure path of its own. Safe because the list
  // preview carries every detail field, `instructions` included:
  // `_serialize_preview` (:188–:194) is `_serialize` plus the truncated output.
  const openEdit = (d: DigestPreview) => {
    setEditing(d)
    setEditOpen(true)
  }
  const closeEdit = useCallback(() => setEditOpen(false), [])
  const closeConfirm = useCallback(() => setDeleting(null), [])

  const items = digests.data ?? []
  const showLoading = digests.isPending || !!digests.error
  const loadingText = digests.error ? 'Failed to load: ' + digests.error.message : 'Loading digests…'

  return (
    <>
      <div className="knowledge-digests-page">
        <section className="page-header page-header--plain">
          <div className="page-header__main">
            <div className="page-header__eyebrow">Agent Experience</div>
            <h1 className="page-header__title">Knowledge digests</h1>
            <p className="page-header__subtitle">
              {SUBTITLE_TEXT}
              {createElement('slug', null, '.md on agnes pull.')}
            </p>
          </div>
        </section>

        <p className="kd-pointer">
          Access to a digest's content is granted like any other resource — grants are managed on the{' '}
          <a href="/admin/access">Access workspace</a> (Maintained digests block).
        </p>

        <div className="kd-toolbar">
          <input
            id="kd-search"
            type="search"
            className="kd-search"
            placeholder="Filter by slug or title…"
            aria-label="Filter by slug or title"
            autoComplete="off"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <button type="button" className="btn btn-primary" id="open-create-btn" onClick={openCreate}>
            + New digest
          </button>
        </div>

        <DigestTable
          digests={items}
          filter={filter}
          loading={showLoading}
          loadingText={loadingText}
          onEdit={openEdit}
          onDelete={setDeleting}
        />
      </div>

      <EditDigestModal
        open={editOpen}
        editing={editing}
        collections={collections.data ?? []}
        pending={save.isPending}
        onClose={closeEdit}
        onSave={onSave}
      />
      <ConfirmDeleteModal
        open={deleting !== null}
        title={deleting?.title ?? ''}
        pending={remove.isPending}
        onClose={closeConfirm}
        onConfirm={() => deleting && !remove.isPending && remove.mutate(deleting.id)}
      />
      <ToastStack toasts={toasts} />
    </>
  )
}
```

Every user-visible string above has a legacy twin. The read failures render `Failed to load: HTTP <status>` — the `'status'` policy in `api.ts`, matching the legacy `throw new Error("HTTP " + r.status)` — and the write failures render the FastAPI `detail`. Edit opens from the loaded row like the legacy handler, so the page adds no failure path of its own.

- [ ] **Step 7: The file route**

```tsx
// web/src/routes/admin/knowledge-digests.tsx
import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeDigestsPage } from '../../features/knowledge-digests/KnowledgeDigestsPage'

export const Route = createFileRoute('/admin/knowledge-digests')({
  component: KnowledgeDigestsRoute,
})

function KnowledgeDigestsRoute() {
  const { api } = Route.useRouteContext()
  return <KnowledgeDigestsPage api={api} />
}
```

The TanStack router plugin (Task 4 `vite.config.ts`) regenerates `src/routeTree.gen.ts` on `pnpm dev` / `pnpm build` / `pnpm test`; commit the regenerated file.

- [ ] **Step 8: Component tests (`KnowledgeDigestsPage.test.tsx`)**

```tsx
// web/src/features/knowledge-digests/KnowledgeDigestsPage.test.tsx
import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { createQueryClient } from '../../query'
import { KnowledgeDigestsPage } from './KnowledgeDigestsPage'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; headers: Headers }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null, headers: req.headers })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const DIGESTS = [
  // Preview rows carry `instructions` — `_serialize_preview` is `_serialize` plus the truncated output.
  { id: 'd1', slug: 'arch', title: 'Architecture', instructions: 'Summarise the architecture docs', status: 'fresh', status_reason: null, source_corpus_ids: ['c1'], generated_at: '2026-09-20T10:00:00Z', model: 'claude-sonnet-5' },
  { id: 'd2', slug: 'ops', title: 'Operations', instructions: 'Summarise the runbooks', status: 'stale', status_reason: 'source changed', source_corpus_ids: [], generated_at: null, model: null },
  { id: 'd3', slug: 'sec', title: 'Security', instructions: 'List the security controls', status: 'pending', status_reason: null, source_corpus_ids: ['c1', 'c2'], generated_at: null, model: null },
]

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/knowledge-digests', () => json({ items: DIGESTS }))
  handlers.set('GET /api/collections', () => json({ items: [{ id: 'c1', name: 'Docs' }, { id: 'c2', name: 'Runbooks' }] }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  // The production defaults, on purpose: the request-count assertions below guard main.tsx too.
  const queryClient = createQueryClient()
  // Node's Request rejects relative URLs, hence the absolute base in tests only.
  const api = createApiClient('csrf-test', 'http://localhost')
  return render(
    <QueryClientProvider client={queryClient}>
      <KnowledgeDigestsPage api={api} />
    </QueryClientProvider>,
  )
}

describe('KnowledgeDigestsPage', () => {
  it('renders one row per digest with the legacy status pills', async () => {
    mount()
    await screen.findByText('Architecture')
    expect(screen.getByText('Fresh')).toHaveClass('status-pill', 'status-fresh')
    expect(screen.getByText('Stale')).toHaveAttribute('title', 'source changed')
    expect(screen.getByText('Pending')).toHaveClass('status-pending')
    expect(screen.queryByText('Loading digests…')).toBeNull()
    expect(screen.getAllByText('never')).toHaveLength(2)
  })

  it('shows the empty state when there are no digests', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ items: [] }) })
    await screen.findByText('No maintained digests yet')
    expect(screen.queryByText('Loading digests…')).toBeNull()
  })

  it('fills the source-collections select from /api/collections', async () => {
    mount()
    await screen.findByText('Architecture')
    const select = screen.getByLabelText('Source collections')
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2))
    expect(within(select).getByRole('option', { name: 'Runbooks' })).toHaveValue('c2')
  })

  it('shows the no-match row when the filter excludes everything', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.type(screen.getByLabelText('Filter by slug or title'), 'zzz')
    expect(screen.getByText('No matches for "zzz"')).toHaveClass('kd-loading')
    expect(screen.queryByText('No maintained digests yet')).toBeNull()
  })

  it('refuses to save without a title, in the legacy validation order', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Title is required')).toHaveClass('toast', 'error')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('creates a digest with the legacy POST body and the CSRF header', async () => {
    mount({
      'POST /api/admin/knowledge-digests': () =>
        json({ id: 'd4', slug: 'arch', title: 'Architecture', status: 'pending', status_reason: null, source_corpus_ids: [], generated_at: null, model: null }, 201),
    })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Digest created')
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ slug: 'arch', title: 'Architecture', instructions: 'Keep it current', source_corpus_ids: [] })
    expect(post?.headers.get('X-CSRF-Token')).toBe('csrf-test')
  })

  it('deletes after confirmation and reports it', async () => {
    mount({ 'DELETE /api/admin/knowledge-digests/d2': () => new Response(null, { status: 204 }) })
    await screen.findByText('Operations')
    const row = screen.getByText('Operations').closest('tr')
    await userEvent.click(within(row as HTMLElement).getByRole('button', { name: 'Delete' }))
    expect(screen.getByText('Remove "Operations"? Any resource grants for it will also be removed.')).toBeInTheDocument()
    // Several buttons read "Delete" (one per row + the confirm button): target by id like the legacy JS does.
    await userEvent.click(document.getElementById('confirm-ok-btn') as HTMLElement)
    await screen.findByText('Digest deleted')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/knowledge-digests/d2')).toBe(true)
  })

  it('shows the legacy failure text after ONE failed list request, like the Jinja page', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ detail: 'boom' }, 500) })
    // "HTTP 500", not "boom": the legacy loadDigests() throws `"HTTP " + r.status` without reading the body.
    await screen.findByText('Failed to load: HTTP 500')
    // No retry: the legacy loadDigests() asks once and renders the error; a retry would delay the text and double the traffic.
    expect(calls.filter((c) => c.method === 'GET' && c.path === '/api/admin/knowledge-digests')).toHaveLength(1)
  })

  it('opens Edit from the loaded row without a detail request, like the legacy handler', async () => {
    mount()
    await screen.findByText('Operations')
    const row = screen.getByText('Operations').closest('tr') as HTMLElement
    await userEvent.click(within(row).getByRole('button', { name: 'Edit' }))
    expect(await screen.findByLabelText('Standing instructions')).toHaveValue('Summarise the runbooks')
    expect(screen.getByLabelText('Slug')).toHaveValue('ops')
    expect(screen.getByLabelText('Slug')).toBeDisabled()
    // The legacy page edits from `allDigests.find(...)`; a GET /{id} here would be a new round-trip with a new failure mode.
    expect(calls.filter((c) => c.method === 'GET' && c.path.startsWith('/api/admin/knowledge-digests/'))).toEqual([])
  })
})
```

- [ ] **Step 9: Run everything**

```bash
pnpm --dir web check
source .venv/bin/activate
.venv/bin/pytest tests/test_design_system_contract.py tests/test_admin_knowledge_digests_page.py tests/test_web_asset_reachability.py tests/test_spa_shell.py -q --tb=short
```

Expected: `check` green (lint, format, typecheck, 9 + 3 vitest files, build writes `app/web/static/spa/`); pytest green — `test_real_route_list_is_valid` accepts the second stylesheet, the reachability guard sees `knowledge_digests.css` linked from the template.

To eyeball the React page before the flip: temporarily set `"spa": true` in `web/spa-routes.json` (do NOT commit), run `pnpm --dir web dev` (or the `agnes-web-dev` launch entry) and `LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload`, open `/admin/knowledge-digests`, compare with `/_legacy/admin/knowledge-digests`. Revert the flag before committing — Task 6 flips it under the gates.

- [ ] **Step 10: Commit**

```bash
git add web/src/routes/admin/knowledge-digests.tsx web/src/routeTree.gen.ts web/src/features/knowledge-digests web/src/components/Toaster.tsx \
        app/web/static/css/knowledge_digests.css app/web/templates/admin_knowledge_digests.html web/spa-routes.json
git commit -m "feat(web): knowledge-digests React pilot (spa:false, parity-ready)"
```

---

### Task 6: Flip the pilot to `spa: true` under the parity gates; web CI job; SPA build stage in the image

**Files:**
- Modify: `web/spa-routes.json` (one flag)
- Modify: `tests/test_admin_knowledge_digests_page.py` (:53–121 — re-point one class, add one)
- Modify: `.github/workflows/ci.yml` (new `web` job; `test` job :180–200 gains a dependency)
- Modify: `.github/workflows/frontend-gates.yml` (Plan B; one step after "Typecheck gates", :1032–1043 region)
- Modify: `Dockerfile` (new `web` stage before `FROM base AS worker` :239; one `COPY --from` under `FROM base AS app` :251)
- Modify: `tests/e2e/Dockerfile.e2e` (the same `web` stage + `COPY --from`, so the gate stack serves a real manifest)

**Interfaces:**
- Consumes: Plan B's `pnpm --dir web gates` (parity + a11y runner) and its `frontend-gates.yml`; `web/spa-routes.json` from Task 3; `pnpm check` and `pnpm gen:api` scripts from Task 4.
- Produces: `/admin/knowledge-digests` served by the shell; `/_legacy/admin/knowledge-digests` unchanged; the image ships `app/web/static/spa/` built from source.

This task is the first "wave" in the sense of `## Decisions and why` — it flips exactly one page, and every later flip repeats Steps 1–3 for its own page.

- [ ] **Step 1: Flip the flag**

```bash
python3 - <<'PY'
import json, pathlib
p = pathlib.Path("web/spa-routes.json")
data = json.loads(p.read_text())
(route,) = [r for r in data["routes"] if r["path"] == "/admin/knowledge-digests"]
assert route["spa"] is False
route["spa"] = True
p.write_text(json.dumps(data, indent=2) + "\n")
PY
```

- [ ] **Step 2: Re-point the legacy page test and add a shell test**

The legacy class `TestKnowledgeDigestsPageStatusBadges` (:87) asserts on server-rendered status badges — those now live only on the `/_legacy` twin (the SPA renders them client-side, which the vitest suite covers). Change every `c.get("/admin/knowledge-digests", ...)` inside that class to `c.get("/_legacy/admin/knowledge-digests", ...)`; leave `TestKnowledgeDigestsPageAuth` (:53) untouched — the auth contract (anonymous → redirect, non-admin → 403/302, admin → 200, flag off → 302 to `/`) must hold identically for the shell, so it keeps hitting `/admin/knowledge-digests`. Append:

```python
class TestKnowledgeDigestsSpaShell:
    """The flipped page is the SPA shell: same guard, same chrome, React mounts inside."""

    def test_admin_gets_the_shell_with_bootstrap_and_page_css(self, seeded_app):
        c = seeded_app["client"]
        r = c.get("/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        assert 'id="agnes-spa"' in body
        assert 'id="agnes-bootstrap"' in body
        assert "css/knowledge_digests.css" in body
        assert "css/icon_btn.css" in body
        # The Jinja page body is gone; the admin chrome and <title> are still server-rendered.
        assert 'id="kd-table"' not in body
        assert "Knowledge digests" in body

    def test_missing_bundle_renders_the_shared_failed_panel(self, seeded_app, monkeypatch):
        from app.web import spa

        monkeypatch.setattr(spa, "read_manifest", lambda path=None: None)
        monkeypatch.delenv(spa.DEV_SERVER_ENV, raising=False)
        r = seeded_app["client"].get("/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'id="agnes-spa-missing"' in r.text and "pnpm --dir web build" in r.text  # macros/_state.html `failed`

    def test_legacy_twin_still_renders_the_jinja_page(self, seeded_app):
        c = seeded_app["client"]
        r = c.get("/_legacy/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'id="kd-table"' in r.text
        assert 'id="agnes-spa"' not in r.text
```

Run:

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_admin_knowledge_digests_page.py tests/test_spa_shell.py tests/test_web_admin_nav.py tests/test_audit_read_posture.py -q --tb=short
```

Expected: PASS. If `test_admin_gets_the_shell_with_bootstrap_and_page_css` fails on the `Maintained digests` assertion, the flag did not flip (the Jinja page still renders) — re-check Step 1.

- [ ] **Step 3: Run the Plan B parity and a11y gates against the pair**

Plan B's runner is `web/gates/serve.sh start|stop|url` plus the `pnpm gates:*` scripts (there is no per-route flag; the manifest `web/gates/pages.json` decides what runs). The served app must see the feature flag, so export it before `serve.sh start`:

```bash
source .venv/bin/activate
pnpm --dir web build
export AGNES_KNOWLEDGE_DIGESTS_ENABLED=1
web/gates/serve.sh start
(cd web && pnpm gates:parity; echo "parity exit=$?"; pnpm gates:a11y; echo "a11y exit=$?")
web/gates/serve.sh stop
```

Expected: both `exit=0`. In *legacy* mode the parity spec renders `/admin/knowledge-digests` (the React shell) and `/_legacy/admin/knowledge-digests` (the Jinja twin) and diffs the two screenshots with pixelmatch; the a11y spec runs axe on both and must not add a violation over the legacy baseline. Any red line is a parity bug in Task 5's components — fix the component, never loosen the threshold, never edit the legacy twin. The two known, accepted structural differences (the `#agnes-spa` wrapper element; no inline `<script>` block) do not paint pixels and therefore do not move the ratio.

Then record the measured tolerance, as Plan B (its final self-review item) asks Plan C to do: read the ratio the parity report prints for `/admin/knowledge-digests` (`web/gates/output/report/`), and set that page's `maxDiffRatio` in `web/gates/pages.json` to the measured value rounded **up** to the next `0.001` step — with a `reason` string such as `"React pilot: sub-pixel font-hinting drift measured 2026-09-23"` whenever it exceeds `DEFAULT_MAX_DIFF_RATIO` (0.001). A measured value above `0.01` is not a tolerance to record but a rendering difference to fix first. The reference render is the legacy twin, so the value is measured, never guessed.

- [ ] **Step 4: The `web` CI job**

Add to `.github/workflows/ci.yml`, next to the other leaf jobs (before the `test` rollup job at :180):

```yaml
  web:
    name: Web (lint, format, typecheck, unit tests, build)
    runs-on: ubuntu-latest
    timeout-minutes: 15
    defaults:
      run:
        working-directory: web
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-node@820762786026740c76f36085b0efc47a31fe5020 # v7.0.0
        with:
          node-version: 22
      - name: Enable pnpm
        run: corepack enable && corepack prepare pnpm@11.9.0 --activate
      - name: Install
        run: pnpm install --frozen-lockfile
      - name: Regenerate API types and run the full check
        run: pnpm gen:api && pnpm check
      - name: Generated files are committed and current
        run: git diff --exit-code -- src/api/schema.d.ts src/routeTree.gen.ts
```

The last step is the drift guard: `gen:api` re-derives `schema.d.ts` from `tests/snapshots/openapi.json`, and `pnpm build` regenerates `routeTree.gen.ts`; if either differs from the committed file the job fails with the diff, which is exactly the message a builder agent needs ("run `pnpm --dir web gen:api` / `pnpm --dir web build` and commit").

Then wire it into the rollup at :180–200:

```yaml
  test:
    needs: [test-shard, test-pg, lock-check, web]
    if: always()
    ...
      - run: |
          ...existing three blocks...
          if [ "${{ needs.web.result }}" != "success" ]; then echo "::error::web check failed"; exit 1; fi
          echo "All 8 test shards, all 8 Postgres contract shards, the uv.lock check and the web check passed."
```

Replace the existing final `echo "All 8 test shards, all 8 Postgres contract shards and the uv.lock check passed."` with the new sentence; keep the three existing `if` blocks verbatim above the new one.

- [ ] **Step 5: Build the SPA inside Plan B's gate workflow**

In `.github/workflows/frontend-gates.yml`, insert immediately after the step named `Typecheck gates`:

```yaml
      - name: Build the SPA
        working-directory: web
        run: pnpm build
```

Without it the gate run serves a shell whose manifest is missing and the SPA side of the parity pair 500s. Plan B :1317 explicitly hands this step to Plan C.

- [ ] **Step 6: Docker — build the bundle in the image**

Insert before `FROM base AS worker` (Dockerfile :239):

```dockerfile
# --- SPA bundle -------------------------------------------------------------
# Built from source in the image so the runtime never depends on a committed
# bundle (app/web/static/spa/ is gitignored). Pinned to the same pnpm the
# repo's packageManager field and CI use.
FROM node:22-alpine AS web
WORKDIR /src/web
RUN corepack enable && corepack prepare pnpm@11.9.0 --activate
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
# vite.config.ts writes to ../app/web/static/spa — the parent does not exist
# in this stage (only web/ was copied), and Vite's outDir is created but its
# parents are not guaranteed, so create the tree first and prove the manifest
# landed before the stage is trusted.
RUN mkdir -p /src/app/web/static && pnpm build \
 && test -f /src/app/web/static/spa/.vite/manifest.json
```

`pnpm build` writes to `../app/web/static/spa` relative to `/src/web`, i.e. `/src/app/web/static/spa` (Task 4 `vite.config.ts` `outDir`). Under `FROM base AS app` (:251), after the existing `COPY`/`RUN` lines and before the final `CMD`/`ENTRYPOINT`, add:

```dockerfile
COPY --from=web /src/app/web/static/spa /app/app/web/static/spa
```

`FROM base AS app` must remain the LAST stage — the release workflow builds the default target. The `worker` stage does not get the bundle; it serves no HTML. `.dockerignore` already excludes `web/node_modules/`, `web/gates/output/` and `app/web/static/spa/` (Task 4), so the `COPY . .` at :66 never drags a host build into the image.

**The e2e image needs the same bundle.** Plan B's gates and Step 3 above run against `tests/e2e/docker-compose.e2e.yml`, which builds `tests/e2e/Dockerfile.e2e` from the repo root — a single `FROM python:3.13-slim` stage with `COPY . .`. Since `app/web/static/spa/` is gitignored and dockerignored, that image would serve a shell with no manifest and the SPA side of every parity pair would render the `failed` panel. Add the identical stage at the top of `tests/e2e/Dockerfile.e2e` (before its `FROM python:3.13-slim`):

```dockerfile
FROM node:22-alpine AS web
WORKDIR /src/web
RUN corepack enable && corepack prepare pnpm@11.9.0 --activate
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
# vite.config.ts writes to ../app/web/static/spa — the parent does not exist
# in this stage (only web/ was copied), and Vite's outDir is created but its
# parents are not guaranteed, so create the tree first and prove the manifest
# landed before the stage is trusted.
RUN mkdir -p /src/app/web/static && pnpm build \
 && test -f /src/app/web/static/spa/.vite/manifest.json
```

and, right after its `COPY . .` into `/app`:

```dockerfile
COPY --from=web /src/app/web/static/spa /app/app/web/static/spa
```

The `test -f` line is the stage's own check — a `pnpm build` that wrote somewhere else, or produced no manifest, fails the image build instead of shipping a shell that renders the `failed` panel. Verify the e2e image the same way as the release image:

```bash
docker compose -f tests/e2e/docker-compose.e2e.yml build && \
docker compose -f tests/e2e/docker-compose.e2e.yml run --rm --no-deps --entrypoint ls app app/web/static/spa/.vite/manifest.json
```

Expected: the manifest path prints (use the compose service name the file gives the web app if it is not `app`).

Verify locally:

```bash
docker build --target app -t agnes-spa-check . && \
docker run --rm agnes-spa-check ls app/web/static/spa/.vite/manifest.json
```

Expected: the manifest path prints; the build stage ran `pnpm build` once.

- [ ] **Step 7: Commit**

```bash
git add web/spa-routes.json tests/test_admin_knowledge_digests_page.py .github/workflows/ci.yml .github/workflows/frontend-gates.yml Dockerfile tests/e2e/Dockerfile.e2e
git commit -m "feat(web): flip /admin/knowledge-digests to the React shell; web CI job; SPA build stage"
```

---

### Task 7: Post-edit hook for TypeScript, SPA recipe doc, guidelines, sync-map rows, changelog fragment

**Files:**
- Modify: `scripts/post-edit-quality.sh` (the `case` Plan B rewrote at its :1112–1116 equivalent; the block after `cd` at :31)
- Create: `docs/frontend-spa.md`
- Modify: `docs/README.md` (:82–88 "For developers" bullets — insert after the `testing/` bullet at :86)
- Modify: `CONTRIBUTING.md` (`## Sync-map` table, last row :236; new `### Frontend toolchain (web/)` between :237 and :238)
- Modify: `CLAUDE.md` (`### Web pages` paragraph before :512; `## Development` bash block after the `uv lock` line)
- Modify: `.claude/skills/agnes-conventions/references/web-page.md` (append after `## Anchors` :82)
- Modify: `.claude/skills/agnes-conventions/references/design-system.md` (append after `## Adding a new theme` :235)
- Create: `changelog.d/frontend-spa-shell.md`

**Interfaces:**
- Consumes: Task 4's scripts (`pnpm --dir web check`, `gen:api`), Task 3's `web/spa-routes.json` shape and `/_legacy` mirror, Task 6's CI job name `web`.
- Produces: the recipe every later page flip follows; the sync-map rows the review team walks.

This is the task the team notices first (hook behaviour + CONTRIBUTING), so its landing is paired with Slack draft 5 in `## Team communication`.

- [ ] **Step 1: Teach the post-edit hook about TypeScript**

Plan B already turned the hook's `case` into a `KIND` dispatcher. Insert two arms after Plan B's css arm (`*/app/web/static/css/*.css|app/web/static/css/*.css) KIND=ui ;;`) and before `*) exit 0 ;;`:

```bash
    */routeTree.gen.ts|*/schema.d.ts) exit 0 ;;   # generated — never lint, never format
    */web/src/*.ts|*/web/src/*.tsx|*/web/gates/*.ts|*/web/*.ts) KIND=ts ;;
```

Then, right after the `cd "${REPO_ROOT:-$(dirname "$FILE_PATH")}"` line (:31), before the ruff lookup:

```bash
if [ "$KIND" = "ts" ]; then
  if [ ! -d web/node_modules ]; then
    echo "post-edit-quality: web/node_modules missing — run 'pnpm --dir web install' to enable eslint/prettier/tsc on edits" >&2
    exit 0
  fi
  REL="${FILE_PATH#"$PWD"/}"
  REL="${REL#web/}"
  if ! pnpm --dir web exec eslint --fix --max-warnings=0 "$REL"; then FAILED=1; fi
  pnpm --dir web exec prettier --log-level warn --write "$REL" >/dev/null || true
  # Advisory, like mypy for Python: whole-project typecheck, first ten lines.
  pnpm --dir web exec tsc --noEmit 2>&1 | head -10 || true
  [ "$FAILED" -ne 0 ] && exit 2
  exit 0
fi
```

`FAILED=0` must be initialised before this block — move the existing `FAILED=0` (:46) up to directly after the `cd`. Exit code 2 is what the hook already uses to surface a blocking ruff failure to the agent; eslint takes the same channel, prettier and tsc are advisory. The `REL` rewrite is needed because eslint's flat config in `web/` resolves patterns relative to `web/`.

Smoke test the arm without an editor:

```bash
printf '{"tool_input":{"file_path":"%s/web/src/bootstrap.ts"}}' "$PWD" | scripts/post-edit-quality.sh; echo "exit=$?"
printf '{"tool_input":{"file_path":"%s/web/src/routeTree.gen.ts"}}' "$PWD" | scripts/post-edit-quality.sh; echo "exit=$?"
```

Expected: first prints nothing (or tsc's advisory lines) and `exit=0`; second prints `exit=0` immediately.

- [ ] **Step 2: `docs/frontend-spa.md` — the recipe**

```markdown
# Web frontend — SPA pages (React, `web/`)

Agnes serves two kinds of HTML page from the same FastAPI process:

- **Jinja pages** — the default; recipe in
  [`architecture.md`](architecture.md) → *Extending the Platform → New Web
  Page*. Nothing about them changed.
- **SPA pages** — a server-rendered *shell* (`app/web/spa.py`) that keeps the
  admin chrome, the theme, the CSRF cookie and the auth guard, and mounts a
  React route inside `<div id="agnes-spa">`. Which paths are SPA pages is
  owned by the server: `web/spa-routes.json`.

The rule that makes gradual migration safe: **a flipped page keeps its Jinja
twin at `/_legacy<path>`**, and the parity gates
(`pnpm --dir web gates`) diff the two renders on every PR. Users must not be
able to tell which one they got.

## Layout

| Path | What lives there |
|---|---|
| `web/spa-routes.json` | The route list. One entry per SPA-capable path: `path`, `spa` (flag), `title`, `chrome`, `guard`, `admin`, `stylesheets`. Read by `app/web/spa.py` at import and by the gates. |
| `app/web/spa.py` | Shell router: `/path` (when `spa: true`) + `/_legacy/path` handling, bootstrap JSON, Vite manifest → `<script>`/`<link>` tags. |
| `app/web/templates/spa_shell_admin.html`, `spa_shell.html` | The two shells. Never put page copy here. |
| `web/src/routes/**` | TanStack file routes. `web/src/routeTree.gen.ts` is generated — commit it, never edit it. |
| `web/src/features/<page>/` | Page components, API wrappers, tests for one page. |
| `web/src/api/client.ts`, `web/src/api/schema.d.ts` | `openapi-fetch` client; the schema file is generated from `tests/snapshots/openapi.json` by `pnpm gen:api` — commit it, never edit it. |
| `app/web/static/spa/` | Vite output. Gitignored; built by CI, the Docker `web` stage and `pnpm build` locally. |

## Adding a page (or flipping an existing Jinja page)

1. **Type the API it needs.** Every route the page calls must have a
   `response_model`. Run `make update-openapi-snapshot`, then
   `pnpm --dir web gen:api`; commit both generated files.
2. **Add the route entry** to `web/spa-routes.json` with `"spa": false`, the
   page's `<title>` text, `chrome`, the flag-guard name (a key in
   `app/web/spa.py`'s `GUARDS`) and the page stylesheets it needs.
3. **Extract the page's `<style>` block** (if any) to
   `app/web/static/css/<page>.css`, link it from the Jinja template and list
   it in `stylesheets`. Run `tests/test_design_system_contract.py` — the
   extracted CSS is now subject to the raw-hex guard.
4. **Write the React page** under `web/src/features/<page>/` and the file
   route under `web/src/routes/`. Copy text, ids, classes and DOM order from
   the Jinja template; reuse the page CSS. Component tests with vitest.
5. **Add the `/_legacy` mirror** to `app/web/router.py` (stack
   `@router.get("/_legacy<path>")` above the existing decorator) and declare
   `GET /_legacy<path>` in `src/audit_posture.py`.
6. **Flip** `"spa": true`, re-point the server-rendered assertions in the page
   test to `/_legacy<path>`, add a shell test, run the gates.

## Dev loop

```bash
pnpm --dir web install          # once
pnpm --dir web dev              # Vite on :5173 (or the agnes-web-dev launch entry)
LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload
pnpm --dir web check            # lint + format + typecheck + test + build — what CI runs
```

With `AGNES_SPA_DEV_SERVER` set the shell loads the bundle from Vite (HMR) instead of the manifest. Unset, it serves the last `pnpm build`.
`LOCAL_DEV_MODE=1` is not optional company for it: `dev_server_from_env` returns `None` outside local dev mode
(`app/web/spa.py`), so the variable alone is read and discarded and the shell quietly serves the built bundle —
the one failure that looks like HMR simply not working.

## Gotchas

- **Never fetch relative URLs in tests** — Node's `Request` rejects them; pass
  `'http://localhost'` as the client's `baseUrl` in vitest.
- **Never bypass the shell's bootstrap** — the CSRF token, flags and the
  instance name come from `#agnes-bootstrap`; do not read cookies from JS.
- **No new Tailwind preflight on the shell** — `.tailwindcss-preflight` is
  scoped to the Radix portal container so legacy chrome is untouched.
- **Do not fix legacy quirks in the React twin alone.** A wrong string in the
  Jinja page is reproduced by the React page until both are fixed in one
  change, otherwise the parity gate turns red for the wrong reason.
- **Generated files fail CI when stale**: `git diff --exit-code -- src/api/schema.d.ts src/routeTree.gen.ts` runs in the `web` job.
```

- [ ] **Step 3: `docs/README.md` — one bullet**

Insert after the `testing/` bullet (:86):

```markdown
- [`frontend-spa.md`](frontend-spa.md) — React SPA pages: the shell, `web/spa-routes.json`, the `/_legacy` twin, adding or flipping a page.
```

- [ ] **Step 4: `CONTRIBUTING.md` — sync-map rows and the toolchain note**

Append three rows to the `## Sync-map` table after its last row (:236), same column order `| Change | Mirror surface that MUST update | Severity | CI guard? |`:

```markdown
| A `web/spa-routes.json` entry is added or its `spa` flag flips | The file route under `web/src/routes/`; `src/audit_posture.py` GET entries for BOTH `<path>` and `/_legacy<path>`; the page test (`tests/test_admin_*_page.py`) re-pointed to `/_legacy<path>` for server-rendered assertions plus a shell test; a parity baseline in `web/gates/` | blocking | partial — `tests/test_spa_shell.py`, `tests/test_audit_read_posture.py`, `frontend-gates.yml` |
| A `response_model` is added or changed on a route the SPA consumes | `tests/snapshots/openapi.json` via `make update-openapi-snapshot`; `web/src/api/schema.d.ts` via `pnpm --dir web gen:api`; both committed | blocking | yes — `tests/test_openapi_snapshot.py`, `web` CI job drift guard |
| A page `<style>` block is extracted to `app/web/static/css/<page>.css` | The `<link>` in the Jinja template AND the `stylesheets` list of the route's `web/spa-routes.json` entry | blocking | yes — `tests/test_web_asset_reachability.py`, `tests/test_spa_shell.py` |
```

Then insert, between the blank line :237 and `### Parity enforcement reality` :238:

```markdown
### Frontend toolchain (web/)

Only needed if your change touches `web/`. Node ≥ 22 with corepack
(`corepack enable && corepack prepare pnpm@11.9.0 --activate`), then
`pnpm --dir web install`. The one command that mirrors CI is
`pnpm --dir web check` (eslint, prettier check, tsc, vitest, vite build).
The post-edit hook runs eslint `--fix` + prettier on every edited
`web/src/**/*.ts(x)` when `web/node_modules` exists and stays silent
otherwise. Two files are generated and must be committed current, never
hand-edited: `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`) and
`web/src/routeTree.gen.ts` (any `pnpm --dir web build`/`dev`/`test`). Full
recipe: [`docs/frontend-spa.md`](docs/frontend-spa.md).

```

- [ ] **Step 5: `CLAUDE.md` — the `### Web pages` paragraph and the Development block**

Text-anchored insertion (line numbers in `CLAUDE.md` move often): immediately after the sentence ending `*Extending the Platform → New Web Page*.` and before the `**Visual standard (binding for ALL UI work):**` paragraph, add one paragraph:

```markdown
**SPA pages (React, `web/`).** A page whose `web/spa-routes.json` entry says `spa: true` is served by the shell in `app/web/spa.py` and rendered by a file route under `web/src/routes/`; the Jinja recipe above still governs every other page, and the flipped page's Jinja twin keeps serving at `/_legacy<path>` for the parity gates. Recipe: [`docs/frontend-spa.md`](docs/frontend-spa.md).
```

In the `## Development` bash block, after the exact line `uv lock`, add:

```bash
# Frontend toolchain (only if you touch web/): node >= 22 + corepack pnpm
pnpm --dir web install && pnpm --dir web check
```

- [ ] **Step 6: `web-page.md` playbook — new section**

Append after the last `## Anchors` line (:82 onward ends with the `contract:` anchor):

```markdown

## SPA page (React, web/)

Use this branch ONLY when the page's `web/spa-routes.json` entry exists (or you are adding one). Otherwise the Jinja recipe above applies unchanged.

- The shell (`app/web/spa.py`) owns auth, flags, chrome, CSRF and the bootstrap JSON. The React route owns everything inside `#agnes-spa`.
- Copy the legacy page's text, ids and class names verbatim; reuse its extracted stylesheet (`app/web/static/css/<page>.css`, listed in the route entry's `stylesheets`). Do not invent new visual treatment — `tests/test_design_system_contract.py` still applies to that CSS.
- Data goes through `web/src/api/client.ts` (typed by `schema.d.ts`). A route without a `response_model` types as `unknown`: add the model server-side first, never cast around it.
- Every flipped page keeps its Jinja twin at `/_legacy<path>` and a parity baseline; `pnpm --dir web gates` must be green before the `spa` flag flips.
- Anchors: `app/web/spa.py`, `web/spa-routes.json`, `web/src/routes/__root.tsx`, `docs/frontend-spa.md`.
```

- [ ] **Step 7: `design-system.md` — new section**

Append after `## Adding a new theme` (:235 onward):

```markdown

## SPA pages and the compiled design-system stylesheet

React pages (`web/`) import `@keboola/design/styles/compiled` once in `web/src/styles.css`. Two rules keep the legacy pages pixel-identical:

- **Tokens flow one way.** The shell emits the instance brand's `--ds-*` tokens scoped to `#agnes-spa, [data-agnes-spa-portal]` (`app/branding.py::brand_spa_tokens_css`). React components read tokens; they never define colours. Raw `#hex` in `web/src/**` is an ESLint error, the same rule the Jinja contract enforces for CSS.
- **Preflight is scoped.** `.tailwindcss-preflight` sits on the Radix portal container only. Do not add it to `#agnes-spa` or `<body>` — it would reset the legacy chrome around the mount point.

Theme switching (`data-theme`) and the rail layout (`data-ui-layout`) are unchanged: the shell inherits them from `base_ds.html`, so a React page renders in whatever theme the surrounding chrome uses.
```

- [ ] **Step 8: Changelog fragment**

```markdown
<!-- changelog.d/frontend-spa-shell.md -->
### Added
- Web: a server-rendered SPA shell (`app/web/spa.py`) with a server-owned route list (`web/spa-routes.json`); `/admin/knowledge-digests` is the first page served by it, with its Jinja twin kept at `/_legacy/admin/knowledge-digests` for parity checks.

### Internal
- Typed response models for `/api/admin/knowledge-digests*` (OpenAPI snapshot updated).
- `/static/spa/assets/*` is served immutable (the nine pruned web assets have their own fragment, `changelog.d/frontend-prune-dead-assets.md`).
- New `web/` toolchain (Vite, React, TanStack Router, vitest, ESLint, Prettier) and a `web` CI job.
```

- [ ] **Step 9: Run the guards that read these files**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_design_system_contract.py -q --tb=short
python scripts/verify_syncmap.py
pnpm --dir web check
```

Expected: PASS; `verify_syncmap.py` prints no missing mirror for the three new rows (they name files this plan created).

- [ ] **Step 10: Commit**

```bash
git add scripts/post-edit-quality.sh docs/frontend-spa.md docs/README.md CONTRIBUTING.md CLAUDE.md \
        .claude/skills/agnes-conventions/references/web-page.md .claude/skills/agnes-conventions/references/design-system.md \
        changelog.d/frontend-spa-shell.md
git commit -m "docs(web): SPA recipe, guidelines, sync-map rows, post-edit hook for TypeScript"
```

---

### Task 8: Mirror registry, the twin notice, and the rule for building new features

**Files:**
- Create: `web/mirrors.json`, `scripts/frontend_mirror_notice.py`, `tests/test_frontend_mirrors.py`, `.claude/rules/frontend-mirrors.md`
- Modify: `.gitignore` (the `.claude/*` allowlist at :2–11), `scripts/post-edit-quality.sh` (after `FILE_PATH` is parsed, before the `KIND` dispatch), `app/web/spa.py` (`SpaRoute`, `load_spa_routes`, `build_spa_router`), `web/spa-routes.json`, `tests/test_spa_shell.py`, `docs/frontend-spa.md`, `CONTRIBUTING.md` (sync-map), `CLAUDE.md`, `changelog.d/frontend-spa-shell.md`

**Interfaces:**
- Consumes: Task 3's `SpaRoute` / `load_spa_routes` / `SPA_ROUTES_PATH`, Task 6's flipped pilot route and its `/_legacy` twin, Plan B's `web/gates/pages.json`, Task 7's `scripts/post-edit-quality.sh` `KIND` dispatcher and `docs/frontend-spa.md`.
- Produces: `web/mirrors.json` (the registry every later flip appends to), `scripts/frontend_mirror_notice.py::notices_for(path, registry) -> list[str]`, and `SpaRoute.legacy: bool` — `legacy: false` declares a React page with no Jinja twin, which is what makes a *new* page cheaper than a migrated one.

This task is why the plan does not end at Task 7. Tasks 1–7 produce the
project's first mirror: one page rendered two ways, sharing one stylesheet and
one legacy JS module. Nothing in the tree says so, and nothing tells the agent
editing one side that the other exists — which is how the pilot's first days
produced three drift defects (row actions stacking instead of sitting inline, a
scroll-cue module the React mount never registered with, legacy `:root` tokens
the design system redefined in an incompatible format), each found by a person
in a browser rather than by a gate. Spec §7.1 and §7.2.

The registry is written now, with one entry, rather than after a dozen flips,
when it would be archaeology.

- [ ] **Step 1: Write the failing freshness test**

```python
# tests/test_frontend_mirrors.py
"""The mirror registry is a fact about the tree, so the tree must enforce it.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_frontend_mirrors.py
Deps:   pytest
Tested: web/mirrors.json, scripts/frontend_mirror_notice.py

A page flipped to React keeps its Jinja head until Phase 6. Both heads read the
same page CSS and the same legacy JS, so a change to either side can move the
other, or fail to. ``web/mirrors.json`` is the list of pages in that state and
``scripts/frontend_mirror_notice.py`` is what says so at the moment of editing.
A registry nobody keeps current is worse than none, hence this test.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MIRRORS = REPO_ROOT / "web" / "mirrors.json"
SPA_ROUTES = REPO_ROOT / "web" / "spa-routes.json"
GATE_PAGES = REPO_ROOT / "web" / "gates" / "pages.json"


def _mirrors() -> list[dict]:
    return json.loads(MIRRORS.read_text())["mirrors"]


def _spa_routes() -> list[dict]:
    return json.loads(SPA_ROUTES.read_text())["routes"]


def test_every_mirrored_route_is_an_spa_route() -> None:
    by_path = {r["path"]: r for r in _spa_routes()}
    for m in _mirrors():
        route = by_path.get(m["route"])
        assert route is not None, f"{m['route']} is in mirrors.json but not in spa-routes.json"
        assert route["spa"] is True, f"{m['route']} is registered as a mirror but is not served as SPA"
        assert route.get("legacy", True) is True, (
            f"{m['route']} declares legacy:false (no Jinja twin) yet has a mirror entry"
        )


def test_every_flipped_route_with_a_jinja_twin_is_registered() -> None:
    registered = {m["route"] for m in _mirrors()}
    missing = [
        r["path"]
        for r in _spa_routes()
        if r["spa"] and r.get("legacy", True) and r["path"] not in registered
    ]
    assert not missing, (
        "flipped pages with a Jinja twin and no mirrors.json entry: "
        + ", ".join(missing)
        + " — add the entry in the PR that flips the page (docs/frontend-spa.md)"
    )


def test_every_registered_path_exists() -> None:
    for m in _mirrors():
        for label, rel in (("jinja", m["heads"]["jinja"]), ("react", m["heads"]["react"])):
            assert (REPO_ROOT / rel).exists(), f"{m['route']} {label} head missing: {rel}"
        for shared in m["shared"]:
            assert (REPO_ROOT / shared["path"]).exists(), (
                f"{m['route']} shared file missing: {shared['path']}"
            )
            assert shared["note"].strip(), (
                f"{m['route']} shared file {shared['path']} has no note — say what the "
                "dependency is, or the notice tells an agent nothing"
            )


def test_mirror_metadata_is_well_formed() -> None:
    for m in _mirrors():
        assert m["legacy_route"] == f"/_legacy{m['route']}", m["route"]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", m["flipped"]), m["route"]


def test_both_heads_are_covered_by_the_parity_gate(shared_app) -> None:
    """A mirror the gate does not render is a mirror nothing compares.

    The two heads are covered asymmetrically, and deliberately. Only the
    CANONICAL path is a manifest entry: ``scripts/list_web_routes.py`` excludes
    ``/_legacy/`` because the twin is the *reference* side of the comparison,
    rendered from the canonical entry through ``legacyEntryOf`` — same masks,
    same tolerance. Adding the twin to ``pages.json`` to satisfy an assertion
    here would fail ``test_manifest_matches_router`` as an entry with no route.
    So the twin's half of the check is that it is actually SERVED: a mirror
    whose ``/_legacy`` route was never registered fails the gate on a 404,
    which reads as a rendering difference and costs an afternoon to unpick.
    """
    if not GATE_PAGES.exists():  # pragma: no cover - Plan B not landed in this tree
        pytest.skip("web/gates/pages.json not present")
    gated = {p["path"] for p in json.loads(GATE_PAGES.read_text())["pages"]}
    served = {getattr(r, "path", None) for r in shared_app.routes}
    for m in _mirrors():
        assert m["route"] in gated, (
            f"{m['route']} is not in web/gates/pages.json — run "
            "scripts/list_web_routes.py --write"
        )
        assert m["legacy_route"] in served, (
            f"{m['legacy_route']} is not registered in app/web — the parity gate's "
            "legacy render would 404. Register the mirror route in the PR that "
            "flips the page (it is NOT in web/gates/pages.json, and must not be)"
        )


def test_every_stylesheet_the_route_declares_is_registered_as_shared() -> None:
    """The one class of shared asset a machine can enumerate, enumerated.

    ``spa-routes.json`` already names the legacy stylesheets the shell links
    for a flipped page — they are shared with the Jinja twin by construction,
    since that is where the list came from. Anything beyond them (a JS module
    that binds the page's DOM, a token file two stylesheets both import)
    remains a judgement call the flipping PR makes; see the note below.
    """
    by_path = {r["path"]: r for r in _spa_routes()}
    for m in _mirrors():
        declared = {s.lstrip("/") for s in by_path[m["route"]].get("stylesheets", [])}
        registered = {s["path"].split("app/web/static/", 1)[-1] for s in m["shared"]}
        missing = sorted(declared - registered)
        assert not missing, (
            f"{m['route']} links {missing} from spa-routes.json but does not list "
            "them in mirrors.json — the notice would stay silent on an edit to a "
            "file both heads render from"
        )
```

`test_every_stylesheet_…` closes the half of registry completeness that is
derivable. The other half is not: a legacy JS module that binds the page's DOM,
or a token file a stylesheet imports, is shared through behaviour rather than
through a list anything already holds, and inferring it would mean parsing
templates and JS for a guess that fails open. That half stays with the PR that
flips the page — which is why **Step 7** puts the registry entry in the same
checklist as the flip, and why every `shared` entry is required to carry a
`note`: an entry nobody could justify writing is an entry the reviewer
challenges.

- [ ] **Step 2: Run it and watch it fail**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_frontend_mirrors.py -q --tb=short
```

Expected: every test errors with `FileNotFoundError: web/mirrors.json`.

- [ ] **Step 3: Write the registry with the pilot's entry**

```json
{
  "$comment": "Pages that currently have TWO heads: a React page and the Jinja twin it was migrated from. One entry per flipped page, appended by the PR that flips it and DELETED by the PR that deletes the Jinja template (Phase 6) — so this file is both the drift warning and the migration's burn-down list. scripts/frontend_mirror_notice.py reads it on every edit; tests/test_frontend_mirrors.py keeps it honest. A new React page that never had a Jinja head does not belong here: give its spa-routes.json entry legacy:false instead.",
  "mirrors": [
    {
      "route": "/admin/knowledge-digests",
      "legacy_route": "/_legacy/admin/knowledge-digests",
      "flipped": "2026-09-24",
      "heads": {
        "jinja": "app/web/templates/admin_knowledge_digests.html",
        "react": "web/src/features/knowledge-digests/"
      },
      "shared": [
        {
          "path": "app/web/static/css/knowledge_digests.css",
          "note": "the page stylesheet both heads link; a selector that stops matching one head's markup silently restyles only the other"
        },
        {
          "path": "app/web/static/js/table_scroll_cue.js",
          "note": "binds .data-table-wrap at DOMContentLoaded, which on an SPA page is before React has rendered one; the React table must call window.AgnesTableScrollCue.scan() on mount or the pinned-column shadow is missing"
        },
        {
          "path": "app/web/static/css/design-tokens.css",
          "note": "owns the legacy :root token names; the compiled design system declares thirteen of the same names in channel format, which is why web/src/build-plugins/scope-design-tokens.ts moves the design system's copies onto #agnes-spa"
        },
        {
          "path": "app/web/static/css/icon_btn.css",
          "note": "row-action button styling; both heads must emit the same wrapper markup or the buttons stack instead of sitting inline"
        }
      ]
    }
  ]
}
```

- [ ] **Step 4: Run the test and watch it pass**

```bash
.venv/bin/pytest tests/test_frontend_mirrors.py -q --tb=short
```

Expected: 5 passed.

- [ ] **Step 5: Write the failing test for the notice, then the notice**

Append to `tests/test_frontend_mirrors.py`:

```python
def test_notice_fires_for_every_registered_path() -> None:
    """Every path in an entry must produce a notice naming the twin."""
    import sys

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from frontend_mirror_notice import notices_for  # noqa: PLC0415

    registry = _mirrors()
    for m in registry:
        for rel in (m["heads"]["jinja"], m["heads"]["react"], *(s["path"] for s in m["shared"])):
            out = "\n".join(notices_for(rel, registry))
            assert m["route"] in out, f"no notice for {rel}"
            assert m["legacy_route"] in out, f"notice for {rel} does not name the Jinja twin"


def test_notice_fires_for_a_file_inside_a_registered_directory() -> None:
    import sys

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from frontend_mirror_notice import notices_for  # noqa: PLC0415

    registry = _mirrors()
    react_dir = registry[0]["heads"]["react"].rstrip("/")
    assert notices_for(f"{react_dir}/DigestTable.tsx", registry), (
        "an edit inside the React feature directory must be recognised"
    )


def test_notice_is_silent_for_an_unrelated_file() -> None:
    import sys

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from frontend_mirror_notice import notices_for  # noqa: PLC0415

    assert notices_for("src/db.py", _mirrors()) == []
    assert notices_for("app/web/static/css/design-tokens.css.bak", _mirrors()) == []
```

Run: `.venv/bin/pytest tests/test_frontend_mirrors.py -q` → the three new tests fail with `ModuleNotFoundError: frontend_mirror_notice`.

Then write it:

```python
#!/usr/bin/env python3
"""Name the other head when an agent edits one side of a mirrored page.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: scripts/frontend_mirror_notice.py
Deps:   stdlib only
Tested: tests/test_frontend_mirrors.py

Called by scripts/post-edit-quality.sh with the edited path. Reads
``web/mirrors.json`` and prints, to stderr, the twin of any mirrored page the
path belongs to. ADVISORY on purpose: it always exits 0. Plenty of edits
legitimately touch one head only, so blocking here would train the reader to
ignore it; what blocks is the parity gate in CI. The value is timing — the
notice arrives while the file is open, not at session start, and it is matched
on the path rather than on a judgement about relevance.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIRRORS_PATH = REPO_ROOT / "web" / "mirrors.json"


def load_registry(path: Path = MIRRORS_PATH) -> list[dict]:
    try:
        return json.loads(path.read_text())["mirrors"]
    except (OSError, ValueError, KeyError):
        return []  # never break an edit over a missing or malformed registry


def _relative(path: str) -> str:
    """Normalise an absolute or repo-relative path to repo-relative POSIX form."""
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(REPO_ROOT.resolve())
        except ValueError:
            return path
    return p.as_posix()


def _covers(entry_path: str, edited: str) -> bool:
    """True when ``edited`` IS ``entry_path`` or lives inside it as a directory.

    The directory branch compares on a trailing slash rather than ``startswith``
    so ``.../knowledge_digests.css.bak`` does not match
    ``.../knowledge_digests.css``.
    """
    entry_path = entry_path.rstrip("/")
    return edited == entry_path or edited.startswith(f"{entry_path}/")


def notices_for(path: str, registry: list[dict] | None = None) -> list[str]:
    edited = _relative(path)
    out: list[str] = []
    for m in registry if registry is not None else load_registry():
        hits = [
            ("react head", m["heads"]["react"], ""),
            ("jinja head", m["heads"]["jinja"], ""),
            *(("shared", s["path"], s["note"]) for s in m["shared"]),
        ]
        hit = next((h for h in hits if _covers(h[1], edited)), None)
        if hit is None:
            continue
        kind, _, note = hit
        lines = [
            f"frontend-mirror: {edited} is the {kind} of a page that currently has TWO heads.",
            f"  {m['route']}  (React, flipped {m['flipped']})",
            f"  {m['legacy_route']}  (Jinja)",
            f"  heads:  {m['heads']['jinja']}",
            f"          {m['heads']['react']}",
        ]
        if note:
            lines.append(f"  why:    {note}")
        lines.append(f"  verify: pnpm --dir web gates -- --grep \"{m['route']}\"")
        lines.append("  Change that lands on one head only? Say so in the PR body, or fix both.")
        out.append("\n".join(lines))
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return 0
    for notice in notices_for(argv[1]):
        print(notice, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
```

Run the file's tests again: 8 passed.

- [ ] **Step 6: Wire it into the post-edit hook**

In `scripts/post-edit-quality.sh`, immediately after `FILE_PATH` is parsed and
the `cd` to the repo root, *before* the `KIND` dispatch:

```bash
# Mirrored page? Name the other head while the file is open. Advisory: never
# changes the hook's exit status (docs/frontend-spa.md → Mirrors).
if [ -f web/mirrors.json ] && command -v python3 >/dev/null 2>&1; then
  python3 scripts/frontend_mirror_notice.py "$FILE_PATH" || true
fi
```

It runs before the dispatch on purpose: a mirror's shared files span `.html`,
`.css`, `.js` and `.tsx`, and each of those leaves the script through a
different arm.

Smoke test without an editor:

```bash
printf '{"tool_input":{"file_path":"%s/app/web/static/js/table_scroll_cue.js"}}' "$PWD" | scripts/post-edit-quality.sh; echo "exit=$?"
printf '{"tool_input":{"file_path":"%s/src/db.py"}}' "$PWD" | scripts/post-edit-quality.sh >/dev/null; echo "exit=$?"
```

Expected: the first prints the `frontend-mirror:` block naming
`/_legacy/admin/knowledge-digests` and exits 0; the second prints no
`frontend-mirror:` line (ruff output only).

- [ ] **Step 7: The session-start rule file**

`.claude/rules/` is currently ignored (`/.gitignore:2` ignores `.claude/*` with
an allowlist). Add one line after `!.claude/launch.json`:

```gitignore
!.claude/rules/
```

Then `.claude/rules/frontend-mirrors.md`:

```markdown
# Frontend: some pages currently have two heads

While the React migration runs, a migrated page exists twice — a React page and
the Jinja twin it came from, at `/_legacy<path>` — and the two share page CSS,
legacy JS modules and the `:root` token namespace. Changing one head without
the other is the characteristic defect of this migration; it has already
shipped three times, each caught by a person comparing the pages in a browser.

**Which pages, and which files:** `web/mirrors.json`. Do not keep a copy of
that list here — the registry is generated per flip and this file must not grow
with it.

**You do not have to remember any of this.** Editing a file that belongs to a
mirrored page prints a `frontend-mirror:` notice naming the twin
(`scripts/frontend_mirror_notice.py`, an arm of the post-edit hook). When it
fires: change both heads, or state in the PR body why one side is deliberately
different.

**Building something new rather than migrating?** New pages are React with no
Jinja twin, and a feature on a page that has not been migrated stays in Jinja —
the feature does not pull that page's migration forward. Full rules:
`docs/frontend-spa.md` → *Building a new feature while the migration is
running*.
```

The file is deleted when the last entry leaves `web/mirrors.json`.

- [ ] **Step 8: `legacy: false` — a React page with no Jinja twin**

Add the failing test to `tests/test_spa_shell.py`:

```python
def test_route_without_a_jinja_twin_declares_legacy_false(tmp_path: Path) -> None:
    """A brand-new React page has no page to mirror; the route list must say so."""
    p = tmp_path / "r.json"
    p.write_text(
        json.dumps({"routes": [{"path": "/admin/new-thing", "spa": True, "legacy": False}]})
    )
    (route,) = spa.load_spa_routes(p)
    assert route.legacy is False


def test_legacy_defaults_to_true_for_a_migrated_route(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [{"path": "/admin/knowledge-digests", "spa": True}]}))
    (route,) = spa.load_spa_routes(p)
    assert route.legacy is True
```

Then in `app/web/spa.py`, add the field to `SpaRoute` (after `admin`):

```python
    # False for a page that was BUILT in React and never had a Jinja rendering:
    # there is no /_legacy twin to register, no parity baseline to compare
    # against and no mirrors.json entry. A migrated page is always True.
    legacy: bool = True
```

and read it in `load_spa_routes` alongside `admin`:

```python
            legacy=bool(entry.get("legacy", True)),
```

The `/_legacy` route is registered in `app/web/router.py` per page, not
generated here, so `legacy: false` simply means no such registration is
written. `tests/test_frontend_mirrors.py` (Step 1) already asserts the two
directions — a `legacy: false` route may not have a mirror entry, and a
`legacy: true` flipped route must.

**The gate must read the field too, or `legacy: false` is a Python-only
opinion.** `web/gates/parity.spec.ts` selects its legacy pairs from
`spa-routes.json`, and a filter on `spa` alone walks a React-only page into a
comparison against a `/_legacy` path nothing serves — the gate then fails on a
404 that reads as a rendering difference. Plan B's Task 3 carries that half:
`SpaRoute` declares `legacy?: boolean`, `loadSpaRoutes` normalises an absent
field to `true`, and the legacy describe filters `r.spa && r.legacy !== false`
(*Plan B, Task 3, Step 1 and Step 4*). If Plan B has already landed when this
task runs, make that change here instead — the selftest and a11y gates keep
covering the page either way, since both iterate the manifest, not this list.

- [ ] **Step 9: `docs/frontend-spa.md` — the two sections this task exists for**

Append after the `## Gotchas` list:

```markdown
## Mirrors: a flipped page has two heads until Phase 6

Flipping a page does not delete the Jinja one. Until its template is removed,
the page is rendered two ways from one set of shared assets — the page CSS, the
legacy JS modules that bind to its DOM, and the `:root` design tokens. Three
defects shipped from exactly that shape in the pilot's first days: row-action
buttons that stacked because only one head kept the wrapper markup, a missing
pinned-column shadow because the React mount never registered with
`table_scroll_cue.js`, and a filter input that lost its border because the
compiled design system redefined thirteen legacy `:root` token names in a
format the legacy rules cannot use.

`web/mirrors.json` lists every page in that state, both heads, and each shared
file with a note saying what the dependency is. Two things read it:

- `scripts/frontend_mirror_notice.py`, an arm of the post-edit hook, prints the
  twin when you edit any file an entry names. Advisory — it never blocks.
- `tests/test_frontend_mirrors.py` keeps the registry in step with
  `web/spa-routes.json` and `web/gates/pages.json`.

**Flipping a page adds an entry** (step 7 of *Adding a page*). **Deleting the
Jinja template removes it**, in the same commit — which makes the file the
migration's burn-down list. A React page that never had a Jinja head is not a
mirror: give it `"legacy": false` in `web/spa-routes.json` instead.

## Building a new feature while the migration is running

The migration takes long enough that ordinary product work happens inside it.
Without a rule, each feature becomes an argument about which stack it belongs
in, and the migration order ends up set by the feature backlog.

| The work | Build it | Its gate |
|---|---|---|
| A brand-new page | React. `"spa": true, "legacy": false` — no `/_legacy` twin, no mirror entry, one head | the parity gate's **selftest** (it renders like any other page, and must render identically twice), the a11y gate, `tests/test_design_system_contract.py` on its CSS, vitest tests. Only the *legacy* comparison is skipped — that one diffs a React head against a Jinja one, and this page has no Jinja head |
| A change to an already-flipped page | Both heads, one change | parity gate + the twin notice |
| A change to a page still on Jinja | Jinja, unchanged recipe. It does **not** trigger that page's migration | the gates a Jinja page already has |
| A feature that really wants the React head first | Flip the page as its own PR, then build the feature on top | the flip carries the parity gate; the feature carries the new-page gates |

Two rules make the table hold:

- **Add no new legacy contract.** New work does not add a global file under
  `app/web/static/css/` or `app/web/static/js/` that a future React head would
  have to mirror. New styling belongs in the React feature or the design
  system; new behaviour belongs in the component. Every mirror defect so far
  came from a shared file of exactly that kind.
- **Type new endpoints on the first commit** (`response_model` + the typing
  ratchet), so a new page never owes an API migration later.

Migration order lives in the roadmap
(`../specs/2026-09-23-web-frontend-contracts-and-react-design.md` §16), not in
whoever files the next request. Pulling a page forward is a decision recorded
in that plan, not a side effect of a feature PR.
```

And extend *Adding a page* — a paragraph above the numbered list, which splits
the two cases the one recipe had been conflating, and a seventh step:

```markdown
Steps 3, 5, 6 and 7 are the *migration* path: they exist because the page
already renders from Jinja. **A brand-new page has no Jinja twin**, so it takes
a shorter route: step 2 declares `"spa": true, "legacy": false` straight away
(there is no `false` → `true` flip later), its CSS is written in the React
feature instead of extracted from a template (step 3), nothing is registered
under `/_legacy` and no page test is re-pointed at it (steps 5 and 6), and
there is no second head to mirror (step 7). What remains is: type the API
(1), add the route entry (2), write the page (4), add a shell test and run the
gates (the tail of 6).

It also owes one step a flip never does: a new page is a **new route**, and
both the selftest and the a11y gate iterate `web/gates/pages.json`. Run
`.venv/bin/python scripts/list_web_routes.py --write` and commit the manifest,
or the page is in neither run — `tests/test_web_pages_manifest.py` fails the
PR rather than letting it land ungated. Flipping a page changes no route, so
its manifest entry is already there.
```

```markdown
7. **Register the mirror.** Append an entry to `web/mirrors.json`: both heads,
   and every file the two share with a note saying what the dependency is.
   `tests/test_frontend_mirrors.py` fails the PR if the entry is missing. A new
   page with no Jinja twin skips this and declares `"legacy": false` instead.
```

- [ ] **Step 10: Sync-map row, `CLAUDE.md`, changelog**

Append to the sync-map table in `CONTRIBUTING.md`, after the rows Task 7 added:

```markdown
| A page is flipped to React (`spa: true`) while its Jinja template still exists | An entry in `web/mirrors.json` naming both heads and every shared CSS/JS file; removed again in the commit that deletes the template | BLOCKING | yes — `tests/test_frontend_mirrors.py` |
| A file named by a `web/mirrors.json` entry changes | The other head of that page changes too, or the PR body says why one side is deliberately different | advisory at edit time (`scripts/frontend_mirror_notice.py`), blocking in CI | partial — `frontend-gates` compares the two renderings |
```

In `CLAUDE.md`, extend the `**SPA pages (React, `web/`).**` paragraph Task 7
added with one sentence:

```markdown
A flipped page keeps two heads until Phase 6: `web/mirrors.json` lists them with the files they share, and editing one prints the twin. New pages are React with `"legacy": false` and no twin; a feature on a page that has not been migrated stays in Jinja and does not pull its migration forward ([`docs/frontend-spa.md`](docs/frontend-spa.md) → *Building a new feature while the migration is running*).
```

Add to `changelog.d/frontend-spa-shell.md` under `### Internal`:

```markdown
- `web/mirrors.json` records every page that currently has both a React and a Jinja rendering, with the CSS and JS the two share; editing one side prints the other (post-edit hook), and `tests/test_frontend_mirrors.py` keeps the list in step with the route list and the gate manifest.
```

- [ ] **Step 11: Run the guards**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_frontend_mirrors.py tests/test_spa_shell.py tests/test_changelog_integrity.py -q --tb=short
python scripts/verify_syncmap.py
```

Expected: PASS, and `verify_syncmap.py` reports no missing mirror for the two
new rows.

- [ ] **Step 12: Commit**

```bash
git add web/mirrors.json scripts/frontend_mirror_notice.py tests/test_frontend_mirrors.py \
        .claude/rules/frontend-mirrors.md .gitignore scripts/post-edit-quality.sh \
        app/web/spa.py web/spa-routes.json tests/test_spa_shell.py \
        docs/frontend-spa.md CONTRIBUTING.md CLAUDE.md changelog.d/frontend-spa-shell.md
git commit -m "feat(web): register mirrored pages and warn on edits to either head"
```

---

## Appendix: API routes the census flagged as suspicious

Task 2 types only the five knowledge-digest routes. The liveness census (`../specs/2026-09-23-web-frontend-liveness-census.md` §3) lists ≈20–25 routes with no non-test consumer; none is touched by this plan. The rule for later waves: when a page flip needs a route from that list, type it (Task 2 pattern) and it leaves the list; when a wave finishes and a route on the list still has no consumer, deprecate it with a `changelog.d` fragment rather than carrying it into the typed API. Do not delete routes in a frontend wave.

---

## Self-review

Run after the last task was written, against the spec with fresh eyes. Issues found were fixed inline; this section records what was checked so an executor knows what is covered and what is deliberately deferred.

### 1. Spec coverage

| Spec section (2026-09-23-web-frontend-contracts-and-react-design.md) | Where in this plan | Status |
|---|---|---|
| Goal: users notice nothing; React pages must render pixel-identical to the Jinja page they replace | Global Constraints; Task 5 Steps 1–8 copy legacy markup/strings verbatim; Task 6 Step 3 runs Plan B's parity + a11y gates before the flip is committed | covered |
| Decision: gradual rewrite behind a shell, not a big bang | `## Decisions and why`; Task 3 (`web/spa-routes.json`, `spa: true/false` per route, `/_legacy<path>` mirror) | covered |
| Decision: TanStack Router with a server-owned route list | Task 3 (`app/web/spa.py` reads `web/spa-routes.json`); Task 4 (`@tanstack/react-router` + `routeTree.gen.ts`, `createFileRoute('/admin/knowledge-digests')`) | covered |
| Decision: typed API contract generated from OpenAPI, no hand-written types | Task 2 (`response_model` on the knowledge-digests routes; `tests/test_openapi_typed_responses.py`); Task 4 (`pnpm gen:api` → `src/api/schema.d.ts`, CI `git diff --exit-code`) | covered |
| Shell: `<div id="agnes-spa">` + `<div data-agnes-spa-portal class="tailwindcss-preflight">` for Radix portals; bootstrap JSON in `<script id="agnes-bootstrap" type="application/json">` | Task 3 (`_spa_shell.html`, `_spa_admin_shell.html`, `build_bootstrap`, `test_bootstrap_json_escapes_script_close`) | covered |
| Theming: React pages consume the same `--ds-*` tokens; no second palette; `data-theme` and `data-ui-layout` keep working | Task 3 (`spa_tokens_css`, shell extends `base_ds.html`); Task 5 (page CSS reused via `spa_stylesheets`); Task 7 `design-system.md` section | covered |
| Security: CSRF token on every mutating request; CSP unchanged; no inline scripts from the SPA; immutable assets only under a hashed path | Task 3 (`X-CSRF-Token` from bootstrap; CSP posture and `test_spa_assets_are_immutable_without_version_param`); Task 4 (`csrfMiddleware`: header on same-origin `POST`/`PUT`/`PATCH`/`DELETE` only, `credentials: 'same-origin'`, `client.test.ts`) | covered |
| Accessibility: axe WCAG 2.1 AA gate; shrink-only allowlist | Plan B owns the gate; Task 6 Step 3 runs `pnpm gates:a11y` on the flipped route | covered (gate lives in Plan B) |
| Toolchain: pnpm, Vite, TypeScript strict, ESLint + Prettier, Vitest + Testing Library, Playwright for the gates; pinned versions | Task 4 (`web/package.json`, `tsconfig.json`, `vite.config.ts`, `eslint.config.js`, `src/test-setup.ts` importing `@testing-library/jest-dom/vitest`) | covered |
| CI: a web job that lints, typechecks, unit-tests and builds; the Docker image builds the SPA | Task 6 Steps 4–6 (`web` job; `frontend-gates.yml` builds the SPA; `FROM node:22-alpine AS web` stage) | covered |
| Guidelines: CLAUDE.md `### Web pages`, `web-page.md`, `design-system.md`, CONTRIBUTING sync-map rows, post-edit hook for TypeScript | Task 7 Steps 1–7 | covered |
| Team communication: an update for every change that affects how others work | `## Team communication` (seven drafts, `#<team-channel>` placeholder; posting needs the user's per-message go-ahead) | covered |
| Dead-code pruning first, guarded | Task 1 (nine files; `tests/test_web_asset_reachability.py`) | covered |
| ADR-FE-4: a migrated page is a mirror, and every mirror is registered (spec §7.1) | Task 8 Steps 1–7 (`web/mirrors.json`, `scripts/frontend_mirror_notice.py` as a post-edit hook arm, `.claude/rules/frontend-mirrors.md`, `tests/test_frontend_mirrors.py`) | covered |
| ADR-FE-5: new features are built on the target head and never reorder the migration (spec §7.2) | Task 8 Steps 8–10 (`SpaRoute.legacy`, the decision table in `docs/frontend-spa.md`, the two supporting rules, sync-map row) | covered |
| Brand registry / per-customer theme packs; layout (menu position) configurability | `## What comes after Plan C` — deliberately after the pilot proves the shell; Plan A carries the token contract this builds on | deferred, stated |
| Chat (WebSocket) page migration; the `router.py` split; typing the remaining ~417 untyped API routes | `## What comes after Plan C`; Appendix lists the suspicious routes and forbids deleting any in a frontend wave | deferred, stated |
| Desktop client (`clients/macos/`) | Global Constraints: out of scope for this plan by the user's decision; the census §4 remains the record | out of scope, stated |

No spec requirement is without either a task or an explicit deferral line.

### 2. Placeholder scan

`grep -nE 'TBD|TODO|implement later|fill in|appropriate error handling|handle edge cases|similar to Task' <this file>` — the only hits are the legitimate ones: the Appendix sentence that says a suspicious route gets a `TODO`-free decision (type-on-demand or deprecate), and the Task 1 note describing how the *census* grep was run. Every code step carries the code; every "Run" step names the command and the expected result. Vendor scan (customer and brand names, company e-mail domains, raw `#hex` colours, internal hostnames, private repository names) over this file and the other four documents: no hits beyond the census's own grep target descriptions. Team channel is `#<team-channel>`; hosts are `example.com` / `127.0.0.1`.

### 3. Type and name consistency

Checked by grep across Tasks 2–7; every later use matches its definition.

- `SpaRoute` fields `path, spa, title, chrome, guard, admin, stylesheets` (Task 3 dataclass) ↔ the keys in `web/spa-routes.json` (Task 3) ↔ the flip in Task 6 Step 1 (`"spa": true`) ↔ the recipe table in `docs/frontend-spa.md` (Task 7) ↔ the `legacy` field Task 8 Step 8 appends (defaulting to `True`, so every route literal written in Tasks 3 and 6 stays valid unchanged).
- `web/mirrors.json` entry keys `route, legacy_route, flipped, heads.{jinja,react}, shared[].{path,note}` (Task 8 Step 3) ↔ every access in `tests/test_frontend_mirrors.py` (Steps 1 and 5) ↔ `notices_for` in `scripts/frontend_mirror_notice.py` (Step 5) ↔ the recipe step in `docs/frontend-spa.md` (Step 9).
- `GUARDS: dict[str, Callable[[], bool]] = {"knowledge_digests": get_knowledge_digests_ui_enabled}` (Task 3) ↔ `"guard": "knowledge_digests"` in the route JSON ↔ Task 7's recipe step "add a `GUARDS` entry".
- Template context keys `spa_title`, `spa_stylesheets`, `spa_bootstrap_json`, `spa_asset_tags`, `spa_build_missing`, `spa_tokens_css` (Task 3 `render_spa_shell`) ↔ `_spa_shell.html` / `_spa_admin_shell.html` ↔ the Task 6 shell test, which asserts on the rendered ids (`agnes-spa`, `agnes-bootstrap`) and the page CSS, not on context keys.
- Pydantic models `KnowledgeDigestPreview`, `KnowledgeDigestDetail`, `KnowledgeDigestList`, `CreateKnowledgeDigestRequest`, `UpdateKnowledgeDigestRequest` (Task 2 `response_model`s) ↔ TS aliases `DigestPreview`, `DigestDetail`, `CreateDigestRequest`, `UpdateDigestRequest` = `components['schemas'][…]` (Task 5 `types.ts`) ↔ the generated `src/api/schema.d.ts` (Task 4 `pnpm gen:api`).
- `createApiClient(csrfToken: string, baseUrl = '')` (Task 5 `client.ts`) ↔ `createApiClient('csrf-test', 'http://localhost')` in the page test ↔ `Route.useRouteContext().api` (Task 5 Step 7 route file, context built in `main.tsx`).
- `digestsApi` methods `list`, `get`, `create`, `update`, `remove`, `collections` (Task 5 `api.ts`) ↔ every call in `KnowledgeDigestsPage.tsx` and the test's fetch stub keys (`GET /api/knowledge-digests`, `POST …`, `DELETE …/<id>`, `GET /api/knowledge-collections`).
- `ToastKind = 'success' | 'error' | ''` and the class list `['toast', kind, show ? 'show' : '']` ↔ the legacy `showToast` classes ↔ the test asserting `toast error`.
- Test names in `tests/test_spa_shell.py` (Task 3) are the ones Task 6 Step 2 and Task 7 Step 9 run; `TestKnowledgeDigestsSpaShell::test_admin_gets_the_shell_with_bootstrap_and_page_css` and `test_legacy_twin_still_renders_the_jinja_page` (Task 6) match their `pytest -k` invocations.
- pnpm scripts `check`, `gen:api`, `typecheck`, `test`, `build`, `gates`, `gates:parity`, `gates:a11y`, `gates:record-a11y` — defined in Task 4 (`check`, `gen:api`, `typecheck`, `test`, `build`) and Plan B (`gates*`); every invocation in Tasks 5–7, `ci.yml` and `frontend-gates.yml` uses one of these names.
- Env: `AGNES_SPA_DEV_SERVER` (Task 3 asset tags → Vite dev origin; Task 5 Step 9 eyeball) and `AGNES_KNOWLEDGE_DIGESTS_ENABLED` (existing flag, Task 6 Step 3) — no third spelling anywhere.
- Hook arms in `scripts/post-edit-quality.sh` (Task 7 Step 1) match the `web/` layout Task 4 creates (`web/src/**/*.ts(x)`, `web/gates/*.ts`, generated `routeTree.gen.ts` / `schema.d.ts` exempt).

### 4. Corrections made during this review

- Task 6 Step 3 invoked a `pnpm gates --route` flag that Plan B never defines and started `uvicorn` by hand. Replaced with Plan B's actual runner (`web/gates/serve.sh start|stop`, `pnpm gates:parity`, `pnpm gates:a11y`, flag exported before start) and added the step Plan B's self-review asks for: record the *measured* `maxDiffRatio` for the flipped route in `web/gates/pages.json`, rounded up to the next `0.001`, with a `reason` above the default.
- Task 6 Step 2's shell test asserted on a body string the pilot also renders (`Maintained digests`); replaced with `'id="kd-table"' not in body` (the Jinja table is gone) plus `"Knowledge digests" in body` (the shell title is present).
- Task 5 part 1 drifted from the legacy DOM in six places (toast kinds, `#kd-loading`/`#kd-empty` placement, `modal` vs `modal-backdrop`, the "Standing instructions" label, `autocomplete="off"`, option-text fallback); all six were corrected to the verbatim legacy markup so the parity gate has a chance of passing on the first run.
- Task 7's changelog fragment repeated Task 1's "nine assets removed" bullet; Task 1 owns that fragment, the duplicate now points to it.

### 5. Known limits an executor should expect

- The parity gate's *legacy* mode (Plan B) must have landed before Task 6 Step 3 can run; until then Steps 1–2 and 4–7 of Task 6 still apply and Step 3 is the blocker to wait on, not skip.
- `web/gates/pages.json` will list `/admin/knowledge-digests` only after Plan B's `scripts/list_web_routes.py --write` has been run on a tree that contains Task 3's shell route; run it once after Task 3 lands and commit the manifest.
- The `500` on `/chat` and `/chats` observed in the census crawl is a lifespan artefact of the crawl harness, not a defect this plan addresses; the parity gate runs against `serve.sh`'s real `uvicorn`, where both render.
