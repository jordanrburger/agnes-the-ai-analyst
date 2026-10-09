### Changed
- **The data package, table and recipe pages read as product pages, not documents.**
  Each opens with a type icon and a strip of key facts (tables, size, last update,
  owner; rows and query mode for a table) instead of an "At a glance" card in the
  side column, and prose sections sit directly on the page while tables and code
  keep their frame. Dates read as "Today" or "3 days ago" with the exact date on
  hover or focus, and sizes use MB rather than MiB.
- **The data package page surfaces caveats before the tables.** A "Watch out for"
  note lists every key gotcha with its table; the tables list gains Rows and Size
  columns, opens a table's details in a side panel on click, and the gotcha badge
  shows its text on hover. "About this package" is clamped behind "Read more". The
  download button now says "Download locally", and admins find "Manage in Admin" in
  the header's ⋯ menu.
- **Long lists stay usable.** A data package's tables and a table's columns show
  the first 25 with "Show all", and a search box in the card's header once a list
  passes 10 items (under the title on phones); a
  package with hundreds of tables or a table with hundreds of columns no longer
  renders every row at once. Long gotcha lists and a recipe's table chips collapse
  behind "Show more" / "+N more".
- **Tables have their own icon.** Data packages keep the database icon; tables get
  a grid icon in the same colour.
- **The detail-page header puts the actions on the title row.** The chat action is
  always secondary, beside the page's main action (Download locally, Preview data,
  Copy SQL), with ⋯ last; the status is a pill beside the title, the description
  runs full width under it, and key facts sit in a band below.
- **The table page shows a table's gotchas, grain, history, partition and source
  system.** Key gotchas appear in a callout under the header and the rest under
  "Good to know"; these were previously visible only in the data package page.
- **The recipe page leads with Copy SQL.** "Adapt with Agnes" sits beside it, the
  tables a recipe touches sit above the SQL as chips that open the table's details in
  a side panel (the same one the data package page uses), and long SQL scrolls
  sideways with an edge fade on narrow screens.
- **Example questions are links that start a chat on every catalog detail page.**
  Without chat access, they show a short note and a copy button per question.
- The data package and recipe detail pages use the white page surface the table
  page and the index pages already use.

### Added
- `GET /api/data-packages/{slug}/detail` returns each table's `rows`, and
  `GET /api/catalog/tables/{table_id}` returns `grain`, `platforms`,
  `partition_col`, `history` and `gotchas`. Both responses normalise stored gotchas
  to `{key, body}` and drop malformed entries.

### Internal
- New web patterns, each with a story and tests: `FactStrip`, `PromptList`,
  `RelatedList` (rows, chips and inline, with an optional `onSelect`), `ReadMore`, `CodeBlock`, `OverflowMenu`,
  `LongList` (with `ListSearch` for a search the page places itself) and `FitGuide`.
  `PageHeader` gains `kind` and `facts`; `DetailPage` gains open (unframed)
  sections, a `wide` layout and a `showcase` variant that scopes the catalog pages'
  styling; `SectionCard` can drop its header divider; `Note` gains an optional
  heading with an icon; `KindGlyph` gains a `table` glyph; `CollapsibleList` gains
  a `wrap` option.
