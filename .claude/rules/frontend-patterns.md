---
paths: ["web/src/**"]
---

# Frontend patterns

Answered frontend questions live in `.claude/rules/frontend-decisions.md`;
read it before asking one. The quick map from what a page needs to the pattern
that does it is `web/src/patterns/README.md`: read it before planning a page,
and look a need up there before writing any markup of your own.

These rules win over generic Keboola UI skills (for example a design-system
skill that says to import `@keboola/design` components into a page): in Agnes
the page's layout comes from an archetype and its slots from these patterns.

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
`pattern` with its message, and a text field takes `type: 'email'` or `type: 'date'`; a `select` option with `unavailable` shows disabled with that reason; any field can take `visibleWhen` (a hidden field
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
`CollapsibleList` from the barrel, placed in a section body. A vertical list that picks one item beside its detail (the
chosen item filled, opening its description; arrow keys move the choice) is
`ChoiceList` from the barrel. A control that sets when something runs on its own (an agent's routine, a workflow's start) is `CadenceEditor` from `patterns/CadenceEditor`: the feature maps its own schedule text to the `Cadence` model (`patterns/cadence.ts`) and back, writes the preview and the Custom help, and never builds a schedule picker of its own (review only; no guard). A table whose
rows are edited in place and saved together (a mode per row, a name, a
schedule only some rows use) is `EditableRows` from the barrel: `choice`
(a few options as a toggle group), `select` (a filterable option list, whose
options can depend on the row), `toggle` (a checkbox sent as `'true'`/`'false'`)
and `text` columns, plus `multi` (several options picked by label, stored one
value per line and read back with `multiValues`; `allowCreate` takes a typed
value that names no option), `enabledWhen` per cell, and a `validate` on `text`,
`select` and `multi` columns that sees every row so a clash between rows is caught before
`onSubmit` (a single value saved the moment it changes is `selectColumn` in `IndexBody` instead, D50); `add` appends rows the page creates (with a unique `rowKey`),
`rowActions={{ quick?, menu, label? }}` adds independent quiet open/manage actions without enabling disabled edit cells; `removable` gives each row a Remove button and drops removed rows from the
submit, `describe` is optional; a disabled cell is sent
as an empty string, edits reset when `rows` changes (pass query data, not a
fresh array per render), and `onDirtyChange` feeds the page's leave warning. Pass `search` (`value`,
`onChange`, `searchText(row, values)`) when the editable collection can exceed six
rows. Filtering hides rows without changing their edits, dirty state,
whole-draft validation or submission. No matches offers Clear search; never
filter the `rows` prop to implement search, because replacing it resets edits. A list whose rows are chosen and then acted on together (archive, delete) passes `selection` to
`IndexBody` (a checkbox column, "Select all shown", `selectable` per row)
and renders `BulkBar` from the barrel with the chosen count and actions. A `FormPage` section inside
another archetype (a settings form in a `DetailPage` section body) comes from
`useFormSections()` in `patterns/FormPage`: `body(section, recordKey)` renders the form
(a new `recordKey` starts it over from the new record's values), `onDirtyChange`
takes any other editor's dirty state
and `guard`, passed once as the archetype's children, keeps the leave warning.
A `FormPage` section whose content is another pattern rather than fields (an
`EditableRows` table saved as one draft) passes `body(onDirtyChange)` instead of
`fields`: the section keeps its card, title and `intro`, the pattern owns its own
submit, and the `onDirtyChange` it is handed feeds the page's leave warning. A single field whose control is another pattern (rows that build one value saved with the section's other fields) is a `kind: 'custom'` field instead: its `render({ value, onChange })` keeps the value a string the form saves; never use it for a single control a declared kind already covers. Picking one of a few options that each need a sentence or more to read (two statements to choose between) is `kind: 'choice'`: the design system's radio cards with a `body` and `meta` per option, `layout: 'columns'` to put two side by side, and `required` checked at the field; a short option list stays `select`.
Import
`ProseView` from `patterns/ProseView`, not the barrel, for the same reason as
`FormPage`. Its renderer is exported from the same module as `ProseBlock`:
a Markdown block inside another archetype (a README in a `DetailPage`
section body, for instance) goes through `ProseBlock`, never a second
`Markdown` call or a sanitiser of its own. Home imports `LandingPage` from `patterns/LandingPage` so other
pages never load its stylesheet. Every page of the way in (sign in, log out, reset or set up a password,
confirm an email link) is `SignInPage`, imported from `patterns/SignInPage` for the same reason (D90). Renat approved it as a shared archetype on 2026-11-21 (“Ano, vytvoř ho”), replacing seven bespoke sign-in screens. `FlowDiagram` (steps drawn as cards with decisions, groups and a run status per step) brings React Flow and the layout engine, so a page loads it only through `React.lazy(() => import('.../patterns/FlowDiagram'))`, never a static import and never the barrel (`flowDiagram-guard.test.ts`). Petr approved it as a shared pattern on 2026-10-27 (“ano, schvaluju ho jako sdílený vzor”); its second consumer is the status overlay in run detail. `SettingsOverview` and `SettingsArea` are for a large settings surface split into
areas. `SettingsOverview` is the front page: what needs attention, setup progress,
recent changes, and search
across every area that can answer a question with a link to the right setting
(`mode="history"` renders the full change history). `SettingsArea` is one area:
its few essential settings on top as plain controls (choice cards, chips,
segmented toggles, money and duration inputs, secrets, an image upload),
connection cards for other services, and everything else folded into "Advanced
settings" by group. Edits stay in a draft for that area only and are reviewed in
a dialog before one save; a change marked `needsConfirmation` needs an
acknowledgement and shows its consequence, and saved changes that wait for a
restart show in a banner on both pages. Area notices go in one `Note` list.
Keep known attention items visible while independent server checks load or fail.
Use a `readonly` item marked `removeOnly`
when a stored setting can only be removed. Its removal uses the same draft and
review as other edits. A setting that shows a valid fallback for an invalid
saved value can offer an explicit repair through `repairLabel`. Shared parts live in
`patterns/settingsParts.tsx` (not an archetype). `ConnectionCard` (from
`patterns/ConnectionCard`) is a connection to another service inside an area:
a status in words, the address and key it needs (keys are write-only and never
shown again), saving that runs the test by itself, and a Test button with a
plain result; only a passing test may read as working. It can hold several
keys under one status (`keyFields`), starts compact unless something needs
fixing, and the feature's `TrackedConnectionCard` keeps the last test result
and sets the card's `outdated` from it, which drops the result shown for the
visit once the settings change elsewhere. Import each from its own file.
`/admin/server-config` is the reference consumer; reach for `FormPage`
first and these only when the settings outgrow it. Both render `SideNavPage`
(`patterns/SideNavPage`) themselves; it is not an archetype a route can root
in. It is the layout for a surface with a secondary sidebar: a
`SideNav` column of sections that is part of the app chrome (full height, flush
with the main menu, never scrolling with the content, a dropdown on phones), with
the site footer moved into the content column while the page is shown. Use it for
a surface of a handful of sections people move between; not for one long page
or two or three views of one thing (`SectionTabs` between sibling pages, `UrlTabs` inside one page; a `FormPage` takes `tabs`, D26). Its story explains the rules. The other
missing patterns and the pages they unlock are listed in #3131. A route file
under `web/src/routes/` is data hooks (queries, mutations, local state) plus
exactly one archetype — never hand-built layout, and never a `@keboola/design`
component imported directly into a route.

