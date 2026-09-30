---
paths: ["web/src/**"]
---

# Frontend patterns

## Find the archetype first

Every SPA page is one of a closed set of archetypes in `web/src/patterns/`:
`IndexPage` (a filterable, searchable list of records with row actions and a
primary action — e.g. an admin table like knowledge digests) and `DetailPage`
(a single record's fields plus its related-record tables). `FormPage` (a
standalone create/edit flow that is not a modal over a list) is planned but
not built yet (#3131): until it lands, a page that is mainly a form is not
migrated, and a new form page waits for it rather than hand-building one. The
other missing patterns and the pages they unlock are listed in the same
issue. A route file
under `web/src/routes/` is data hooks (queries, mutations, local state) plus
exactly one archetype — never hand-built layout, and never a `@keboola/design`
component imported directly into a route.

## A missing element is a pattern change

If a page needs something `web/src/patterns/` does not offer yet — a new
column type, a new state, a new dialog shape — that element is added to
`web/src/patterns/` in its own PR, with its own story and its own test, never
copied into a local, one-off component next to the route. Changing an
existing archetype re-verifies every page already built on it in the same
change, since every consumer shares the one implementation.

## Bespoke is rare

A route that genuinely cannot compose from an archetype is allowlisted in
`web/src/patterns/bespoke.json` with a one-line reason (more than ten
characters — "special" is not a reason). This is expected to stay a short
list, on the order of three entries in total; reaching for it as the default
answer defeats the guard.
