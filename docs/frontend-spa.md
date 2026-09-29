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
twin at `/_legacy<path>`**, permanently, so the two renders can be compared
side by side. The gates that diff them are already in the repo —
`web/gates/parity.spec.ts` (pixels) and `web/gates/a11y.spec.ts` (axe
violations) walk every `spa: true` entry against its `/_legacy` twin — and both
skip while no entry is flipped. So the flip is what turns them on; today every
entry is still `spa: false` and React ships unflipped.

## Layout

| Path | What lives there |
|---|---|
| `web/spa-routes.json` | The route list. One entry per SPA-capable path: `path`, `spa` (flag), `title`, `chrome`, `guard`, `admin`, `stylesheets`, `section_tabs` (opt-in bool; the server resolves the section's tab strip into the bootstrap for that entry's own path). Read by `app/web/spa.py` at import. |
| `app/web/spa.py` | Shell router: `/path` (when `spa: true`), bootstrap JSON, Vite manifest → `<script>`/`<link>` tags. |
| `app/web/templates/spa_shell_admin.html`, `spa_shell.html` | The two shells. Never put page copy here. |
| `web/src/routes/**` | TanStack file routes. `web/src/routeTree.gen.ts` is generated — commit it, never edit it. |
| `web/src/features/<page>/` | Page components, API wrappers, tests for one page. `web/src/features/knowledge-digests/` is the worked example. |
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
4. **Compose the route from an archetype** in `web/src/patterns/`
   (`IndexPage`, `DetailPage`, `FormPage`) — a route file is data hooks plus
   one archetype, never hand-built layout (`.claude/rules/frontend-patterns.md`).
   Page-specific parts (columns, forms, API calls) live under
   `web/src/features/<page>/`. The archetype guard
   (`web/src/patterns/archetype-guard.test.ts`) fails a route whose root is
   not one of `ARCHETYPES`, unless it is allowlisted in
   `web/src/patterns/bespoke.json` with a reason. Component tests with
   vitest.
5. **Add the `/_legacy` mirror** to `app/web/router.py` (stack
   `@router.get("/_legacy<path>")` above the existing decorator) and declare
   `GET /_legacy<path>` in `src/audit_posture.py`.
