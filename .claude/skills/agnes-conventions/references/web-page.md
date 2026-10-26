# Playbook: web pages

A new page is React. Jinja is only for changing a page that has no React head
yet. Before planning either, read `web/src/patterns/README.md` (the pattern
catalogue), then `.claude/rules/frontend-patterns.md` and
`.claude/rules/frontend-decisions.md`: those rules load on their own only once a
file under `web/` is edited, which is after the layout is decided. They win
over generic Keboola UI skills that suggest importing `@keboola/design`
components straight into a page. For any UI change also follow `ui.md` (the UI
work procedure).

## New page (React, web/)

- **Pick the page type first.** A route file under `web/src/routes/` is data
  hooks plus exactly one archetype from `web/src/patterns/`: `IndexPage`
  (a list), `DetailPage` (one record), `FormPage` (settings or edit,
  `patterns/FormPage`), `ProseView` (one Markdown document,
  `patterns/ProseView`), `SettingsOverview`/`SettingsArea` (a large settings
  surface, their own files). Never hand-built layout and never a
  `@keboola/design` component imported into the route
  (`.claude/rules/frontend-patterns.md`, enforced by
  `web/src/patterns/archetype-guard.test.ts`).
- **Fill the slots from the catalogue.** Filters, tables, facts, menus,
  dialogs, notices and empty states each have a pattern; a list's filters are
  only the shared filter patterns. A missing element follows the ladder in
  `.claude/rules/frontend-patterns.md` → *When nothing fits* (use, compose,
  extend, then ask), never a one-off component next to the route.
- **A new list page is one `IndexPage` in single-list mode** with `viewsModel`
  (tabs, places, saved views), a structured `display` (layout, grouping,
  ordering, fields), quiet `rowActions` `{ quick, menu }`, and an `aside` for
  the details panel. Kinds that share columns are one table grouped by kind,
  not one section each. A feature never builds its own frame, toolbar, drawer,
  dialog chrome or name cell, and never imports `Modal`, `Sheet`,
  `AlertModal` or `FullScreenModal` from `@keboola/design`; a need the pattern
  lacks extends the pattern in the same PR (D31 in
  `.claude/rules/frontend-decisions.md`, guarded by
  `patterns/index-exceptions-guard.test.ts` and
  `patterns/modal-imports-guard.test.ts`).
- **Route record.** `web/pages/<page>.json` with `"spa": true`,
  `"legacy": false` (no twin, no mirror entry) and no page stylesheet
  (decision D17). App pages sit on the white sheet by default (decision D18).
- Page-specific parts (columns, API calls) live under
  `web/src/features/<page>/`, built from the patterns and `@keboola/design`
  components, never native `<button>`/`<select>`/`<table>` or a `.css`
  import (ESLint + `web/src/design-system-baseline.test.ts`). Reference
  pages: `routes/me/issues.tsx` (list), `routes/catalog/p/$slug.tsx`
  (detail), `routes/admin/datasource-credentials.tsx` (form). The older
  `web/src/features/knowledge-digests/` predates the design-system guard and
  is not the pattern to copy.
- Data goes through `web/src/api/client.ts` (typed by `schema.d.ts`). A route
  without a `response_model` types as `unknown`: add the model server-side
  first, never cast around it.
- The shell (`app/web/spa.py`) owns auth, flags, chrome, CSRF and the bootstrap
  JSON. The React route owns everything inside `#agnes-spa`.
- Full recipe: `docs/frontend-spa.md`.

## Migrating a Jinja page to React

- What must survive the move is the page's behaviour, not its pixels: every
  record and field, action, permission, URL and keyboard path of the legacy
  page (decision D10). The look is meant to change where pages of one kind
  converge, so the page takes the archetype's layout and the catalogue's
  patterns, not a copy of the old markup.
- Pages are built staged (`spa: false`) and flipped in batches (decision D5).
  A flipped page keeps its Jinja twin at `/_legacy<path>` until its template
  is deleted, and the structure, a11y and pixel gates diff the two — land a
  flip only with `frontend-gates` green. The flip also adds a
  `mirror` record in `web/pages/<page>.json` (both heads and every shared file);
  `tests/test_frontend_mirrors.py` fails without it, and a `PostToolUse` hook
  names the twin whenever you edit one of those files.
- A feature on a page still on Jinja stays in Jinja. Rules: `docs/frontend-spa.md`
  → *Building a new feature while the migration is running*.
- Anchors: `app/web/spa.py`, `web/pages/`,
  `web/src/routes/__root.tsx`, `web/src/patterns/`, the `mirror` and `staged`
  records in `web/pages/`, `docs/frontend-spa.md`.

