# Web frontend — SPA pages (React, `web/`)

Agnes serves two kinds of HTML page from the same FastAPI process:

- **Jinja pages** — the pages not migrated yet; recipe in
  [`architecture.md`](architecture.md) → *Extending the Platform → New Web
  Page*. No new Jinja page is added: a new page is an SPA page (decision D1).
- **SPA pages** — a server-rendered *shell* (`app/web/spa.py`) that keeps the
  admin chrome, the theme, the CSRF cookie and the auth guard, and mounts a
  React route inside `<div id="agnes-spa">`. Which paths are SPA pages is
  owned by the server: the `route` records in `web/pages/`, one JSON file per page.

The Artifacts reader host (`artifacts.<host>`) is neither: its pages are
self-contained documents built in `app/artifacts/pages.py` under their own
CSP, with no rail or shell and its own sign-in (the `pub_session` cookie the
handoff mints, never the app's session). It stays server-rendered (decision D65);
a reader page that needs React mounts an island the way the collection map
does (`app/artifacts/collection_map_reader.py`).

Questions about SPA pages that have already been answered are logged in
[`.claude/rules/frontend-decisions.md`](../.claude/rules/frontend-decisions.md);
read it before asking one, and add the answer there when a PR needs a new one.

The rule that makes gradual migration safe: **a flipped page keeps its Jinja
twin at `/_legacy<path>`** until its Jinja template is deleted, so the two
renders can be compared side by side. A page in that state carries a `mirror`
record in its `web/pages/` file, and every page whose React head is built but not flipped yet (see
*Mirrors* below). A brand-new page has no twin and declares
`"legacy": false`. The gates that diff them are already in the repo —
`web/gates/parity.spec.ts` (pixels) and `web/gates/a11y.spec.ts` (axe
violations) walk every `spa: true` entry against its `/_legacy` twin, so the
flip is what turns them on for a page.

## Layout

| Path | What lives there |
|---|---|
| `web/pages/<page>.json` | One file per page, named after its path (`/admin/tables` → `admin.tables.json`, `/` → `index.json`, a `{name:converter}` segment written `{name}`), so two PRs that touch different pages never edit the same file. It holds `path` plus up to five records: `status` (where the page stands in the migration — `state` one of `blocked`, `building`, `staged`, `jinja`, `flipped`, or `server` for a route that stays a server route and is not ported (D51, e.g. `/artifacts/handoff`), optional `pr`, and the open question in `blocked` when it is blocked; `python3 scripts/spa_status_table.py` prints them all as one table), `route` (below), `gate` (the gates' entry, written by `scripts/list_web_routes.py --write`), `mirror` and `staged` (the two heads and their shared files, see *Mirrors*). `app/web/page_registry.py` and `web/gates/lib/pageRegistry.ts` are the only readers; a file whose name does not match its path, or that carries an unknown key, fails to load. The `route` record of an SPA-capable path: `path`, `spa` (flag), `title`, `chrome`, `guard` (a zero-argument feature switch from `GUARDS`; off redirects to `/`), `access` (a per-user check from `ACCESS` in `app/web/spa.py`, e.g. `wallet` for Admins and Agent Wallet grant holders; a refused user gets `403`), `admin`, `requires` (`admin` by default; `transcript_access`, `audit_log_access` or `super_admin` swaps the route's `require_admin` for the matching dependency of `app/auth/super_admin.py`, which behaves as `admin` while super admin mode is off; a route without `admin` takes none), `stylesheets`, `section_tabs` (opt-in bool; the server resolves the section's tab strip into the bootstrap for that entry's own path), `detail_back` (a `detail_back()` kind such as `data_package`; the server resolves the detail page's back link, honouring `named_browse_destinations`, into the bootstrap — read it with `detailBackFor`), `legacy` (default `true`; `false` for a page built in React that never had a Jinja rendering, so the gates skip its twin comparison and it needs no `mirror` record), `sheet` (bool, default `true` for `chrome: "app"` and `false` otherwise; paints the page on the white `page-sheet` surface instead of the grey app background, and `false` opts an app page out; admin chrome has its own white container), `full_width` (opt-in bool; renders the page in `.container--full` rather than the centred, padded container, for a page with its own secondary sidebar), `app_screen` (opt-in bool; a fixed, full-bleed screen: no container padding, no footer, and the window never scrolls, so the page scrolls its own panes), `public` (opt-in bool, requires `chrome: "bare"`, and `bare` requires it; the shell serves signed-out visitors with no session lookup and an empty user in the bootstrap, so it cannot be combined with `admin`, `access` or `entity`), `redirect` (a key in `REDIRECTS`, e.g. `privacy_policy`; when its resolver returns a URL the route answers `302` to it instead of the shell). Read by `app/web/spa.py` at import. |
| `app/web/spa.py` | Shell router: `/path` (when `spa: true`), bootstrap JSON, Vite manifest → `<script>`/`<link>` tags. |
| `app/web/templates/spa_shell_admin.html`, `spa_shell.html` | The two shells. Never put page copy here. |
| `web/src/routes/**` | TanStack file routes. `web/src/routeTree.gen.ts` is generated and git-ignored — never commit or edit it; `pnpm --dir web gen:routes` (also run by `typecheck`, `storybook`, `build-storybook`, `build`, `dev` and `test`) writes it from `web/tsr.config.json`. |
| `web/src/features/<page>/` | Page components, API wrappers, tests for one page. `routes/me/issues.tsx` with `web/src/features/issues/` is the model (more reference pages in `web/src/patterns/README.md`). `knowledge-digests/` was the pilot and predates the design-system guard; do not copy it. |
| `web/src/api/client.ts`, `web/src/api/schema.d.ts` | `openapi-fetch` client; the schema file is generated from `tests/snapshots/openapi.json` by `pnpm gen:api` — commit it, never edit it. |
| `app/web/static/spa/` | Vite output. Gitignored; built by CI, the Docker `web` stage and `pnpm build` locally. |

## Adding a page (or flipping an existing Jinja page)

Steps 3, 5, 6 and 7 are the *migration* path: they exist because the page
already renders from Jinja. **A brand-new page has no Jinja twin**, so it takes
a shorter route: step 2 declares `"spa": true, "legacy": false` straight away,
it has no template CSS to leave behind (step 3), nothing is registered under `/_legacy` and no page test is
re-pointed at it (steps 5 and 6), and there is no second head to mirror
(step 7). What remains is: type the API (1), add the route entry (2), write
the page (4), add a shell test and run the gates (the tail of 6).

A new page also owes one step a flip never does: it is a **new route**, and
both the parity selftest and the a11y gate iterate the `gate` records in
`web/pages/`. Run `.venv/bin/python scripts/list_web_routes.py --write` and
commit the fragment it writes, giving it a `status` of `flipped`,
or the page is in neither run — `tests/test_web_pages_manifest.py` fails the
PR rather than letting it land ungated.

1. **Type the API it needs.** Every route the page calls must have a
   `response_model`. Run `make update-openapi-snapshot`, then
   `pnpm --dir web gen:api`; commit both generated files.
2. **Add the route record** to the page's `web/pages/<page>.json` with `"spa": false` while
   you build (step 6 flips it in the same PR, D27), the page's `<title>` text, `chrome`, the flag-guard name (a key in
   `app/web/spa.py`'s `GUARDS`), and no `stylesheets`.
3. **Leave the page's CSS with the Jinja template.** The React page is styled
   by `@keboola/design` components and `web/src/patterns`, never by the
   template's extracted `<style>` block: a card is DS `Card`, a select is
   `field.SelectField`, a button is `Button`, a table is `Table` or the
   `IndexBody` pattern. Two guards hold this, both fed by
   `web/design-system-baseline.json`: ESLint refuses a native `<select>`,
   `<input>`, `<button>`, `<table>`, `<textarea>`, `<a>`, `<label>`,
   `<details>`, `<kbd>` or `<hr>` and any `.css` import in
   `web/src/routes/` and `web/src/features/`, and
   `web/src/design-system-baseline.test.ts` refuses a `stylesheets` entry the
   baseline does not already hold and a native element beyond the count the
   baseline records for its file and tag. The baseline lists only the pages that
   predate the guard and only shrinks; when you migrate one, lower or drop its
   entries and the totals in the test. A look the DS and the patterns cannot
   produce follows the ladder in `.claude/rules/frontend-patterns.md` →
   *When nothing fits* (compose, extend, then ask), not hand-styled in the
   feature.
4. **Compose the route from an archetype** in `web/src/patterns/`
   (`IndexPage`, `DetailPage`, `FormPage`, `ProseView`, `SettingsOverview`, `SettingsArea`) — a route file is data
   hooks plus one archetype, never hand-built layout
   (`.claude/rules/frontend-patterns.md`).
   `IndexPage` and `DetailPage` come from the `patterns` barrel; `FormPage` is
   imported from `patterns/FormPage` and `ProseView` from `patterns/ProseView`,
   so the DS form and Markdown runtimes they carry stay in their own lazy
   chunks instead of the shared `patterns-*.js` chunk every flipped page loads
   (see *Bundle budget* below). `FormPage`
   covers text, number, multiline, toggle, select, write-only secret
   (stored / not stored, or pinned read-only by an environment variable),
   single-file upload (accepted types, size cap, current file) and read-only
   fields; a length limit with a live counter and a format pattern on text
   fields, `visibleWhen` to show a field only for some values of another,
   help and read-only values computed from the current form values,
   per-section badges and intro, and a "Test connection" action;
   `/admin/datasource-credentials` is the reference consumer.
   `SettingsOverview` and `SettingsArea` (each from its own file) compose a
   large settings surface split into areas instead: an overview with
   attention items, setup progress and recent changes, and one page per area
   with essentials on top, advanced settings by group and a per-area draft
   reviewed before saving; `/admin/server-config` is their reference consumer.
   Both use `SideNavPage` (`patterns/SideNavPage`), the layout for a page with a
   secondary sidebar: a full-height `SideNav` column that stays put while the
   content scrolls, with the site footer in the content column.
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
   what block the flip. The flip lands in the PR that builds the page (D27);
   only a risky page (sign-in and sign-out, chat, the builders) is merged
   `spa: false` and flipped in a later PR.

   **A parameterized route** (a path with one `{name}` segment) additionally
   needs: an `"entity"` key on the page's `route` record naming
   an `ENTITIES` lookup in `app/web/spa.py` (existence check + the 404 detail
   the Jinja twin already gives); and a `seed` plus a template `path` entry in
   its `gate` record so the gates have a concrete id to render against.

   **A splat route** (a path ending in `/$`, TanStack's catch-all, e.g.
   `/semantic-layer/{slug}/$`) is served as `{_splat:path}` — the same shape
   as a Jinja `{x:path}` twin, which `anchor_param_routes` matches regardless
   of the parameter's name. It still declares one `{name}` segment and an
   entity, and that entity's `EntityLookup` also sets `splat_exists(value,
   rest, user, query)`: the existence check for the whole path, so a missing
   object behind an existing parent answers the twin's 404 instead of a 200
   shell. `tests/test_spa_role_parity.py` needs a seed for the entity.
7. **Register the mirror.** Add a `mirror` record to the page's `web/pages/<page>.json`: both heads,
   and every file the two share with a note saying what the dependency is.
   A page whose React head landed earlier behind `spa: false` already has one
   under `staged`: the flip moves it to `mirrors` and adds `legacy_route` and
   `flipped`. A risky page whose PR leaves it `spa: false` (D27) adds the
   `staged` entry itself.
   `heads.jinja` lists the template first, then every page script and
   stylesheet only the Jinja head loads (`filter_toolbar.js`, a page's own
   `admin_x.js` or `admin_x.css`), so editing one of those hands you the notice
   too. `tests/test_frontend_mirrors.py` fails the PR if the entry is missing or
   a script or stylesheet the template loads is unlisted. A new
   page with no Jinja twin skips this and declares `"legacy": false` instead.

## `IndexPage`: sections and facets

`IndexPage` has two modes, chosen by its props (a discriminated union):

- **Single list** — `query`, `search?`, `filter?`, `primaryAction?`,
  `cards?`, `body`. One table under the page header; `/me/issues`
  is the example. The toolbar reads search, then
  `filter` (e.g. an `ExclusiveFacetFilter`), then a right-aligned group
  holding the view switch and the primary action — the legacy toolbars'
  `space-between` layout. `cards` (`{ card: (row) => ReactNode,
  storageKey? }`) adds a table/cards icon toggle (the design system's
  `ToggleGroup`): in cards mode each row becomes a card in a fluid grid (`auto-fill`, 280px minimum track) with
  `body.rowActions` in its footer, and the loading/empty/failed states render
  as a plain message. The choice is kept per viewer in `localStorage` under
  `agnes.indexView:<storageKey>` when a key is given. `cards.defaultView`
  (`'table'` unless set) is the view shown until the viewer picks one — a
  page whose legacy twin was a card grid opens on `'cards'`.
  A card that opens a record renders `IndexCardLink` (`href`, `title`,
  `description?`, `detail?`) and the body sets `onRowActivate` to the same
  URL: the link spans the card and reads as card text, so a click anywhere on
  the card opens the record. A hand-written `<a>` in a card picks up the SPA's
  primary link color and underline instead (`/documentation`, `/admin/studio`).
  `body.rowClassName(row)` adds classes to that record's `<tr>` or card
  `<article>` (a revoked or expired record's tint), alongside the pattern's
  own. `/admin/studio/suggestions` is the example.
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

`Facet` models the legacy toolbar's basic multi-select only. Its
search-spanning and toggle modes are not there yet; the first page that needs
one extends `Facet` (the ladder in `.claude/rules/frontend-patterns.md` →
*When nothing fits*).

An **exclusive** facet — single-choice, always one value selected, no way to
clear it, modeled on the ARIA APG automatic-activation Tabs pattern rather
than the multi-select menu above — is `ExclusiveFacet`/`ExclusiveFacetFilter`
in `web/src/patterns/facets.ts` / `FacetFilter.tsx`. It renders a `tablist` of
status tabs (roving `tabIndex`, arrow-key + Home/End navigation), takes an
optional `controls` prop to point a shared `aria-controls` at a single
tabpanel-like target and is safe to omit when the page has nothing single to
point at (e.g. an `IndexBody` table, which exposes no `id` to attach to). Its
pilot, `/admin/studio/suggestions`, is built and tested as
`web/src/routes/admin/studio/suggestions.tsx` but ships `spa: false`: the
legacy Jinja page keeps serving that path until a follow-up flips it.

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
the `route` records are read once at import.

### Links under client navigation

With `spa_client_navigation` on, a click on any same-origin `<a>` to a route the
shell serves moves through the client router (`web/src/clientLinks.ts`, one
`click` listener on `window`), so a plain `<a>` in a pattern or a feature does
not reload the document. It leaves alone a click a handler already took
(`defaultPrevented`), a modified or middle click, `download`, a `target` other
than `_self`, another origin, a hash on the current page and any path
`leavesShell` hands to the server (`/api`, `/static`, `/apps/`, the server-only
routes). `AppLink` still does the same for a link a component renders itself.

### A 401 under client navigation

With `spa_client_navigation` on, a `401` from any request sends a signed-in
reader to `/login?next=<page>` (`web/src/api/sessionExpiry.ts`, armed in
`main.tsx`). Every `createApiClient` carries the middleware, and a request
outside the client goes through `sessionFetch`; ESLint refuses a bare `fetch`
in `web/src`. A request that carries its own `Authorization` header is left
alone: its 401 is about that credential, not the session. A WebSocket handshake
refused for auth reaches the browser without its status, so it is caught only
where the socket first asks for its ticket or URL over HTTP.

### Client-navigation smoke

`web/gates/client-navigation.nav.ts` proves `spa_client_navigation` once per
page archetype (list, detail with id, admin, settings or sub-section,
query-param deep link, full-screen app): a cold deep link, a section crossing
with back/forward and no document reload, a 401 that goes to `/login?next=`
and back, the 403 state for a member (through view-as) and the 404 state for an
unknown id and an unknown path. Every case runs with the switch on and then
off; a case that cannot apply with the switch off is skipped with its reason.
It flips the switch on the server, so it runs on its own after the gates, never
next to them:

```bash
web/gates/serve.sh start && pnpm --dir web gates:nav; web/gates/serve.sh stop
```

A page whose shape fits none of these archetypes gets an entry in `ARCHETYPES`;
a page that fits one is covered by it and by the per-page gates.

### Patterns Storybook

Every module in `web/src/patterns/` has a sibling `<Module>.stories.tsx`.
`pnpm --dir web storybook` serves them on :6006; the `main` build is published
at <https://agnes-patterns.vercel.app> by `.github/workflows/storybook-deploy.yml`
for anyone without a checkout, designers and PMs included. The preview renders
each story inside the same `#agnes-spa` shell and legacy `--ds-*` sheets the
SPA shell loads, with a toolbar for the `data-theme` values.

`web/src/patterns/stories-coverage.test.ts` fails `pnpm check` when a pattern
module ships without a story, and the `web` CI job runs `pnpm build-storybook`,
so a story that no longer compiles against a changed pattern fails the pull
request. Fixtures in `web/src/patterns/fixtures/` are invented and generic: the
page is public.

## Pilot scorecard

What each flipped page cost, so the decision gates in the frontend plan are
decided on measured numbers rather than estimates.

| Gate | Page | Calendar days / PRs | Review rounds / findings | Tests added | axe (React vs. legacy) | SPA entry gzip |
|---|---|---|---|---|---|---|
| **Decision gate #2** | `/admin/data-packages/{package_id}` | Built 2026-09-25, merged 2026-09-28 (a weekend between), 1 PR (#2942) for Tasks 5–8, stacked on 2 prerequisite PRs (#2940 param routes + structural gate, #2938 `IndexPage` archetype) | 1 local `/agnes-review` round before the PR opened: 0 blocking, 1 non-blocking (a Postgres happy-path test, added), 1 nit (inherited, no action); then 4 Devin rounds, 11 findings (4 flagged as bugs). Prerequisites: #2940 3 rounds / 12, #2938 2 / 4 | 58 Vitest `it` + 18 pytest functions at merge, counted as the diff over the two prerequisite PRs merged | 5 vs. 5, the same rules on the same elements | `main` 45.13 kB + shared styles chunk 70.97 kB; the page's own lazy chunk 3.31 kB |
| **Decision gate #2** | `/admin/data-packages` | 2 calendar days (2026-09-28–29), 1 PR (#3025) for Tasks 8–9 (route + flip), stacked on the same 2 prerequisite PRs plus `FacetFilter`/`IndexSection` (#3011), the overview API/columns module (#3013) and the section tab strip (#3019) | 1 Devin round, 2 findings (1 flagged as a bug, fixed in the next commit). Prerequisites: #3011 3 rounds / 11, #3013 1 / 2, #3019 1 / 1 | 16 Vitest `it` (route test) + 1 Playwright gate spec (`data-packages-filters.spec.ts`, filtered/nothing-found states); ~87 existing pytest assertions re-pointed to `/_legacy/admin/data-packages` | 12 vs. 12, the same rules on the same elements (baseline re-keyed by the React shell's DOM, not regressed) | `main` 44.98 kB + shared styles chunk 70.97 kB; the page's own lazy chunk 2.88 kB |
| **Decision gate #4** | `/admin/mcp-sources` | Built in one agent session, 2026-09-29 (~50 min to a green fast lane), 1 PR plus a typed-API prerequisite commit in the same PR | #3074, merged 2026-09-30: **1 round / 2 findings**, both fixed in that round (a second toggle click could not reverse the first until the list refetch landed; the tool count fetched the whole tool registry). Under the > 2 rounds / ≥ 6 findings fail line, so #4 holds | 12 Vitest `it` (route test); 2 existing pytest assertions re-pointed to `/_legacy/admin/mcp-sources`; structural parity, a11y (incl. legacy-twin) and advisory pixel-parity gates all green with one stale allowlist entry (`.btn-primary`, no longer present now that the primary action renders via the DS `Button`) removed | 10 vs. 10 on `/admin/mcp-sources` (the header-cell contrast findings this page already carried), 0 new violations vs. `/_legacy/admin/mcp-sources` | shared chunks unchanged (`main` 45.08 kB, `styles` 70.04 kB, `patterns` 31.55 kB); the page's own lazy chunk 2.07 kB. No new pattern was added — the whole page composes from `IndexPage`/`ConfirmAction`, and its one header tooltip is `Column.headTitle`, an existing `IndexBody` prop, not a new element. |
| Wave page (not a gate measurement) | `/admin/store/lint` | Built in one agent session, 2026-09-30, 1 PR | Not yet reviewed at merge time — not a #2/#4 gate condition | 14 Vitest `it` (route test); 2 existing pytest assertions re-pointed to `/_legacy/admin/store/lint` | Structural parity and both a11y gates (per-page WCAG and legacy-twin comparison) green with no allowlist growth — the new column captions use `--ds-text-secondary` (`lint-th`) so they clear AA contrast instead of being allowlisted | `main` 45.15 + `styles` 70.04 + `patterns` 31.57 + own chunk 1.71 = **148.47 kB gzip**, ~1.5 kB under the 150 KB guard. No new pattern was added — the whole page composes from `IndexPage` alone, flattening the legacy per-entity cards into one row per finding (an Entity column carries the name+type an `IndexSection` grouping would have needed a new, open-ended shape for); the toolbar (Audit now / Show-Hide dismissed / last-run line) uses `PageHeader`'s existing `actions` slot, since none of those controls fit `primaryAction`'s `{label, onClick\|href}` shape. `GET /lint-findings` gained `entity_name`/`entity_type` on each finding (additive) so the flattened row never needs a second lookup. Three structural-gate findings needed fixes rather than masks: (1) the legacy back-link's flat `&larr; Submissions` text was split into a nested `aria-hidden` arrow span (matching `PageHeader`'s own `.page-header__back` convention) so both twins split the same way; (2) the legacy "Show/Hide dismissed" control moved from a self-referencing `<a href="?...">` to a `<button>` with the same `location.search` reload, since a relative query-string href can never match across the `/admin/...`/`/_legacy/admin/...` shells; (3) the React table prints column captions (Entity / Severity / Finding / Actions) the legacy card layout never had — a blank header row read as broken in review — so the structure gate masks `.data-table thead` for this page (`web/gates/pages.json`, with a reason), the one record the twins differ on by design. A page-wide fix also landed: `.page-header--plain` is `display: block`, so its `actions` slot now gets a 16px top margin (`patterns.css`) instead of butting against the subtitle. |
| Pilot flip (not a gate measurement) | `/admin/knowledge-digests` | Built as the Plan C pilot (#2777 stack, merged 2026-09-25) and left `spa: false`; flipped 2026-09-30 in one small PR | Not yet reviewed at merge time | No new Vitest `it`; 3 existing pytest assertions re-pointed to `/_legacy/admin/knowledge-digests`, and the mirror test now asserts the canonical path serves the shell | Structural parity and both a11y gates green with no allowlist growth. One fix was needed: the Sources header's tooltip moved from a nested `<span title>` to `Column.headTitle` on the `<th>`, as the Jinja twin has it, so the header's existing contrast finding lands on the same element in both twins | shared chunks unchanged (`main` 45.26 kB, `styles` 70.04 kB, `patterns` 37.23 kB); the page's own lazy chunk 3.32 kB |
| Flip (not a gate measurement) | `/admin/agents` | Built earlier and left `spa: false`; flipped 2026-10-06 in one PR together with the back-link fix on `/connections/{source_id}` | Not yet reviewed at merge time | No new Vitest `it` for the page; 13 existing pytest requests re-pointed to `/_legacy/admin/agents`, plus 2 new ones (the canonical path serves the shell, a non-admin is refused it) | Structural parity and both a11y gates green with no allowlist growth. Two fixes, one mask: the role line and the owner's email/id now render as their own block lines, as the legacy `display: block` puts them; the status and owner chips are masked (`.adm-ag-pill`, `[data-slot="badge"]`, with a reason in `web/gates/pages.json`) because a design-system `Badge` lays out as its own line while the legacy pill sits inline beside the name. Known cosmetic gaps, not regressions in function: the deep-linked row is scrolled to but not tinted, and the legacy name-cell glyph is not drawn | shared chunks unchanged; no new pattern was added |
| Flip (not a gate measurement) | `/admin/mcp-tools/{tool_id}/grants` | Built earlier and left `spa: false`; flipped 2026-10-06 in one PR together with `/connections/{source_id}`, stacked on the `/admin/agents` flip | Not yet reviewed at merge time | No new Vitest `it`; 2 new pytest functions (the canonical path serves the shell, a non-admin is refused it). A gate seed (`web/gates/seed/mcp-tool.ts`) gives both twins a real tool | Structural parity and both a11y gates green with no allowlist growth. One fix: the header title now carries the tool's name, as the legacy hero does. The redesigned tool card, the origin chips (a `Badge` on its own line against an inline legacy chip), the legacy back-link arrow and the React table header are masked, with a reason in `web/gates/pages.json`. The structure gate now reads a design-system checkbox (`role="checkbox"`) as `field[checkbox]`, as it reads the legacy native one | shared chunks unchanged; no new pattern was added |
| Flip (not a gate measurement) | `/connections/{source_id}` | Built earlier and left `spa: false`; back link fixed in the `/admin/agents` flip PR, flipped 2026-10-06 in the same PR as the tool grants page | Not yet reviewed at merge time | 2 new pytest functions (the canonical path serves the shell, an unreachable source is a 404); 4 pytest requests re-pointed to `/_legacy/connections/...`, plus the Postgres endpoint smoke; a role-parity seed for the `mcp_source` entity. A gate seed (`web/gates/seed/mcp-connection.ts`) is also pinned instance-wide, since a shared source is granted to Everyone | Structural parity and both a11y gates green with no allowlist growth. Masked, with a reason: the legacy hero meta line (`PageHeader` has no meta slot; the same facts are in the Facts section), the side-column titles (uppercased by legacy CSS, untitled Facts in React) and the React table header | shared chunks unchanged; no new pattern was added |
| Wave page (not a gate measurement) | `/me/connections` | Built and flipped in one agent session, 2026-10-06, 1 PR | Not yet reviewed at merge time | 12 Vitest `it` (route test); pytest requests re-pointed to `/_legacy/me/connections`, plus API tests for the new `GET /api/me/connections`, a shell test and the Postgres endpoint smoke | Structure and a11y gates not run locally; `web/gates/pages.json` keeps `masks: []` for the page | shared chunks unchanged; no new pattern was added |
| Flip (not a gate measurement) | `/agents` | Built and left `spa: false` (staged), flipped 2026-10-12 in the PR that retires `/agents/schedules`; the builder moved to `/agents/build` and stays on Jinja | Not yet reviewed at merge time | 15 pytest requests re-pointed to `/_legacy/agents` (list, cards, chat-access notice, attention notice and tab), 20 kept on `/agents/build` (builder sections, limits, pickers); the rail badge tests now run against the shell at `/agents`; 3 new pytest functions (the shell, the flag guard on both twins, a builder link redirecting to `/agents/build`) and the vacuous list check made real against `/_legacy/agents`; the phone long-names check restored against `/_legacy/agents` | Structural parity green with ten masks and a reason in `web/pages/agents.json`: the page is a redesign, so only the title is compared. One fix: `tour.js` treated `/_legacy/agents` as another page and navigated to `/agents`. `/agents/schedules` (now a redirect) and `/agents/build` (bounces to `/agents` without an agent) are skipped with reasons. Both a11y gates red on a colour pair from the theme lower in the stack (`#2563eb` on `#e9effd`, 4.48:1) on `.app-avatar` and the DS secondary button; no allowlist entry added | not measured; no new pattern was added |

The number includes building `DetailPage` once. The next single-record page
composes it instead of building it, so it should cost less.

Rounds and findings are counted the same way for every PR in the table and in
the baseline below. A round is a Devin review with at least one inline comment
that a later commit followed. A finding is a top-level inline review comment
from Devin or from a reviewer other than the author. No PR here or in the
baseline had a comment from a human reviewer, so every finding is Devin's. The
index page's plan PR (#3010, docs only) took 5 rounds and 18 findings and is
not counted as page cost.

### Gates #2 and #4 on the second page (2026-09-29)

**Baseline for #4.** The last 20 PRs merged to `main` that touch `app/web/`,
SPA branches (`claude/spa-*`) excluded, taken from
`git log --first-parent origin/main -- app/web/` (#2883 through #3027):
median **2 rounds** and **5.5 findings** per PR, 2.5 of them flagged as bugs.

**Agent time for #2 is an estimate from commit timestamps** (author dates,
UTC). Commits show when work was saved, not when it started, and the gaps
between them include waiting on Devin and CI. Each figure is therefore an
upper bound on active time from the first commit on, and it misses any work
done before that commit.

- `/admin/data-packages/{package_id}` (#2940, #2938, #2942): about 5 h on
  2026-09-25 (17:55–23:02) and at most 5 h of review rounds on 2026-09-28
  (11:54–16:50). That is ≤ 10 h over two working days, four calendar days
  with the weekend.
- `/admin/data-packages` (#3011, #3013, #3019, #3025): about 4 h on
  2026-09-28 (16:51–20:47) and 1.5 h of review fixes on 2026-09-29
  (04:49–05:12, 06:42–07:58). That is about 5.5 h of work inside 15 h of
  wall-clock time. The table's "2 calendar days" come from crossing midnight,
  not from two days of work.

Against the baseline, the index page's flip and its two smaller prerequisites
sit below the median: #3025 1 round / 2 findings, #3013 1 / 2, #3019 1 / 1.
The PRs that build a new shared piece sit above it: #2942 4 / 11 (builds
`DetailPage`), #2940 3 / 12 (parameter routes + structural gate), #3011
3 / 11 (`IndexSection`, `FacetFilter`). #2938 sits at it, 2 / 4. Every page PR
adds tests; the Jinja pages ship none.

**Proposed reading, for the team to confirm.** Go on #2: the index page,
which reused `IndexPage` and added two patterns, landed in about 5.5 h of
agent time including review, under the 1-agent-day bound. The detail page's
≤ 10 h includes one-off pipeline work (parameter routes, the structural gate,
`DetailPage`) that later pages do not repeat. Go on #4 with a condition: page
PRs are below the Jinja median and pattern-building PRs are above it, so #4 is
re-read on the next page that adds no new pattern, and that PR above 2 rounds
or 5.5 findings would be a fail.

**The condition, measured.** The next page that adds no new pattern,
`/admin/mcp-sources` (#3074), took 1 round and 2 findings, the same as the
earlier page PRs and below the Jinja median of 2 rounds and 5.5 findings. #4
holds on that reading.

Gate #3 is still incomplete for two reasons. `@keboola/validate-ui` scores
runtime health 0 on both twins because its overlay check matches the raw HTML,
`<script>` bodies included, rather than the rendered text — a bug in the tool
(`keboola/ui`), not in Agnes; with the check fixed locally both twins score 100. The archetypes do not yet render `@keboola/design` React
components, which is being done separately.

## Design-system components inside archetypes

The archetypes in `web/src/patterns/` render real `@keboola/design` React
components where a family's gates allow it, so a route composed from an
archetype (`IndexPage`, `DetailPage`, `FormPage`, `ProseView`,
`SettingsOverview`, `SettingsArea`) never has to choose the design system's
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
- **`FacetFilter`**'s entire button/menu/chip vocabulary is untouched — it
  keeps the dense pill chrome and bespoke submenu-positioning math of the
  Jinja filter toolbar; DS `Button` has no equivalent density token, so
  swapping would fight the library rather than use it. The pattern ships
  those `.fbar-*` rules itself in `patterns.css`, so a flipped page renders
  the toolbar, menu, category popovers and chips without a `stylesheets`
  entry for `css/filter_toolbar.css`.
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

**`FormPage` stays out of the barrel (2026-09-30, #3131).** Re-exporting it
from `web/src/patterns/index.ts` pulled the DS form runtime (TanStack Form,
the field bindings, `Select`) into `patterns-*.js`, which grew from 43.35 to
89.74 kB gzip for every flipped page, whether or not it has a form. The
`@keboola/design` dist is split per component, so importing `FormPage` from
its own module keeps that cost in the importing route's chunk: after the
change `patterns-*.js` is 46.23 kB, `main` 45.88 kB, and `/me/memory-mining`
pays 32.32 kB in its own lazy chunk plus a 14.50 kB `Select` chunk. The
archetype guard accepts `patterns/FormPage` for that reason. Note that the
`main` + `styles` + `patterns` baseline on `main` was already ~159 kB gzip
before this change (`patterns-*.js` at 43.35 kB, not the 31.55 kB above), so
the 150 KB guard is exceeded independently of `FormPage` and the figures above
are out of date.

**`CollapsibleList` — what `<details>` would have done (2026-10-08, #3131).**
`ProseView` cannot fold anything away, so a list that should (release notes,
a long history, a plugin's command list) is `CollapsibleList` inside a section
body. It takes `label` (the list's accessible name), `items` (`id`,
`summary`, optional `detail`) and `initialCount` (default 5). Only the first
`initialCount` items render; a "Show N more" button, with `aria-expanded` and
`aria-controls` on the list, reveals the rest and moves focus to the first
revealed item, and "Show fewer" folds them again. An item with `detail` has a
disclosure button built on the DS `Collapsible`, which carries `aria-expanded`
and `aria-controls` itself; the summary stays on one line and ends in an
ellipsis. An item without `detail` is plain text, indented to line up with
the expandable ones. A hidden item is not in the DOM, so the browser's
find-in-page does not see it — a list a reader must search belongs on an
`IndexPage`.

**`EditableRows` and `useFormSections` — a detail page that edits (2026-10-08, #3131).**
A detail page whose record carries a short form (rotate a secret, enter an
OAuth client) and a table edited row by row (the tools an MCP server offers,
each with a mode, an exposed name and a schedule) composes both inside
`DetailPage` sections. `useFormSections()` from `patterns/FormPage` returns
`body(section, recordKey)`, the same form a `FormPage` section renders, without
its card and keyed by the record so a route reused for another record starts
over, `guard`, the one leave warning for every form it rendered, and
`onDirtyChange(id, dirty)` for another editor on the page; pass `guard` as the
archetype's children. `EditableRows` from the barrel takes `rows`,
`rowKey`, `rowLabel` (named in every cell's accessible label), a `describe`
column, `columns` of kind `choice` (a DS `ToggleGroup`) or `text` (a DS
`TextInput`), `initial(row)` and `onSubmit(entries)`. A cell whose
`enabledWhen` is false is disabled, blank, never validated and sent as an
empty string. Edits live until `rows` changes, so a successful save keeps them
on screen until the refetched rows arrive, and another record's rows start
clean; pass the query's array, not one rebuilt on every render. Its
`onDirtyChange` joins the table to the page's leave warning. A text column's
`validate(value, values, all)` sees every row, so a duplicate name across rows
is caught before saving; the first Save shows each error under its cell and a
count above the button, and later edits re-validate live. A rejected
`onSubmit` keeps the edits and shows the error's message. A whole-record
settings edit still belongs on its own `FormPage`; an inline copy of it inside
a detail page is the duplicate this pattern is not for.

**`ProseView` stays out of the barrel (2026-10-07, #3131).** Same reason: it
carries `react-markdown` and `remark-gfm` through the DS `Markdown`, which a
page without a document must not download. The archetype guard accepts
`patterns/ProseView`.

**`ProseView` and untrusted Markdown.** The DS `Markdown` is `react-markdown`
v10 with `remark-gfm`, no `rehype-raw` and the default URL transform: raw
`<script>`, `<iframe>` and event-handler HTML render as escaped text, and
`javascript:`, `vbscript:` and `data:` URLs (also entity-encoded) lose their
`href`/`src`. `ProseView.test.tsx` pins that. A page that needs raw HTML in
its document therefore cannot use the pattern; that is a pattern decision, not
a reason to add a second sanitizer. Headings get their ids from the ATX lines
of the source (`patterns/prose.ts`, the same slugging as the server's
`app/documentation.py`), and callouts rely on the `> [!NOTE]` convention.

**`ProseBlock` — the same renderer without the page (2026-10-08, #3131).** A
Markdown block that is one part of a page rather than the whole of it (a
plugin README in a `DetailPage` section, a description in a card) renders
through `ProseBlock` from `patterns/ProseView`: the component `ProseView`
renders its body with, so headings, callouts, steps, code blocks and the
untrusted-Markdown guarantees above are identical, and there is still one
sanitiser. It takes `source`, and optionally `layout` and `toc` (off by
default); it draws no header, nav or footer. Inside a section card its first
and last blocks lose their outer margin so the text lines up with the card
header. Headings render exactly as in `ProseView`: a Markdown `#` becomes an
`h2` (the page title is the only `h1`), `##`–`###` keep their level and
`####`–`######` become `h4`. Ids come from the heading text, so two blocks on
one page that share a heading text share its id; give each block distinct
headings, or none.

## Spacing and frames

A page built from the archetypes needs no spacing of its own. When one looks
off — a box drawn inside a box, a one-line empty state 180 px tall, a link in
the browser's default blue — the fault is in `web/src/patterns/`, and the fix
goes there so every page gets it at once. What the patterns already guarantee:

| You write | You get |
|---|---|
| `IndexBody` as a `SectionCard` / `DetailSection` body (`data-table` or `ds-table`) | The table bleeds to the card's edges: no border, no radius, no inset; cell padding lines up with the card header. Do not wrap it in a `div`, or the bleed does not apply. |
| `StateView` anywhere | One layer of padding, left-aligned. Inside a card or a table row it drops its own frame and becomes a line of text; `blocked` and `failed` keep their tone as a tinted line with a coloured left edge. |
| An `Alert` (from `@keboola/design`) in a card body | No frame of its own: a tinted line with a coloured left edge in the alert's tone, like a `blocked` / `failed` `StateView`. |
| Several `<p>` / lists in a card body | 8 px between them. |
| A plain `<a href>` without a class | The primary colour, underlined. |

Do not patch around a pattern with `tw:` margins, paddings or gaps in a
feature or route file: the next page copies the patch, not the fix. The
evidence of how often that has happened is `tw:m-0` in 31 files.

`web/gates/layout.spec.ts` (`pnpm --dir web gates:layout`) renders every
`spa: true` page and fails on three defects, each measured in the browser
rather than read from the source:

- **`ua-link`** — a visible link inside `#agnes-spa` painted in the browser's
  default link colour.
- **`nested-frame`** — a bordered box at least 240 × 48 px holding text,
  inside another such box (code blocks are not counted as boxes).
- **`stacked-padding`** — the first line of text in a bordered box, in
  reading order, sits more than 40 px from its top or left edge, the
  signature of two padded layers.

It runs as part of `pnpm gates` in CI (`frontend-gates.yml`). It has no
allowlist: a finding is fixed in the pattern, or the pattern grows the
variant the page needs.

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
- **Stale generated API types fail CI**: `git diff --exit-code --
  src/api/schema.d.ts` runs in the `web` job. The route tree is not committed,
  so it cannot be stale.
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
- **A legacy rule styling bare form controls must not paint a DS
  component's internals.** Every `@keboola/design` component puts
  `.tailwindcss-preflight` on its own root; exclude `.tailwindcss-preflight *`
  inside `:where(...)` so the rule keeps its specificity, as `paper-skin.css`'s
  input rules do.
- **`SearchInput`'s root wrapper has no intrinsic width.** It sizes to
  content unless given one via its own `className` prop (`IndexSection.tsx`,
  `IndexPage.tsx`) — do not reach for a legacy descendant selector to widen
  it; scope any legacy CSS meant for the old bare `<input>` markup to a direct
  child combinator (`.fbar__search > input`), since `SearchInput` nests its
  input one level deeper and a plain descendant selector also matches (and
  fights) its internals.

## Mirrors: a flipped page has two heads until its template is deleted

Flipping a page does not delete the Jinja one. Until its template is removed,
the page is rendered two ways from one set of shared assets — the page CSS, the
legacy JS modules that bind to its DOM, and the `:root` design tokens. The
pilot shipped defects from exactly that shape: row-action buttons that stacked
because only one head kept the wrapper markup, a missing pinned-column shadow
because the React mount never registered with `table_scroll_cue.js`, and a
filter input that lost its border because a design-system token shadowed a
legacy `:root` name (see *Gotchas*).

A page in that state carries a `mirror` record in its `web/pages/` file: both
heads, and each shared file with a note saying what the dependency is. A
`staged` record marks a page one step earlier: the React head is built and
merged, its `route` record still says `spa: false`, so users see Jinja and no gate compares the two. Those
pages have two heads just the same, and an edit to one that skips the other is
found only when the page flips and the structural parity gate fails on drift
nobody remembers making. A staged record has the same `heads` and `shared` shape
and no `legacy_route`, because nothing is served at `/_legacy<path>` yet. The shared files are
**page-level** only: the page's own CSS and legacy JS, and every stylesheet its
`route` record declares. Assets every page inherits — the
design-system tokens, `base_ds.html`, the SPA shell and the global JS it loads
— are not listed per page: a change there touches every page on both heads,
and is verified by running the gates across all of them, not by the notice.
Two things read these records:

- `scripts/frontend_mirror_notice.py`, a `PostToolUse` hook in
  `.claude/settings.json`, hands the agent the twin as additional context when
  it edits any file a record names, `staged` included — there it says the
  React head is not live yet. Advisory — it never blocks. Run it by hand with
  a path to see the same notice on stderr.
- `tests/test_frontend_mirrors.py` keeps them in step with the `route` and
  `gate` records and the served `/_legacy` routes, and fails when a
  `spa: false` route has no `staged` record.

**Building a React head behind `spa: false` adds a `staged` record** and sets
`status` to `staged`. **Flipping a page turns it into a `mirror` record**, or adds
one, and sets `status` to `flipped` (step 7 of *Adding
a page*). **Deleting the Jinja template removes it**, in the same commit (see *Deleting a Jinja twin* below) — and `scripts/spa_status_table.py`
prints the migration's burn-down list from the `status` records. A React page that never had a Jinja head is not a
mirror: give its `route` record `"legacy": false` instead.

### Deleting a Jinja twin

A twin is deleted in one PR, page by page or in a batch, once the React page has
been the one users see for a release. The PR does all of this, because each
item is something a guard or a stale assertion would otherwise keep alive:

1. **Check the shell covers the handler.** `app/web/spa.py` already carries the
   guard, `admin`/`access` check and `entity` lookup from the page's
   `route` record. Read the Jinja handler once more: a redirect,
   a 404 or a gate it has that the entry does not declare is ported into the
   record (or `GUARDS` / `ACCESS` / `ENTITIES`) first, and the PR body says so.
2. **Delete the Jinja side.** The template, the `@router.get` handlers for the
   canonical path and for `f"{LEGACY_MIRROR_PREFIX}<path>"`, any helper only
   those handlers called, and the page-only script or stylesheet once a
   `git grep` finds no other reader. A stylesheet the React route links through
   `stylesheets` stays; so does anything shared (`filter_toolbar.js`,
   `ds_dropdown.*`).
3. **Drop the registrations.** Remove the `GET /_legacy<path>` rows from
   `src/audit_posture.py` (the canonical row stays while the shell route is
   audited through it), set `"legacy": false` in its `route` record, and
   delete its `mirror` record. `tests/test_frontend_mirrors.py`
   fails if a `legacy: false` route still serves a `/_legacy` path or still has
   a `mirror` record.
4. **Re-aim the tests.** A test that asserted Jinja HTML or requested
   `/_legacy<path>` is deleted when the behavior is also covered through the
   API, and rewritten against the API when it is not. Keep three tests per page:
   the canonical path serves the shell (`id="agnes-spa"`), a user without access
   is refused, and a missing entity answers 404. Take the page's pair out of
   `tests/test_legacy_mirror_chrome.py`, its seeds out of
   `tests/test_spa_role_parity.py` only when nothing else uses them, and any
   allowlist entry that named the template.
5. **Clean the gates.** Keep the page's `gate` record: the a11y gate
   and the parity selftest still run on it. Delete the `masks` and `reason`
   that existed only because the two heads differed, and any spec that compared
   the React page with `/_legacy`.
6. **Leave history alone.** Released changelog entries, `docs/superpowers/` and
   `.test_durations` keep their old names.

Check with a `git grep` for each template name and for `_legacy<path>`: the only
hits left are the history in item 6.

## Building a new feature while the migration is running

The migration takes long enough that ordinary product work happens inside it.
Without a rule, each feature becomes an argument about which stack it belongs
in, and the migration order ends up set by the feature backlog.

| The work | Build it | Its gate |
|---|---|---|
| A brand-new page | React. `"spa": true, "legacy": false` — no `/_legacy` twin, no mirror entry, one head; one archetype, slots from `web/src/patterns/README.md` | the parity gate's **selftest** (it must render identically twice), the a11y gate, `tests/test_design_system_contract.py` on its CSS, vitest tests. Only the *legacy* comparisons are skipped — they diff a React head against a Jinja one, and this page has no Jinja head |
| A change to an already-flipped page | Both heads, one change | structural parity + a11y twin audit + the mirror notice |
| A change to a page whose React head is built but not flipped (`spa: false`, listed under `staged`) | Both heads, one change — Jinja is what users see, the React head is what they see after the flip. Leaving the React head behind is allowed only when the PR body says so | the mirror notice and the React head's vitest tests; structural parity only once the page flips, which is why the drift has to be closed in the PR that makes it |
| A change to a page still on Jinja, with no React head | Jinja, unchanged recipe. It does **not** trigger that page's migration | the gates a Jinja page already has |
| A feature that really wants the React head first | Flip the page as its own PR, then build the feature on top | the flip carries the parity gates; the feature carries the new-page gates |

Two rules make the table hold:

- **Add no new legacy contract.** New work does not add a global file under
  `app/web/static/css/` or `app/web/static/js/` that a future React head would
  have to mirror. New styling belongs in the React feature or the design
  system; new behaviour belongs in the component. Every mirror defect so far
  came from a shared file of exactly that kind.
- **Type new endpoints on the first commit** (`response_model` + the typing
  ratchet), so a new page never owes an API migration later.

Migration order lives in the roadmap
([`superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`](superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md)
§16) and in the tracking issues (#3131 for the missing patterns, #3132 for the
pages that compose from today's patterns), not in whoever files the next
request. Pulling a page forward is a decision recorded there, not a side effect
of a feature PR.
