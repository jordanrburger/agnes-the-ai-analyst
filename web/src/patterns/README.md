# Agnes pattern library: catalogue

Read this before you plan any page or UI change. It maps what a page needs to
the pattern that already does it. Rules and reasons live in
[`.claude/rules/frontend-patterns.md`](../../../.claude/rules/frontend-patterns.md)
and [`.claude/rules/frontend-decisions.md`](../../../.claude/rules/frontend-decisions.md);
every pattern has a story in the published Storybook
(<https://agnes-patterns.vercel.app>, title `Patterns/<Name>` or
`Archetypes/<Name>`).

## How to build a page

1. A new page is React (`web/src/routes/`), never a new Jinja template
   (decision D1). Its route record in `web/pages/<page>.json` sets
   `"spa": true, "legacy": false` and no page stylesheet (D17); app pages sit
   on the white sheet by default (D18).
2. Pick exactly one page type from the first table. The route file is data
   hooks plus that one archetype (`archetype-guard.test.ts`).
3. Fill its slots with the patterns below. Look for the need in the tables
   before writing any markup of your own.
4. Nothing fits? That is a pattern change: add or grow the pattern in
   `web/src/patterns/` in its own PR with a story. Never a one-off component
   next to the route, and never a local restyle of a `@keboola/design`
   component.
5. Page-specific parts (columns, API calls, small composites) live in
   `web/src/features/<page>/` and are built from these patterns and
   `@keboola/design` components, not from native elements or page CSS.

## Page types

| The page shows                                          | Use                                                                        | Import from          | Reference page                            |
| ------------------------------------------------------- | -------------------------------------------------------------------------- | -------------------- | ----------------------------------------- |
| A searchable, filterable list of records                | `IndexPage` (single list)                                                  | `patterns`           | `routes/me/issues.tsx`                    |
| Several lists of different kinds on one page            | `IndexPage` with `sections` of `IndexSection`                              | `patterns`           | `routes/admin/data-packages/index.tsx`    |
| One record: header, facts, sections, related records    | `DetailPage` (rules in its `Rules` story)                                  | `patterns`           | `routes/catalog/p/$slug.tsx`              |
| A settings or edit page that is not a modal over a list | `FormPage`                                                                 | `patterns/FormPage`  | `routes/admin/datasource-credentials.tsx` |
| One Markdown document (guide, policy, changelog)        | `ProseView`                                                                | `patterns/ProseView` | `routes/documentation/$slug.tsx`          |
| A large settings surface split into areas               | `SettingsOverview` + `SettingsArea` (they render `SideNavPage` themselves) | their own files      | `routes/admin/server-config/`             |

A page none of these can produce is bespoke: listed in `bespoke.json` with a
reason. The list is meant to stay around five entries.

## Inside a page

### Lists and tables

| Need                                                                   | Use                                                                                                  |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Saved views of a list (tabs with counts) above its toolbar             | `ViewTabs` (via `IndexPage` `views`)                                                                 |
| Layout, ordering, grouping and shown fields of a list                  | `DisplayMenu` (via `IndexPage` `display`)                                                            |
| The table or card grid of a list                                       | `IndexBody` (via `IndexPage`/`IndexSection` `body`)                                                  |
| A card that opens a record                                             | `IndexCardLink` + `onRowActivate`                                                                    |
| Actions on a row                                                       | `RowActions` (`actionsColumn` in `IndexBody`)                                                        |
| Choose rows and act on them together (archive, delete)                 | `IndexBody` `selection` (checkbox column, "Select all shown") + `BulkBar` with the count and actions |
| A short list behind "Show N more", or rows that expand to their detail | `CollapsibleList`                                                                                    |
| A long list inside a section, with its own search                      | `LongList` + `ListSearch`                                                                            |
| Pick one item from a vertical list beside its detail                   | `ChoiceList`                                                                                         |
| Rows edited in place and saved together                                | `EditableRows`                                                                                       |
| Related records (rows, chips or inline)                                | `RelatedList`                                                                                        |

### Search and filters

`IndexPage` owns the toolbar: search first, then the `filter` slot, then the
view switch and the primary action on the right. Until the filter bar rules
are written, fill the `filter` slot only with these, and never build a
feature-specific filter bar or use a `Select` as a list filter:

| Need                                                | Use                                                                                                                                                                                                                                                                      |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Search the list                                     | `IndexPage` `search`                                                                                                                                                                                                                                                     |
| One always-on scope or status (All / Open / Closed) | `ExclusiveFacetFilter` (at most one per list)                                                                                                                                                                                                                            |
| Any number of optional multi-select filters         | `FacetFilter` (one "Filter" menu) in the `filter` slot. In `IndexSection`, `facets` renders the menu, the applied `FacetChips` and the count together. A single-list `IndexPage` has no row for the chips yet: grow it in `patterns/` rather than placing chips yourself |
| Table or cards                                      | `IndexPage` `cards` (built-in view switch)                                                                                                                                                                                                                               |

