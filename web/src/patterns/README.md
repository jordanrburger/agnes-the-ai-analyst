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

| The page shows                                                                 | Use                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | Import from             | Reference page                            |
| ------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | ----------------------------------------- |
| A searchable, filterable list of records                                       | `IndexPage` (single list)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | `patterns`              | `patterns/ListToolbar.stories.tsx`        |
| Several lists of different kinds on one page                                   | `IndexPage` with `sections` of `IndexSection`                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | `patterns`              | `routes/admin/data-packages/index.tsx`    |
| One record: header, facts, sections, related records                           | `DetailPage` (rules in its `Rules` story)                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | `patterns`              | `routes/catalog/p/$slug.tsx`              |
| A settings or edit page that is not a modal over a list                        | `FormPage`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | `patterns/FormPage`     | `routes/admin/datasource-credentials.tsx` |
| One Markdown document (guide, policy, changelog)                               | `ProseView`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | `patterns/ProseView`    | `routes/documentation/$slug.tsx`          |
| A document of prose, capability cards, screenshots, diagrams and divider bands | `ProseView` `blocks` (typed `ProseDocBlock`s: `prose`, `capabilities`, `screenshot`, `diagram`, `divider`; a block `id` is the heading anchor and the table-of-contents link)                                                                                                                                                                                                                                                                                                                                         | `patterns/ProseView`    | none yet                                  |
| An LLM builder: a conversation that fills a live draft                         | `BuilderShell` with `useBuilderConversation` (chat pane + `config` pane; the config is numbered `BuilderSection` cards holding fields and `BuilderItem` rows; `blocked` swaps both panes for one explanation when the person cannot build here; `BuilderLink` is the step after a save that attaches the result to another record, starting over when its `subject` names a different saved result; a builder with no conversation passes `preview` instead, a read-only pane of what the configuration will produce) | `patterns/BuilderShell` | `patterns/BuilderShell.stories.tsx`       |
| A large settings surface split into areas                                      | `SettingsOverview` + `SettingsArea` (they render `SideNavPage` themselves)                                                                                                                                                                                                                                                                                                                                                                                                                                            | their own files         | `routes/admin/server-config/`             |
| Headline numbers and charts of one subject (dashboard)                         | `DetailPage` `wide`, sections of `KpiTiles` and `Chart`                                                                                                                                                                                                                                                                                                                                                                                                                                                               | `patterns`              | `routes/me/activity.tsx`                  |

A page none of these can produce is bespoke: listed in `bespoke.json` with a
reason. The list is meant to stay around five entries.

## Inside a page

### Lists and tables

| Need                                                                               | Use                                                                                                                                                                                                       |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Saved views of a list (tabs with counts) above its toolbar                         | `ViewTabs` (via `IndexPage` `views`)                                                                                                                                                                      |
| Layout, ordering, grouping and shown fields of a list                              | `DisplayMenu` (via `IndexPage` `display`)                                                                                                                                                                 |
| The table or card grid of a list                                                   | `IndexBody` (via `IndexPage`/`IndexSection` `body`)                                                                                                                                                       |
| A list whose results are not a table or card grid (e.g. grouped `CollapsibleList`) | `IndexPage`/`IndexSection` `body.results(rows)`: toolbar, facets, count and the empty, loading and nothing-found states stay the pattern's                                                                |
| A card that opens a record                                                         | `IndexCardLink` + `onRowActivate`                                                                                                                                                                         |
| Actions on a row                                                                   | `RowActions` (`actionsColumn` in `IndexBody`)                                                                                                                                                             |
| Choose rows and act on them together (archive, delete)                             | `IndexBody` `selection` (checkbox column, "Select all shown") + `BulkBar` with the count and actions                                                                                                      |
| A short list behind "Show N more", or rows that expand to their detail             | `CollapsibleList` (`group` on an item draws a visible sub-heading where a run starts)                                                                                                                     |
| Server-paged results (older/newer pages), chosen by `?page=`                       | `Pager` (`page`, `totalPages` or `range` for a server total read as "201–300 of 1,204 events" (its `reachable` caps the pages at what the server can still serve), `param`, `previousLabel`, `nextLabel`) |
| Cursor-paged results that grow by "Load more" (no total, no page number)           | `LoadMore` (`hasMore`, `busy`, `onLoad`, `shown` count, `label`) in `IndexBody` `footer`                                                                                                                  |
| A long list inside a section, with its own search                                  | `LongList` + `ListSearch`                                                                                                                                                                                 |
| Pick one item from a vertical list beside its detail                               | `ChoiceList`                                                                                                                                                                                              |
| Rows edited in place and saved together, rows added and removed                    | `EditableRows` (`add`, `removable`; `select` and `toggle` columns)                                                                                                                                        |
| A form section whose body is another pattern (rows, a list)                        | `FormPage` section with `body` (gets `onDirtyChange` for the leave warning)                                                                                                                               |
| A single short form on a signed-out page (centred, narrow)                         | `FormPage` with `width="narrow"`                                                                                                                                                                          |
| Related records (rows, chips or inline)                                            | `RelatedList`                                                                                                                                                                                             |
| A row's title cell: the link, an optional badge, one line of its text              | `TitleCell`                                                                                                                                                                                               |

