# a-clickable-row-is-a-row

**Status:** accepted

**Rule:** A row or card that opens a record is built with the shared row or card-link pattern, never as a button or a hand-styled link, so it behaves, focuses and looks like every other row.

**Applies to:** every list, table, card grid and panel entry that a person clicks to open a record or a detail view, including rows inside panels and sections.

**Not for:** a control that performs an action rather than opening something (a button), and a link inside running text.

**Why:** A `Button` stretched into a multi-line row, or a styled anchor, gets its own hover, focus, keyboard and layout behaviour, so rows of the same kind differ from page to page and break on narrow screens. The row patterns carry the shared states, the activate behaviour and the row actions.

**Enforcement:**

- spa: a row in a list is a `ListRow` (decision D34); a table row opens through `IndexBody`'s `onRowActivate` or a `TitleCell` link; a card is an `IndexCardLink`. The guard `web/src/patterns/list-row-guard.test.ts` fails a `Button` whose class names a row in a route or feature. Everything else is review only (`agnes-reviewer-ui`).
- jinja: review only.

**Known gaps:**

- A `<div onClick>`, a hand-styled anchor, or a `Button` whose class does not name a row escapes the guard and is caught in review.