### Records and facts

| Need                                         | Use                                                   |
| -------------------------------------------- | ----------------------------------------------------- |
| Label/value facts of a record                | `FactList`                                            |
| A short row of headline facts under a header | `FactStrip`                                           |
| "Good fit / Not a fit" guidance              | `FitGuide`                                            |
| A titled block of content on a page          | `SectionCard` (a `DetailPage` section is already one) |
| Long text clamped behind "Read more"         | `ReadMore`                                            |
| Code, SQL or YAML                            | `CodeBlock`, never a raw `<pre>`                      |
| A value people copy (id, URL, key)           | `CopyValue`                                           |
| Markdown inside another archetype            | `ProseBlock` from `patterns/ProseView`                |
| Example prompts that open chat               | `PromptList`                                          |

### Actions, menus and dialogs

| Need                                                  | Use                                                                                                                      |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| The page's main action                                | the archetype's `primaryAction`; several things to create become one `New` menu (`PrimaryActionButton` with `menu`)      |
| Header actions on any page                            | at most one `secondaryAction`, then `primaryAction`, then the ⋯ `menu`; nothing else (the free `actions` slot is frozen) |
| Secondary and destructive actions on a record         | `DetailPage` header `secondaryAction` + `menu` (`OverflowMenu`); destructive items go in the menu                        |
| A quiet button in a toolbar                           | `ToolbarButton`                                                                                                          |
| Confirm a destructive action                          | `ConfirmAction`; on a `FormPage`, its `danger` zone                                                                      |
| A dialog with a form or several actions               | `DialogShell`                                                                                                            |
| Show the result of an action (a new token, a summary) | `ResultDialog`                                                                                                           |
| Edit or inspect a record beside the list              | `SidePanel`                                                                                                              |
| A multi-step flow                                     | `PanelSteps` (decision D12: grow it, no second stepper)                                                                  |

### Status, notices and empty states

| Need                                             | Use                                                                                                                                                                                                                                                                 |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Loading, empty, nothing found, failed, no access | `StateView` (the archetypes already use it)                                                                                                                                                                                                                         |
| A page's or list's first load                    | nothing to add: the archetype draws `PageSkeleton` from `query.isPending` (pass `loading` text for screen readers); the shell and router draw it too. Its pieces are `SkeletonRows`, `SkeletonCards` and `SkeletonBlock` (what `StateView state="loading"` renders) |
| A secondary nav while its page loads             | `SideNavSkeleton` (`SettingsFrame` uses it)                                                                                                                                                                                                                         |
| A page-level warning or note                     | `Note` in `IndexPage` `notice`, or `DetailPage`/`FormPage`/`ProseView` `notes`                                                                                                                                                                                      |
| A note inside a section                          | `Note`                                                                                                                                                                                                                                                              |
| A status on a record                             | the `DetailPage` header `status` slot; in a table, a `Badge` from a feature column                                                                                                                                                                                  |

### Navigation and identity

| Need                                            | Use                                                        |
| ----------------------------------------------- | ---------------------------------------------------------- |
| Tabs between sibling pages of one section       | `SectionTabs` (`IndexPage` `tabs`; detail pages have none) |
| Switching views of one list                     | `ExclusiveFacetFilter`, not tabs                           |
| An in-app link                                  | `AppLink`                                                  |
| The kind of a resource (table, skill, agent...) | `KindTile` (tile) or `KindGlyph` (icon)                    |
| A logo with an initials fallback                | `LogoOrMonogram`                                           |
| A connection to another service                 | `ConnectionCard`                                           |

## Inside other patterns, or not for pages yet

- `PageHeader`: every archetype renders it from its `header` prop; a route
  never places one itself, except a page listed in `bespoke.json`. A list
  title's record count goes in `count`, an explainer button in `help`.
- `SideNavPage` / `SideNav`: rendered by the settings archetypes.
- `DialogHost`: lets a dialog open inside a drawer or panel (`DialogShell`).
- `FacetToggle`, `FilterTabs`: exported but not used by any page and not
  styled for one yet. Use a facet in the `FacetFilter` menu or an
  `ExclusiveFacetFilter` instead.

## Not covered yet

These have no pattern today. Ask before building, and build the pattern, not
the page: pagination and sort menus, a
dashboard or KPI page, a list beside a detail pane (inbox style), page-level
promo or onboarding banners, tabs inside a dialog. The tracking issue is #3131.