6. **Flip** `"spa": true` — the flip is what makes the parity, a11y and
   **structural parity** gates run on this page (`pnpm --dir web gates:structure`,
   `web/gates/structure.spec.ts`), plus the Python role-parity check
   (`tests/test_spa_role_parity.py`, every legacy role × anonymous against the
   `/_legacy` twin), so land it only with the `frontend-gates` workflow green
   on the flipped entry. Re-point the server-rendered assertions in the page
   test to `/_legacy<path>` and add a shell test in the same change. The pixel
   diff (`gates:parity`'s "legacy" mode) is advisory only now — a review aid
   attached to the PR, not a gate — because a deliberate visual rewrite is
   expected to diff in pixels; structural parity plus the a11y twin audit are
   what block the flip.

   **A parameterized route** (a path with one `{name}` segment) additionally
   needs: an `"entity"` key on the route's `web/spa-routes.json` entry naming
   an `ENTITIES` lookup in `app/web/spa.py` (existence check + the 404 detail
   the Jinja twin already gives); and a `seed` plus a template `path` entry in
   `web/gates/pages.json` so the gates have a concrete id to render against.

## `IndexPage`: sections and facets

`IndexPage` has two modes, chosen by its props (a discriminated union):

- **Single list** — `query`, `search?`, `primaryAction?`, `body`. One table
  under the page header; the pilot `/admin/knowledge-digests` is the example.
- **Sections** — `sections`, a fragment of `<IndexSection>` elements, and no
  `query`/`body`. Use it when one index inventories **more than one kind of
  row** (packages and memory domains on one page). Elements rather than an
  array of props, so each section keeps its own row type.

Both modes take `notice?`, a page-level strip (a `Note` warning) rendered
under the header, above the list(s), and `tabs?`, rendered directly after
`PageHeader` — a `SectionTabs` fed by `sectionTabsFor(bootstrap, path)`, for a
page whose Jinja twin includes `_admin_tabs.html`. A page below its section's
lenses (a detail page) does not opt in: its route entry carries no
`section_tabs`, `sectionTabsFor` returns `[]`, and `SectionTabs` renders
nothing for an empty list, same as `_admin_tabs.html` does.

An `IndexSection` is one titled list: an `.apg-sechead` head (`title`,
`meta`, `actions`), then an `.fbar` toolbar — search, the `FacetFilter` menu
and a "V of N <noun>" count — the `FacetChips` row, and an `IndexBody`. The
head always renders; when the query returns no rows, `empty` replaces the
toolbar and table, as the legacy `{% if … %}{% else %}<div class="empty-state">`
does. Facets follow `filter_toolbar.js`: AND across facets, OR within one,
chips collapse past three values, and a facet with no values is left out of
the menu. A selected value the rows no longer carry (the query refreshed) stays
among its facet's options, so its chip still opens an editor. A chip's edit button opens the menu in single-category mode
(`.fbar-menu--single`, `data-single-cat`, the category `is-single`, focus on
its first option), as `openCategory(key, true)` does; closing drops the mode,
so the Filter button always opens the full menu. A category with more than
ten options grows its own search field (`.fbar-cat__search`), which narrows the
options and never the rows; Escape with a query clears the query rather than
closing the menu. The menu's height is clamped to the room below its button, so
Clear/Done stay on screen, and the Filter button takes `is-active` while any
facet is applied. The pure logic lives in `web/src/patterns/facets.ts`.

`Facet` models the legacy toolbar's basic multi-select only. Its exclusive,
default-selection, search-spanning and toggle modes are not there yet; the
first page that needs one adds it to `web/src/patterns/` as a pattern change.

When search or facets match nothing, the body's `messages.nothingFound` fills
a row inside the table by default. Pass `nothingFound` instead to keep the
header row and render the message under the table, inside `.data-table-wrap`,
as the legacy `.adp-noresults` does; it takes
the place of `body.footer` only while it shows.

A page whose legacy table has its own classes passes them through the body
rather than restyling: `tableExtraClassName` joins `data-table`, a column's
`col` (`className`, `width`) emits a `<colgroup>`, and `headClassName` /
`headTitle` land on its `<th>`. The row-actions column takes the same hooks
through `actionsColumn`; without it that column stays `num`. `IndexSection`'s own `className` joins `index-section`, for CSS keyed on the legacy wrapper (`.adp-section`).

```tsx
<IndexPage
  header={{ title: 'Data Packages & Memory Domains' }}
  notice={orphans > 0 && <Note tone="warn">…</Note>}
  sections={
    <>
      <IndexSection<Pkg>
        title="Data Packages"
        actions={<a href="/admin/data-packages/new">+ New package</a>}
        query={packages}
        search={{ label: 'Search data packages', value, onChange, matches }}
        facets={{ label: 'Filter data packages', list: PACKAGE_FACETS, selection, onChange: setSelection }}
        count={{ noun: 'package' }}
        empty={<div className="empty-state">…</div>}
        body={{ columns, rowKey: (p) => p.id, messages }}
      />
      <IndexSection<Domain> title="Memory Domains" … />
    </>
  }
/>
```

## Dev loop

```bash
pnpm --dir web install          # once
pnpm --dir web dev              # Vite on :5173
LOCAL_DEV_MODE=1 AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload
pnpm --dir web check            # lint + format + typecheck + test + build — what CI runs
```

`LOCAL_DEV_MODE=1` is not optional: `dev_server_from_env` (`app/web/spa.py`)
reads `AGNES_SPA_DEV_SERVER` only in dev mode, because a deployed instance has
no Vite server to point at and the variable is an origin an operator could be
talked into setting. With both set the shell loads the bundle from Vite (HMR);
with the dev server unset it serves the last `pnpm build`.

Only a `spa: true` entry gets a shell handler — a `spa: false` path is still the
Jinja page. `/admin/data-packages/{package_id}` is the first `spa: true` entry,
so it renders in React at its own URL with no extra step. To preview a page whose
entry is still `spa: false`, flip it in your working copy and restart uvicorn;
`web/spa-routes.json` is read once at import.

## Pilot scorecard

What each flipped page cost, so the decision gates in the frontend plan are
decided on measured numbers rather than estimates.

| Gate | Page | Calendar days / PRs | Review rounds / findings | Tests added | axe (React vs. legacy) | SPA entry gzip |
|---|---|---|---|---|---|---|
| **Decision gate #2** | `/admin/data-packages/{package_id}` | 1 day (2026-09-25), 1 PR for Tasks 5–8, stacked on 2 prerequisite PRs (param routes + structural gate, `IndexPage` archetype) | 1 local `/agnes-review` round before the PR opened: 0 blocking, 1 non-blocking (a Postgres happy-path test, added), 1 nit (inherited, no action) | 56 Vitest `it` + 16 pytest functions, counted as the diff over the two prerequisite PRs merged | 5 vs. 5, the same rules on the same elements | `main` 45.13 kB + shared styles chunk 70.97 kB; the page's own lazy chunk 3.31 kB |
| **Decision gate #2** | `/admin/data-packages` | 2 calendar days (2026-09-28–29), 1 PR for Tasks 8–9 (route + flip), stacked on the same 2 prerequisite PRs plus `FacetFilter`/`IndexSection` (#3011) and the overview API/columns module (#3013) | fill at merge | 15 Vitest `it` (route test) + 1 Playwright gate spec (`data-packages-filters.spec.ts`, filtered/nothing-found states); ~87 existing pytest assertions re-pointed to `/_legacy/admin/data-packages` | 12 vs. 12, the same rules on the same elements (baseline re-keyed by the React shell's DOM, not regressed) | `main` 44.98 kB + shared styles chunk 70.97 kB; the page's own lazy chunk 2.88 kB |

The number includes building `DetailPage` once. The next single-record page
composes it instead of building it, so it should cost less. The prerequisite
PRs for the reference chain — #3011 (`IndexPage`/`FacetFilter` patterns),
#3013 (data-packages overview API + feature module), #3019 (section tab
strip) — merged in 1 day each with 11, 5 and 2 commits respectively, one
`github-actions` auto-approval and a handful of `devin-ai-integration` /
author review comments apiece, no blocking findings.