## Lists use one toolbar: views, find, display, act

A list splits its controls by job, one control per job, in this order:

1. **Views** (`ViewTabs`, `IndexPage` `views`): which set of records. Stat cards, segmented controls and standalone Selects that pick records become view tabs, with a count when the list already knows it (never add a query just to count).
2. **Find**: the search box, then one Filter menu (`IndexPage` `facets`), with the applied chips, "Clear all" and an "N of M" count under it.
3. **Display** (`DisplayMenu`, `IndexPage` `display`): how results look, never which records. Layout, Ordering (sort lives only here), Grouping, fields shown.
4. **Act**: in the page header, never the toolbar. The same header rule holds on every page type: at most one `secondaryAction`, then `primaryAction`, then the ⋯ `menu`. Several things to create become one `New` menu (`PrimaryActionButton` with `menu`). The free-form `PageHeader` `actions` slot and hand-built `h1.page-title` heads are frozen by `web/src/patterns/header-actions-guard.test.ts`; a list title's count goes in `PageHeader` `count`, an explainer button in `help` (it explains the page in a dialog; a docs link goes in the ⋯ `menu`).

A list beside the record it opens (`SplitView`) keeps the same jobs in `ListPaneHeader`: views as a `ToggleGroup` under the title, the search under the views, Filter and Display as icon actions beside the title. Show only what the list needs; a short list may have only search. The list state (view, search, filters, ordering) lives in the URL. The legacy `IndexPage` `filter` slot and `ExclusiveFacetFilter` are frozen by `web/src/patterns/list-toolbar-guard.test.ts` and `list-toolbar-baseline.json` (it only shrinks). The full rules, with a live example, are the `Rules` story at `Patterns/ListToolbar`; the reasoning is D22 in `frontend-decisions.md`.