### Search and filters

`IndexPage` owns the toolbar, one control per job: view tabs above it, then
search, Filter and Display grouped on the left. Actions live in the page
header, never the toolbar. Never build a feature-specific filter bar or use a
`Select` as a list filter:

| Need                                                                       | Use                                                                                                                                                                                                          |
| -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Pick which set of records (All / Open / Failing, stat-card counts)         | `ViewTabs` in `IndexPage` `views`, each tab a named preset, with a count when the list already knows it                                                                                                      |
| Search the list                                                            | `IndexPage` `search`                                                                                                                                                                                         |
| Any number of optional filters                                             | `IndexPage` `facets` (renders `FacetFilter`): one Filter menu, the applied `FacetChips` with "Clear all" and an "N of M" count under the toolbar                                                             |
| Sort, table or cards, grouping, fields shown                               | `DisplayMenu` in `IndexPage` `display` (ordering, layout, grouping, fields); no sort `Select`, no clickable column headers                                                                                   |
| Several kinds of record on one page                                        | `IndexPage` `sharedToolbar` with an `IndexSection` per kind: one list grouped by kind, one toolbar                                                                                                           |
| Filter a server-paged list (counts over every record, not the loaded page) | each `Facet` takes `counts` from the API and the menu shows those totals (no counts otherwise); values the server knows appear even when the page holds none, a zero is hidden unless picked or in `options` |
| Filter values that are ids (a user id shown as the person's name)          | a `Facet` `display`: the menu, its search and the chips show the text, the URL keeps the id                                                                                                                  |
| Legacy, frozen (do not add)                                                | the `IndexPage` `filter` slot and `ExclusiveFacetFilter`; `list-toolbar-guard.test.ts` lets their current users only shrink                                                                                  |

The full rules, with a live example, are the `Rules` story at `Patterns/ListToolbar`.

### Records and facts

| Need                                                     | Use                                                                                                                                    |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Label/value facts of a record                            | `FactList`                                                                                                                             |
| A short row of headline facts under a header             | `FactStrip`                                                                                                                            |
| A point in time (created, updated, last run)             | `Timestamp` (text only: `formatTimestamp` from the barrel)                                                                             |
| "Good fit / Not a fit" guidance                          | `FitGuide`                                                                                                                             |
| A titled block of content on a page                      | `SectionCard` (a `DetailPage` section is already one; `sectionsBar` adds Expand all / Collapse all above two or more collapsible ones) |
| Long text clamped behind "Read more"                     | `ReadMore`                                                                                                                             |
| Code, SQL or YAML                                        | `CodeBlock`, never a raw `<pre>`                                                                                                       |
| Edit code, a template or a prompt in a form              | `code` field in `FormPage` (`CodeField`)                                                                                               |
| Compare an edited text with its default                  | the `code` field's `compareTo`                                                                                                         |
| A value people copy (id, URL, key)                       | `CopyValue`                                                                                                                            |
| An image people may need at full size                    | `ExpandableImage`                                                                                                                      |
| A screenshot with a caption, known size and lazy loading | `ScreenshotFigure` via `ProseView` `blocks`, or `ExpandableImage` `width`/`height`/`loading`                                           |
| Markdown inside another archetype                        | `ProseBlock` from `patterns/ProseView`                                                                                                 |
| Stored HTML the server already sanitized (news)          | `ProseHtml` from `patterns/ProseView`, or `ProseView` `html`                                                                           |
| Example prompts that open chat                           | `PromptList`                                                                                                                           |

### Conversations

| Need                                                                          | Use                                                                                               |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| A recorded conversation: prompt turns, messages, tool calls and their results | `TranscriptView` (events from a session transcript; chat and agent runs map onto the same events) |

### Numbers and charts

Decision D13: charts come from `@keboola/design/charts`, never a hand-drawn
SVG or a second chart library.

| Need                                                                     | Use                                                                           |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| Two to four headline numbers (KPI tiles)                                 | `KpiTiles`                                                                    |
| Headline numbers that filter the list (a click sets a filter in the URL) | `KpiTiles` with `href` + `current` per tile                                   |
| A chart inside a section that already has a title                        | `Chart` (bar, line or area, with an empty state)                              |
| A chart standing on its own with title and toolbar                       | `ChartTile`                                                                   |
| The time range a dashboard section shows                                 | `TimeRange` in the section's `actions`                                        |
| A from–to date window a section is filtered by                           | `DateRangeFilter` in the section's `actions`                                  |
| A date window with presets of its own (e.g. last 14 days)                | `DateRangeFilter` `presets` (`{ label, days? }`; no `days` is the open range) |

### Actions, menus and dialogs

| Need                                                                        | Use                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The page's main action                                                      | the archetype's `primaryAction`; several things to create become one `New` menu (`PrimaryActionButton` with `menu`)                                                                                                                                                                                                                                                                                                                             |
| Header actions on any page                                                  | at most one `secondaryAction`, then `primaryAction`, then the ⋯ `menu`; nothing else (the free `actions` slot is frozen)                                                                                                                                                                                                                                                                                                                        |
| Secondary and destructive actions on a record                               | `DetailPage` header `secondaryAction` + `menu` (`OverflowMenu`); destructive items go in the menu                                                                                                                                                                                                                                                                                                                                               |
| A quiet button in a toolbar                                                 | `ToolbarButton`                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Confirm a destructive action                                                | `ConfirmAction`; on a `FormPage`, its `danger` zone                                                                                                                                                                                                                                                                                                                                                                                             |
| A dialog with a form or several actions                                     | `DialogShell` (`error` shows a failed action once, inside the dialog, never also as a toast)                                                                                                                                                                                                                                                                                                                                                    |
| Show the result of an action (a new token, a summary)                       | `ResultDialog`                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Edit or inspect a record beside the list                                    | `SidePanel`                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| A multi-step flow in a side panel (wizard: back, next, per-step validation) | `PanelSteps` (D12): a step's `validate` may be async (the primary shows its `busyLabel`, an error stays on the step); `submitLabel` names the primary; `alternative` finishes early and marks the later steps skipped; `result` shows a final step with Done, without it the page closes the panel once its `onFinish` succeeds, and an `alternative` closes it itself; branch by recomputing `steps` (only steps after the current one change) |
| Step progress for a flow whose steps another state machine drives           | `PanelStepsIndicator`                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Pick folders from a tree in a step body (a source's scope)                  | `TreePicker`: breadcrumbs, a branch opens on its name, a tick calls `onToggle` and a rejected promise shows its message on the row; the filter narrows the loaded level, and with `search` a term past `minLength` runs `search.run` on the server in the chosen mode, shows its `notice` (a truncated walk) and offers Select all; `rowExtra` adds a per-row control                                                                           |

### Which button style (decision D23)

Patterns above already pick the style; these rules are for a `Button` you place yourself. See them all at `Foundations/Buttons` in Storybook.

| Job                                                                                | `@keboola/design` `Button` variant                              |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| The one main action on a page, in a dialog, on a row                               | `primary` (the default)                                         |
| Any other visible action: header secondary, row actions, form side actions, cards  | `secondary`                                                     |
| Back out of a dialog or panel without doing anything (Cancel, Keep editing, Close) | `invisible`                                                     |
| A quiet control: toolbar, panel close, icon button                                 | `invisible` (in a list toolbar, use `ToolbarButton`)            |
| Delete or revoke something: a row's Delete, a danger zone, the destructive Confirm | `danger`                                                        |
| A text-like action beside other controls (Clear, Undo, Show all)                   | `inline` or `ButtonInline`                                      |
| `outline`                                                                          | never; retired, refused by the `agnes/button-variant` lint rule |

### Status, notices and empty states

| Need                                             | Use                                                                                                                                                                                                                                                                                                                |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Loading, empty, nothing found, failed, no access | `StateView` (the archetypes already use it)                                                                                                                                                                                                                                                                        |
| A page's or list's first load                    | nothing to add: the archetype draws `PageSkeleton` from `query.isPending` (pass `loading` text for screen readers); the shell and router draw it too. Its pieces are `SkeletonRows`, `SkeletonCards` and `SkeletonBlock` (what `StateView state="loading"` renders)                                                |
| A secondary nav while its page loads             | `SideNavSkeleton` (`SettingsFrame` uses it)                                                                                                                                                                                                                                                                        |
| A page-level warning or note                     | `Note` in `IndexPage` `notice`, or `DetailPage`/`FormPage`/`ProseView` `notes`                                                                                                                                                                                                                                     |
| A note inside a section                          | `Note`                                                                                                                                                                                                                                                                                                             |
| A status on a record                             | the `DetailPage` header `status` slot; in a table, a `Badge` from a feature column                                                                                                                                                                                                                                 |
| A result of an action (saved, failed, deleted)   | `toast` from `patterns/toast` (`toast.success(text)`, `toast.error(text)`, an Undo `action`); the shell mounts the one Toaster, a page never renders one. A failed mutation with no `onError` gets an error toast from the query client; one that shows its error in place sets `meta: { errorShownInline: true }` |

### Navigation and identity

| Need                                            | Use                                                                                                                             |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Tabs between sibling pages of one section       | `SectionTabs` (`IndexPage` `tabs`; detail pages have none)                                                                      |
| Tabs inside one page, chosen by the URL         | `UrlTabs` (`?tab=` or `#hash`; `resetParams` drops params such as `page` a tab change invalidates); on a `FormPage`, its `tabs` |
| Switching views of one list                     | `ExclusiveFacetFilter`, not tabs                                                                                                |
| An in-app link                                  | `AppLink`                                                                                                                       |
| The kind of a resource (table, skill, agent...) | `KindTile` (tile) or `KindGlyph` (icon)                                                                                         |
| A logo with an initials fallback                | `LogoOrMonogram`                                                                                                                |
| A connection to another service                 | `ConnectionCard`                                                                                                                |

## Inside other patterns, or not for pages yet

- `PageHeader`: every archetype renders it from its `header` prop; a route
  never places one itself, except a page listed in `bespoke.json`. A list
  title's record count goes in `count`, an explainer button in `help`. `help`
  opens an explanation in the page (a dialog); a link to docs elsewhere is a
  ⋯ `menu` item.
- `SideNavPage` / `SideNav`: rendered by the settings archetypes.
- `DialogHost`: lets a dialog open inside a drawer or panel (`DialogShell`).
- `FacetToggle`, `FilterTabs`: exported but not used by any page and not
  styled for one yet. Use a facet in the `FacetFilter` menu or an
  `ExclusiveFacetFilter` instead.

## Not covered yet

These have no pattern today. Ask before building, and build the pattern, not
the page: a list beside a detail pane (inbox style), page-level
promo or onboarding banners, tabs inside a dialog. The tracking issue is #3131.