## Design-system components inside archetypes

The archetypes in `web/src/patterns/` render real `@keboola/design` React
components where a family's gates allow it, so a route composed from an
archetype (`IndexPage`, `DetailPage`) never has to choose the design system's
vocabulary itself:

| Archetype part | DS component | Where |
|---|---|---|
| `PrimaryActionButton`, `ConfirmAction`'s Cancel/Confirm | `Button` | `IndexPage.tsx`, `ConfirmAction.tsx` |
| `IndexPage`'s single-list search, `IndexSection`'s `.fbar__search` | `SearchInput` (`disableDebounce`, `allowClear`) | `IndexPage.tsx`, `IndexSection.tsx` |
| `IndexBody`'s table body | `Table.Body` / `Table.Row` / `Table.Cell` | `IndexBody.tsx` |
| `StateView`'s loading/empty/error panel | `EmptyState` (`variant="compact"`, `.Description`/`.Actions`, never `.Title` — a status message must not inject a heading) | `StateView.tsx` |

**Gaps, left on legacy vocabulary, with reasons:**

- **`IndexBody`'s table *header* cells** (`<thead>/<tr>/<th>`) stay native,
  not `Table.Header`/`Table.Row`/`Table.Head`. These cells already carry an
  accepted, allowlisted color-contrast finding (`web/gates/a11y-allowlist.json`
  — one instance-wide token decision, not a per-page fix), and the a11y
  gate's Jinja-twin comparison (`web/gates/a11y.spec.ts`) keys a violation to
  the offending element's own markup: changing so much as a spacing class on
  an element that already carries an accepted finding makes the gate read it
  as a *new* violation on a changed element. The table body's cells carry no
  such finding, so they use the DS components; the header does not.
- **`Note`'s container and action button** stay on the legacy `.note`/`.btn`
  markup entirely (not DS `Alert` + `Button`). Two reasons compound: (1) the
  same a11y-twin-keys-to-markup issue as the table header applies to the
  action link, which shares the page's single allowlisted `.btn-primary`
  contrast finding with an unrelated element in `sections.tsx` — swapping it
  to `Button` (no `btn-primary` class) made that OTHER element's axe selector
  collapse to an unlisted one and fail the gate; and (2) `Alert` alone costs
  ~10 kB gzip in the shared `patterns-*.js` chunk (see budget below) for a
  single, conditionally-rendered banner — not worth the bundle cost for the
  lowest-traffic archetype part.
- **`FacetFilter`**'s entire button/menu/chip vocabulary is untouched — it is
  tightly coupled to `filter_toolbar.css`'s dense pill chrome and bespoke
  submenu-positioning math; DS `Button` has no equivalent density token, so
  swapping would fight the library rather than use it.
- **`PageHeader`** is untouched — its breadcrumb/action-cap/overflow contract
  has no matching DS component.
