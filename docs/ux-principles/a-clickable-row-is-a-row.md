# a-clickable-row-is-a-row

**Status:** accepted

**Rule:** A row or card that opens a record is built with the shared row or card-link pattern, never as a button or a hand-styled link, so it behaves, focuses and looks like every other row.

**Applies to:** every list, table, card grid and panel entry that a person clicks to open a record or a detail view, including rows inside panels and sections.

**Not for:** a control that performs an action rather than opening something (a button), and a link inside running text.

**Why:** A `Button` stretched into a multi-line row, or a styled anchor, gets its own hover, focus, keyboard and layout behaviour, so rows of the same kind differ from page to page and break on narrow screens. The row patterns carry the shared states, the activate behaviour and the row actions.

**Enforcement:**

- spa: a row in a list is a `ListRow` (decision D34); a table row opens through `IndexBody`'s `onRowActivate` or a `TitleCell` link; a card is an `IndexCardLink`. The guard `web/src/patterns/list-row-guard.test.ts` fails, in a route or feature, a `Button` whose class names a row, a native element other than a control with an `onClick` and no role (or with `role="button"`), and an `a` or `AppLink` whose class is a row (`row`, `*-row`); the files that predate it are in `list-row-baseline.json`, which only shrinks. Everything else is review only (`agnes-reviewer-ui`).
- jinja: review only.

**Known gaps:**

- A hand-styled anchor or `Button` whose class does not name a row, and a clickable element that only delegates link clicks (`NativePage`), are judged in review; four files are in the baseline: the agent builder's ingredient toggle, the agents list and templates rows (`agents-row`), and the native Inbox pane's click delegation.
