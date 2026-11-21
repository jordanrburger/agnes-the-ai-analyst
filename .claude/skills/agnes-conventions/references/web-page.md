# Playbook: web pages

Every page is React (D66). Before planning one, read `web/src/patterns/README.md` (the pattern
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
  surface, their own files), `SignInPage` (a page of the way in on the bare
  chrome, `patterns/SignInPage`). Never hand-built layout and never a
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
- **Route record.** `web/pages/<page>.json` with `"spa": true` and no page
  stylesheet (decision D17). App pages sit on the white sheet by default (decision D18).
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

## The SPA document

There is no Jinja page to change or extend. `spa_document.html` (app and admin
chrome) and `spa_document_bare.html` (sign-in pages) are the only page
documents, rendered by the catch-all in `app/web/spa.py`; their partials under
`app/web/templates/` carry no page copy. The only other template is
`data_app_waking.html`, the data-app proxy's holding page. The `--ds-*` tokens in
`app/web/static/css/design-tokens.css` stay because React reads them, and
`tests/test_design_system_contract.py` still guards the stylesheets the
document loads.
