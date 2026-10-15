# a-clickable-row-is-a-row

**Status:** proposed

**Rule:** A row or card that opens a record is built with the shared row or card-link pattern, never as a button or a hand-styled link, so it behaves, focuses and looks like every other row.

**Applies to:** every list, table, card grid and panel entry that a person clicks to open a record or a detail view, including rows inside panels and sections.

**Not for:** a control that performs an action rather than opening something (a button), and a link inside running text.

**Why:** A `Button` stretched into a multi-line row, or a styled anchor, gets its own hover, focus, keyboard and layout behaviour, so rows of the same kind differ from page to page and break on narrow screens. The row patterns carry the shared states, the activate behaviour and the row actions.

**Enforcement:**

- spa: review only (`agnes-reviewer-ui`). Use the row and card-link patterns the catalogue in `web/src/patterns/README.md` lists.
- jinja: review only.

**Known gaps:**

- No guard detects a button or anchor styled as a row.
