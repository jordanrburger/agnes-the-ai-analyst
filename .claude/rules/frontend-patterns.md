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
of text, number, multiline, toggle, select, secret, file and read-only
fields, each saved on its own, server field errors mapped onto their fields, a leave
warning while any section is dirty, and a danger zone confirmed through
`ConfirmAction`). A `secret` field is write-only: it starts empty, shows
whether a value is stored (`set` / `unset`), is sent only when typed and is
cleared after a save; `pinned` renders it read-only because an environment
variable outranks it. A `file` field takes one file within `accept` and
`maxSize`, names the `current` one and sends the `File` only when chosen.
Text and multiline fields take `maxLength` (a live "N / max" counter) and a
`pattern` with its message; any field can take `visibleWhen` (a hidden field
is neither validated nor sent), and `help` or a read-only `value` can be a
function of the current form values. A section can carry header `badges`, an `intro` above
its fields and a `test` action ("Test connection") whose result is announced
next to the buttons. Import
`FormPage` from `patterns/FormPage`, not the `patterns` barrel — the barrel
lands in the shared chunk every page loads, and the form runtime does not
belong there. `ProseView` is the fourth: a page whose body is one Markdown
document (a guide, a policy, a changelog) with permalinked headings, an
optional "On this page" outline, `[!NOTE]`-style callouts, numbered steps and
an optional sibling nav and footer. It renders through the design system's
`Markdown`, which escapes raw HTML and drops unsafe URLs, so a document that
reaches it from an author or an API is never a second sanitizer's job; it
cannot express raw HTML or images from a trusted source. A list that shows
only its first few items behind "Show N more", or whose items open from a
one-line summary to their detail (what `<details>` would do in HTML), is
`CollapsibleList` from the barrel, placed in a section body. A table whose
rows are edited in place and saved together (a mode per row, a name, a
schedule only some rows use) is `EditableRows` from the barrel: `choice` and
`text` columns, `enabledWhen` per cell, and a `validate` that sees every row so
a clash between rows is caught before `onSubmit`; a disabled cell is sent
as an empty string, edits reset when `rows` changes (pass query data, not a
fresh array per render), and `onDirtyChange` feeds the page's leave warning. A `FormPage` section inside
another archetype (a settings form in a `DetailPage` section body) comes from
`useFormSections()` in `patterns/FormPage`: `body(section, recordKey)` renders the form
(a new `recordKey` starts it over from the new record's values), `onDirtyChange`
takes any other editor's dirty state
and `guard`, passed once as the archetype's children, keeps the leave warning.
Import
`ProseView` from `patterns/ProseView`, not the barrel, for the same reason as
`FormPage`. Its renderer is exported from the same module as `ProseBlock`:
a Markdown block inside another archetype (a README in a `DetailPage`
section body, for instance) goes through `ProseBlock`, never a second
`Markdown` call or a sanitiser of its own. The other
missing patterns and the pages they unlock are listed in #3131. A route file
under `web/src/routes/` is data hooks (queries, mutations, local state) plus
exactly one archetype — never hand-built layout, and never a `@keboola/design`
component imported directly into a route.

`IndexPage` and `IndexSection` own list search: a page passes
`search={{ label, value, onChange, searchText: (row) => string | string[] }}` and
the pattern matches case- and accent-blind with every word required
(`matchesAllTerms` in `patterns/quickFilter.ts`) — a page never writes its own
`matches`. A collection whose query already searches the whole collection on
the server (a paginated one) passes `server: true` instead of `searchText` and
the pattern renders the box without filtering. Every list needs a `search`
unless `web/ux-exemptions.json` exempts its file
(`.claude/rules/ux-principles.md` → `list-quick-filter`).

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

## Spacing belongs to the pattern

Do not fix a page's spacing in the page: no `tw:` margin, padding or gap to
undo a gap, no wrapper `div` around `IndexBody` or `StateView`. A box inside a
box, an oversized empty state or a default-blue link is a pattern defect —
fix it in `web/src/patterns/patterns.css` so every page gets it.
`web/gates/layout.spec.ts` (`pnpm --dir web gates:layout`) fails on all three
on every React page (`docs/frontend-spa.md` → *Spacing and frames*).

## Bespoke is rare

A route that genuinely cannot compose from an archetype is allowlisted in
`web/src/patterns/bespoke.json` with a one-line reason (more than ten
characters — "special" is not a reason). This is expected to stay a short
list, on the order of three entries in total; reaching for it as the default
answer defeats the guard.