- **`Modal`** (the DS component, not `ConfirmAction`'s bespoke markup) was
  evaluated and rejected: `ModalContent`'s Radix `Portal` has no `container`
  prop, so it cannot render into the shell's `[data-agnes-spa-portal]` — the
  scoping boundary that keeps DS/Tailwind preflight off `#agnes-spa` and
  `<body>`.

**Bundle budget.** `@keboola/design` ships one barrel entry (`dist/index.js`,
no per-component subpath), so the first component ever imported into
`patterns-*.js` pays a large, mostly fixed activation cost (Radix/CVA/Tailwind
merge helpers) — measured at ~25 kB gzip for `Button`+`SearchInput` alone.
After that, `Table.Body`/`Row`/`Cell` and `EmptyState` cost ~1 kB gzip
combined; `Alert` alone would have cost another ~10 kB. With `Alert` left on
legacy vocabulary, the shared `patterns-*.js` chunk grew from 5.20 kB gzip
(pre-adoption baseline) to 31.55 kB gzip. Counting `patterns-*.js` (an eager,
non-dynamic import of every flipped route's own chunk — confirmed via the
Vite manifest, so it is genuinely part of a flipped page's initial JS, even
though the existing "SPA entry gzip" pilot-scorecard formula above predates
this and does not name it), the real initial-JS totals are:

- `/admin/data-packages`: main 44.99 + styles 70.04 + patterns 31.55 + own
  chunk 2.92 = **149.5 kB gzip**
- `/admin/data-packages/{package_id}`: main 44.99 + styles 70.04 + patterns
  31.55 + own chunk 3.32 = **149.9 kB gzip**

Both are under the 150 KB gzip guard, but by well under 1 KB — there is
effectively no headroom left in this budget. Anyone adding another DS
component to `web/src/patterns/` should rebuild and re-measure `patterns-*.js`
before assuming the budget still holds, and should read `patterns-*.js` into
the "SPA entry gzip" figure rather than the three-chunk formula alone.

## Gotchas

- **Never fetch relative URLs in tests** — Node's `Request` rejects them; pass
  `'http://localhost'` as the client's `baseUrl` in vitest.
- **`cleanup` is not automatic.** vitest runs without `globals`, so Testing
  Library registers no auto-cleanup; `web/src/test-setup.ts` calls
  `afterEach(cleanup)` for the whole suite. Without it every `render()` leaks
  into the next test's DOM.
- **Never bypass the shell's bootstrap** — the CSRF token, flags and the
  instance name come from `#agnes-bootstrap`; do not read cookies from JS.
- **No new Tailwind preflight on the shell** — `.tailwindcss-preflight` is
  scoped to the Radix portal container so legacy chrome is untouched.
- **Do not fix legacy quirks in the React twin alone.** A wrong string in the
  Jinja page is reproduced by the React page until both are fixed in one
  change, otherwise the parity comparison diverges for the wrong reason.
- **Generated files fail CI when stale**: `git diff --exit-code --
  src/api/schema.d.ts src/routeTree.gen.ts` runs in the `web` job.
- **A shared stylesheet must be reachable through `imports`, not just
  `css`.** Vite hoists a stylesheet imported by more than one entry
  (`src/main.tsx` and the `deck-preview` island both `import './styles.css'`)
  onto its own shared chunk rather than listing it under either entry's own
  `css`; `app/web/spa.py`'s `_collect_css` walks a manifest entry's `imports`
  recursively for exactly this reason (#3039 — before this fix, no SPA page
  or island linked the DS's compiled Tailwind stylesheet at all, and every DS
  component was missing its own layout/spacing utility classes as a result).
  A new entry point that imports a shared stylesheet needs no code change,
  but a change to how the shell reads the manifest must keep walking
  `imports`.
- **DS design tokens can collide with legacy `--name` custom properties
  inside `#agnes-spa`.** `web/src/build-plugins/scope-design-tokens.ts`
  re-scopes the DS's own `:root` tokens to `#agnes-spa, .tailwindcss-preflight`
  — an ID selector, which outranks a legacy `:root` declaration of the same
  name (`styles.css`'s header names 13 such collisions). `--border` is one:
  the DS's is an unprefixed RGB triplet, `style-custom.css`'s a hex colour. A
  legacy shorthand referencing the shadowed name (`border: 1px solid
  var(--border)`) goes invalid at computed-value time inside the SPA mount,
  dropping width and style along with color — split into longhands so only
  the actually-colliding longhand is at risk.
- **DS components take their colours from the active Agnes theme.** The DS
  reads colours as bare channels (`rgb(var(--primary))`); `web/src/styles.css`
  sets each one with relative colour syntax from its `--ds-*` counterpart
  (`--primary: from var(--ds-primary) r g b`), so every theme, dark mode and an
  operator `theme:` block reach the React components exactly as they reach the
  Jinja chrome. An operator brand file still wins (its `#agnes-spa-tokens` rule
  is heavier). Map a new DS colour role there, never per component;
  `tests/test_branding.py` checks every `--ds-*` it reads exists. A legacy rule
  styling bare form controls must not also paint a DS component's internals:
  exclude `.tailwindcss-preflight *` inside `:where(...)`, as `paper-skin.css`'s
  input rules do.
- **`SearchInput`'s root wrapper has no intrinsic width.** It sizes to
  content unless given one via its own `className` prop (`IndexSection.tsx`,
  `IndexPage.tsx`) — do not reach for a legacy descendant selector to widen
  it; scope any legacy CSS meant for the old bare `<input>` markup to a direct
  child combinator (`.fbar__search > input`), since `SearchInput` nests its
  input one level deeper and a plain descendant selector also matches (and
  fights) its internals.
