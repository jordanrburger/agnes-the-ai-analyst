---
paths: ["web/src/**"]
---

# Frontend patterns

## Find the archetype first

Every SPA page is one of a closed set of archetypes in `web/src/patterns/`:
`IndexPage` (a filterable, searchable list of records with row actions and a
primary action — e.g. an admin table like knowledge digests; a card that opens a record is an
`IndexCardLink` plus `onRowActivate`, never a hand-styled `<a>`), `DetailPage`
(a single record's fields plus its related-record tables) and `FormPage` (a
settings or edit page that is not a modal over a list: declarative sections
of text, number, multiline and toggle fields, each saved on its own, server
field errors mapped onto their fields, a leave warning while any section is
dirty, and a danger zone confirmed through `ConfirmAction`). `FormPage` does
not yet offer select, secret (write-only, set / not set), environment-pinned
or "test connection" fields: a form that needs one waits for it. Import
`FormPage` from `patterns/FormPage`, not the `patterns` barrel — the barrel
lands in the shared chunk every page loads, and the form runtime does not
belong there. `ProseView` is the fourth: a page whose body is one Markdown
document (a guide, a policy, a changelog) with permalinked headings, an
optional "On this page" outline, `[!NOTE]`-style callouts, numbered steps and
an optional sibling nav and footer. It renders through the design system's
`Markdown`, which escapes raw HTML and drops unsafe URLs, so a document that
reaches it from an author or an API is never a second sanitizer's job; it
cannot express raw HTML, `<details>` or images from a trusted source. Import
`ProseView` from `patterns/ProseView`, not the barrel, for the same reason as
`FormPage`. The other
missing patterns and the pages they unlock are listed in #3131. A route file
under `web/src/routes/` is data hooks (queries, mutations, local state) plus
exactly one archetype — never hand-built layout, and never a `@keboola/design`
component imported directly into a route.

## A missing element is a pattern change

If a page needs something `web/src/patterns/` does not offer yet — a new
column type, a new state, a new dialog shape — that element is added to
`web/src/patterns/` in its own PR, with its own story and its own test, never
copied into a local, one-off component next to the route. The story is
enforced by `web/src/patterns/stories-coverage.test.ts` and published at
<https://agnes-patterns.vercel.app> (`docs/frontend-spa.md` → *Patterns
Storybook*). Changing an
existing archetype re-verifies every page already built on it in the same
change, since every consumer shares the one implementation.

## Design-system components, not page CSS

Inside `web/src/features/`, a page's parts are built from `@keboola/design`
components (`Card`, `Button`, `field.SelectField`, `TextInput`, `Textarea`,
`Table`) — never a native `<select>`, `<input>`, `<button>`, `<table>` or
`<textarea>`, never a `.css` import, never a new `stylesheets` entry in
`web/spa-routes.json`. ESLint and `web/src/design-system-baseline.test.ts`
enforce this; `web/design-system-baseline.json` holds the pages that predate
the rule and only shrinks.

## Bespoke is rare

A route that genuinely cannot compose from an archetype is allowlisted in
`web/src/patterns/bespoke.json` with a one-line reason (more than ten
characters — "special" is not a reason). This is expected to stay a short
list, on the order of three entries in total; reaching for it as the default
answer defeats the guard.