A section that sits under a page whose search already narrows it (Admin › Service workflows' built-in jobs) passes `search` with `joint: true`, so the page has one search box and one Filter and the section draws none.

`IndexPage` and `IndexSection` own list search: a page passes
`search={{ label, value, onChange, searchText: (row) => string | string[] }}` and
the pattern matches case- and accent-blind with every word required
(`matchesAllTerms` in `patterns/quickFilter.ts`) — a page never writes its own
`matches`. A collection whose query already searches the whole collection on
the server (a paginated one) passes `server: true` instead of `searchText` and
the pattern renders the box without filtering. Every list needs a `search`
unless `web/ux-exemptions.json` exempts its file
(`.claude/rules/ux-principles.md` → `list-quick-filter`).

ResourcePicker server search may return `{ items, total, nextOffset }` for paginated results; the shared picker keeps selections while loading further pages and shows a Load more action. Existing array-returning searches remain supported. Never discard continuation metadata from a bounded resource search.

## Buttons: one style per job

`primary` for the one main action, `secondary` for every other visible action, `invisible` for quiet controls and for Cancel (any button that backs out of a dialog or panel without doing anything), `danger` for a button that deletes or revokes (a row's Delete, a danger zone, the destructive Confirm), `inline` for a text-like action. Never `outline`: it is retired and the `agnes/button-variant` lint rule refuses it, along with a Cancel that is not `invisible`. Classic Jinja pages use the same mapping through `ds.button` (`secondary` is the same tinted fill, `ghost` is invisible and is what Cancel uses). The table is in `web/src/patterns/README.md` → "Which button style"; the reasoning is D23 in `frontend-decisions.md`; the live reference is `Foundations/Buttons` in Storybook.

## When nothing fits: use, compose, extend, then ask

A page need is met by the first of these that works:

1. **Use** a catalogue pattern as it is.
2. **Compose** it in the feature: a small part in `web/src/features/<page>/`
   built only from patterns and `@keboola/design` components, with no native
   elements, page CSS or restyle. A need only one page has stays here.
3. **Extend** the pattern that already does the nearest job: a prop, slot or
   variant, re-checking the pages built on it. It may land in the same PR as
   the first page that needs it (D27).
4. **Propose** a new pattern, only when the first three fail and a second page
   needs the same thing. An agent never creates one on its own: it stops and
   gives the person a proposal (the need, the catalogue rows it tried and why
   each falls short, the pages that would use it, a name and props), and the
   person decides. Creating a component file in `web/src/patterns/`, or
   changing the shared status words, asks for their explicit approval
   (`scripts/dev/ui_review_gate.py`).
5. **Ask** when none of these works and only one page needs it (it cannot be
   composed and no second page needs it): stop and give the person the same
   proposal. They choose between a `bespoke.json` entry, a design-system
   request, or a part in the feature they accept.

A local component that re-implements what a pattern does (its own table,
dialog, status, filter bar, row or empty state) is none of these and is never
right. Ship an approved new pattern in `web/src/patterns/` with its first consumer.
A new pattern or an extension comes with its own story and a row in the
catalogue (`web/src/patterns/README.md`). Decision D47 records this ladder. The catalogue row is enforced by
`web/src/patterns/catalogue-coverage.test.ts`, the story by
`web/src/patterns/stories-coverage.test.ts` and published at
<https://agnes-patterns.vercel.app> (`docs/frontend-spa.md` → _Patterns
Storybook_). Changing an
existing archetype re-verifies every page already built on it in the same
change, since every consumer shares the one implementation.

## A detail page says each thing once

The full reasoning is D30 and D31 in `frontend-decisions.md`; the short form:

- **Status once.** The header states it, and only when it isn't healthy; one `Note` explains it with the fix; sections don't restate it in prose, and a table row keeps its own fields (a schedule's Last run still reads "Failed · yesterday").
- **No fact twice.** The header's one meta line is the summary (status, whose, who can use it, how many schedules); the sections below hold the detail and never repeat that line as prose. A description lives in one place, as the lead paragraph under the header, with no heading of its own.
- **Actors get `ActorHeader`.** A record with a face and a live state (an agent) puts `ActorHeader` on top of one column (at most 640px wide); other records use `DetailPage` `header`. No eyebrow that repeats the status or the owner. Who can use the record is also its own one-line section (groups as small `ResourceChip` `kind="group"` chips, with Share).
- **Notes with fixes.** Pass `actions` (the first is the fix) and `onDismiss`; `Note` draws the white fix button, the text actions and the ×. The heading says what happened; names and times go in the body. Several problems go in one note as a list (`items`), one row and one fix each; the × shows on hover or focus.
- **Surfaces by role.** Open sections separated by space; a tint means something needs you; grey holds authored text; no border inside an open column or on a tint.
- **Rows of activity** (runs, schedules, events) are `ActivityList`: the whole row opens it, one right edge, the time on the right; `table` for things with the same fields (schedules), `compact` for a short list under a row.
- **Status by urgency.** Needs you, then failed, then running, then ready; a run in progress shows beside a more urgent status, never instead of it.
- **A feed of runs or events** is `ActivityList` `layout="feed"` (D36): sticky period headers, one `ListRow` per event, consecutive identical items folded into one danger row, a listbox with one Tab stop and ↑/↓. Never a page's own grouping, fold or period code.
- **A time or a date** is formatted by `web/src/patterns/moment.ts` (D35): `momentText`, `relativeAgo`, `periodLabel`, `groupByPeriod`; never `toLocaleTimeString`, `toLocaleDateString` or `Intl.DateTimeFormat` outside the patterns (`ux-dates.test.ts` enforces it).
- **A time in a chat thread** is `ChatTimeMark`, above a stretch of messages, the way a messaging app shows it: the thread places one before a message that comes an hour or more after the one before (`timeMarks.ts`). An answer or a message never carries a time row of its own, and `ChatAnswerActions` has no time slot.
- **A panel beside the content** is `SidePanel` `docked` (D37): one header row (section `tabs` on the left, a `bar` of actions, Close), a fixed header over a scrolling body; on a phone the same props open the overlay sheet. The workflow designer's dock is the one exception (D93).
- **A step's details in a workflow run diagram** are the `FlowDiagram` `selectedCard`, never a `SidePanel` (D106).
- **A clickable row** (a run, an event, a schedule, a search result) is `ListRow` (D34): grows with its content, hover, selected and focus cover the whole row; never a `Button` with row content (one line, 36px at most) or a native `<button>`. An action such as Run now is its `action`, beside the row, never inside it. `list-row-guard.test.ts` rejects a `<Button` whose class names a row in features and routes; its baseline may only shrink.
- **Status as a dot and a word** is `StatusMark`, with its words from `statusWords.ts` (D32): never a hand-drawn dot, a page's own colour map, a status glyph imported outside `web/src/patterns` or a new word for a state that already has one; map a run with `runStatus(status, report_kind)`.
- **Empty sections** fold into one line ("No schedules · Add schedule", "Works with nothing yet · Attach data or skills"); the add action is there only for someone who can change it, and the section is left out when there is nothing to say and nothing to add.
- **Query results** (sample rows, a preview of what someone sees) are `ResultTable`: arbitrary columns, cells a policy or edit changed marked with the primary dot and named for screen readers; never a hand-built table or a `<pre>` of rows.
- **No machine values.** Cron, ids, slugs and ISO times go through a formatter and show raw only on hover; times are in the reader's clock.

## Menus open on release

A dropdown menu is `OverflowMenu`, or `DropdownMenu` from `web/src/patterns/DropdownMenu` when the menu is not a list of actions (a picker, a status switch). Never `DropdownMenu` from `@keboola/design`: its trigger opens on a touch press, which iPhone Safari closes again when the finger lifts, while the pattern's opens a tap on release and keeps the mouse press and the keyboard. `web/src/patterns/dropdown-imports-guard.test.ts` enforces it.

## Filters come from the patterns

A list's filters go in `IndexPage`'s `filter` slot (or `IndexSection`'s
`facets`) and are built only from the shared filter patterns: at most one
`ExclusiveFacetFilter` for an always-on scope or status, every optional filter
in one `FacetFilter` menu (an on/off filter is a facet in that menu;
`FacetToggle` has no page styles yet). `IndexSection`'s `facets` lays out the
menu, the applied `FacetChips` and the count; a single-list `IndexPage` has no
chips row yet, so a list that needs one grows `IndexPage` as a pattern change
instead of placing the chips itself. A feature does not build its own filter bar, and a
design-system `Select` is not a list filter. The filter bars already in
`web/src/features/` predate this rule; do not copy them.
A named facet can set `valueInTitle` to keep repeated labels readable by
putting raw values in the hover title and accessible description. With two
or more options, the search field can match the value as well as its label.

## Design-system components, not page CSS

Inside `web/src/features/`, a page's parts are built from `@keboola/design`
components (`Card`, `Button`, `field.SelectField`, `TextInput`, `Textarea`,
`Table`, `Label`, `Collapsible`, `Kbd`, `Separator`) — never a native
`<select>`, `<input>`, `<button>`, `<table>`, `<textarea>`, `<label>`,
`<details>`, `<kbd>` or `<hr>`. A link is `AppLink` from the patterns: an
in-app path navigates without a reload, and an external URL, mailto, a
download or a new-tab link falls through to the browser; never a native `<a>`.
Never a `.css` import, never a new `stylesheets` entry in
`web/pages/`. ESLint and `web/src/design-system-baseline.test.ts`
enforce this. `web/design-system-baseline.json` holds the pages that
predate the rule, counts their native elements per tag, and only shrinks.

## Loading is the archetype's job

A page's or a list's first load is a skeleton, never a spinner, a `DotsLoader`
or "Loading…" text. Pass the archetype its query and a short `loading` string
("Loading package…"); the archetype draws the skeleton while `query.isPending`
and the string is what a screen reader hears. `IndexPage` keeps its real header
and toolbar and fills the table or card grid with skeleton rows; `DetailPage`,
`FormPage`, `ProseView`, `SettingsOverview` and `SettingsArea` draw their own
skeleton kind (`PageSkeleton`, `web/src/patterns/`). A part that loads after the
page is shown (a panel, a sheet, a section's own query) renders
`<StateView state="loading" message="…" />` in its slot, which is a skeleton
too. While data is pending a page shows no counts or totals ("0 packages" reads
as an empty list); `IndexSection` holds back its `meta` and count. A button's own
busy label ("Saving…") is not a page load and stays. `agnes/no-loading-text`
(`web/eslint.config.js`) fails hand-written "Loading…" text in routes and
features.

Before the bundle runs, the SPA shell serves the skeleton of the route's own
archetype: the build reads each route's archetype (the same reading the
archetype guard uses) and renders the matching skeleton to HTML. A bespoke
screen gets the generic one unless the build plugin
(`web/src/build-plugins/page-skeleton.ts`) names its own, as the inbox does.
The classic Home skeleton follows how the visitor's last Home ended
(`web/src/patterns/homeShape.ts`, remembered in the browser): Start here, or the
sections. A build-time inline script picks it before first paint, so its Start
here sizes mirror the `StartHere` pattern and change with it.
The router shows `PageSkeleton` while a page's code loads; a route whose layout
outlives the page (a secondary nav) sets its own `pendingComponent` that keeps
that layout, as `/admin/server-config` does.

## Spacing belongs to the pattern

Do not fix a page's spacing in the page: no `tw:` margin, padding or gap to
undo a gap, no wrapper `div` around `IndexBody` or `StateView`. A box inside a
box, an oversized empty state, a default-blue link or a heading glued to the
text under it is a pattern defect — fix it in `web/src/patterns/patterns.css`
so every page gets it. `web/gates/layout.spec.ts` (`pnpm --dir web
gates:layout`) fails on all four on every React page (`docs/frontend-spa.md` →
_Spacing and frames_, `heading-typography` in `.claude/rules/ux-principles.md`).

## A user page and its admin twin render one shared list

When a user page and an admin page list the same records (Apps and Admin › Apps, Workflows and Admin › Service workflows), both render one list built once in the feature folder: a component that is an `IndexPage` root (`WorkflowsList`), or a hook that returns `{ props, search, body }` for a route-owned `IndexPage` (`useAppsList`). Register the pair in `web/src/build-plugins/shared-lists.ts` (`SHARED_LISTS`: `name`, `kind`, `export`, `module`, `user`, `admin`); that one table is the registry the archetype guard and the route-archetype build plugin read.

What differs between the two pages goes through slots, never an `if admin` or a boolean switch inside the list: `title` and `subtitle`, `views` (items with their `href` and `keep`, supplied by the route), `extraFacets`, `extraColumns`, `primaryAction`, row and panel actions (`rowMenu`, `panel`), `messages` (`empty`, and `off` or `disabled`), and extra sections or dialogs. The layout, search, filters, sort and selection live in the URL search of the route, the same way on both pages. A new twin pair builds the list once and registers it before the second page exists.

`web/src/patterns/archetype-guard.test.ts` enforces it: each registered route imports the shared list and renders it as its root, renders no list-building element or call of its own (`ArtifactCard`, `DisplayMenu`, `ViewTabs`, `FacetFilter`, `SearchBox`, `IndexBody`, `columns`, `useQuery`), a route that imports a shared list must be registered, an admin page whose user counterpart is registered must be too, and no unregistered route renders the list card.

## Bespoke is rare

A route that genuinely cannot compose from an archetype is allowlisted in
`web/src/patterns/bespoke.json` with a one-line reason (more than ten
characters — "special" is not a reason). This is expected to stay a short
list, on the order of three entries in total; reaching for it as the default
answer defeats the guard.

A `DetailPage` view retains its inactive form sections with `hidden` on their descriptors rather than removing them. View changes use `UrlTabs`; hidden sections do not participate in expand/collapse-all.