## Changing a page that is still Jinja

No new Jinja page is added (decision D1). The recipe below is how the existing
ones are built, for changes to them.

### Which base

- **Extend `base_page.html`** for a standard page (hero strip + toolbar + body).
  It extends `base_ds.html` and gives you the three-section shell.
- Extend `base_ds.html` directly only for bespoke full-width layout (override
  `{% block layout %}`).
- **Never `base.html`** — legacy. `ds.*` macros are auto-imported
  (the `{% import '_components.html' as ds %}` line in `app/web/templates/base_ds.html`) — no `{% import %}` needed.

### Files

1. `app/web/templates/<page>.html`
2. `app/web/router.py` — a route handler.

### Template skeleton

```html
{% extends "base_page.html" %}
{% block title %}My Page — {{ config.INSTANCE_NAME }}{% endblock %}
{% set page_hero_eyebrow = "Section" %}
{% set page_hero_title = "My Page" %}
{% set page_hero_subtitle = "One line." %}
{% block head_extra %}<style>/* page-local CSS, see rules */</style>{% endblock %}
{% block toolbar %}{{ ds.button('+ Add', variant='primary') }}{% endblock %}
{% block page %}<table class="data-table">…</table>{% endblock %}
{% block scripts %}<script>/* page JS */</script>{% endblock %}
```

Wider shell: `{% block container_modifier %}container--wide{% endblock %}`.

### Route (`app/web/router.py`)

```python
@router.get("/my-page", response_class=HTMLResponse)
async def my_page(request: Request, user: dict = Depends(require_admin),
                  conn: duckdb.DuckDBPyConnection = Depends(_get_db)):
    ctx = _build_context(request, user=user, conn=conn, my_data=...)
    return templates.TemplateResponse(request, "my_page.html", ctx)
```

Real pattern: `app/web/router.py` `admin_users_page`.

### Visual standard

Read `references/design-system.md` before styling anything — tokens
(`--ds-*`), theme switch (`paper` default | `blue` still supported), the
rail chrome (the only layout — topnav was retired in Wave 0, 2026-08),
and the accent vocabularies (brand vs kind vs assistant vs status) are
binding for all UI work.

### CSS rules (enforced by `tests/test_design_system_contract.py`)

Buttons follow decision D23: `ds.button` `variant='primary'` for the one
main action, `'secondary'` for other visible actions, `'ghost'` for Cancel
and quiet controls, `'danger'` for a button that deletes or revokes.

Use canonical classes (`.btn`, `.btn-primary`, `.search-input`, `.data-table`,
`.empty-state`, …). **Banned:** `var(--primary)` → use `var(--ds-primary)`; raw
`#RRGGBB` hex → use `var(--ds-*)`; `.container:has(.X-page)` opt-out → use the
`container--wide`/`--narrow` modifier block; bare `:root{}` in a leaf template
(only base/theme files may); deprecated aliases (`.modal-btn`, `.users-table`,
`.btn-warning`). Page CSS goes in `{% block head_extra %}`, never inline in
the body.

### Steps

1. Create the template (extend `base_page.html`) + the route.
2. Open the page locally; the design-system contract test
   (`tests/test_design_system_contract.py`) reads its template, and the route
   parity sweep (`tests/db_pg/test_get_status_parity_sweep.py`) and the docker
   smoke route sweep (`scripts/smoke_route_sweep.py`) refuse a raw 500 — no
   page test of its own.
3. **Wire an inbound link — a route is not a shipped page.** Pick one:
   admin page → register it in `app/web/admin_nav.py`, the single inventory
   for the `/admin` sidebar (`_admin_tabs.html` / `_admin_nav.html`) — the
   rail itself carries just one plain `Admin` link to `/admin`
   (`app/web/templates/_app_rail.html`), no flyout, no `<details>`, no
   sub-rows; `tests/test_web_admin_nav.py` fails the build if a new
   `require_admin`, template-rendering route has no entry there; per-user
   page → the user dropdown in `_app_rail.html` (`.app-user-menu`); a
   fallback/secondary surface → a contextual link from the page that owns
   the job. Add a Cmd/Ctrl-K entry in `_app_scripts.html` too — three pages have shipped
   URL-only so far, each found by audit rather than by a user.

### Anchors

- bases: `app/web/templates/base_ds.html` (the `ds` import), `app/web/templates/base_page.html`
- real page: `app/web/templates/admin_users.html:1`
- route: `app/web/router.py::admin_users_page`
- contract: `tests/test_design_system_contract.py`
