# exceptions-carry-marks

**Status:** accepted

**Rule:** In a collection, only the rows that need attention carry a mark; settled rows (healthy, done, default) stay quiet, so an exception is the first thing the eye finds.

**Applies to:** record collections and related-record lists where most rows are in the normal state: tables, cards, activity and history lists, and the status column of each.

**Not for:** a column whose whole job is to show every row's state to compare them (a status board a person filters on), and a collection where no state is the common one (the cards of Settings › Connections, where people come to see what they have connected, say Connected: frontend decision D94).

**Why:** A badge, icon or colour on every row makes a long list loud and hides the one row that failed. When the common case is quiet, a failing, waiting or blocked row stands out without a filter.

**Enforcement:**

- spa: `StatusMark` passed `quiet` in a list draws nothing for a settled row (decision D32), so a list built on it follows the rule. Guard: `web/src/patterns/ux-exceptions-carry-marks.test.ts` fails a `StatusMark` in a table `cell` that has no `quiet` (or `bare`) and whose tone is computed or settled, unless its file is in `web/ux-exemptions.json` as `status-board` (a column whose job is to compare every row's state) or `debt`; the number of `debt` entries only goes down. Collections not built on `StatusMark` are review only (`agnes-reviewer-ui`).
- jinja: review only.

**Known gaps:**

- The guard sees `StatusMark` inside a `cell:` of a column definition only; a list that renders rows by hand, or marks every row another way, is review only.
- 16 files are `debt`: their lists can mark settled rows until each is made quiet or exempted as a status board.
- Which states count as settled for a given collection is a judgement the reviewer makes from the page's purpose.
